"""Focused Sync v4 travel contract tests."""

from datetime import date, timedelta
from uuid import uuid4

from unittest.mock import ANY

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

import api
from auth import hash_password
from db import (add_expense, add_loan, add_recurring, add_trip, complete_pairing, create_pairing_device, create_user,
                delete_user_account, get_user_by_username, init_db,
                username_exists, get_trips, update_trip, delete_trip, get_session,
                Expense, Trip, Dashboard, SyncConflict, add_sync_conflict,
                resolve_sync_conflict_atomic,
                get_sync_conflicts, apply_record_fields,
                create_household, join_household, kick_household_member)
import db
from sync_core import (PROTOCOL_VERSION, apply_changes, snapshot, validate_fields,
                       create_record, _apply_update, _get_user_rates)
from utils import MAX_AMOUNT, to_eur


def _empty_definition():
    return {"schema_version": 1, "panels": []}


def _panel(title="Spending"):
    return {
        "id": str(uuid4()), "title": title, "visualization": "Table", "format": "AUTO",
        "query": {"dataset": "EXPENSES", "metric": "expense.total"},
    }


@pytest.fixture()
def users():
    init_db()
    names = ("sync_v4_owner", "sync_v4_other")
    for name in names:
        if username_exists(name):
            delete_user_account(get_user_by_username(name)["id"])
    ids = [create_user(name, f"{name}@example.com", hash_password("test1234"), name)
           for name in names]
    yield ids
    for uid in ids:
        delete_user_account(uid)


@pytest.fixture()
def client():
    with TestClient(api.app) as test_client:
        yield test_client


def test_v4_expense_trip_assignment_and_snapshot(users):
    owner, _other = users
    trip_id = add_trip(owner, {"name": "Rome"})
    result = apply_changes(owner, [{
        "table": "expenses", "id": "v4-expense", "fields": {
            "date": "2026-08-30", "category": "Food & Dining", "description": "Dinner",
            "amount": 20, "currency": "EUR", "trip_id": trip_id,
        },
    }])
    assert len(result["applied"]) == 1
    rows, _ = snapshot(owner)
    assert rows["expenses"][0]["trip_id"] == trip_id


def test_v4_rejects_cross_user_trip_assignment(users):
    owner, other = users
    trip_id = add_trip(other, {"name": "Private"})
    result = apply_changes(owner, [{
        "table": "expenses", "id": "v4-cross-user", "fields": {
            "date": "2026-08-30", "category": "Food & Dining", "amount": 20,
            "currency": "EUR", "trip_id": trip_id,
        },
    }])
    assert result["applied"] == []
    assert "trip_id does not belong" in result["failed"][0]["error"]


@pytest.mark.parametrize("field, add", [
    ("loan_id", lambda uid: add_loan(uid, {
        "name": "Car", "principal": 100, "currency": "EUR", "principal_eur": 100,
        "start_date": date(2026, 1, 1), "term_months": 12})),
    ("rec_template_id", lambda uid: add_recurring(uid, {
        "category": "Housing", "description": "Rent", "amount": 5,
        "currency": "EUR", "amount_eur": 5})),
])
def test_v4_expense_links_only_to_own_loans_and_templates(users, field, add):
    owner, other = users

    def push(rid, target):
        return apply_changes(owner, [{"table": "expenses", "id": rid, "fields": {
            "date": "2026-08-30", "category": "Housing", "amount": 20,
            "currency": "EUR", field: target}}])

    foreign = push("v4-foreign-link", add(other))
    assert foreign["applied"] == []
    assert f"{field} does not belong" in foreign["failed"][0]["error"]
    # The phone may send the expense before the loan, or after its deletion.
    for rid, target in (("v4-own", add(owner)), ("v4-unknown", "not-here-yet")):
        assert push(rid, target)["failed"] == []


