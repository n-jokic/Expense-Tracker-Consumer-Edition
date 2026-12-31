"""
api.py — Phone sync API (FastAPI). Run separately:  python api.py   (port 8502)

Used by the (future) offline phone PWA: pair with a one-time code, then push
local changes and pull a server snapshot. Conflicts are recorded and resolved
in the web app (Settings → Sync).

v2 (/api/v2/sync) is the secure protocol:
- every completed response carries a cursor. The client returns the last one
  it stored, so rows of a lost response are sent again;
- the device's server-recorded last_sync_at caps every client timestamp — the
  client cannot pass null/future timestamps to bypass conflict detection;
- every change is validated against per-table field schemas (sync_core);
- compare-and-update is atomic; payload sizes are capped.
Schema-version negotiation (Sync v4) rides on top of it; the deprecated v1
transport (/api/sync) has been removed — exactly one generation remains.

EXPERIMENTAL: this API and the phone pairing flow are under active
development — see README for the caveats.
"""

import os
import time
import threading
from copy import deepcopy
from datetime import date, datetime, timezone
from typing import Annotated, Optional

from fastapi import FastAPI, HTTPException, Header, Path, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from db import (init_db, complete_pairing, device_by_token, issued_cursors, touch_device_sync,
                new_sync_cursor, forget_future_cursors, bump_data_revision, get_settings,
                get_budgets, effective_taxonomy, get_data_revision, get_household_by_member, get_session,
                get_sync_conflicts, resolve_sync_conflict_atomic)
from utils import get_rates
from ai.orchestrator import try_deterministic
import sync_core
from services import sync_admin_commands
from domain.errors import (
    # Re-exported so this module's contract surface still names ErrorResponse
    # (identity-pinned by tests/test_error_envelope.py).
    ErrorResponse,
    error_payload as _error,
    error_responses as _error_responses,
    http_error as _http_error,
    unexpected_error as _unexpected_error,
    validation_error as _validation_error,
)

app = FastAPI(title="Expense Tracker Sync API")


# ── Project API error envelope ────────────────────────────────────────────────
# AGENTS.md law: "All errors use the project API error schema. No ad-hoc error
# shapes." Every failure on this API responds
#   {"error": {"code": "...", "message": "...", "details": {...}|null}}
# The envelope models and exception handlers are shared with the desktop API
# via domain/errors.py, so both apps emit one contract (drift-guarded by
# tests/test_error_envelope.py).

app.add_exception_handler(RequestValidationError, _validation_error)
app.add_exception_handler(HTTPException, _http_error)
app.add_exception_handler(StarletteHTTPException, _http_error)
app.add_exception_handler(Exception, _unexpected_error)


# Above any real sync: 500 changes with the largest allowed unknown fields
# (8 KB each) and long texts stay below it.
MAX_BODY_BYTES = 10 * 1024 * 1024


