"""services/sync_admin_commands.py — paired phones and sync conflicts for the
desktop Settings page (legacy Sync tab)."""

from __future__ import annotations

import json
from datetime import datetime

from services.idempotency import (ClaimMode, IdempotencyEngine, ReleasePolicy,
                                  canonical_request_hash, store_result_on_marker)
from services.plan_commands import (_ENGINE_ERRORS, PlanCommandError, PlanOutcome,
                                    check_revision, rejected, run_plan_command)

MAX_CONFLICTS = 100  # as in GET /api/v2/conflicts
# A conflict choice never writes these, so they are not shown as differences.
_PROTECTED = {"id", "user_id", "created_at", "updated_at", "revision"}


def create_pairing(user_id: int) -> dict:
    """A new one-time code, with the payload that the phone scans.

    There is no idempotent replay: that would store the code a second time. A
    repeated request makes another code, and an unused code expires."""
    import qrcode
    from api import pairing_payload
    from db import create_pairing_device
    _device_id, code = create_pairing_device(int(user_id))
    payload = json.dumps(pairing_payload(code))
    qr = qrcode.QRCode(border=1)
    qr.add_data(payload)
    qr.make(fit=True)
    return {"code": code, "payload": payload,
            "qr": ["".join("1" if dark else "0" for dark in row)
                   for row in qr.get_matrix()]}


def revoke_device(user_id: int, device_id: str, *,
                  idempotency_key: str | None) -> PlanOutcome:
    """A device has no revision: its only change is the time of the last sync,
    and that must not block a revoke."""
    import db as db_module

    def execute(session, _prepared):
        if not db_module.revoke_device(int(user_id), device_id,
                                       session=session):
            raise PlanCommandError(404, "DEVICE_NOT_FOUND",
                                   "This device is not paired any more.")
        return True, (device_id,), "Device revoked. It cannot sync any more."

    return run_plan_command(user_id, "sync.device.revoke",
                            {"device_id": device_id}, idempotency_key,
                            prepare=lambda: None, execute=execute)


def _state(session, user_id: int, conflict) -> tuple:
    """(record, device values, server values, revision) of a conflict. The record
    is as it is NOW: the stored server value is from the time of the sync, and the
    record can have changed since. ``revision`` changes with every such change, but not
    with a refresh of the market price."""
    import db as db_module
    import sync_core
    table, record_id = conflict.table_name, conflict.record_id
    record = None
    if table == "dashboards":
        try:
            record = db_module._dashboard_record_by_id(session, record_id)[1]
        except ValueError:
            pass
    elif table in db_module._SYNC_MODELS:
        record = session.get(db_module._SYNC_MODELS[table], record_id)
    if record is not None and record.user_id != int(user_id):
        record = None
    current = {} if record is None else {
        **sync_core._extra_fields(session, table, [record.id]).get(record.id, {}),
        **sync_core._serialize(record)}
    device = sync_core.with_currency(table, conflict.device_value or {},
                                     conflict.server_value or {})
    # A new market price is not a change of the user, and "Keep mine" does not replace it.
    quote = {"last_price", "last_price_date"} - device.keys() if table == "holdings" else set()
    return record, device, current, canonical_request_hash(
        {"conflict": conflict.id, "device": device,
         "server": {name: value for name, value in current.items() if name not in quote}})


def _view(session, user_id: int, conflict) -> dict:
    """The conflict for the desktop page."""
    record, device, current, revision = _state(session, user_id, conflict)
    return {
        "id": conflict.id, "table_name": conflict.table_name,
        "record_id": conflict.record_id,
        "title": str(current.get("description") or current.get("name")
                     or current.get("source") or ""),
        "created_at": conflict.created_at,
        "record_exists": record is not None,
        "in_trash": bool(getattr(record, "is_deleted", False)
                         or getattr(record, "deleted_at", None)),
        "fields": [{"name": name, "device": value, "server": current.get(name)}
                   for name, value in device.items()
                   if name not in _PROTECTED and value != current.get(name)],
        "revision": revision}


def open_conflicts(user_id: int) -> list[dict]:
    """The open conflicts for the card on the phone, newest first."""
    import db as db_module
    from sync_core import json_safe
    result = []
    with db_module.get_session() as session:
        for conflict in (session.query(db_module.SyncConflict)
                         .filter(db_module.SyncConflict.user_id == int(user_id),
                                 db_module.SyncConflict.resolved.is_(False))
                         .order_by(db_module.SyncConflict.created_at.desc())
                         .limit(MAX_CONFLICTS)):
            record, device, current, revision = _state(session, user_id, conflict)
            result.append({
                "id": conflict.id, "table_name": conflict.table_name,
                "record_id": current.get("id", conflict.record_id), "device_value": device,
                "server_value": json_safe(current) if record is not None
                else {**(conflict.server_value or {}), "is_deleted": True},
                "created_at": conflict.created_at, "revision": revision})
    return result