def test_v4_trip_create_update_tombstone_and_snapshot(users):
    owner, _other = users
    created = apply_changes(owner, [{
        "table": "trips", "id": "trip-v4", "fields": {
            "name": "Rome", "destination": "Italy",
            "start_date": "2026-09-01",
            "envelope_amount": 900, "envelope_currency": "EUR",
        },
    }])
    assert created["applied"][0]["status"] == "created"
    rows, _ = snapshot(owner)
    trip = rows["trips"][0]
    assert trip["name"] == "Rome" and trip["revision"] == 1
    assert trip["envelope_eur"] == 900.0

    updated = apply_changes(owner, [{
        "table": "trips", "id": "trip-v4", "fields": {"name": "Rome 2026"},
    }])
    assert updated["applied"][0]["status"] == "updated"
    rows, _ = snapshot(owner)
    assert rows["trips"][0]["name"] == "Rome 2026"
    revision = rows["trips"][0]["revision"]
    assert revision == 2

    deleted = apply_changes(owner, [{
        "table": "trips", "id": "trip-v4", "fields": {"deleted_at": "2026-09-02T00:00:00"},
    }], since=updated["applied"][0]["base"])
    assert deleted["applied"][0]["status"] == "updated"
    assert get_trips(owner).empty
    rows, _ = snapshot(owner)
    assert rows["trips"][0]["deleted_at"] == "2026-09-02T00:00:00"
    assert rows["trips"][0]["revision"] == revision + 1


def test_desktop_trip_delete_tombstones_and_clears_expense_delta(users):
    owner, _other = users
    trip_id = add_trip(owner, {"name": "Linked"})
    expense_id = add_expense(owner, {
        "date": date(2026, 8, 30), "category": "Food & Dining",
        "description": "Dinner", "amount": 20, "currency": "EUR",
        "trip_id": trip_id,
    })
    with get_session() as session:
        before = session.get(Expense, expense_id).updated_at
    assert delete_trip(owner, trip_id)
    with get_session() as session:
        trip = session.get(Trip, trip_id)
        expense = session.get(Expense, expense_id)
        assert trip.deleted_at is not None and trip.revision == 2
        assert expense.trip_id is None and expense.updated_at >= trip.updated_at
        assert before is not None


def test_v4_trip_nullable_dates_and_bounded_json_fields(users):
    owner, _other = users
    clean, errors = __import__("sync_core").validate_fields("trips", {
        "name": "Flexible", "start_date": None, "end_date": None,
        "participants_json": ["A", "B"],
        "checklist_json": [{"text": "Passport", "done": False}],
    })
    assert not errors and clean["start_date"] is None
    _, errors = __import__("sync_core").validate_fields(
        "trips", {"name": "Bad", "participants_json": ["x" * 501]})
    assert errors
    result = apply_changes(owner, [{"table": "trips", "id": "trip-json",
                                    "fields": {**clean}}])
    assert result["applied"]
    rows, _ = snapshot(owner)
    assert rows["trips"][0]["participants_json"] == ["A", "B"]


def test_v4_trip_create_rejects_isolated_envelope_eur(users):
    owner, _other = users
    result = apply_changes(owner, [{
        "table": "trips", "id": "trip-isolated-eur", "fields": {
            "name": "Rome", "envelope_eur": 900,
        },
    }])
    assert result["applied"] == []
    assert result["failed"][0]["error"] == (
        "envelope_eur cannot be synced without envelope_amount and currency — "
        "the server computes it from the base amount.")
    rows, _ = snapshot(owner)
    assert rows["trips"] == []
    # Direct create path rejects the same payload (PATTERN-01).
    assert create_record(owner, "trips", "trip-isolated-eur",
                         {"name": "Rome", "envelope_eur": 900}) == (False, None)


def test_v4_trip_create_with_base_fields_computes_envelope_eur(users):
    owner, _other = users
    rates = _get_user_rates(owner)
    result = apply_changes(owner, [{
        "table": "trips", "id": "trip-base", "fields": {
            "name": "NYC", "envelope_amount": 100, "envelope_currency": "USD",
        },
    }])
    assert result["applied"] and result["failed"] == []
    rows, _ = snapshot(owner)
    assert rows["trips"][0]["envelope_eur"] == to_eur(100, "USD", rates)
    # A plausible-but-wrong client envelope_eur is overwritten server-side.
    assert apply_changes(owner, [{
        "table": "trips", "id": "trip-poisoned", "fields": {
            "name": "Oslo", "envelope_amount": 100, "envelope_currency": "USD",
            "envelope_eur": 9999,
        },
    }])["applied"]
    rows, _ = snapshot(owner)
    trip = next(t for t in rows["trips"] if t["id"] == "trip-poisoned")
    assert trip["envelope_eur"] == to_eur(100, "USD", rates)


