"""Loan and holding sync: stale edits conflict (NJO-7), deletions converge (NJO-6)."""

from datetime import date, datetime, timezone

from unittest.mock import ANY

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api
import db
from auth import hash_password
from services.portfolio_commands import record_portfolio_buy, sell_holding_units

DELETED_AT = "2026-12-01T10:00:00.000Z"
CASES = [
    ("loans", {"name": "Car", "principal": 5000.0, "currency": "EUR"},
     {"name": "Phone name"}, "name", db.update_loan, db.delete_loan, db.get_loans),
    ("holdings", {"symbol": "VWCE", "quantity": 2.0, "cost_total": 200.0,
                  "currency": "EUR"},
     {"symbol": "PHONE"}, "symbol", db.update_holding, db.delete_holding, db.get_holdings),
]
both_tables = pytest.mark.parametrize(
    "table,fields,edit,key,update,delete,get", CASES, ids=["loans", "holdings"])


@pytest.fixture()
def user():
    db.init_db()
    name = "sync_loans_holdings"
    if db.username_exists(name):
        db.delete_user_account(db.get_user_by_username(name)["id"])
    uid = db.create_user(name, "slh@example.com", hash_password("test1234"), "S")
    yield uid
    db.delete_user_account(uid)


@pytest.fixture()
def phone(user):
    """Pair a phone; calling the result syncs it and returns the response."""
    with TestClient(api.app) as client:
        def pair():
            _device, code = db.create_pairing_device(user)
            headers = {"Authorization": f"Bearer {db.complete_pairing(code, 'Phone')}"}

            def sync(*changes):
                response = client.post("/api/v2/sync", headers=headers, json={
                    "schema_version": 4,
                    "changes": [{"table": t, "id": i, "fields": f} for t, i, f in changes]})
                assert response.status_code == 200, response.text
                assert response.json()["failed"] == []
                return response.json()
            sync.client, sync.headers = client, headers
            return sync
        yield pair


def _row(response, table, rid):
    return next(r for r in response["snapshot"][table] if r["id"] == rid)


@both_tables
def test_edit_of_existing_row_syncs(user, phone, table, fields, edit, key, update, delete, get):
    sync = phone()
    sync((table, "r1", fields))
    result = sync((table, "r1", edit))
    assert result["applied"] == [{"id": "r1", "table": table, "status": "updated",
                                  "base": ANY}]
    assert _row(result, table, "r1")[key] == edit[key]


@both_tables
def test_stale_edit_conflicts_and_keeps_pc_version(
        user, phone, table, fields, edit, key, update, delete, get):
    sync = phone()
    sync((table, "r1", fields))
    assert update(user, "r1", {key: "PC"})

    # The second call is a retry after a lost response: the cursor moved on.
    for _ in range(2):
        result = sync((table, "r1", edit))
        assert result["applied"] == []
        assert result["conflicts"] == [{"id": "r1", "table": table}]
        assert _row(result, table, "r1")[key] == "PC"
    conflicts = db.get_sync_conflicts(user, resolved=False)
    assert len(conflicts) == 1
    assert conflicts[0]["device_value"][key] == edit[key]
    assert conflicts[0]["server_value"][key] == "PC"

    resolved = sync.client.post(f"/api/v2/conflicts/{conflicts[0]['id']}/resolve",
                                headers=sync.headers, json={"choice": "device"})
    assert resolved.json()["applied"] is True
    assert _row(sync(), table, "r1")[key] == edit[key]


def test_retry_with_an_extra_edit_still_conflicts(user, phone):
    sync = phone()
    sync(("loans", "r1", {"name": "Car", "principal": 5000.0, "currency": "EUR"}))
    db.update_loan(user, "r1", {"name": "PC"})
    assert sync(("loans", "r1", {"name": "Phone"}))["conflicts"]
    result = sync(("loans", "r1", {"name": "Phone", "notes": "later"}))
    assert result["conflicts"] and _row(result, "loans", "r1")["name"] == "PC"
    assert len(db.get_sync_conflicts(user, resolved=False)) == 2


@both_tables
def test_edit_from_second_phone_conflicts(
        user, phone, table, fields, edit, key, update, delete, get):
    first, second = phone(), phone()
    first((table, "r1", fields))
    second()
    first((table, "r1", {key: "FIRST"}))
    assert second((table, "r1", edit))["conflicts"]
    assert _row(first(), table, "r1")[key] == "FIRST"


