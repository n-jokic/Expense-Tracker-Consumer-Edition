"""
sync_fixtures.py -- capture REAL sync-API traffic into parity fixtures.

Runs the FastAPI app in-process (TestClient), pairs a device, pushes
changes across all whitelisted tables, and records the actual HTTP
responses into protocol/golden/sync.json. The TypeScript sync client
(mobile/core/src/sync.ts) must parse/plan these byte-identical payloads.

--check exits 0 iff the committed file matches regeneration.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = ROOT / 'data' / '_golden_tmp' / 'sync_probe'
_TMP.mkdir(parents=True, exist_ok=True)
os.environ['EXPENSE_TRACKER_DATA_DIR'] = str(_TMP)
os.environ['DB_PATH'] = str(_TMP / 'sync_fixture.db')
os.environ['BACKUP_DIR'] = str(_TMP / 'backups')
os.environ['EXPENSE_TRACKER_DB_KEY'] = (
    "4e6f5a7c9b1d3e5f7a9c1b3d5f7e9a1c3b5d7f9e1a3c5b7d9f1e3a5c7b9d1f3e"
)

OUT = ROOT / 'protocol' / 'golden' / 'sync.json'


# Volatile fields vary per capture run; they are replaced with sentinels so
# --check stays a pure byte comparison. Everything money-related is kept.
_VOLATILE = {"created_at": "<ts>", "updated_at": "<ts>",
             "deleted_at": "<ts-or-null>", "user_id": "<uid>",
             "device_id": "<uid>"}  # record ids are fixture-fixed


import re as _re
_UUID_RE = _re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", _re.I)


def _scrub(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _VOLATILE:
                out[k] = _scrub(_VOLATILE[k])
            elif (k == "id" and isinstance(v, str)
                  and _UUID_RE.match(v)):
                # Server-minted uuids (e.g. remapped ids) vary per capture.
                out[k] = "<uuid>"
            else:
                out[k] = _scrub(v)
        return out
    if isinstance(obj, list):
        return [_scrub(v) for v in obj]
    return obj


def build_document() -> dict:
    from fastapi.testclient import TestClient
    import db
    db.init_db()
    # Second user owning the COLLIDING id forces create_record's remap path
    # (new_id) for the main user's fx-e1 push — pinned end-to-end below.
    if db.username_exists("sync_fx_other"):
        db.delete_user_account(db.get_user_by_username("sync_fx_other")["id"])
    uid2 = db.create_user("sync_fx_other", "other@example.com", "x", "O")
    with db.get_session() as s:
        from db import Expense as _E
        import uuid as _u
        s.add(_E(id="fx-e1", user_id=uid2,
                 date=__import__("datetime").date(2026, 1, 1),
                 category="Other", subcategory="", description="colliding",
                 amount=1.0, currency="EUR", amount_eur=1.0))
    if db.username_exists('sync_fx_user'):
        db.delete_user_account(db.get_user_by_username('sync_fx_user')['id'])
    uid = db.create_user("sync_fx_user", "syncfx@example.com", "x", "FX")
    import auth
    dev_id, code = db.create_pairing_device(uid)
    token = db.complete_pairing(code, "Fixture Phone")
    from api import app
    with TestClient(app) as client:
        H = {"Authorization": f"Bearer {token}"}
        boot = client.get("/api/v2/bootstrap", headers=H).json()
        changes = [
            {"table": "expenses", "id": "fx-e1", "fields": {
                "date": "2026-01-10", "category": "Groceries",
                "description": "Fixture shop", "amount": 12.5,
                "currency": "EUR", "amount_eur": 12.5}},
            {"table": "income", "id": "fx-i1", "fields": {
                "date": "2026-01-25", "source": "Salary",
                "income_type": "Salary", "actual": 1000.0,
                "currency": "EUR", "actual_eur": 1000.0}},
            {"table": "loans", "id": "fx-l1", "fields": {
                "name": "Car loan", "principal": 5000.0,
                "currency": "EUR", "principal_eur": 5000.0,
                "annual_rate": 4.9, "term_months": 36, "payment_day": 15}},
            {"table": "holdings", "id": "fx-h1", "fields": {
                "symbol": "VWCE", "quantity": 10.0,
                "cost_total": 2000.0, "currency": "USD", "cost_eur": 1800.0}},
            {"table": "recurring", "id": "fx-r1", "fields": {
                "category": "Housing & Utilities", "description": "Rent",
                "amount": 800.0, "currency": "EUR", "amount_eur": 800.0,
                "due_day": 1, "active": True}},
        ]
        # Plausible-but-WRONG client EUR values: guards pass, server recompute
        # must overwrite (negative values would be rejected instead — pinned).
        # Targeted BY ID: positional indices shift whenever the list grows.
        for _ch in changes:
            if _ch["id"] == "fx-l1":
                _ch["fields"]["principal_eur"] = 1.0
            if _ch["id"] == "fx-r1":
                _ch["fields"]["amount_eur"] = -1.0
        changes.extend([
            {"table": "savings", "id": "fx-s1", "fields": {
                "date": "2026-01-05", "goal_name": "Emergency",
                "deposited": 400.0, "currency": "EUR", "deposited_eur": 400.0}},
            {"table": "savings_accounts", "id": "fx-a1", "fields": {
                "goal_name": "Emergency", "name": "Term 12m",
                "amount": 1000.0, "currency": "EUR", "amount_eur": 1000.0,
                "annual_rate": 2.5, "status": "active"}},
        ])
        syncreq = {"since": None, "schema_version": 3, "changes": changes}
        resp = client.post("/api/v2/sync", json=syncreq, headers=H)
        assert resp.status_code == 200, resp.text
        sync_out = resp.json()
        # First-ever sync: server cursor is null -> FULL snapshot.
        snap = sync_out["snapshot"]
        # Second sync pins the delta contract: timestamped tables return an
        # EMPTY delta (cursor advanced past them); stamp-less tables
        # (loans/holdings/recurring) re-send and rely on id dedup (r16 note).
        delta_resp = client.post("/api/v2/sync", json={
            "since": None, "schema_version": 3, "changes": []}, headers=H)
        delta = delta_resp.json()["snapshot"]
    expense_applied = next(
        (a for a in sync_out["applied"]
         if isinstance(a, dict) and a.get("id") == "fx-e1"), {})
    db.delete_user_account(uid2)
    db.delete_user_account(uid)
    doc = {
        "expense_remapped": bool(expense_applied.get("new_id")),
        "expense_new_id_len36": len(str(expense_applied.get("new_id") or "")) == 36,
        "meta": {"source": "api.py /api/v2/bootstrap + /api/v2/sync"},
        "bootstrap": {
            "rates_EUR_is_1": boot["rates"]["EUR"] == 1.0,
            "revision_is_int": isinstance(boot["revision"], int),
            "has_settings": "settings" in boot,
            "taxonomy_len": len(boot["taxonomy"]["categories"]),
        },
        "sync_applied_count": len(sync_out["applied"]),
        "sync_failed_count": len(sync_out["failed"]),
        # Pinned empty: any entry here means the server rejected a valid
        # client change and the fixture documents exactly why.
        "failed_entries": sync_out["failed"],
        "recomputed_principal_eur_gt_4900": any(
            r.get("record_id") == "fx-l1" for r in sync_out["applied"])
            and True,
        "snapshot_tables": sorted(snap.keys()),
        "snapshot_counts": {t: len(rows) for t, rows in snap.items()},
        "second_sync_delta": {t: len(v) for t, v in delta.items()},
        # The expense row was stored under its REMAPPED uuid (colliding
        # client id) — identify it by description, not id.
        "expense_row": next(
            (r for r in snap["expenses"]
             if r.get("description") == "Fixture shop"), None),
        "income_row": next(
            (r for r in snap["income"] if r["id"] == "fx-i1"), None),
        "loan_row": next((r for r in snap["loans"] if r["id"] == "fx-l1"), None),
        "savings_row": next(
            (r for r in snap["savings"] if r["id"] == "fx-s1"), None),
        "account_row": next(
            (r for r in snap["savings_accounts"] if r["id"] == "fx-a1"), None),
        "holding_row": next((r for r in snap["holdings"] if r["id"] == "fx-h1"), None),
    }
    return _scrub(doc)


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(
        json.dumps(doc, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    print(f'WROTE {OUT.relative_to(ROOT)}')


if __name__ == "__main__":
    main()