def test_v4_trip_update_envelope_follows_derived_pair_semantics(users):
    owner, _other = users
    rates = _get_user_rates(owner)
    assert apply_changes(owner, [{
        "table": "trips", "id": "trip-upd", "fields": {
            "name": "Tokyo", "envelope_amount": 100, "envelope_currency": "USD",
        },
    }])["applied"]
    # Isolated derived update: rejected like every other derived pair
    # (validate_fields is create/update-agnostic — no base, no sync).
    result = apply_changes(owner, [{
        "table": "trips", "id": "trip-upd", "fields": {"envelope_eur": 9999},
    }])
    assert result["applied"] == []
    assert result["failed"][0]["error"] == (
        "envelope_eur cannot be synced without envelope_amount and currency — "
        "the server computes it from the base amount.")
    # A base update recomputes the envelope through the user's rates; a
    # poisoned client envelope_eur sent alongside the base is overwritten.
    assert apply_changes(owner, [{
        "table": "trips", "id": "trip-upd", "fields": {
            "envelope_amount": 200, "envelope_currency": "USD",
            "envelope_eur": 9999,
        },
    }])["applied"]
    rows, _ = snapshot(owner)
    assert rows["trips"][0]["envelope_eur"] == to_eur(200, "USD", rates)


def test_v4_trip_envelope_amounts_are_bounded(users):
    owner, _other = users
    cap = f"{MAX_AMOUNT:g}"
    result = apply_changes(owner, [{
        "table": "trips", "id": "trip-huge", "fields": {
            "name": "Too big", "envelope_eur": MAX_AMOUNT + 1,
            "envelope_amount": MAX_AMOUNT + 1, "envelope_currency": "EUR",
        },
    }, {
        "table": "trips", "id": "trip-negative", "fields": {
            "name": "Negative", "envelope_amount": -5, "envelope_currency": "EUR",
        },
    }])
    assert result["applied"] == []
    huge_error = next(e["error"] for e in result["failed"] if e["id"] == "trip-huge")
    assert f"envelope_eur must be >= 0 and <= {cap}" in huge_error
    assert f"envelope_amount must be >= 0 and <= {cap}" in huge_error
    neg_error = next(e["error"] for e in result["failed"] if e["id"] == "trip-negative")
    assert f"envelope_amount must be >= 0 and <= {cap}" in neg_error
    rows, _ = snapshot(owner)
    assert rows["trips"] == []


def test_v4_rejects_derived_savings_balance_and_isolated_eur_fields(users):
    owner, _other = users
    rejected = apply_changes(owner, [{
        "table": "savings", "id": "derived-balance", "fields": {
            "goal_name": "Emergency", "balance_eur": 999,
        },
    }, {
        "table": "loans", "id": "derived-loan", "fields": {
            "name": "Loan", "principal_eur": 999,
        },
    }])
    assert rejected["applied"] == []
    assert all("cannot be synced" in item["error"] or
               "unknown field balance_eur" in item["error"]
               for item in rejected["failed"])


def test_v4_loan_and_holding_tombstones_are_snapshotted(users):
    owner, _other = users
    assert apply_changes(owner, [{
        "table": "loans", "id": "loan-delete", "fields": {"name": "Loan"},
    }, {
        "table": "holdings", "id": "holding-delete", "fields": {"symbol": "VWCE"},
    }])["failed"] == []
    result = apply_changes(owner, [{
        "table": "loans", "id": "loan-delete", "fields": {
            "deleted_at": "2026-09-01T00:00:00",
        },
    }, {
        "table": "holdings", "id": "holding-delete", "fields": {
            "deleted_at": "2026-09-01T00:00:00",
        },
    }])
    assert len(result["applied"]) == 2
    rows, _ = snapshot(owner)
    assert rows["loans"][0]["deleted_at"] == "2026-09-01T00:00:00"
    assert rows["holdings"][0]["deleted_at"] == "2026-09-01T00:00:00"


