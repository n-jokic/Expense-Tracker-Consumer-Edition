"""Phone edits through the real sync API change only what the user edited.

The payloads in protocol/golden/mobile_edits.json are the ones the phone
builds; mobile/core/test/edits.test.ts pins that side.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
from auth import hash_password
from db import (add_trip, complete_pairing, create_pairing_device, create_user,
                delete_user_account, get_session, get_user_by_username, init_db,
                save_settings, username_exists)
from sync_core import SYNC_MODELS, apply_changes

CASES = json.loads((Path(__file__).resolve().parents[1] / "protocol" / "golden"
                    / "mobile_edits.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture()
def phone():
    """(user id, sync function) for a paired phone."""
    init_db()
    if username_exists("mobile_edits"):
        delete_user_account(get_user_by_username("mobile_edits")["id"])
    uid = create_user("mobile_edits", "mobile_edits@example.com",
                      hash_password("test1234"), "mobile_edits")
    save_settings(uid, {"currency_rates": {"USD": 1.25}})
    _device, code = create_pairing_device(uid)
    headers = {"Authorization": f"Bearer {complete_pairing(code, 'Phone')}"}
    with TestClient(api.app) as client:
        def sync(*changes):
            res = client.post("/api/v2/sync", headers=headers, json={
                "since": None, "schema_version": 4, "changes": list(changes)})
            assert res.status_code == 200, res.text
            body = res.json()
            assert not body["failed"] and not body["conflicts"], body
            return body
        yield uid, sync
    delete_user_account(uid)


def _row(uid, table, rid):
    with get_session() as s:
        obj = s.query(SYNC_MODELS[table]).filter_by(id=rid, user_id=uid).one()
        return {c.name: getattr(obj, c.name) for c in obj.__table__.columns
                if c.name != "updated_at"}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_edit_changes_only_the_edited_fields(phone, case):
    uid, sync = phone
    table, row = case["table"], dict(case["row"])
    if "trip_id" in row:
        row["trip_id"] = add_trip(uid, {"name": "Rome"})
    result = apply_changes(uid, [{"table": table, "id": "edit-1", "fields": row}])
    assert not result["failed"], result
    # Store the EUR values from the case: they come from an older exchange rate,
    # so a recompute on a label edit would show up as a change.
    with get_session() as s:
        obj = s.query(SYNC_MODELS[table]).filter_by(id="edit-1", user_id=uid).one()
        for k, v in row.items():
            if k.endswith("_eur"):
                setattr(obj, k, v)
    before = _row(uid, table, "edit-1")
    sync()

    change = {"table": table, "id": "edit-1", "fields": case["fields"]}
    sync(change)
    assert _row(uid, table, "edit-1") == {**before, **case["changed"]}
    sync(change)  # the phone retries when the first response was lost
    assert _row(uid, table, "edit-1") == {**before, **case["changed"]}


def test_retried_offline_create_with_edits_makes_one_row(phone):
    uid, sync = phone
    change = {"table": "expenses", "id": "offline-1", "fields": {
        "date": "2026-01-10", "category": "Groceries", "subcategory": "",
        "description": "edited", "amount": 12, "currency": "EUR",
        "amount_eur": 12, "is_deleted": False}}
    sync(change)
    created = _row(uid, "expenses", "offline-1")
    sync(change)
    assert _row(uid, "expenses", "offline-1") == created
    assert created["description"] == "edited" and created["amount"] == 12
    with get_session() as s:
        assert s.query(SYNC_MODELS["expenses"]).filter_by(user_id=uid).count() == 1


@pytest.mark.parametrize("day", ["2026-02-28", "2028-02-29", "2026-03-29",
                                 "2026-12-31", "2027-01-01"])
def test_expense_day_from_the_phone_survives_a_round_trip_and_a_label_edit(phone, day):
    _uid, sync = phone
    change = {"table": "expenses", "id": "dated-1", "fields": {
        "date": day, "category": "Groceries", "subcategory": "",
        "description": "a", "amount": 12, "currency": "EUR",
        "amount_eur": 12, "is_deleted": False}}
    edit = {"table": "expenses", "id": "dated-1", "fields": {"description": "b"}}
    for sent, text in ((change, "a"), (edit, "b")):
        sync(sent)
        rows = [r for r in sync()["snapshot"]["expenses"] if r["id"] == "dated-1"]
        assert [(r["date"][:10], r["description"]) for r in rows] == [(day, text)]
