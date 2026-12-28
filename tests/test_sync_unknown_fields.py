"""Fields this version does not know survive sync unchanged (NJO-8).

They are stored beside the record and can never reach a database column.
"""

import json

import pytest
from fastapi.testclient import TestClient

import api
import db
import sync_core
from auth import hash_password

# Values chosen to show any type change on the way: 1.0 / 1, true / 1, null.
FUTURE = {"x_mood": "ok ✓", "x_nested": {"b": [1, 1.5, True, None], "a": {"k": ""}},
          "x_null": None, "xCount": 0}
ROWS = {
    "expenses": {"date": "2026-01-10", "category": "Groceries", "description": "Shop",
                 "amount": 5.0, "currency": "EUR", "is_deleted": False},
    "income": {"date": "2026-01-10", "source": "Job", "actual": 5.0, "currency": "EUR"},
    "savings": {"date": "2026-01-10", "goal_name": "G", "deposited": 5.0, "currency": "EUR"},
    "savings_accounts": {"goal_name": "G", "amount": 5.0, "currency": "EUR"},
    "loans": {"name": "Car", "principal": 5.0, "currency": "EUR"},
    "holdings": {"symbol": "VWCE", "quantity": 1.0, "cost_total": 5.0, "currency": "EUR"},
    "recurring": {"category": "Groceries", "description": "Box", "amount": 5.0,
                  "currency": "EUR"},
    "trips": {"name": "Rome"},
    "dashboards": {"name": "Board", "definition_json": {"schema_version": 1, "panels": []}},
}
RID = "ee000000-0000-4000-8000-0000000000e1"


@pytest.fixture()
def user():
    db.init_db()
    name = "sync_unknown_user"
    if db.username_exists(name):
        db.delete_user_account(db.get_user_by_username(name)["id"])
    uid = db.create_user(name, "unknown@example.com", hash_password("test1234"), "U")
    yield uid
    db.delete_user_account(uid)


@pytest.fixture()
def pair(user):
    """Pair a phone; calling the result syncs it. The phone keeps its cursor."""
    with TestClient(api.app) as client:
        def _pair():
            _device, code = db.create_pairing_device(user)
            headers = {"Authorization": f"Bearer {db.complete_pairing(code, 'Phone')}",
                       "Content-Type": "application/json"}

            def sync(*changes, version=4, status=200):
                response = client.post("/api/v2/sync", headers=headers, content=json.dumps({
                    "schema_version": version, "since": sync.cursor,
                    "changes": [{"table": t, "id": RID, "fields": f, "base": sync.cursor}
                                for t, f in changes]}))
                assert response.status_code == status, response.text
                body = response.json()
                sync.cursor = body.get("cursor", sync.cursor)
                return body
            sync.cursor = "1970-01-01T00:00:00"
            sync.client, sync.headers = client, headers
            return sync
        yield _pair


def _row(body, table):
    return next(r for r in body["snapshot"][table] if r["id"] == RID)


def _future(row):
    return {k: v for k, v in row.items() if k in FUTURE}


def _same(actual, expected):
    """Equal including JSON types: 1, 1.0 and true are different."""
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _stored(table):
    with db.get_session() as s:
        row = s.get(db.SyncExtraFields, (table, RID))
        return row and dict(row.fields)


@pytest.mark.parametrize("table", sorted(sync_core.SYNC_MODELS))
def test_unknown_fields_round_trip_on_every_table(user, pair, table):
    a, b = pair(), pair()
    create = (table, {**ROWS[table], **FUTURE})
    result = a(create)
    assert result["failed"] == [], result
    assert _same(_future(_row(result, table)), FUTURE)
    assert _same(_future(_row(b(), table)), FUTURE)

    # An older phone edits a field it knows. It never sends the unknown ones.
    name = next(k for k in ("description", "source", "name", "symbol", "goal_name")
                if k in ROWS[table])
    edited = b((table, {name: "Edited"}))
    assert edited["applied"] and _row(edited, table)[name] == "Edited"
    assert _same(_future(_row(a(), table)), FUTURE)

    # A change of only an unknown field reaches the other phone.
    a((table, {"x_mood": "new"}))
    assert _future(_row(b(), table)) == {**FUTURE, "x_mood": "new"}


@pytest.mark.parametrize("name", [
    "id", "user_id", "created_at", "updated_at", "revision",  # server-managed
    "suggest_source", "balance_eur", "accrual_key",           # columns outside sync
    "trip_id", "archived_at",                                 # known for other tables
    "metadata", "registry", "__class__", "__table__", "a-b", "", "x" * 65])
def test_reserved_names_are_rejected_and_change_nothing(user, pair, name):
    sync = pair()
    sync(("loans", {**ROWS["loans"], **FUTURE}))
    before = _row(sync(), "loans")
    result = sync(("loans", {"name": "Edited", name: 1}))
    assert result["applied"] == [] and len(result["failed"]) == 1
    assert _row(sync(), "loans") == before


