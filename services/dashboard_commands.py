"""services/dashboard_commands.py — the single write path for dashboards.

Law: service-owned writes. The desktop API layer (server/desktop/
dashboard_api.py) maps the typed rejections below onto HTTP envelopes; it
never touches the session itself.

One command = ONE transaction = one audit entry + dashboard revision bump,
exactly matching the wire behavior these commands took over from the API
handlers:

* create — active-count limit, name-uniqueness pre-checks, scope
  normalization via the shared sync_core helpers, default-pin demotion of
  siblings (no audit rows for demotions), revision=1, audit CREATE
  {"name": ...}; an IntegrityError from the flush maps to NAME_EXISTS.
* update — ordered If-Match semantics AFTER the not-found check
  (404 -> 428 required -> 400 invalid -> 409 conflict), no-op empty patch,
  name-uniqueness, scope normalization (its added scope/household_id keys
  land in the audited field list), demote-on-pin, revision+1, updated_at,
  audit UPDATE {"fields": [...]}.
* soft delete — tombstone (deleted_at), is_default cleared, revision+1,
  updated_at, audit DELETE {"soft": True}.

Every command also accepts an optional ``idempotency_key``: when supplied it
is claimed durably in the same transaction (shared mutation_idempotency
table), an exact retry replays the cached result, and reusing a key with a
different payload raises DashboardIdempotencyConflict (409
IDEMPOTENCY_KEY_REUSED).

Definition validation stays in the domain layer
(domain.dashboard_definition.validate_dashboard_definition) and is invoked
here so direct service callers get the same guarantees the API's pydantic
validators give HTTP callers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from domain.dashboard_definition import validate_dashboard_definition
from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  store_result_on_marker)

MAX_DASHBOARDS = 20

_NOT_FOUND_DETAIL = {"code": "DASHBOARD_NOT_FOUND",
                     "message": "Dashboard not found"}
_NAME_EXISTS_DETAIL = {"code": "DASHBOARD_NAME_EXISTS",
                       "message": "Dashboard name already exists",
                       "details": None}
_LIMIT_DETAIL = {"code": "DASHBOARD_LIMIT",
                 "message": "A user may have at most 20 dashboards",
                 "details": None}
_IDEMPOTENCY_CONFLICT_DETAIL = {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency key reused with a different payload",
    "details": None}


class DashboardCommandError(Exception):
    """A dashboard command was rejected before any write was committed.

    ``status`` is the HTTP status the API layer maps it to and ``detail``
    the exact wire payload, so the response envelope cannot drift from the
    service contract.
    """

    status = 400

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("message")) or "dashboard command rejected")
        self.detail = dict(detail)


class DashboardNotFound(DashboardCommandError):
    status = 404


class DashboardLimit(DashboardCommandError):
    status = 400


class DashboardNameExists(DashboardCommandError):
    status = 409


class DashboardScopeInvalid(DashboardCommandError):
    status = 400


class DashboardDefinitionInvalid(DashboardCommandError):
    status = 400


class DashboardRevisionRequired(DashboardCommandError):
    status = 428


class DashboardRevisionInvalid(DashboardCommandError):
    status = 400


class DashboardRevisionConflict(DashboardCommandError):
    status = 409


class DashboardIdempotencyConflict(DashboardCommandError):
    status = 409


class DashboardIdempotencyInvalid(DashboardCommandError):
    status = 400


class DashboardIdempotencyUnknownOutcome(DashboardCommandError):
    status = 409


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: DashboardIdempotencyConflict(
        dict(_IDEMPOTENCY_CONFLICT_DETAIL)),
    on_invalid=lambda exc: DashboardIdempotencyInvalid(
        {"code": "IDEMPOTENCY_KEY_INVALID", "message": str(exc),
         "details": None}),
    on_unknown=lambda exc: DashboardIdempotencyUnknownOutcome({
        "code": "IDEMPOTENCY_UNKNOWN_OUTCOME",
        "message": "The outcome of a previous attempt with this Idempotency-Key "
                   "is unknown — check your dashboards, then retry with a NEW key.",
        "details": None}))


def _engine(operation: str) -> IdempotencyEngine:
    """CALLER_TXN engine: the claim rides the command's own transaction, so
    a failure rolls the claim back with the write — nothing to release
    (NEVER_RELEASE_ON_UNKNOWN; the crash-window claim stays claimed)."""
    return IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.CALLER_TXN,
        release_policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN)


@dataclass(frozen=True)
class DashboardRecord:
    """Detached snapshot of one dashboard row (safe to read post-commit)."""

    id: str
    user_id: int
    name: str
    scope: str
    household_id: int | None
    definition_json: dict
    definition_version: int
    revision: int
    is_default: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row) -> "DashboardRecord":
        return cls(
            id=str(row.id), user_id=int(row.user_id), name=row.name,
            scope=row.scope, household_id=row.household_id,
            definition_json=row.definition_json,
            definition_version=int(row.definition_version),
            revision=int(row.revision), is_default=bool(row.is_default),
            created_at=row.created_at, updated_at=row.updated_at,
        )


def _session():
    from db import get_engine
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


def _request_hash(payload: dict) -> str:
    """Stable hash over the logical request payload (canonical JSON)."""
    return canonical_request_hash(payload)


def _claim(session, user_id: int, operation: str, idempotency_key: str | None,
           request_hash: str):
    """Claim an optional Idempotency-Key durably inside the command txn.

    Reuses the shared mutation_idempotency machinery (db._claim_idempotency —
    the same table and semantics as the expense mutations), so dashboard
    retries get one durable row per (actor, operation, key), cached-response
    replay for an exact retry, and a typed conflict when the same key carries
    a different payload. Returns ``(marker, replay)``; both None when no key
    was supplied.

    5E-0 decision — NOT migrated onto idempotency.run_idempotent: that
    scaffold is the SEPARATE_TXN lifecycle (claim commits alone before the
    write; result stored post-success; release on failure). Here the claim
    rides the CALLER's transaction (ClaimMode.CALLER_TXN): the snapshot is
    attached to the marker pre-commit, commit/rollback of the command's own
    session IS the arbitration (there is nothing to release), and the cached
    payload is a full dashboard record, not the shared outcome shape. Forcing
    that through the SEPARATE_TXN scaffold would change the claim/store
    lifecycle, not simplify it.
    """
    return _engine(operation).claim_on_session(
        session, int(user_id), idempotency_key, request_hash)


def _record_to_cache(record: DashboardRecord) -> dict:
    return {
        "id": record.id, "user_id": record.user_id, "name": record.name,
        "scope": record.scope, "household_id": record.household_id,
        "definition_json": record.definition_json,
        "definition_version": record.definition_version,
        "revision": record.revision, "is_default": record.is_default,
        "created_at": record.created_at.isoformat(),
        "updated_at": record.updated_at.isoformat(),
    }


def _record_from_cache(data) -> DashboardRecord:
    """Rebuild a detached record from a cached command result."""
    if not isinstance(data, dict) or "id" not in data:
        raise _ENGINE_ERRORS.on_unknown(data)
    return DashboardRecord(
        id=str(data["id"]), user_id=int(data["user_id"]), name=str(data["name"]),
        scope=str(data["scope"]),
        household_id=(int(data["household_id"])
                      if data["household_id"] is not None else None),
        definition_json=data["definition_json"],
        definition_version=int(data["definition_version"]),
        revision=int(data["revision"]), is_default=bool(data["is_default"]),
        created_at=datetime.fromisoformat(str(data["created_at"])),
        updated_at=datetime.fromisoformat(str(data["updated_at"])))


def _store_result(marker, record: DashboardRecord) -> None:
    """Attach the replayable result snapshot to the claim (pre-commit)."""
    store_result_on_marker(marker, _record_to_cache(record))


def _validated_definition(definition_json) -> dict:
    try:
        return validate_dashboard_definition(definition_json)
    except (TypeError, ValueError) as exc:
        raise DashboardDefinitionInvalid({
            "code": "DASHBOARD_DEFINITION_INVALID", "message": str(exc),
            "details": None}) from exc


def _check_if_match(if_match: str | None, current: int) -> int:
    """Ordered If-Match semantics — MUST run after the not-found check."""
    if if_match is None:
        raise DashboardRevisionRequired({
            "code": "DASHBOARD_REVISION_REQUIRED",
            "message": "If-Match revision is required", "details": None})
    try:
        expected = int(str(if_match).strip().strip('"'))
    except (TypeError, ValueError) as exc:
        raise DashboardRevisionInvalid({
            "code": "DASHBOARD_REVISION_INVALID",
            "message": "If-Match must contain a dashboard revision",
            "details": None}) from exc
    if expected != current:
        raise DashboardRevisionConflict({
            "code": "DASHBOARD_REVISION_CONFLICT",
            "message": "Dashboard was changed elsewhere",
            "details": {"expected": expected, "current": current}})
    return expected


def _load_owned(session, user_id: int, dashboard_id: str):
    from db import Dashboard
    return session.query(Dashboard).filter(
        Dashboard.id == str(dashboard_id), Dashboard.user_id == int(user_id),
        Dashboard.deleted_at.is_(None)).first()


def _scope_error(exc: Exception) -> DashboardScopeInvalid:
    return DashboardScopeInvalid({
        "code": "DASHBOARD_SCOPE_INVALID", "message": str(exc), "details": None})


def create_dashboard(user_id: int, *, name: str, scope: str,
                     definition_json: dict, definition_version: int = 1,
                     is_default: bool = False,
                     idempotency_key: str | None = None) -> DashboardRecord:
    """Create one dashboard: one transaction, audit CREATE, revision=1.

    With an ``idempotency_key`` the command claims it durably first and
    replays the cached result for an exact retry (no duplicate dashboard);
    key reuse with a different payload raises DashboardIdempotencyConflict.
    """
    import uuid
    from db import Dashboard, log_audit
    from sqlalchemy.exc import IntegrityError
    from sync_core import _demote_dashboard_defaults, _normalize_dashboard_fields

    definition_json = _validated_definition(definition_json)
    request_hash = _request_hash({
        "name": name, "scope": scope, "definition_json": definition_json,
        "definition_version": definition_version, "is_default": is_default})
    session = _session()
    try:
        marker, replay = _claim(session, user_id, "dashboard.create",
                                idempotency_key, request_hash)
        if replay is not None:
            return _record_from_cache(replay)
        if session.query(Dashboard).filter(
                Dashboard.user_id == user_id,
                Dashboard.deleted_at.is_(None)).count() >= MAX_DASHBOARDS:
            raise DashboardLimit(dict(_LIMIT_DETAIL))
        if session.query(Dashboard).filter(
                Dashboard.user_id == user_id, Dashboard.name == name,
                Dashboard.deleted_at.is_(None)).first():
            raise DashboardNameExists(dict(_NAME_EXISTS_DETAIL))
        fields = {"scope": scope, "name": name,
                  "definition_json": definition_json,
                  "definition_version": definition_version,
                  "is_default": is_default}
        try:
            _normalize_dashboard_fields(session, user_id, fields)
        except (TypeError, ValueError) as exc:
            raise _scope_error(exc) from exc
        if is_default:
            _demote_dashboard_defaults(session, user_id)
        dashboard = Dashboard(id=str(uuid.uuid4()), user_id=int(user_id),
                              revision=1, **fields)
        session.add(dashboard)
        try:
            session.flush()
        except IntegrityError as exc:
            raise DashboardNameExists(dict(_NAME_EXISTS_DETAIL)) from exc
        log_audit(session, user_id, "CREATE", "dashboards", dashboard.id,
                  {"name": dashboard.name})
        _store_result(marker, DashboardRecord.from_row(dashboard))
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return DashboardRecord.from_row(dashboard)


def update_dashboard(user_id: int, dashboard_id: str, fields: dict, *,
                     if_match: str | None = None,
                     idempotency_key: str | None = None) -> DashboardRecord:
    """Patch one owned dashboard: one transaction, audit UPDATE, revision+1.

    An empty patch is a no-op (still revision-checked, per the wire
    contract this service took over). An ``idempotency_key`` is claimed
    before the not-found/If-Match checks so a committed update replays its
    cached result even though the live revision has since moved on."""
    from db import Dashboard, log_audit
    from sync_core import _demote_dashboard_defaults, _normalize_dashboard_fields

    clean = dict(fields or {})
    if "definition_json" in clean:
        clean["definition_json"] = _validated_definition(clean["definition_json"])
    request_hash = _request_hash(
        {"dashboard_id": str(dashboard_id), "fields": clean})
    session = _session()
    try:
        marker, replay = _claim(session, user_id, "dashboard.update",
                                idempotency_key, request_hash)
        if replay is not None:
            return _record_from_cache(replay)
        dashboard = _load_owned(session, user_id, dashboard_id)
        if dashboard is None:
            raise DashboardNotFound(dict(_NOT_FOUND_DETAIL))
        _check_if_match(if_match, int(dashboard.revision))
        if not clean:
            return DashboardRecord.from_row(dashboard)
        if ("name" in clean and clean["name"] != dashboard.name
                and session.query(Dashboard).filter(
                    Dashboard.user_id == user_id,
                    Dashboard.name == clean["name"],
                    Dashboard.id != dashboard.id,
                    Dashboard.deleted_at.is_(None)).first()):
            raise DashboardNameExists(dict(_NAME_EXISTS_DETAIL))
        try:
            _normalize_dashboard_fields(session, user_id, clean,
                                        existing=dashboard)
        except (TypeError, ValueError) as exc:
            raise _scope_error(exc) from exc
        if clean.get("is_default") is True:
            _demote_dashboard_defaults(session, user_id, exclude_id=dashboard.id)
        for key, value in clean.items():
            setattr(dashboard, key, value)
        if dashboard.deleted_at is not None:
            dashboard.is_default = False
        dashboard.revision = int(dashboard.revision) + 1
        dashboard.updated_at = datetime.now(timezone.utc)
        log_audit(session, user_id, "UPDATE", "dashboards", dashboard.id,
                  {"fields": list(clean)})
        _store_result(marker, DashboardRecord.from_row(dashboard))
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return DashboardRecord.from_row(dashboard)


def soft_delete_dashboard(user_id: int, dashboard_id: str, *,
                          if_match: str | None = None,
                          idempotency_key: str | None = None) -> DashboardRecord:
    """Tombstone one owned dashboard: one transaction, audit DELETE.

    An ``idempotency_key`` is claimed before the not-found check so the
    retry of a committed delete replays the tombstone record instead of
    failing with DASHBOARD_NOT_FOUND."""
    from db import log_audit

    request_hash = _request_hash({"dashboard_id": str(dashboard_id)})
    session = _session()
    try:
        marker, replay = _claim(session, user_id, "dashboard.delete",
                                idempotency_key, request_hash)
        if replay is not None:
            return _record_from_cache(replay)
        dashboard = _load_owned(session, user_id, dashboard_id)
        if dashboard is None:
            raise DashboardNotFound(dict(_NOT_FOUND_DETAIL))
        _check_if_match(if_match, int(dashboard.revision))
        now = datetime.now(timezone.utc)
        dashboard.deleted_at = now
        dashboard.is_default = False
        dashboard.revision = int(dashboard.revision) + 1
        dashboard.updated_at = now
        log_audit(session, user_id, "DELETE", "dashboards", dashboard.id,
                  {"soft": True})
        _store_result(marker, DashboardRecord.from_row(dashboard))
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return DashboardRecord.from_row(dashboard)