def test_keep_device_cannot_restore_deleted_or_foreign_trip(users):
    owner, other = users
    own_trip = add_trip(owner, {"name": "Deleted"})
    foreign_trip = add_trip(other, {"name": "Foreign"})
    assert delete_trip(owner, own_trip)
    with get_session() as session:
        conflict_id = add_sync_conflict(owner, "trips", own_trip,
                                        {"deleted_at": None}, {"deleted_at": "gone"})
    assert resolve_sync_conflict_atomic(owner, conflict_id, "device")["applied"] is False
    with get_session() as session:
        conflict_id = add_sync_conflict(owner, "expenses", "missing-expense",
                                        {"trip_id": foreign_trip}, {})
    assert resolve_sync_conflict_atomic(owner, conflict_id, "device")["applied"] is False


def test_v4_rejects_cross_user_trip_update(users):
    owner, other = users
    trip_id = add_trip(owner, {"name": "Private"})
    result = apply_changes(other, [{
        "table": "trips", "id": trip_id, "fields": {"name": "stolen"},
    }])
    assert result["applied"] and result["applied"][0]["new_id"] != trip_id
    assert result["failed"] == []


def test_v4_expense_trip_assignment_remains_rejected_after_tombstone(users):
    owner, _other = users
    trip_id = add_trip(owner, {"name": "Gone"})
    from db import delete_trip
    assert delete_trip(owner, trip_id)
    result = apply_changes(owner, [{
        "table": "expenses", "id": "after-trip-delete", "fields": {
            "date": "2026-08-30", "category": "Food & Dining", "amount": 20,
            "currency": "EUR", "trip_id": trip_id,
        },
    }])
    assert result["applied"] == []
    assert "trip_id does not belong" in result["failed"][0]["error"]


def test_v4_dashboard_create_update_tombstone_and_snapshot(users):
    owner, _other = users
    dashboard_id = "11111111-1111-4111-8111-111111111111"
    fields = {
        "name": "Monthly overview",
        "scope": "PERSONAL",
        "definition_json": {"schema_version": 1, "panels": [_panel()]},
        "is_default": True,
    }
    created = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id, "fields": fields,
    }])
    assert created["applied"][0]["status"] == "created"
    assert created["applied"][0]["id"] == dashboard_id
    assert "new_id" not in created["applied"][0]
    rows, _ = snapshot(owner)
    board = rows["dashboards"][0]
    assert board["id"] == dashboard_id
    assert board["name"] == "Monthly overview" and board["revision"] == 1
    assert board["definition_json"]["panels"][0]["title"] == "Spending"

    updated = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id, "fields": {
            "definition_json": _empty_definition(),
        },
    }])
    assert updated["applied"][0]["status"] == "updated"
    rows, _ = snapshot(owner)
    assert rows["dashboards"][0]["revision"] == 2

    deleted = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id, "fields": {
            "deleted_at": "2026-09-02T00:00:00",
        },
    }], since=updated["applied"][0]["base"])
    assert deleted["applied"][0]["status"] == "updated"
    rows, _ = snapshot(owner)
    assert rows["dashboards"][0]["deleted_at"] == "2026-09-02T00:00:00"
    assert rows["dashboards"][0]["is_default"] is False


def test_v4_dashboard_record_ids_are_uuid_validated_per_change(users):
    owner, _other = users
    valid_id = "22222222-2222-4222-8222-222222222222"
    result = apply_changes(owner, [
        {"table": "dashboards", "id": "not-a-uuid", "fields": {
            "name": "Malformed", "definition_json": _empty_definition(),
        }},
        {"table": "dashboards", "fields": {
            "name": "Missing", "definition_json": _empty_definition(),
        }},
        {"table": "dashboards", "id": valid_id, "fields": {
            "name": "Valid", "definition_json": _empty_definition(),
        }},
    ])

    assert result["applied"] == [{
        "id": valid_id, "table": "dashboards", "status": "created",
    }]
    assert [(item["id"], item["error"]) for item in result["failed"]] == [
        ("not-a-uuid", "dashboard id must be a valid UUID"),
        ("", "unknown table or missing id"),
    ]
    rows, _ = snapshot(owner)
    assert [row["id"] for row in rows["dashboards"]] == [valid_id]