def test_is_deleted_on_a_loan_is_rejected(user, pair):
    """Loans use deleted_at. A stored is_deleted would delete it on the phone."""
    sync = pair()
    sync(("loans", ROWS["loans"]))
    assert sync(("loans", {"is_deleted": True}))["failed"]
    assert "is_deleted" not in _row(sync(), "loans")


def _nested(levels):
    value = 1
    for _ in range(levels):
        value = [value]
    return value


@pytest.mark.parametrize("value", [
    "x" * 9000, _nested(11), _nested(400), float("nan"), float("inf"), "\ud800"],
    ids=["too large", "too deep", "very deep", "nan", "inf", "surrogate"])
def test_values_that_would_break_later_syncs_are_rejected(user, pair, value):
    sync = pair()
    result = sync(("expenses", {**ROWS["expenses"], "x_bad": value}))
    assert result["applied"] == [] and "unknown fields" in result["failed"][0]["error"]
    assert sync()["snapshot"]["expenses"] == []


def test_total_size_per_record_is_capped(user, pair):
    sync = pair()
    assert sync(("expenses", {**ROWS["expenses"], "x_a": "x" * 5000}))["applied"]
    result = sync(("expenses", {"description": "Edited", "x_b": "x" * 5000}))
    assert "exceed" in result["failed"][0]["error"]
    with db.get_session() as s:
        assert s.get(db.Expense, RID).description == "Shop"


def test_unknown_fields_alone_do_not_create_a_row(user, pair):
    result = pair()(("expenses", {"x_mood": "ok"}))
    assert result["failed"][0]["error"] == "create rejected"
    assert _stored("expenses") is None


@pytest.mark.parametrize("choice", ["device", "server"])
def test_conflict_keeps_unknown_fields_of_both_sides(user, pair, choice):
    a, b = pair(), pair()
    a(("expenses", {**ROWS["expenses"], "x_mood": "first", "x_only_pc": 1}))
    b()
    a(("expenses", {"x_mood": "from A"}))
    edit = ("expenses", {"description": "from B", "x_mood": "from B"})
    base = b.cursor
    for _ in range(2):  # the second one is a retry
        b.cursor = base
        assert b(edit)["conflicts"] == [{"id": RID, "table": "expenses"}]

    conflicts = b.client.get("/api/v2/conflicts", headers=b.headers).json()["conflicts"]
    assert len(conflicts) == 1
    assert conflicts[0]["device_value"] == edit[1]
    assert conflicts[0]["server_value"]["x_mood"] == "from A"

    b.client.post(f"/api/v2/conflicts/{conflicts[0]['id']}/resolve",
                  headers=b.headers, json={"choice": choice})
    winner = "from B" if choice == "device" else "from A"
    b.cursor = a.cursor = base
    for phone in (a, b):
        row = _row(phone(), "expenses")
        assert (row["x_mood"], row["x_only_pc"]) == (winner, 1)


def test_desktop_conflict_resolution_keeps_unknown_fields(user, pair):
    sync = pair()
    for table in ("expenses", "dashboards"):
        sync((table, ROWS[table]))
        assert db.apply_record_fields(user, table, RID, {"x_mood": "kept"})
        assert _stored(table) == {"x_mood": "kept"}


def test_a_retried_conflict_with_a_new_unknown_eur_value_is_recorded(user, pair):
    a, b = pair(), pair()
    a(("expenses", {**ROWS["expenses"], "x_fee_eur": 1}))
    b()
    a(("expenses", {"x_fee_eur": 2}))
    base = b.cursor
    for fee in (3, 4):
        b.cursor = base
        assert b(("expenses", {"x_fee_eur": fee}))["conflicts"]
    assert {c["device_value"]["x_fee_eur"] for c in db.get_sync_conflicts(user)} == {3, 4}


@pytest.mark.parametrize("table", ["expenses", "loans"])
def test_tombstone_and_pc_edit_keep_unknown_fields(user, pair, table):
    sync = pair()
    sync((table, {**ROWS[table], **FUTURE}))
    if table == "expenses":
        db.update_expense(user, RID, {"description": "PC"})
    else:
        db.update_loan(user, RID, {"name": "PC"})
    assert _same(_future(_row(sync(), table)), FUTURE)
    delete = {"deleted_at": "2026-02-01T10:00:00"}
    if table == "expenses":
        delete["is_deleted"] = True
    sync((table, delete))
    # A repeated deletion can still carry something new.
    row = _row(sync((table, {**delete, "x_reason": "sold"})), table)
    assert row["deleted_at"] and row["x_reason"] == "sold"
    assert _same(_future(row), FUTURE)