class BodyLimit:
    """Stop reading a request body at MAX_BODY_BYTES. FastAPI reads the body
    before the token check, so anyone on the network can send one."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        size = 0

        async def limited():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail={
                    "code": "BODY_TOO_LARGE",
                    "message": "The request is too large"})
            return message

        await self.app(scope, limited, send)


app.add_middleware(BodyLimit)


# ── Pairing rate limiting (in-memory, per client IP) ─────────────────────────
_PAIR_WINDOW_S = 600          # 10 minutes
_PAIR_MAX_ATTEMPTS = 5
_pair_lock = threading.Lock()
_pair_attempts: dict = {}

# Active keyset cursors are server-owned so a client cannot forge a pull
# cursor and thereby advance its trusted conflict timestamp. A restart simply
# makes a continuation return 409; page zero safely starts the pull again.
_snapshot_lock = threading.Lock()
_snapshot_sessions: dict[str, dict] = {}

_MOBILE_SETTINGS_KEYS = (
    "default_currency", "monthly_budget", "fun_money", "fun_categories",
    "travel_budget", "travel_categories", "salary_day",
    "bill_reminder_days", "agent_confirm_threshold_eur",
    "rates_updated_at",
)


def _pair_rate_limited(ip: str) -> bool:
    now = time.monotonic()
    with _pair_lock:
        # Bound the in-memory dict: forget idle IPs beyond a sane cap.
        if len(_pair_attempts) > 1000:
            _pair_attempts.clear()
        attempts = [t for t in _pair_attempts.get(ip, [])
                    if now - t < _PAIR_WINDOW_S]
        _pair_attempts[ip] = attempts
        if len(attempts) >= _PAIR_MAX_ATTEMPTS:
            return True
        attempts.append(now)
        return False


def _sync_api_port() -> int:
    for name in ("EXPENSE_TRACKER_API_PORT", "EXPENSE_TRACKER_SYNC_PORT"):
        try:
            port = int(os.environ.get(name, ""))
        except (TypeError, ValueError):
            continue
        if 1 <= port <= 65535:
            return port
    return 8502


def sync_tls_enabled() -> bool:
    """HTTPS is the default. EXPENSE_TRACKER_TLS=0 turns it off."""
    return os.environ.get("EXPENSE_TRACKER_TLS") != "0"


def pairing_payload(code: str) -> dict:
    """What the pairing QR code carries. The phone accepts only the
    certificate with this fingerprint, so it needs no public authority."""
    payload = {"url": sync_api_url(), "code": code}
    if sync_tls_enabled():
        from make_cert import cert_fingerprint
        payload["cert"] = cert_fingerprint()
    return payload


def sync_api_url() -> str:
    """Best-effort LAN URL of this sync API for QR pairing payloads.

    Uses a UDP 'connected' socket trick to find the primary LAN address
    without sending packets; falls back to localhost when offline. The port
    honors EXPENSE_TRACKER_SYNC_PORT so reverse proxies can advertise their
    own public URL.
    """
    import socket
    ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        pass
    port = _sync_api_port()
    scheme = "https" if sync_tls_enabled() else "http"
    return f"{scheme}://{ip}:{port}"


# ── Request models ────────────────────────────────────────────────────────────

class PairRequest(BaseModel):
    code: str = Field(max_length=20)
    device_name: str = Field(default="Phone", max_length=80)


class Change(BaseModel):
    table: str
    id: Optional[str] = None
    fields: dict
    # Cursor the device had stored when the user made this edit. Absent if it
    # had none, and for older clients: these send no `since` either, and the
    # server's own cursor is used.
    base: Optional[str] = None


class SyncRequest(BaseModel):
    # Last cursor the device stored. Absent for older clients.
    since: Optional[str] = None
    changes: list[Change] = Field(default_factory=list,
                                  max_length=sync_core.MAX_CHANGES)
    # Schema-version negotiation (Sync v3): absent = legacy client, accepted
    # as current; a WRONG version gets 426 Upgrade Required.
    schema_version: Optional[int] = None
    client_name: Optional[str] = Field(default=None, max_length=80)
    # Large snapshots are paged with a server-bounded integer. Page > 0 is
    # read-only: changes belong on page 0 and are never replayed.
    snapshot_page: int = Field(default=0, ge=0, le=1000)


def _auth(request: Request, authorization: Optional[str]) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail={
            "code": "UNAUTHORIZED", "message": "Missing token"})
    token = authorization.removeprefix("Bearer ").strip()
    dev = device_by_token(token)
    if not dev:
        raise HTTPException(status_code=401, detail={
            "code": "UNAUTHORIZED", "message": "Invalid or expired token"})
    # Its token was sent in plain text before, so others can know it (NJO-76).
    if request.url.scheme == "https" and not dev["paired_over_https"]:
        raise HTTPException(status_code=401, detail={
            "code": "UNAUTHORIZED",
            "message": "This phone was paired without HTTPS. Pair it again with a new QR code"})
    return dev


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok", "protocol_version": sync_core.PROTOCOL_VERSION}


def _check_schema_version(req_schema_version: Optional[int], client_name: Optional[str] = None) -> None:
    """Return a structured incompatibility for clients naming an old schema."""
    if req_schema_version is not None and req_schema_version != sync_core.PROTOCOL_VERSION:
        # Negotiation semantics ride INSIDE details so clients can decide
        # which side to upgrade (sync-transport.md rule 4).
        raise HTTPException(
            status_code=426,
            detail={"code": "SYNC_PROTOCOL_INCOMPATIBLE",
                    "message": "schema version mismatch — update the app",
                    "details": {"required": sync_core.PROTOCOL_VERSION,
                                "received": req_schema_version,
                                "client": client_name,
                                "supported_versions": [sync_core.PROTOCOL_VERSION]}})


@app.post("/api/pair", responses=_error_responses(400, 413, 422, 429))
def pair(req: PairRequest, request: Request):
    init_db()
    ip = request.client.host if request.client else "unknown"
    if _pair_rate_limited(ip):
        raise HTTPException(status_code=429, detail={
            "code": "PAIRING_RATE_LIMITED",
            "message": "Too many pairing attempts — try again in 10 minutes"})
    token = complete_pairing(req.code, req.device_name,
                             over_https=request.url.scheme == "https")
    if not token:
        raise HTTPException(status_code=400, detail={
            "code": "PAIRING_CODE_INVALID",
            "message": "Invalid or expired pairing code"})
    dev = device_by_token(token)
    return {"token": token, "user_id": dev["user_id"]}


def _bump_after_sync(user_id: int, result: dict) -> None:
    """Invalidate the web app's cached readers after any real change — the
    API and the web app share one database and one data-revision counter."""
    if result.get("applied") or result.get("conflicts"):
        bump_data_revision(user_id, include_household=True)


@app.post(
    "/api/v2/sync",
    responses={
        426: {
            "description": "The client requested an unsupported sync schema version.",
            "content": {
                "application/json": {
                    "example": _error(
                        "SYNC_PROTOCOL_INCOMPATIBLE",
                        "schema version mismatch — update the app",
                        {"required": sync_core.PROTOCOL_VERSION,
                         "received": 3,
                         "client": "mobile-v3",
                         "supported_versions": [sync_core.PROTOCOL_VERSION]}),
                }
            },
        },
        **_error_responses(400, 401, 409, 413, 422, 500),
    },
)
def sync_v2(request: Request, req: SyncRequest, authorization: Optional[str] = Header(default=None)):
    init_db()
    _check_schema_version(req.schema_version, req.client_name)
    forget_future_cursors()
    dev = _auth(request, authorization)
    if req.snapshot_page > 0 and req.changes:
        raise HTTPException(status_code=400, detail={
            "code": "SNAPSHOT_PAGE_INVALID",
            "message": "snapshot continuation pages cannot contain changes"})
    cursors = issued_cursors(dev["user_id"])
    # Server-owned paging state prevents a client from forging the keyset
    # cursor and advancing its trusted conflict timestamp.
    with _snapshot_lock:
        if req.snapshot_page == 0:
            state = {
                "page": 0,
                # A device that never finished a sync gets everything. The same holds for a
                # cursor of another PC with a copy of the data: the device can show its rows.
                "since": (sync_core.earlier_cursor(req.since, dev["last_sync_at"])
                          if dev.get("last_sync_at") and (
                              req.since is None or sync_core.parse_since(req.since) in cursors)
                          else None),
                "started_at": None,
                "after": {},
                "resend": [],
            }
            _snapshot_sessions[dev["id"]] = state
        else:
            state = _snapshot_sessions.get(dev["id"])
            if state is None or state["page"] != req.snapshot_page:
                raise HTTPException(
                    status_code=409,
                    detail={"code": "SNAPSHOT_SESSION_EXPIRED",
                            "message": "snapshot session expired or page is "
                                       "out of order; restart at page 0"})
        state = deepcopy(state)
    since = state["since"]

    def had_cursor(base):
        """Whether this PC gave ``base`` to a phone of the user. It can also be from another
        PC with a copy of the data, and the times of the two PCs say nothing about that."""
        if not base:  # an app that sends `since` also sends `base`
            return req.since is None and dev["last_sync_at"] is not None
        return sync_core.parse_since(base) in cursors
    result = sync_core.apply_changes(
        dev["user_id"],
        [{**c.model_dump(), "had_cursor": had_cursor(c.base)} for c in req.changes],
        dev["last_sync_at"])
    _bump_after_sync(dev["user_id"], result)
    if req.snapshot_page == 0:
        started_at = new_sync_cursor(dev["id"])
        with _snapshot_lock:
            current = _snapshot_sessions.get(dev["id"])
            if current is None or current["page"] != 0:
                raise HTTPException(status_code=409, detail={
                    "code": "SNAPSHOT_SESSION_REPLACED",
                    "message": "snapshot session was replaced; restart at page 0"})
            current["started_at"] = started_at
            current["resend"] = result["resend"]
            state = deepcopy(current)
    snap, truncated, next_after = sync_core.snapshot_page(
        dev["user_id"], since, after=state["after"],
        until=state["started_at"], resend=state["resend"])
    with _snapshot_lock:
        current = _snapshot_sessions.get(dev["id"])
        if current is None or current["page"] != req.snapshot_page:
            raise HTTPException(status_code=409, detail={
                "code": "SNAPSHOT_SESSION_REPLACED",
                "message": "snapshot session was replaced; restart at page 0"})
        if truncated:
            current["after"] = next_after
            current["page"] += 1
        else:
            _snapshot_sessions.pop(dev["id"], None)
    if not truncated:
        touch_device_sync(dev["id"], state["started_at"])
    return {"applied": result["applied"], "conflicts": result["conflicts"],
            "failed": result["failed"], "snapshot": snap,
            "truncated": truncated, "snapshot_page": req.snapshot_page,
            "cursor": None if truncated else state["started_at"].isoformat()}


@app.get("/api/v2/bootstrap", responses=_error_responses(401, 422, 500))
def bootstrap(request: Request, authorization: Optional[str] = Header(default=None)):
    """One-shot pull for a freshly paired phone (Sync v4).

    Returns everything a client needs before its first delta sync: an
    explicit non-secret settings subset, the CANONICAL rates
    JSON (same engine as desktop money math), the effective per-user
    taxonomy (honoring renames/deletes), the category budgets (read-only on
    the phone: their integer ids cannot sync), and the current data revision so
    the client can detect divergence. Read-only; requires a valid token.
    """
    init_db()
    dev = _auth(request, authorization)
    uid = dev["user_id"]
    settings = get_settings(uid)
    mobile_settings = {key: settings.get(key) for key in _MOBILE_SETTINGS_KEYS}
    cats, cats_dict = effective_taxonomy(uid)
    # Old rows can hold NULLs. Without a month or category a budget counts nowhere.
    budgets = get_budgets(uid).dropna(subset=["year", "month", "category"]).fillna(
        {"subcategory": "", "budgeted_eur": 0.0})
    household = get_household_by_member(uid)
    membership_key = (f"{household['id']}:{household.get('membership_revision', 0)}"
                      if household else "")
    return {
        "user_id": uid,
        "household_id": int(household["id"]) if household else None,
        "household_membership": membership_key,
        "protocol_version": sync_core.PROTOCOL_VERSION,
        "revision": get_data_revision(uid),
        "settings": mobile_settings,
        "rates": get_rates(settings),
        "taxonomy": {"categories": cats, "subcategories": cats_dict},
        "budgets": [{"year": int(b["year"]), "month": int(b["month"]),
                     "category": b["category"], "subcategory": b["subcategory"],
                     "budgeted_eur": float(b["budgeted_eur"])}
                    for b in budgets.to_dict("records")],
        "server_time": datetime.now(timezone.utc).isoformat(),
    }

class AskIn(BaseModel):
    """One Ask question from the phone. Deterministic surface only —
    see ai.orchestrator.try_deterministic."""
    question: str = Field(max_length=2000)  # as on the desktop


@app.post("/api/v2/ask", responses=_error_responses(401, 413, 422, 500))
def ask_question(request: Request, req: AskIn,
                 authorization: Optional[str] = Header(default=None)):
    """Deterministic Ask over Sync v4: mutation proposals (A7, never
    executed server-side) and fast-route tool answers computed against
    THIS user's data. Questions needing the local LLM return
    requires_local_model=true so the phone can say so honestly."""
    init_db()
    dev = _auth(request, authorization)
    result = try_deterministic(dev["user_id"], req.question, settings={})
    if result is None:
        return {"answer": None, "tool_calls": [], "proposal": None,
                "error": None, "requires_local_model": True,
                "protocol_version": sync_core.PROTOCOL_VERSION}
    result.setdefault("proposal", None)
    proposal = result["proposal"]
    if proposal and proposal["category"]:
        from services.budget_commands import budget_target
        proposal["current_eur"], proposal["revision"] = budget_target(
            dev["user_id"], category=proposal["category"],
            year=proposal["year"], month=proposal["month"])
    result["requires_local_model"] = False
    result["protocol_version"] = sync_core.PROTOCOL_VERSION
    return result


class ApplyProposalIn(BaseModel):
    """Phone-side confirmation of an A7 advisor proposal (#26 parity).
    Re-validated server-side via services.commands.set_budget — the stored
    or transmitted proposal is never trusted blindly."""
    type: str
    category: Optional[str] = None
    amount_eur: Optional[float] = None
    year: Optional[int] = None
    month: Optional[int] = None
    confirmed: bool = False


@app.post("/api/v2/ask/apply", responses=_error_responses(400, 401, 409, 413, 422, 429, 500))
def apply_proposal(request: Request, req: ApplyProposalIn,
                   idempotency_key: Optional[str] = Header(
                       default=None, alias="Idempotency-Key"),
                   if_match: Optional[str] = Header(
                       default=None, alias="If-Match"),
                   authorization: Optional[str] = Header(default=None)):
    """Execute one CONFIRMED advisor proposal from the phone.

    Mirrors the desktop confirm-card contract: rate-capped at
    MAX_AGENT_MUTATIONS_PER_DAY per rolling 24h; amounts above the user's
    confirm threshold require confirmed=true (the phone shows its own
    card first). Every field is re-validated in services.commands.

    Idempotency-Key makes a retry return the first result. If-Match is the
    proposal's revision: a budget that changed since then is a 409. Older
    phones send neither and keep the unchecked behavior."""
    init_db()
    dev = _auth(request, authorization)
    uid = dev["user_id"]
    from services import budget_commands
    from services.commands import confirm_threshold_eur
    if req.type != "budget_change":
        raise HTTPException(status_code=422, detail={
            "code": "UNSUPPORTED_PROPOSAL_TYPE",
            "message": "unsupported proposal type"})
    today = date.today()
    try:
        outcome = budget_commands.apply_budget_proposal(
            uid, category=req.category, amount_eur=req.amount_eur,
            year=req.year or today.year, month=req.month or today.month,
            confirmed=req.confirmed, if_match=if_match,
            idempotency_key=idempotency_key, require_revision=False)
    except budget_commands.BudgetCommandError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    if outcome is None:
        return {"applied": False,
                "requires_confirmation": True,
                "threshold_eur": confirm_threshold_eur(uid)}
    return {"applied": True, "requires_confirmation": False,
            "revision": outcome.revision,
            "affected_ids": list(outcome.affected_ids)}


class ResolveRequest(BaseModel):
    """Phone-side conflict resolution (Sync v4). "device" applies the
    device value to the server record; "server" keeps the PC version."""
    choice: str


@app.get("/api/v2/conflicts", responses=_error_responses(401, 422, 500))
def list_conflicts(request: Request, resolved: bool = False,
                   authorization: Optional[str] = Header(default=None)):
    """Unresolved sync conflicts for this device's user (newest first),
    capped at 100. Additive Sync v4 surface: until now only the desktop
    Settings UI could see these. ``server_value`` of an open conflict is the
    record as it is now, and ``revision`` identifies both versions."""
    init_db()
    dev = _auth(request, authorization)
    rows = (get_sync_conflicts(dev["user_id"], resolved=True)[:100] if resolved
            else sync_admin_commands.open_conflicts(dev["user_id"]))
    return {"conflicts": rows, "count": len(rows)}


@app.post("/api/v2/conflicts/{conflict_id}/resolve",
          responses=_error_responses(401, 404, 409, 413, 422, 500))
def resolve_conflict(request: Request, conflict_id: Annotated[int, Path(ge=0, le=2**63 - 1)],
                     req: ResolveRequest,
                     if_match: Optional[str] = Header(default=None, alias="If-Match"),
                     authorization: Optional[str] = Header(default=None)):
    """Resolve one conflict. choice="device" writes the device value into
    the server record first; choice="server" keeps the PC version. Both
    mark the conflict resolved. Cross-user ids resolve to 404.

    If-Match is the ``revision`` of the conflict that the user saw. If the
    record changed since then, choice="device" is a 409 and writes nothing.
    If the device value cannot be written, for example because the record is
    gone, it is a 422 and the conflict stays open.
    Older phones send none: their last sync decides."""
    init_db()
    dev = _auth(request, authorization)
    if req.choice not in ("device", "server"):
        raise HTTPException(status_code=422, detail={
            "code": "CONFLICT_CHOICE_INVALID",
            "message": "choice must be device or server"})
    uid = dev["user_id"]
    try:
        with get_session() as session:
            result = resolve_sync_conflict_atomic(
                uid, conflict_id, req.choice, session=session,
                check=lambda session, conflict: sync_admin_commands.check_seen(
                    session, uid, conflict, if_match, dev["last_sync_at"]))
            if result and result["resolved"] and req.choice == "device":
                if not result["applied"]:  # rolls back, so the phone's version is not lost
                    raise ValueError(
                        "The PC could not write this version, for example because the entry "
                        "was deleted there, so nothing was saved. Choose the version of the "
                        "PC to close this conflict")
                bump_data_revision(uid, session=session)
    except sync_admin_commands.ConflictChanged:
        raise HTTPException(status_code=409, detail={
            "code": "CONFLICT_CHANGED",
            "message": "The PC changed this entry again, so nothing was saved. "
                       "Sync to see its new values, then choose again"})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={
            "code": "CONFLICT_RESOLVE_INVALID", "message": str(exc)})
    if result is None:
        raise HTTPException(status_code=404, detail={
            "code": "CONFLICT_NOT_FOUND", "message": "conflict not found"})
    if not result["resolved"]:
        raise HTTPException(status_code=409, detail={
            "code": "CONFLICT_ALREADY_RESOLVED",
            "message": "conflict already resolved"})
    return result


if __name__ == "__main__":
    import uvicorn
    kwargs = {"host": "0.0.0.0", "port": _sync_api_port()}
    if sync_tls_enabled():
        from make_cert import ensure_cert
        cert, key = ensure_cert()
        kwargs.update(ssl_certfile=cert, ssl_keyfile=key)
    uvicorn.run(app, **kwargs)
