"""Sync keeps the rules of the PC pages for entries that another money flow wrote."""

import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import api
from auth import hash_password
from db import (Income, Savings, SavingsAccount, complete_pairing,
                create_pairing_device, create_user, delete_user_account,
                get_session, get_sync_conflicts, get_user_by_username, init_db,
                save_settings, username_exists)

TERM = "0a1b2c3d-0000-4000-8000-000000000001"
DAY = date(2026, 1, 10)
MANAGED = {
    "monthly interest": (Savings, {"accrual_key": "savings-interest:x"}),
    "term payout": (Savings, {"settlement_ref": f"term-settle:{TERM}:p"}),
    "term edit": (Savings, {"settlement_ref": f"term-edit:{TERM}:1"}),
    "purchase": (Savings, {"settlement_ref": "wishlist-buy:x", "deposited": -50.0}),
    "term opened": (Savings, {"notes": "Term opened: Bank (0a1b2c3d)", "deposited": -50.0}),
    "term interest": (Income, {"settlement_ref": f"term-settle:{TERM}"}),
    "sale": (Income, {"settlement_ref": "sell:x"}),
}


@pytest.fixture()
def phone():
    """(user id, sync function, resolve function) for a paired phone."""
    init_db()
    if username_exists("managed"):
        delete_user_account(get_user_by_username("managed")["id"])
    uid = create_user("managed", "managed@example.com",
                      hash_password("test1234"), "managed")
    save_settings(uid, {"currency_rates": {"USD": 1.25}})
    with get_session() as s:
        s.add(SavingsAccount(id=TERM, user_id=uid, goal_name="Car", name="Bank",
                             amount=50.0, currency="EUR", amount_eur=50.0))
    _device, code = create_pairing_device(uid)
    headers = {"Authorization": f"Bearer {complete_pairing(code, 'Phone')}"}
    with TestClient(api.app) as client:
        def sync(since, *changes):
            res = client.post("/api/v2/sync", headers=headers, json={
                "since": since, "schema_version": 4, "changes": list(changes)})
            assert res.status_code == 200, res.text
            return res.json()

        def resolve(conflict_id, choice):
            return client.post(f"/api/v2/conflicts/{conflict_id}/resolve",
                               headers=headers, json={"choice": choice})
        yield uid, sync, resolve
    delete_user_account(uid)


def _add(uid, model, **fields):
    rid = str(uuid.uuid4())
    if model is Savings:
        amount = fields.pop("deposited", 50.0)
        values = {"goal_name": "Car", "deposited": amount, "deposited_eur": amount}
    else:
        values = {"source": "PC", "budgeted": 50.0, "budgeted_eur": 50.0,
                  "actual": 50.0, "actual_eur": 50.0}
    with get_session() as s:
        s.add(model(id=rid, user_id=uid, date=DAY, currency="EUR",
                    is_deleted=False, **{**values, **fields}))
    return rid


def _row(model, rid):
    with get_session() as s:
        obj = s.get(model, rid)
        return {c.name: getattr(obj, c.name) for c in obj.__table__.columns
                if c.name != "updated_at"}


def _change(model, rid, fields):
    return {"table": model.__tablename__, "id": rid, "fields": fields}


@pytest.mark.parametrize("name", MANAGED)
@pytest.mark.parametrize("edit", ["amount", "day", "deletion"])
def test_a_managed_entry_keeps_its_money(phone, name, edit):
    uid, sync, resolve = phone
    model, marks = MANAGED[name]
    rid = _add(uid, model, **marks)
    before = _row(model, rid)
    cursor = sync(None)["cursor"]
    amount = "deposited" if model is Savings else "actual"
    change = _change(model, rid, {
        "amount": {amount: 70.0, "currency": "EUR", f"{amount}_eur": 70.0},
        "day": {"date": "2026-02-01"},
        "deletion": {"is_deleted": True, "deleted_at": "2026-02-01T00:00:00"},
    }[edit])

    body = sync(cursor, change)
    assert body["conflicts"] == [{"id": rid, "table": model.__tablename__}], body
    assert _row(model, rid) == before
    # The phone already shows its own version, so it needs the row again.
    assert rid in [row["id"] for row in body["snapshot"][model.__tablename__]]

    sync(cursor, change)  # the phone retries when the first response was lost
    [conflict] = get_sync_conflicts(uid)
    refused = resolve(conflict["id"], "device")
    assert refused.status_code == 422 and "cannot be changed" in refused.text
    assert _row(model, rid) == before
    assert len(get_sync_conflicts(uid)) == 1
    assert resolve(conflict["id"], "server").status_code == 200
    assert _row(model, rid) == before