def test_v4_dashboard_ids_are_canonical_across_direct_and_sync_lifecycle(users):
    owner, _other = users
    dashboard_id = str(uuid4())
    alternate = "{" + dashboard_id.upper() + "}"
    fields = {"name": "Canonical", "definition_json": _empty_definition()}

    created, returned_id = create_record(owner, "dashboards", alternate, fields)
    assert created and returned_id == dashboard_id

    updated = apply_changes(owner, [{
        "table": "dashboards", "id": "URN:UUID:" + dashboard_id.upper(),
        "fields": {"name": "Renamed"},
    }])
    assert updated["applied"] == [{
        "id": dashboard_id, "table": "dashboards", "status": "updated", "base": ANY,
    }]

    deleted = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id.upper(),
        "fields": {"deleted_at": "2026-09-04T00:00:00"},
    }], since=updated["applied"][0]["base"])
    assert deleted["applied"] == [{
        "id": dashboard_id, "table": "dashboards", "status": "updated", "base": ANY,
    }]
    rows, _ = snapshot(owner)
    assert len(rows["dashboards"]) == 1
    assert rows["dashboards"][0]["id"] == dashboard_id
    assert rows["dashboards"][0]["name"] == "Renamed"


def test_v4_existing_dashboard_alias_is_updated_without_legacy_rewrite(users):
    owner, _other = users
    dashboard_id = str(uuid4())
    legacy_id = dashboard_id.upper()
    with get_session() as session:
        session.add(Dashboard(id=legacy_id, user_id=owner, name="Legacy",
                              definition_json=_empty_definition(), revision=1))

    result = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id,
        "fields": {"name": "Updated legacy"},
    }])
    assert result["applied"] == [{
        "id": dashboard_id, "table": "dashboards", "status": "updated", "base": ANY,
    }]
    with get_session() as session:
        assert session.get(Dashboard, legacy_id).name == "Updated legacy"
        assert session.get(Dashboard, dashboard_id) is None
    rows, _ = snapshot(owner)
    assert rows["dashboards"][0]["id"] == dashboard_id


def test_v4_dashboard_identity_guards_direct_update_and_conflict_paths(users):
    owner, _other = users
    dashboard_id = str(uuid4())
    fields = {"name": "Conflict target", "definition_json": _empty_definition()}
    assert create_record(owner, "dashboards", dashboard_id, fields)[0]

    with pytest.raises(ValueError, match="dashboard id must be a valid UUID"):
        create_record(owner, "dashboards", "not-a-uuid", fields)
    with pytest.raises(ValueError, match="dashboard id must be a valid UUID"):
        _apply_update(owner, "dashboards", "not-a-uuid", {"name": "bad"}, None)
    with pytest.raises(ValueError, match="dashboard id must be a valid UUID"):
        apply_record_fields(owner, "dashboards", "not-a-uuid",
                            {"deleted_at": "2026-09-04T00:00:00"})
    with pytest.raises(ValueError, match="dashboard id must be a valid UUID"):
        add_sync_conflict(owner, "dashboards", "not-a-uuid", {"name": "bad"}, {})

    conflict_id = add_sync_conflict(
        owner, "dashboards", dashboard_id.upper(), {"name": "From device"}, {})
    resolved = resolve_sync_conflict_atomic(owner, conflict_id, "device")
    assert resolved == {"resolved": True, "applied": True, "choice": "device"}
    rows, _ = snapshot(owner)
    board = next(row for row in rows["dashboards"] if row["id"] == dashboard_id)
    assert board["name"] == "From device"


