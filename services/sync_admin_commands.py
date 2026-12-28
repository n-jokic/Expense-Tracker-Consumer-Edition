"""services/sync_admin_commands.py — paired phones and sync conflicts for the
desktop Settings page (legacy Sync tab)."""

from __future__ import annotations

import json

from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, rejected, run_plan_command)

MAX_CONFLICTS = 100  # as in GET /api/v2/conflicts
# A conflict choice never writes these, so they are not shown as differences.
_PROTECTED = {"id", "user_id", "created_at", "updated_at", "revision"}


def create_pairing(user_id: int) -> dict:
    """A new one-time code, with the {url, code} payload that the phone scans.

    There is no idempotent replay: that would store the code a second time. A
    repeated request makes another code, and an unused code expires."""
    import qrcode
    from api import sync_api_url
    from db import create_pairing_device
    _device_id, code = create_pairing_device(int(user_id))
    payload = json.dumps({"url": sync_api_url(), "code": code})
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


def _view(session, user_id: int, conflict) -> dict:
    """The conflict next to the record as it is NOW. The stored server value
    is from the time of the sync, and the record can have changed since."""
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
    device = conflict.device_value or {}
    return {
        "id": conflict.id, "table_name": table, "record_id": record_id,
        "title": str(current.get("description") or current.get("name")
                     or current.get("source") or ""),
        "created_at": conflict.created_at,
        "record_exists": record is not None,
        "in_trash": bool(getattr(record, "is_deleted", False)
                         or getattr(record, "deleted_at", None)),
        "fields": [{"name": name, "device": value, "server": current.get(name)}
                   for name, value in device.items()
                   if name not in _PROTECTED and value != current.get(name)],
        "revision": canonical_request_hash(
            {"conflict": conflict.id, "device": device, "server": current})}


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
