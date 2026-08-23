"""
api.py — Phone sync API (FastAPI). Run separately:  python api.py   (port 8502)

Used by the (future) offline phone PWA: pair with a one-time code, then push
local changes and pull a server snapshot. Conflicts are recorded and resolved
in the web app (Settings → Sync).

v2 (/api/v2/sync) is the secure protocol:
- the sync cursor is the device's server-recorded last_sync_at — the client
  cannot pass null/future timestamps to bypass conflict detection;
- every change is validated against per-table field schemas (sync_core);
- compare-and-update is atomic; payload sizes are capped.
v1 (/api/sync) remains for compatibility and is deprecated.

EXPERIMENTAL: this API and the phone pairing flow are under active
development — see README for the caveats.
"""

import os
import time
import threading
from copy import deepcopy
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, HTTPException, Header, Request
from pydantic import BaseModel, Field

from db import (init_db, complete_pairing, device_by_token, touch_device_sync,
                bump_data_revision, get_settings, effective_taxonomy,
                get_data_revision,
                get_sync_conflicts, resolve_sync_conflict_atomic)
from utils import get_rates
from ai.orchestrator import try_deterministic
import sync_core

app = FastAPI(title="Expense Tracker Sync API")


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
    try:
        port = int(os.environ.get("EXPENSE_TRACKER_SYNC_PORT", "8502"))
    except ValueError:
        port = 8502
    return f"http://{ip}:{port}"


# ── Request models ────────────────────────────────────────────────────────────

class PairRequest(BaseModel):
    code: str = Field(max_length=20)
    device_name: str = "Phone"


class Change(BaseModel):
    table: str
    id: str
    fields: dict


class SyncRequest(BaseModel):
    since: Optional[str] = None
    changes: list[Change] = Field(default_factory=list,
                                  max_length=sync_core.MAX_CHANGES)
    # Schema-version negotiation (Sync v3): absent = legacy client, accepted
    # as current; a WRONG version gets 426 Upgrade Required.
    schema_version: Optional[int] = None
    # Large snapshots are paged with a server-bounded integer. Page > 0 is
    # read-only: changes belong on page 0 and are never replayed.
    snapshot_page: int = Field(default=0, ge=0, le=1000)


def _auth(authorization: Optional[str]) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing token")
    token = authorization.removeprefix("Bearer ").strip()
    dev = device_by_token(token)
    if not dev:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return dev


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok", "protocol_version": sync_core.PROTOCOL_VERSION}


def _check_schema_version(req_schema_version: Optional[int]) -> None:
    """426 Upgrade Required when a client names a protocol we don't speak."""
    if req_schema_version is not None and req_schema_version != sync_core.PROTOCOL_VERSION:
        raise HTTPException(
            status_code=426,
            detail={"message": "schema version mismatch — update the app",
                    "required": sync_core.PROTOCOL_VERSION,
                    "received": req_schema_version})


@app.post("/api/pair")
def pair(req: PairRequest, request: Request):
    init_db()
    ip = request.client.host if request.client else "unknown"
    if _pair_rate_limited(ip):
        raise HTTPException(status_code=429,
                            detail="Too many pairing attempts — try again in 10 minutes")
    token = complete_pairing(req.code, req.device_name)
    if not token:
        raise HTTPException(status_code=400, detail="Invalid or expired pairing code")
    dev = device_by_token(token)
    return {"token": token, "user_id": dev["user_id"]}


@app.post("/api/sync", deprecated=True)
def sync_v1(req: SyncRequest, authorization: Optional[str] = Header(default=None)):
    """DEPRECATED: client-supplied `since` is not trusted going forward.
    Use /api/v2/sync (server-issued cursor)."""
    init_db()
    dev = _auth(authorization)
    since = sync_core.parse_since(req.since)
    result = sync_core.apply_changes(dev["user_id"],
                                     [c.model_dump() for c in req.changes], since)
    _bump_after_sync(dev["user_id"], result)
    touch_device_sync(dev["id"])
    snap, _truncated = sync_core.snapshot(dev["user_id"], since)
    return {"applied": result["applied"], "conflicts": result["conflicts"],
            "snapshot": snap}