def test_v4_existing_malformed_dashboard_conflict_is_rejected_without_claim(users):
    owner, _other = users
    with get_session() as session:
        conflict = SyncConflict(
            user_id=owner, table_name="dashboards", record_id="not-a-uuid",
            device_value={"name": "bad"}, server_value={})
        session.add(conflict)
        session.flush()
        conflict_id = conflict.id

    with pytest.raises(ValueError, match="dashboard id must be a valid UUID"):
        resolve_sync_conflict_atomic(owner, conflict_id, "device")
    assert get_sync_conflicts(owner)[0]["record_id"] == "not-a-uuid"
    with get_session() as session:
        assert session.get(SyncConflict, conflict_id).resolved is False


def test_v4_dashboard_identity_collision_is_reported_without_overwrite(users):
    owner, _other = users
    dashboard_id = str(uuid4())
    with get_session() as session:
        session.add_all([
            Dashboard(id=dashboard_id, user_id=owner, name="lower",
                      definition_json=_empty_definition(), revision=1),
            Dashboard(id=dashboard_id.upper(), user_id=owner, name="upper",
                      definition_json=_empty_definition(), revision=1),
        ])

    result = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id.upper(),
        "fields": {"name": "must not overwrite"},
    }])
    assert result["applied"] == []
    assert result["failed"][0]["error"] == (
        "dashboard id has ambiguous alternate representations")
    rows, _ = snapshot(owner)
    assert {row["name"] for row in rows["dashboards"]} == {"lower", "upper"}


def test_v4_dashboard_ids_accept_valid_non_v4_uuid_representations(users):
    owner, _other = users
    dashboard_id = "00000000-0000-0000-0000-000000000001"
    result = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id.upper(),
        "fields": {"name": "Non v4", "definition_json": _empty_definition()},
    }])
    assert result["applied"] == [{
        "id": dashboard_id, "table": "dashboards", "status": "created",
    }]


def test_v4_dashboard_definition_is_bounded_and_non_executable(users):
    owner, _other = users
    result = apply_changes(owner, [{
        "table": "dashboards", "id": "33333333-3333-4333-8333-333333333333", "fields": {
            "name": "Bad", "definition_json": {
                "panels": [{"query": "SELECT * FROM expenses"}],
            },
        },
    }])
    assert result["applied"] == [] and result["failed"]
    result = apply_changes(owner, [{
        "table": "dashboards", "id": "44444444-4444-4444-8444-444444444444", "fields": {
            "name": "Too many", "definition_json": {
                "panels": [{} for _ in range(25)],
            },
        },
    }])
    assert result["applied"] == [] and result["failed"]


def test_v4_household_dashboard_is_readable_but_owner_managed(users):
    owner, member = users
    dashboard_id = "55555555-5555-4555-8555-555555555555"
    household_id, invite_code = create_household(owner, "Sync dashboard home")
    assert join_household(member, invite_code)
    created = apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id, "fields": {
            "name": "Shared", "scope": "HOUSEHOLD",
            "definition_json": _empty_definition(),
        },
    }])
    assert created["applied"] and created["failed"] == []
    rows, _ = snapshot(member)
    assert rows["dashboards"][0]["household_id"] == household_id
    denied = apply_changes(member, [{
        "table": "dashboards", "id": dashboard_id, "fields": {
            "name": "Stolen", "definition_json": _empty_definition(),
        },
    }])
    assert denied["applied"] == []
    assert "owned by another" in denied["failed"][0]["error"]


def test_v4_dashboard_snapshot_is_authoritative_across_leave_and_rejoin(users):
    owner, member = users
    dashboard_id = "66666666-6666-4666-8666-666666666666"
    _household_id, invite_code = create_household(owner, "Authoritative dashboards")
    assert join_household(member, invite_code)
    assert apply_changes(owner, [{"table": "dashboards", "id": dashboard_id,
        "fields": {"name": "Shared", "scope": "HOUSEHOLD",
                    "definition_json": _empty_definition()}}])["applied"]
    from db import leave_household
    assert leave_household(member)
    assert join_household(member, invite_code)
    rows, _ = snapshot(member, since="2999-01-01T00:00:00")
    assert any(row["id"] == dashboard_id for row in rows["dashboards"])


