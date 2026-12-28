"""NJO-71 and the PC side of it: categories that the user created work everywhere."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import db
import mcp_server
from api import app as sync_app
from services import bank_import_commands, commands


@pytest.fixture()
def own(desktop):
    db.ensure_user_taxonomy_seeded(desktop.user_id)
    db.upsert_user_category(desktop.user_id, "Pets", ["Vet"], sort_order=99)
    db.rename_user_category(desktop.user_id, "Groceries", "Food shop")
    return desktop


def _sync(user_id, *changes):
    _device, code = db.create_pairing_device(user_id)
    with TestClient(sync_app) as phone:
        token = db.complete_pairing(code, "Phone")
        response = phone.post("/api/v2/sync", json={"changes": list(changes)},
                              headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    return {row["id"]: row["error"] for row in response.json()["failed"]}


def _change(rid, category, subcategory="", table="expenses"):
    fields = {"category": category, "subcategory": subcategory, "description": "x",
              "amount": 5.0, "currency": "EUR", "amount_eur": 5.0}
    if table == "expenses":
        fields["date"] = "2026-01-05"
    return {"table": table, "id": rid, "fields": fields}


def _pairs(frame):
    return {row.id: (row.category, row.subcategory) for row in frame.itertuples()}


@pytest.mark.parametrize("table", ["expenses", "recurring"])
def test_sync_accepts_the_categories_of_the_user(own, table):
    failed = _sync(own.user_id, *(_change(rid, *pair, table=table) for rid, pair in {
        "own": ("Pets", "Vet"), "renamed": ("Food shop", "Groceries"),
        "reserved": ("Uncategorized",), "typed": ("pets",), "blank": ("",),
        "old-name": ("Personal", "Gifts"), "unknown": ("Nope",),
        "unknown-sub": ("Pets", "Nope")}.items()))
    assert failed == {"unknown": "unknown category", "unknown-sub": "unknown subcategory"}
    rows = db.get_expenses(own.user_id) if table == "expenses" else db.get_recurring(own.user_id)
    assert _pairs(rows) == {
        "own": ("Pets", "Vet"), "renamed": ("Food shop", "Groceries"),
        "reserved": ("Uncategorized", ""), "typed": ("Pets", ""),
        "blank": ("Uncategorized", ""), "old-name": ("Shopping", "Gifts")}


def test_sync_keeps_an_own_category_with_an_old_built_in_name(own):
    db.upsert_user_category(own.user_id, "Personal", ["Gifts"], sort_order=100)
    assert _sync(own.user_id, _change("a", "Personal", "Gifts"), _change("b", "Personal")) == {}
    assert _pairs(db.get_expenses(own.user_id)) == {
        "a": ("Personal", "Gifts"), "b": ("Personal", "")}


def test_sync_does_not_accept_the_category_of_another_user(own):
    other = db.create_user("own_categories_2", "own2@example.test", "x", "Other")
    try:
        assert _sync(other, _change("a", "Pets")) == {"a": "unknown category"}
    finally:
        db.delete_user_account(other)


def test_conflict_from_the_phone_can_use_an_own_category(own):
    rid = own.expense("Transport")
    conflict = db.add_sync_conflict(own.user_id, "expenses", rid,
                                    {"category": "Pets", "subcategory": "Vet"}, {})
    assert db.resolve_sync_conflict_atomic(own.user_id, conflict, "device")
    assert _pairs(db.get_expenses(own.user_id))[rid] == ("Pets", "Vet")


def test_an_edit_on_the_pc_keeps_an_own_subcategory(own):
    rid = own.expense("Pets", subcategory="Vet")
    db.update_expense(own.user_id, rid, {"category": "Pets", "subcategory": "Vet", "amount": 7.0})
    assert _pairs(db.get_expenses(own.user_id))[rid] == ("Pets", "Vet")
    db.update_expense(own.user_id, rid, {"category": "Transport"})
    assert _pairs(db.get_expenses(own.user_id))[rid] == ("Transport", "")


def test_a_bill_keeps_a_subcategory_that_exists_in_its_new_category(own):
    db.upsert_user_category(own.user_id, "Animals", ["Vet"], sort_order=100)
    rid = db.add_recurring(own.user_id, {"category": "Animals", "subcategory": "Vet",
                                         "description": "x", "amount": 1.0, "amount_eur": 1.0})
    db.update_recurring(own.user_id, rid, {"category": "Pets"})
    assert _pairs(db.get_recurring(own.user_id))[rid] == ("Pets", "Vet")
    commands.reorder_recurring_items(own.user_id, [commands.ItemMove(rid, "Animals", 0)])
    assert _pairs(db.get_recurring(own.user_id))[rid] == ("Animals", "Vet")
    commands.reorder_recurring_items(own.user_id, [commands.ItemMove(rid, "Transport", 0)])
    assert _pairs(db.get_recurring(own.user_id))[rid] == ("Transport", "")


def test_import_and_mcp_accept_an_own_category(own, monkeypatch):
    row = {"date": "2026-01-05", "description": "Clinic", "amount": 5.0,
           "currency": "EUR", "category": "Pets", "subcategory": "Vet"}
    result = bank_import_commands.apply_bank_import(
        own.user_id, [row, {**row, "description": "Other", "subcategory": "Nope"}])
    assert (result["summary"]["imported"], result["summary"]["skipped_invalid"]) == (1, 1)

    monkeypatch.setattr(mcp_server, "_resolve_user", lambda: own.user_id)
    added = asyncio.run(mcp_server._add_expense_impl(5, "Pets", "Shots", subcategory="Vet"))
    assert added["ok"], added
    assert not asyncio.run(mcp_server._add_expense_impl(5, "Nope", "Shots"))["ok"]
    assert not asyncio.run(mcp_server._add_expense_impl(5, "Pets", "Shots", subcategory="Nope"))["ok"]
    assert set(_pairs(db.get_expenses(own.user_id)).values()) == {("Pets", "Vet")}