@both_tables
def test_deletion_stays_deleted_on_both_sides(
        user, phone, table, fields, edit, key, update, delete, get):
    first, second = phone(), phone()
    first((table, "r1", fields))
    second()
    deletion = (table, "r1", {key: fields[key], "deleted_at": DELETED_AT})
    # Sent twice: a retry of a deletion is not a conflict.
    for _ in range(2):
        assert first(deletion)["applied"]
    assert get(user).empty
    for sync in (first, second, first, second):
        assert _row(sync(), table, "r1")["deleted_at"]
    # The other phone deletes the same row on its own.
    result = second((table, "r1", {key: fields[key],
                                   "deleted_at": "2026-12-02T10:00:00.000Z"}))
    assert result["applied"] and not result["conflicts"]
    assert _row(result, table, "r1")["deleted_at"] == "2026-12-01T10:00:00"


@both_tables
def test_edit_of_deleted_row_conflicts_and_never_restores(
        user, phone, table, fields, edit, key, update, delete, get):
    sync = phone()
    sync((table, "r1", fields))
    assert delete(user, "r1")
    sync()  # the cursor is now after the deletion
    result = sync((table, "r1", edit))
    assert result["conflicts"] and not result["applied"]
    conflict = db.get_sync_conflicts(user, resolved=False)[0]
    db.resolve_sync_conflict_atomic(user, conflict["id"], "device")
    assert get(user).empty
    assert _row(sync(), table, "r1")["deleted_at"]


@both_tables
def test_row_deleted_before_first_sync(
        user, phone, table, fields, edit, key, update, delete, get):
    sync = phone()
    assert sync((table, "r1", {key: fields[key], "deleted_at": DELETED_AT}))["applied"]
    assert get(user).empty


@both_tables
def test_old_database_upgrades_without_data_loss(
        user, phone, table, fields, edit, key, update, delete, get):
    sync = phone()
    sync((table, "r1", fields))
    with db.get_engine().begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} DROP COLUMN updated_at"))
        before = conn.execute(text(f"SELECT * FROM {table}")).mappings().all()
    db.init_db(force_migrate=True)
    with db.get_engine().begin() as conn:
        after = conn.execute(text(f"SELECT * FROM {table}")).mappings().all()
    assert all(r["updated_at"] for r in after)
    assert [{k: v for k, v in r.items() if k != "updated_at"} for r in after] \
        == [dict(r) for r in before]
    # The last edit time was unknown, so an edit queued before the upgrade conflicts.
    assert sync((table, "r1", edit))["conflicts"]

    db.init_db(force_migrate=True)
    with db.get_engine().begin() as conn:
        assert conn.execute(text(f"SELECT * FROM {table}")).mappings().all() == after


def test_price_refresh_does_not_conflict_with_phone_deletion(user, phone):
    sync = phone()
    sync(("holdings", "r1", {"symbol": "VWCE", "quantity": 2.0, "cost_total": 200.0}))
    db.update_holding(user, "r1", {"last_price": 120.0,
                                   "last_price_date": datetime.now(timezone.utc)})
    assert _row(sync(), "holdings", "r1")["last_price"] == 120.0
    db.update_holding(user, "r1", {"last_price": 121.0})
    result = sync(("holdings", "r1", {"symbol": "VWCE", "deleted_at": DELETED_AT}))
    assert result["applied"] and not result["conflicts"]


def test_full_sale_reaches_the_phone_and_symbol_can_be_bought_again(user, phone):
    sync = phone()
    day = date(2026, 1, 5)
    record_portfolio_buy(user, symbol="VWCE", quantity=2, price=100, trade_date=day,
                      currency="EUR")
    held = str(db.get_holdings(user).iloc[0]["id"])
    sync()
    sell_holding_units(user, held, 2, 100, sell_date=day)
    assert db.get_holdings(user).empty
    assert _row(sync(), "holdings", held)["deleted_at"]

    record_portfolio_buy(user, symbol="VWCE", quantity=1, price=110,
                      trade_date=date(2026, 1, 6), currency="EUR")
    again = db.get_holdings(user)
    assert len(again) == 1 and str(again.iloc[0]["id"]) != held
    assert float(again.iloc[0]["quantity"]) == 1.0