def test_other_fields_and_equal_values_are_applied(phone):
    uid, sync, _resolve = phone
    # The rate of that day gave 45 EUR. The rate of today gives 40 EUR.
    rid = _add(uid, Savings, settlement_ref="wishlist-buy:y", deposited=-50.0,
               interest_rate=2.0)
    with get_session() as s:
        s.get(Savings, rid).currency = "USD"
        s.get(Savings, rid).deposited_eur = -45.0
    before = _row(Savings, rid)
    body = sync(None, _change(Savings, rid, {
        "goal_name": "Bike", "date": "2026-01-10", "deposited": -50.0,
        "currency": "USD", "deposited_eur": -45.0, "is_deleted": False}))
    assert not body["conflicts"] and not body["failed"], body
    assert _row(Savings, rid) == {**before, "goal_name": "Bike"}


@pytest.mark.parametrize("model,marks", [
    (Savings, {}), (Savings, {"notes": "Paid (ffffffff)", "deposited": -50.0}),
    (Income, {}), (Income, {"settlement_ref": "tpl:card:2026:1"})])
def test_an_entry_of_the_user_can_still_change(phone, model, marks):
    uid, sync, _resolve = phone
    rid = _add(uid, model, **marks)
    amount = "deposited" if model is Savings else "actual"
    body = sync(None, _change(model, rid, {
        "date": "2026-02-01", amount: 70.0, "currency": "EUR"}))
    assert not body["conflicts"] and not body["failed"], body
    row = _row(model, rid)
    assert row["date"] == date(2026, 2, 1) and row[amount] == 70.0
    body = sync(None, _change(model, rid, {
        "is_deleted": True, "deleted_at": "2026-02-01T00:00:00"}))
    assert not body["conflicts"] and _row(model, rid)["is_deleted"]


def test_a_refused_edit_gives_a_second_phone_no_conflict(phone, monkeypatch):
    """NJO-158: the refusal changes nothing, so the entry must not look changed."""
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    uid, sync, _resolve = phone
    rid = _add(uid, Savings, accrual_key="savings-interest:x")
    first = sync(None)["cursor"]
    _device, code = create_pairing_device(uid)
    second_phone = {"Authorization": f"Bearer {complete_pairing(code, 'Second')}"}
    with TestClient(api.app) as client:
        def second(since, *changes):
            res = client.post("/api/v2/sync", headers=second_phone, json={
                "since": since, "schema_version": 4, "changes": list(changes)})
            assert res.status_code == 200, res.text
            return res.json()
        cursor = second("1970-01-01T00:00:00")["cursor"]
        stamp = _stamp(rid)
        body = sync(first, _change(Savings, rid, {"deposited": 70.0, "currency": "EUR"}))
        assert body["conflicts"] == [{"id": rid, "table": "savings"}]
        [row] = body["snapshot"]["savings"]  # the first phone goes back to the version of the PC
        assert (row["id"], row["deposited"]) == (rid, 50.0)
        assert _stamp(rid) == stamp
        # The second phone changed the goal, which the user may do, before it synced again.
        waiting = {**_change(Savings, rid, {"goal_name": "Bike"}), "base": cursor}
        assert second(cursor)["snapshot"]["savings"] == []
        assert second(cursor, waiting)["conflicts"] == []
    assert _row(Savings, rid)["goal_name"] == "Bike"
    assert sync(body["cursor"])["snapshot"]["savings"][0]["goal_name"] == "Bike"


def _stamp(rid):
    with get_session() as s:
        return s.get(Savings, rid).updated_at