def _bump_after_sync(user_id: int, result: dict) -> None:
    """Invalidate the web app's cached readers after any real change — the
    API and the web app share one database and one data-revision counter."""
    if result.get("applied") or result.get("conflicts"):
        bump_data_revision(user_id, include_household=True)


@app.post("/api/v2/sync")
def sync_v2(req: SyncRequest, authorization: Optional[str] = Header(default=None)):
    init_db()
    _check_schema_version(req.schema_version)
    dev = _auth(authorization)
    if req.snapshot_page > 0 and req.changes:
        raise HTTPException(status_code=400,
                            detail="snapshot continuation pages cannot contain changes")
    # Server-owned paging state prevents a client from forging the keyset
    # cursor and advancing its trusted conflict timestamp.
    with _snapshot_lock:
        if req.snapshot_page == 0:
            state = {
                "page": 0,
                "since": sync_core.parse_since(dev.get("last_sync_at")),
                "started_at": None,
                "after": {},
            }
            _snapshot_sessions[dev["id"]] = state
        else:
            state = _snapshot_sessions.get(dev["id"])
            if state is None or state["page"] != req.snapshot_page:
                raise HTTPException(
                    status_code=409,
                    detail="snapshot session expired or page is out of order; restart at page 0")
        state = deepcopy(state)
    since = state["since"]
    result = sync_core.apply_changes(dev["user_id"],
                                     [c.model_dump() for c in req.changes], since)
    _bump_after_sync(dev["user_id"], result)
    if req.snapshot_page == 0:
        with _snapshot_lock:
            current = _snapshot_sessions.get(dev["id"])
            if current is None or current["page"] != 0:
                raise HTTPException(status_code=409,
                                    detail="snapshot session was replaced; restart at page 0")
            current["started_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
            state = deepcopy(current)
    snap, truncated, next_after = sync_core.snapshot_page(
        dev["user_id"], since, after=state["after"],
        until=state["started_at"])
    with _snapshot_lock:
        current = _snapshot_sessions.get(dev["id"])
        if current is None or current["page"] != req.snapshot_page:
            raise HTTPException(status_code=409,
                                detail="snapshot session was replaced; restart at page 0")
        if truncated:
            current["after"] = next_after
            current["page"] += 1
        else:
            _snapshot_sessions.pop(dev["id"], None)
    if not truncated:
        touch_device_sync(dev["id"], state["started_at"])
    return {"applied": result["applied"], "conflicts": result["conflicts"],
            "failed": result["failed"], "snapshot": snap,
            "truncated": truncated, "snapshot_page": req.snapshot_page}


@app.get("/api/v2/bootstrap")
def bootstrap(authorization: Optional[str] = Header(default=None)):
    """One-shot pull for a freshly paired phone (Sync v3).

    Returns everything a client needs before its first delta sync: an
    explicit non-secret settings subset, the CANONICAL rates
    JSON (same engine as desktop money math), the effective per-user
    taxonomy (honoring renames/deletes), and the current data revision so
    the client can detect divergence. Read-only; requires a valid token.
    """
    init_db()
    dev = _auth(authorization)
    uid = dev["user_id"]
    settings = get_settings(uid)
    mobile_settings = {key: settings.get(key) for key in _MOBILE_SETTINGS_KEYS}
    cats, cats_dict = effective_taxonomy(uid)
    return {
        "user_id": uid,
        "protocol_version": sync_core.PROTOCOL_VERSION,
        "revision": get_data_revision(uid),
        "settings": mobile_settings,
        "rates": get_rates(settings),
        "taxonomy": {"categories": cats, "subcategories": cats_dict},
        "server_time": datetime.now(timezone.utc).isoformat(),
    }

class AskIn(BaseModel):
    """One Ask question from the phone. Deterministic surface only —
    see ai.orchestrator.try_deterministic."""
    question: str


@app.post("/api/v2/ask")
def ask_question(req: AskIn,
                 authorization: Optional[str] = Header(default=None)):
    """Deterministic Ask over Sync v3: mutation proposals (A7, never
    executed server-side) and fast-route tool answers computed against
    THIS user's data. Questions needing the local LLM return
    requires_local_model=true so the phone can say so honestly."""
    init_db()
    dev = _auth(authorization)
    result = try_deterministic(dev["user_id"], req.question, settings={})
    if result is None:
        return {"answer": None, "tool_calls": [], "proposal": None,
                "error": None, "requires_local_model": True,
                "protocol_version": sync_core.PROTOCOL_VERSION}
    result.setdefault("proposal", None)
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


@app.post("/api/v2/ask/apply")
def apply_proposal(req: ApplyProposalIn,
                   authorization: Optional[str] = Header(default=None)):
    """Execute one CONFIRMED advisor proposal from the phone.

    Mirrors the desktop confirm-card contract: rate-capped at
    MAX_AGENT_MUTATIONS_PER_DAY per rolling 24h; amounts above the user's
    confirm threshold require confirmed=true (the phone shows its own
    card first). Every field is re-validated in services.commands."""
    init_db()
    dev = _auth(authorization)
    uid = dev["user_id"]
    from services import commands as _cmd
    if _cmd.mutation_rate_limited(uid):
        raise HTTPException(status_code=429, detail=(
            "agent mutation cap reached "
            f"({_cmd.MAX_AGENT_MUTATIONS_PER_DAY}/24h)"))
    if req.type != "budget_change":
        raise HTTPException(status_code=422,
                            detail="unsupported proposal type")
    amount = float(req.amount_eur or 0)
    if not req.confirmed and _cmd.mutation_requires_confirmation(uid, amount):
        return {"applied": False,
                "requires_confirmation": True,
                "threshold_eur": _cmd.confirm_threshold_eur(uid)}
    try:
        res = _cmd.set_budget(uid, str(req.category or ""),
                              float(req.amount_eur or 0),
                              year=req.year, month=req.month)
    except _cmd.CommandError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _cmd.record_agent_mutation(uid)
    return {"applied": True, "requires_confirmation": False,
            "revision": res.revision,
            "affected_ids": list(res.affected_ids)}


class ResolveRequest(BaseModel):
    """Phone-side conflict resolution (Sync v3). "device" applies the
    device value to the server record; "server" keeps the PC version."""
    choice: str


@app.get("/api/v2/conflicts")
def list_conflicts(resolved: bool = False,
                   authorization: Optional[str] = Header(default=None)):
    """Unresolved sync conflicts for this device's user (newest first),
    capped at 100. Additive Sync v3 surface: until now only the desktop
    Settings UI could see these."""
    init_db()
    dev = _auth(authorization)
    rows = get_sync_conflicts(dev["user_id"], resolved=resolved)[:100]
    return {"conflicts": rows, "count": len(rows)}


@app.post("/api/v2/conflicts/{conflict_id}/resolve")
def resolve_conflict(conflict_id: int, req: ResolveRequest,
                     authorization: Optional[str] = Header(default=None)):
    """Resolve one conflict. choice="device" writes the device value into
    the server record first; choice="server" keeps the PC version. Both
    mark the conflict resolved. Cross-user ids resolve to 404."""
    init_db()
    dev = _auth(authorization)
    if req.choice not in ("device", "server"):
        raise HTTPException(status_code=422, detail="choice must be device or server")
    uid = dev["user_id"]
    try:
        result = resolve_sync_conflict_atomic(uid, conflict_id, req.choice)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="conflict not found")
    if not result["resolved"]:
        raise HTTPException(status_code=409, detail="conflict already resolved")
    return result


if __name__ == "__main__":
    import uvicorn
    kwargs = {"host": "0.0.0.0", "port": 8502}
    if os.environ.get("EXPENSE_TRACKER_TLS") == "1":
        from app_paths import state_dir
        cert_dir = os.path.join(state_dir(), "certs")
        cert = os.path.join(cert_dir, "cert.pem")
        key = os.path.join(cert_dir, "key.pem")
        if os.path.exists(cert) and os.path.exists(key):
            kwargs.update(ssl_certfile=cert, ssl_keyfile=key)
    uvicorn.run(app, **kwargs)