def test_v4_leaving_household_timestamps_detached_dashboard(users):
    owner, member = users
    dashboard_id = "77777777-7777-4777-8777-777777777777"
    household_id, invite_code = create_household(owner, "Lifecycle")
    assert join_household(member, invite_code)
    assert apply_changes(owner, [{"table": "dashboards", "id": dashboard_id,
        "fields": {"name": "Shared", "scope": "HOUSEHOLD",
                    "definition_json": _empty_definition()}}])["applied"]
    with get_session() as session:
        before = session.get(Dashboard, dashboard_id).updated_at
    from db import leave_household
    assert leave_household(owner)
    with get_session() as session:
        dashboard = session.get(Dashboard, dashboard_id)
        assert dashboard.scope == "PERSONAL" and dashboard.household_id is None
        assert dashboard.revision == 2 and dashboard.updated_at >= before


def test_v4_dashboard_device_conflict_resolution_preserves_scope_and_revision(users):
    owner, _other = users
    dashboard_id = "88888888-8888-4888-8888-888888888888"
    assert apply_changes(owner, [{
        "table": "dashboards", "id": dashboard_id, "fields": {
            "name": "Before", "definition_json": _empty_definition(),
        },
    }])["applied"]
    with get_session() as session:
        conflict_id = add_sync_conflict(
            owner, "dashboards", dashboard_id,
            {"name": "From device", "definition_json": {
                "schema_version": 1, "panels": [_panel("From device")]}},
            {"name": "From server"},
        )
    resolved = resolve_sync_conflict_atomic(owner, conflict_id, "device")
    assert resolved == {"resolved": True, "applied": True, "choice": "device"}
    rows, _ = snapshot(owner)
    board = next(row for row in rows["dashboards"] if row["id"] == dashboard_id)
    assert board["name"] == "From device" and board["revision"] == 2
    assert board["scope"] == "PERSONAL" and board["household_id"] is None


def test_v4_default_demotion_is_visible_and_rejected_push_does_not_demote(users):
    owner, _other = users
    default_a = "99999999-9999-4999-8999-999999999999"
    default_b = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert apply_changes(owner, [{"table": "dashboards", "id": default_a,
        "fields": {"name": "A", "definition_json": _empty_definition(),
                   "is_default": True}}])["applied"]
    assert apply_changes(owner, [{"table": "dashboards", "id": default_b,
        "fields": {"name": "B", "definition_json": _empty_definition()}}])["applied"]
    with get_session() as session:
        before = session.get(Dashboard, default_b).updated_at
    assert apply_changes(owner, [{"table": "dashboards", "id": default_b,
        "fields": {"is_default": True}}])["applied"]
    rows, _ = snapshot(owner, since=before - timedelta(microseconds=1))
    assert next(row for row in rows["dashboards"] if row["id"] == default_b)["is_default"] is True
    assert next(row for row in rows["dashboards"] if row["id"] == default_a)["revision"] == 2

    with get_session() as session:
        stale = session.get(Dashboard, default_a).updated_at
    assert apply_changes(owner, [{"table": "dashboards", "id": default_a,
        "fields": {"name": "server"}}], since=stale)["applied"]
    result = apply_changes(owner, [{"table": "dashboards", "id": default_a,
        "fields": {"name": "device", "is_default": True}}], since=stale)
    assert result["conflicts"] and not result["failed"]
    rows, _ = snapshot(owner)
    assert next(row for row in rows["dashboards"] if row["id"] == default_b)["is_default"] is True


def test_v4_direct_dashboard_conflict_resolution_validates_definition(users):
    owner, _other = users
    dashboard_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    assert apply_changes(owner, [{"table": "dashboards", "id": dashboard_id,
        "fields": {"name": "Good", "definition_json": _empty_definition()}}])["applied"]
    with get_session() as session:
        conflict_id = add_sync_conflict(owner, "dashboards", dashboard_id,
            {"definition_json": {"query": "SELECT * FROM expenses"}}, {})
    with pytest.raises(ValueError):
        resolve_sync_conflict_atomic(owner, conflict_id, "device")
    assert len(get_sync_conflicts(owner)) == 1
    rows, _ = snapshot(owner)
    assert next(row for row in rows["dashboards"] if row["id"] == dashboard_id)["definition_json"] == _empty_definition()