def _check_seen(session, user_id: int, conflict, revision: str | None,
                last_sync: datetime | None) -> None:
    """Raise if "Keep mine" would replace values that the phone did not show.

    A phone app from before NJO-159 sends no revision. It gets the open conflicts
    at the end of every sync, so it did not see a change after its last one."""
    record, _device, _current, current_revision = _state(session, user_id, conflict)
    if revision is not None:
        seen = revision == current_revision
    else:
        changed_at = getattr(record, "updated_at", None)
        seen = not (changed_at and last_sync) or changed_at <= last_sync
    if not seen:
        raise PlanCommandError(
            409, "CONFLICT_CHANGED",
            "The PC changed this entry again, so nothing was saved. "
            "Sync to see its new values, then choose again")


_PHONE_RESOLVE = IdempotencyEngine(
    operation="sync.phone.conflict.resolve", errors=_ENGINE_ERRORS,
    mode=ClaimMode.CALLER_TXN,
    release_policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN)


def resolve_phone_conflict(user_id: int, conflict_id: int, choice: str, *,
                           if_match: str | None, last_sync: datetime | None,
                           idempotency_key: str | None) -> dict:
    """Commit the phone choice and its replay response together."""
    import db as db_module

    revision = if_match.strip().strip('"') if if_match is not None else None
    request_hash = _PHONE_RESOLVE.request_hash(
        {"conflict_id": conflict_id, "choice": choice, "revision": revision})
    with db_module.get_session() as session:
        marker, replay = _PHONE_RESOLVE.claim_on_session(
            session, user_id, idempotency_key, request_hash)
        if replay is not None:
            if replay != {"resolved": True, "applied": choice == "device", "choice": choice}:
                raise _ENGINE_ERRORS.on_unknown(replay)
            return replay

        try:
            result = db_module.resolve_sync_conflict_atomic(
                user_id, conflict_id, choice, session=session,
                check=lambda session, conflict: _check_seen(
                    session, user_id, conflict, revision, last_sync))
        except ValueError as exc:
            raise PlanCommandError(422, "CONFLICT_RESOLVE_INVALID", str(exc)) from exc
        if result is None:
            raise PlanCommandError(404, "CONFLICT_NOT_FOUND", "conflict not found")
        if not result["resolved"]:
            raise PlanCommandError(
                409, "CONFLICT_ALREADY_RESOLVED", "conflict already resolved")
        if choice == "device":
            if not result["applied"]:
                # Roll back the conflict claim when the phone's version cannot be written.
                raise PlanCommandError(
                    422, "CONFLICT_RESOLVE_INVALID",
                    "The PC could not write this version, for example because the entry "
                    "was deleted there, so nothing was saved. Choose the version of the "
                    "PC to close this conflict")
            db_module.bump_data_revision(user_id, session=session)
        store_result_on_marker(marker, result)
        return result


def sync_overview(user_id: int) -> dict:
    import db as db_module
    devices = [{"id": d["id"], "name": d["name"] or "Phone",
                "last_sync_at": d["last_sync_at"],
                "expires_at": d["token_expires_at"]}
               for d in db_module.get_devices(int(user_id))]
    with db_module.get_session() as session:
        rows = (session.query(db_module.SyncConflict)
                .filter(db_module.SyncConflict.user_id == int(user_id),
                        db_module.SyncConflict.resolved.is_(False))
                .order_by(db_module.SyncConflict.created_at.desc(),
                          db_module.SyncConflict.id.desc()))
        return {"devices": devices, "conflict_count": rows.count(),
                "conflicts": [_view(session, user_id, row)
                              for row in rows.limit(MAX_CONFLICTS)]}


def resolve_conflict(user_id: int, conflict_id: int, choice: str, *,
                     if_match: str | None,
                     idempotency_key: str | None) -> PlanOutcome:
    """``choice`` is "device" (write the phone's version) or "server"."""
    import db as db_module

    def execute(session, _prepared):
        conflict = session.get(db_module.SyncConflict, conflict_id)
        if (conflict is None or conflict.user_id != int(user_id)
                or conflict.resolved):
            raise PlanCommandError(404, "CONFLICT_NOT_FOUND",
                                   "This conflict is already resolved.")
        check_revision(if_match, _view(session, user_id, conflict)["revision"],
                       area="CONFLICT")
        try:
            result = db_module.resolve_sync_conflict_atomic(
                int(user_id), conflict_id, choice, session=session)
        except ValueError as exc:
            raise rejected(str(exc)) from exc
        if choice == "device" and not result["applied"]:
            # Rolls back, so the phone's version is not lost.
            raise rejected("The phone's version could not be applied, for "
                           "example because the record was deleted. The "
                           "conflict stays open.")
        return True, (conflict.record_id,), (
            "Kept the phone's version." if choice == "device"
            else "Kept this PC's version.")

    return run_plan_command(user_id, "sync.conflict.resolve",
                            {"conflict_id": conflict_id, "choice": choice},
                            idempotency_key, prepare=lambda: None,
                            execute=execute)