def test_a_real_column_wins_over_a_stored_field(user, pair):
    sync = pair()
    sync(("expenses", {**ROWS["expenses"], "x_mood": "ok"}))
    with db.get_session() as s:
        s.get(db.SyncExtraFields, ("expenses", RID)).fields = {"amount": 999, "user_id": 0}
    sync.cursor = None
    row = _row(sync(("expenses", {"notes": "n"})), "expenses")
    assert row["amount"] == 5.0 and row["user_id"] == user


def test_id_remap_and_other_users_stay_separate(user, pair):
    sync = pair()
    other = db.create_user("sync_unknown_other", "unknown2@example.com",
                           hash_password("test1234"), "O")
    try:
        sync_core.apply_changes(other, [{"table": "expenses", "id": RID, "fields": {
            **ROWS["expenses"], "x_mood": "private"}}])
        result = sync(("expenses", {**ROWS["expenses"], "x_mood": "mine"}))
        rows = result["snapshot"]["expenses"]
        assert [r["x_mood"] for r in rows] == ["mine"]
        assert rows[0]["id"] == result["applied"][0]["new_id"] != RID
        assert _stored("expenses") == {"x_mood": "private"}
    finally:
        db.delete_user_account(other)
    assert _stored("expenses") is None


@pytest.mark.parametrize("server,client", [(4, 3), (3, 4)], ids=["v3 to v4", "v4 to v3"])
def test_version_mismatch_changes_nothing_and_recovers(user, pair, monkeypatch, server, client):
    sync = pair()
    change = ("expenses", {**ROWS["expenses"], **FUTURE})
    monkeypatch.setattr(sync_core, "PROTOCOL_VERSION", server)
    error = sync(change, version=client, status=426)["error"]
    assert error["code"] == "SYNC_PROTOCOL_INCOMPATIBLE"
    assert error["details"] == {"required": server, "received": client, "client": None,
                                "supported_versions": [server]}
    assert db.get_expenses(user).empty and _stored("expenses") is None
    assert db.get_devices(user)[0]["last_sync_at"] is None

    # After the update of the older side, the same queued change goes through.
    monkeypatch.setattr(sync_core, "PROTOCOL_VERSION", 4)
    assert _same(_future(_row(sync(change), "expenses")), FUTURE)


def test_nested_unknown_keys_are_rejected_as_a_whole(user, pair):
    """Structured columns stay strict. The phone keeps the failed change."""
    sync = pair()
    result = sync(
        ("trips", {"name": "Rome", "checklist_json": [{"text": "a", "x_due": 1}]}),
        ("dashboards", {"name": "B", "definition_json": {
            "schema_version": 1, "panels": [], "x_theme": 1}}))
    assert result["applied"] == [] and len(result["failed"]) == 2


def test_a_type_change_alone_is_stored(user, pair):
    sync = pair()
    sync(("expenses", {**ROWS["expenses"], "x_flag": 1}))
    assert _row(sync(("expenses", {"x_flag": True})), "expenses")["x_flag"] is True


def test_household_dashboard_keeps_unknown_fields_after_its_owner_leaves(user, pair):
    owner = db.create_user("sync_unknown_owner", "unknown3@example.com",
                           hash_password("test1234"), "O")
    try:
        _household, code = db.create_household(owner, "Home")
        db.join_household(user, code)
        result = sync_core.apply_changes(owner, [{"table": "dashboards", "id": RID, "fields": {
            **ROWS["dashboards"], "scope": "HOUSEHOLD", "x_mood": "shared"}}])
        assert result["applied"], result
        assert _row(pair()(), "dashboards")["x_mood"] == "shared"
    finally:
        db.delete_user_account(owner)
    row = _row(pair()(), "dashboards")
    assert (row["user_id"], row["x_mood"]) == (user, "shared")


def test_keep_device_over_the_size_cap_changes_nothing(user, pair):
    a, b = pair(), pair()
    a(("expenses", {**ROWS["expenses"], "x_a": "a"}))
    b()
    a(("expenses", {"description": "PC", "x_a": "a" * 5000}))
    assert b(("expenses", {"description": "dev", "x_b": "b" * 5000}))["conflicts"]
    conflict = db.get_sync_conflicts(user)[0]
    url = f"/api/v2/conflicts/{conflict['id']}/resolve"

    response = b.client.post(url, headers=b.headers, json={"choice": "device"})
    assert response.status_code == 422
    assert "exceed" in response.json()["error"]["message"]
    with db.get_session() as s:
        assert s.get(db.Expense, RID).description == "PC"
    assert _stored("expenses") == {"x_a": "a" * 5000}
    assert [c["id"] for c in db.get_sync_conflicts(user)] == [conflict["id"]]

    # The user can still choose the PC version.
    response = b.client.post(url, headers=b.headers, json={"choice": "server"})
    assert response.json()["resolved"] is True