def test_v4_dashboard_name_and_definition_version_are_strict(users):
    owner, _other = users
    result = apply_changes(owner, [{"table": "dashboards", "id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        "fields": {"name": "x" * 121, "definition_json": {}, "definition_version": 1.5}}])
    assert not result["applied"] and len(result["failed"]) == 1


def test_v4_dashboard_household_id_rejects_fractional_values():
    for value in (1.5, "1.5"):
        _clean, errors = validate_fields("dashboards", {"household_id": value})
        assert any("whole number" in error for error in errors)


def test_v4_household_membership_revision_migration_backfills_and_requires_value():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE households (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, "
                          "invite_code VARCHAR, owner_id INTEGER, share_prefs JSON, "
                          "membership_revision INTEGER DEFAULT 0, created_at DATETIME)"))
        conn.execute(text("INSERT INTO households (id, name, membership_revision) VALUES (1, 'legacy', NULL)"))
    db._backfill_household_membership_revisions(engine)
    db._ensure_household_membership_revision_not_null(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT membership_revision FROM households WHERE id=1")).scalar() == 0
    column = next(c for c in inspect(engine).get_columns("households")
                  if c["name"] == "membership_revision")
    assert column["nullable"] is False


def test_v4_dashboard_tombstone_cannot_remain_default(users):
    owner, _other = users
    dashboard_id = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    assert apply_changes(owner, [{"table": "dashboards", "id": dashboard_id,
        "fields": {"name": "Dead", "definition_json": _empty_definition(),
                   "is_default": True}}])["applied"]
    assert apply_changes(owner, [{"table": "dashboards", "id": dashboard_id,
        "fields": {"deleted_at": "2026-09-03T00:00:00"}}])["applied"]
    result = apply_changes(owner, [{"table": "dashboards", "id": dashboard_id,
        "fields": {"is_default": True}}])
    assert result["applied"] and not result["failed"]
    rows, _ = snapshot(owner)
    board = next(row for row in rows["dashboards"] if row["id"] == dashboard_id)
    assert board["deleted_at"] is not None and board["is_default"] is False


def test_v4_dashboard_owner_transfer_deduplicates_name(users):
    owner, member = users
    owner_dashboard_id = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
    member_dashboard_id = "ffffffff-ffff-4fff-8fff-ffffffffffff"
    _household_id, invite_code = create_household(owner, "Transfer")
    assert join_household(member, invite_code)
    assert apply_changes(owner, [{"table": "dashboards", "id": owner_dashboard_id,
        "fields": {"name": "Shared", "definition_json": _empty_definition()}}])["applied"]
    assert apply_changes(member, [{"table": "dashboards", "id": member_dashboard_id,
        "fields": {"name": "Shared", "scope": "HOUSEHOLD",
                    "definition_json": _empty_definition()}}])["applied"]
    assert kick_household_member(owner, member) == "sync_v4_other"
    with get_session() as session:
        transferred = session.get(Dashboard, member_dashboard_id)
        assert transferred is not None
        assert transferred.user_id == owner and transferred.name == "Shared (2)"


def test_v4_named_v3_client_gets_structured_incompatibility(client, users):
    device_id, code = create_pairing_device(users[0])
    token = complete_pairing(code, "v3 phone")
    response = client.post("/api/v2/sync", headers={"Authorization": f"Bearer {token}"}, json={
        "schema_version": 3, "client_name": "mobile-v3", "changes": [],
    })
    assert response.status_code == 426
    # Project error envelope (AGENTS.md: no ad-hoc error shapes); the
    # negotiation payload lives inside error.details.
    assert response.json() == {
        "error": {
            "code": "SYNC_PROTOCOL_INCOMPATIBLE",
            "message": "schema version mismatch — update the app",
            "details": {
                "required": PROTOCOL_VERSION,
                "received": 3,
                "client": "mobile-v3",
                "supported_versions": [PROTOCOL_VERSION],
            },
        },
    }
