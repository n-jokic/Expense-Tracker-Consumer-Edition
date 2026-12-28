"""Wave 5D-1 — desktop Plan savings core money-flow backend.

Bare-app FastAPI tests mirroring tests/test_desktop_plan_budgets.py: the
route module is registered on a stub app with a stub principal and a stub
CSRF dependency. Envelope codes are read from response.json()["detail"]["code"];
pydantic rejections use the project VALIDATION_ERROR envelope.

The service under test (services/savings_commands.py) owns the ENTIRE
idempotency lifecycle (claim-first, replay, release-on-failure) and
delegates every write to the FIN-04 commands in services/commands.py —
legacy Streamlit behavior stays byte-identical (proven by
tests/test_savings_commands.py).
"""

from datetime import date, timedelta
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import db
import services.commands as cmd
import services.purchase_commands as pc
from auth import hash_password
from domain.errors import validation_error as _validation_error
from services.idempotency import IdempotencyEngine
from tests.desktop_client import FreshPageClient

JAN1 = date(2026, 1, 1)


def _user(suffix: str) -> int:
    username = f"plan_savings_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, _validation_error)

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    def require_csrf(request: Request,
                     user: dict[str, int] = Depends(web_current_user)
                     ) -> dict[str, int]:
        if not request.headers.get("X-CSRF-Token"):
            raise HTTPException(status_code=403, detail={
                "code": "CSRF_INVALID",
                "message": "CSRF token is missing or invalid"})
        return user

    from server.desktop.plan import register_plan_routes
    register_plan_routes(app, web_current_user, require_csrf)
    return FreshPageClient(app, user_id)


def _income(user_id, amount, d=JAN1, source="Salary"):
    db.add_income(user_id, {
        "date": d, "source": source, "income_type": source,
        "budgeted": amount, "budgeted_eur": amount,
        "actual": amount, "actual_eur": amount, "currency": "EUR", "notes": "",
    })


def _rows(user_id, include_deleted=False):
    frame = db.get_savings(user_id, include_deleted=include_deleted)
    return frame


def _create(client: TestClient, goal_name="Laptop", target_amount=1200.0,
            currency="EUR", interest_rate_pct=3.5, deposit_amount=200.0,
            deposit_currency=None, **extra) -> object:
    initial = {"amount": deposit_amount}
    if deposit_currency is not None:
        initial["currency"] = deposit_currency
    body = {"goal_name": goal_name, "currency": currency,
            "interest_rate_pct": interest_rate_pct,
            "initial_deposit": initial}
    if target_amount is not None:
        body["target_amount"] = target_amount
    body.update(extra)
    return client.post("/api/web/v1/plan/savings/goals",
                       headers={"X-CSRF-Token": "t"}, json=body)


# ── GET /plan/savings/goals ───────────────────────────────────────────────────

def test_get_goals_math_sorting_currency_and_scoping():
    db.init_db()
    first, second = _user("get"), _user("get-other")
    try:
        _income(first, 1000.0)
        db.add_savings(first, {
            "date": date(2026, 8, 1), "goal_name": "Zebra",
            "target_eur": 500, "deposited": 100.0, "currency": "EUR",
            "deposited_eur": 100.0, "interest_rate": 1.5,
        })
        db.add_savings(first, {
            "date": date(2026, 8, 2), "goal_name": "Alpha",
            "target_eur": 400, "deposited": 50.0, "currency": "USD",
            "deposited_eur": 25.0, "interest_rate": 2.0,
        })
        db.add_savings(first, {
            "date": date(2026, 8, 3), "goal_name": "Alpha",
            "target_eur": 400, "deposited": 20.0, "currency": "USD",
            "deposited_eur": 10.0, "interest_rate": 2.0,
        })
        with _client(first) as client:
            response = client.get("/api/web/v1/plan/savings/goals")
        with _client(second) as other:
            empty = other.get("/api/web/v1/plan/savings/goals")

        assert response.status_code == 200
        body = response.json()
        assert [g["goal_name"] for g in body["goals"]] == ["Alpha", "Zebra"]
        alpha, zebra = body["goals"]
        assert set(alpha) == {"goal_name", "balance_eur", "target_eur",
                              "interest_rate_pct", "progress", "currency", "revision"}
        # balance = cumulative posted principal of the goal's chain
        assert alpha["balance_eur"] == 35.0
        assert alpha["target_eur"] == 400.0
        assert alpha["progress"] == 0.0875          # 35 / 400, 4dp
        assert alpha["currency"] == "USD"           # last-row currency
        assert alpha["interest_rate_pct"] == 2.0
        assert zebra["balance_eur"] == 100.0
        assert zebra["progress"] == 0.2
        assert zebra["currency"] == "EUR"
        assert body["total_balance_eur"] == 135.0
        assert body["interest_total_eur"] == 0.0
        assert body["unallocated_eur"] == 865.0     # 1000 income - 135 allocated
        assert empty.status_code == 200
        assert empty.json()["goals"] == []
        assert empty.json()["unallocated_eur"] == 0.0
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


# ── Create goal (first deposit creates it) ────────────────────────────────────

def test_create_goal_happy_first_row_stamped():
    db.init_db()
    user_id = _user("create")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        _income(user_id, 1000.0)
        before = db.get_data_revision(user_id)
        with _client(user_id) as client:
            response = _create(client, goal_name="Laptop", target_amount=1200.0,
                               currency="USD", interest_rate_pct=3.5,
                               deposit_amount=200.0)
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["changed"] is True
        assert body["message"] == "Goal created."
        assert len(body["affected_ids"]) == 1
        assert body["revision"] == db.get_data_revision(user_id)
        assert body["revision"] > before

        frame = _rows(user_id)
        assert len(frame) == 1
        row = frame.iloc[0]
        assert str(row["id"]) == body["affected_ids"][0]
        assert row["goal_name"] == "Laptop"
        # target/rate stamped on the FIRST row (legacy mechanism)
        assert row["target_eur"] == 600.0            # 1200 USD @ 2.0
        assert float(row["interest_rate"]) == 3.5
        # consistent native triple: deposited native, deposited_eur converted
        assert row["deposited"] == 200.0
        assert row["currency"] == "USD"
        assert row["deposited_eur"] == 100.0
        audit = db.get_audit_log(user_id)
        created = audit[audit["action"] == "CREATE"]
        assert (created["table_name"] == "savings").any()
    finally:
        db.delete_user_account(user_id)


def test_create_goal_name_taken_case_insensitive():
    db.init_db()
    user_id = _user("clash")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            first = _create(client, goal_name="Vacation")
            clash = _create(client, goal_name="vacation", deposit_amount=50.0)
        assert first.status_code == 200
        assert clash.status_code == 409
        detail = clash.json()["detail"]
        assert detail["code"] == "GOAL_NAME_TAKEN"
        assert "A goal named" in detail["message"]
        assert "already exists" in detail["message"]
        frame = _rows(user_id)
        assert len(frame) == 1                        # nothing extra written
        assert frame.iloc[0]["goal_name"] == "Vacation"
    finally:
        db.delete_user_account(user_id)


def test_create_goal_unsupported_currency():
    db.init_db()
    user_id = _user("bad-cur")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            response = _create(client, currency="XXX")
            dep_response = _create(client, goal_name="Other",
                                   deposit_currency="XXX")
        for bad in (response, dep_response):
            assert bad.status_code == 422
            assert bad.json()["detail"]["code"] == "UNSUPPORTED_CURRENCY"
        assert _rows(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_create_goal_caps_after_conversion():
    db.init_db()
    user_id = _user("cap")
    db.save_settings(user_id, {"currency_rates": {"USD": 0.5}})  # 1 USD = 2 EUR
    try:
        _income(user_id, 3_000_000.0)
        with _client(user_id) as client:
            over_deposit = _create(client, goal_name="TooBig",
                                   deposit_amount=600_000.0,
                                   deposit_currency="USD", target_amount=None)
            over_target = _create(client, goal_name="TooHigh",
                                  target_amount=6_000_000.0,
                                  deposit_amount=100.0)
            at_cap = _create(client, goal_name="AtCap",
                             deposit_amount=500_000.0,
                             deposit_currency="USD", target_amount=None)
        assert over_deposit.status_code == 422
        assert over_deposit.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert over_target.status_code == 422
        assert over_target.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert at_cap.status_code == 200              # 1,000,000 EUR exactly
        row = _rows(user_id).iloc[0]
        assert row["deposited_eur"] == 1_000_000.0
    finally:
        db.delete_user_account(user_id)


# ── Deposit ───────────────────────────────────────────────────────────────────

def test_deposit_happy_converts_and_carries_target_rate():
    db.init_db()
    user_id = _user("deposit")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            # The create needs an explicit date BEFORE the deposit's
            # 2026-01-15: the assertions below pick the LAST row by date and
            # an undated create would stamp today's date (after the
            # deposit), flipping that pick on the wall clock alone.
            created = _create(client, goal_name="Trip", target_amount=500.0,
                              interest_rate_pct=1.25, deposit_amount=100.0,
                              initial_deposit={"amount": 100.0,
                                               "date": "2026-01-01"})
            assert created.status_code == 200, created.json()
            response = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Trip", "amount": 100.0, "currency": "USD",
                      "date": "2026-01-15", "notes": "top-up"})
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["message"] == "Deposit saved."
        assert body["changed"] is True
        assert len(body["affected_ids"]) == 1

        frame = _rows(user_id).sort_values("date")
        assert len(frame) == 2
        row = frame.iloc[-1]
        assert str(row["id"]) == body["affected_ids"][0]
        # non-EUR consistent triple
        assert row["deposited"] == 100.0
        assert row["currency"] == "USD"
        assert row["deposited_eur"] == 50.0
        # target/rate carried forward from the goal's last row (legacy parity)
        assert row["target_eur"] == 500.0
        assert float(row["interest_rate"]) == 1.25
    finally:
        db.delete_user_account(user_id)


def test_deposit_pool_rejection_exact_message_nothing_written():
    db.init_db()
    user_id = _user("pool")
    try:
        _income(user_id, 10.0)
        with _client(user_id) as client:
            created = _create(client, goal_name="Tiny", deposit_amount=10.0)
            assert created.status_code == 200
            before = len(_rows(user_id))
            response = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Tiny", "amount": 1000.0})
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "INSUFFICIENT_FUNDS"
        assert detail["message"] == (
            "Insufficient funds: 1000.00 € requested, 0.00 € unallocated.")
        assert len(_rows(user_id)) == before          # NOTHING written
    finally:
        db.delete_user_account(user_id)


# ── Withdraw ──────────────────────────────────────────────────────────────────

def test_withdraw_happy_non_eur_consistent_triple_and_derived_pair():
    db.init_db()
    user_id = _user("withdraw")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            # Explicit create date BEFORE the withdrawal's 2026-01-15 so the
            # "last row by date" assertions pick the withdrawal, not an
            # undated (today-stamped) create row.
            created = _create(client, goal_name="Fund", target_amount=500.0,
                              interest_rate_pct=2.0, deposit_amount=300.0,
                              initial_deposit={"amount": 300.0,
                                               "date": "2026-01-01"})
            assert created.status_code == 200
            response = client.post(
                "/api/web/v1/plan/savings/withdraw",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Fund", "amount": 100.0, "currency": "USD",
                      "date": "2026-01-15"})
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["message"] == "Withdrawal saved."
        assert len(body["affected_ids"]) == 1

        frame = _rows(user_id).sort_values("date")
        row = frame.iloc[-1]
        assert str(row["id"]) == body["affected_ids"][0]
        # the REQUIRED-B consistent triple: deposited=-native (NOT -amount_eur)
        assert row["deposited"] == -100.0
        assert row["currency"] == "USD"
        assert row["deposited_eur"] == -50.0
        assert row["target_eur"] == 500.0             # carried forward

        # sync's derived-pair recompute must agree with the stored row —
        # savings (deposited, deposited_eur) is a _DERIVED_PAIRS entry, so a
        # legacy-style -amount_eur native field would be silently rewritten.
        from sync_core import _recompute_derived_eur
        clean = {"deposited": -100.0, "currency": "USD"}
        _recompute_derived_eur("savings", clean, {"USD": 2.0})
        assert clean["deposited_eur"] == -50.0

        goal = frame[frame["goal_name"] == "Fund"]
        assert round(float(goal["deposited_eur"].sum()), 2) == 250.0
    finally:
        db.delete_user_account(user_id)


def test_withdraw_overdraft_rejection_exact_message():
    db.init_db()
    user_id = _user("overdraft")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            created = _create(client, goal_name="Fund", deposit_amount=300.0)
            assert created.status_code == 200
            before = len(_rows(user_id))
            response = client.post(
                "/api/web/v1/plan/savings/withdraw",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Fund", "amount": 400.0})
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "INSUFFICIENT_FUNDS"
        assert detail["message"] == (
            "Withdrawal exceeds spendable goal principal: "
            "400.00 € requested, 300.00 € available.")
        assert len(_rows(user_id)) == before
    finally:
        db.delete_user_account(user_id)


# ── Rename ────────────────────────────────────────────────────────────────────

def test_rename_happy_rewrites_rows_and_term_linkage():
    db.init_db()
    user_id = _user("rename")
    try:
        _income(user_id, 1000.0)
        dep_id = cmd.deposit_to_goal(user_id, "GoalTwo", 500.0,
                                     entry_date=JAN1).affected_ids[0]
        acc_id = cmd.open_term_from_goal(user_id, "GoalTwo", "CD", 200.0, 3.0,
                                         JAN1, date(2027, 1, 1)).affected_ids[0]
        before = db.get_data_revision(user_id)
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/plan/savings/goals/rename",
                headers={"X-CSRF-Token": "t"},
                json={"old_name": "GoalTwo", "new_name": "Renamed"})
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["message"] == "Goal renamed."
        assert body["revision"] == db.get_data_revision(user_id)
        assert body["revision"] > before
        assert str(dep_id) in [str(row["id"]) for _, row in
                               _rows(user_id).iterrows()]
        frame = _rows(user_id)
        assert (frame["goal_name"] == "Renamed").all()
        accounts = db.get_savings_accounts(user_id)
        assert accounts.iloc[0]["goal_name"] == "Renamed"
        assert str(accounts.iloc[0]["id"]) == str(acc_id)
    finally:
        db.delete_user_account(user_id)


def test_rename_not_found_taken_and_unchanged():
    db.init_db()
    user_id = _user("rename-guards")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="Alpha").status_code == 200
            assert _create(client, goal_name="Beta").status_code == 200
            missing = client.post(
                "/api/web/v1/plan/savings/goals/rename",
                headers={"X-CSRF-Token": "t"},
                json={"old_name": "Nope", "new_name": "Whatever"})
            taken = client.post(
                "/api/web/v1/plan/savings/goals/rename",
                headers={"X-CSRF-Token": "t"},
                json={"old_name": "Alpha", "new_name": "beta"})
            unchanged = client.post(
                "/api/web/v1/plan/savings/goals/rename",
                headers={"X-CSRF-Token": "t"},
                json={"old_name": "Alpha", "new_name": "Alpha"})
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "GOAL_NOT_FOUND"
        assert taken.status_code == 409
        assert taken.json()["detail"]["code"] == "GOAL_NAME_TAKEN"
        assert unchanged.status_code == 422
        assert unchanged.json()["detail"]["code"] == "MUTATION_REJECTED"
        names = sorted(set(_rows(user_id)["goal_name"]))
        assert names == ["Alpha", "Beta"]
    finally:
        db.delete_user_account(user_id)


# ── Archive ───────────────────────────────────────────────────────────────────

def test_archive_happy_soft_deletes_rows_and_audits():
    db.init_db()
    user_id = _user("archive")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="Shortlived",
                           deposit_amount=100.0).status_code == 200
            assert client.post(
                "/api/web/v1/plan/savings/withdraw",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Shortlived", "amount": 100.0}
            ).status_code == 200
            before = db.get_data_revision(user_id)
            response = client.post(
                "/api/web/v1/plan/savings/goals/archive",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Shortlived"})
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["message"] == "Goal archived."
        assert body["changed"] is True
        assert body["revision"] == db.get_data_revision(user_id)
        assert body["revision"] > before
        assert _rows(user_id).empty                    # all rows soft-deleted
        trashed = _rows(user_id, include_deleted=True)
        assert (trashed["is_deleted"] == True).all()
        audit = db.get_audit_log(user_id)
        deleted = audit[(audit["action"] == "DELETE")
                        & (audit["table_name"] == "savings")]
        assert len(deleted) == 2
        assert '"soft": true' in str(deleted.iloc[0]["details"]).lower() or \
            '"soft":True' in str(deleted.iloc[0]["details"])
        assert "goal_delete" in str(deleted.iloc[0]["details"])
    finally:
        db.delete_user_account(user_id)


def test_archive_not_empty_and_unknown():
    db.init_db()
    user_id = _user("archive-guards")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="Rich",
                           deposit_amount=100.0).status_code == 200
            not_empty = client.post(
                "/api/web/v1/plan/savings/goals/archive",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Rich"})
            missing = client.post(
                "/api/web/v1/plan/savings/goals/archive",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Ghost"})
        assert not_empty.status_code == 422
        detail = not_empty.json()["detail"]
        assert detail["code"] == "GOAL_NOT_EMPTY"
        assert detail["message"] == (
            "Goal 'Rich' is not empty (100.00 € principal, 0 active term "
            "accounts). Withdraw the money or settle the terms first.")
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "GOAL_NOT_FOUND"
        assert not _rows(user_id).empty
    finally:
        db.delete_user_account(user_id)


# ── Row restore ───────────────────────────────────────────────────────────────

_RESTORE_ID = str(UUID(int=1))


def test_restore_happy_noop_and_system_leg_rejection():
    db.init_db()
    user_id = _user("restore")
    try:
        _income(user_id, 1000.0)
        dep_id = cmd.deposit_to_goal(user_id, "G", 300.0,
                                     entry_date=JAN1).affected_ids[0]
        assert cmd.soft_delete_savings_row_checked(user_id, dep_id).changed
        with _client(user_id) as client:
            happy = client.post(
                f"/api/web/v1/plan/savings/rows/{dep_id}/restore",
                headers={"X-CSRF-Token": "t"})
            unknown = client.post(
                f"/api/web/v1/plan/savings/rows/{_RESTORE_ID}/restore",
                headers={"X-CSRF-Token": "t"})
        assert happy.status_code == 200
        assert happy.json()["message"] == "Row restored."
        assert happy.json()["changed"] is True
        assert happy.json()["affected_ids"] == [str(dep_id)]
        assert unknown.status_code == 200
        assert unknown.json()["changed"] is False
        assert unknown.json()["affected_ids"] == []
        assert not _rows(user_id)[_rows(user_id)["id"] == dep_id].empty

        # system leg: refund tombstones the wishlist funding debit
        item = db.add_big_purchase(user_id, {
            "name": "Laptop", "category": "Other", "price": 250.0,
            "currency": "EUR", "price_eur": 250.0, "usage_hours": 20.0,
            "importance": 4, "status": "wishlist",
            "funding_source": "savings_goal",
            "funding_goal_ref": str(dep_id), "notes": "",
        })
        assert pc.buy_wishlist_item(user_id, item, entry_date=JAN1).changed
        assert pc.refund_wishlist_item(user_id, item).changed
        trashed = _rows(user_id, include_deleted=True)
        debit = trashed[trashed["settlement_ref"].fillna("").str.startswith(
            "wishlist-buy:")]
        assert len(debit) == 1
        with _client(user_id) as client:
            rejected = client.post(
                f"/api/web/v1/plan/savings/rows/{debit.iloc[0]['id']}/restore",
                headers={"X-CSRF-Token": "t"})
        assert rejected.status_code == 422
        detail = rejected.json()["detail"]
        assert detail["code"] == "MUTATION_REJECTED"
        assert "system ledger row" in detail["message"]
    finally:
        db.delete_user_account(user_id)


# ── Idempotency ───────────────────────────────────────────────────────────────

def test_create_goal_idempotency_replay_and_key_reuse():
    db.init_db()
    user_id = _user("idem-create")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "sav-1"}
            payload = {"goal_name": "Laptop", "target_amount": 1200.0,
                       "initial_deposit": {"amount": 200.0}}
            first = client.post("/api/web/v1/plan/savings/goals",
                                headers=headers, json=payload)
            replay = client.post("/api/web/v1/plan/savings/goals",
                                 headers=headers, json=payload)
            mismatch = client.post(
                "/api/web/v1/plan/savings/goals", headers=headers,
                json=dict(payload, initial_deposit={"amount": 999.0}))
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()           # byte-identical
        assert mismatch.status_code == 409
        assert (mismatch.json()["detail"]["code"]
                == "IDEMPOTENCY_KEY_REUSED")
        assert len(_rows(user_id)) == 1
    finally:
        db.delete_user_account(user_id)


def test_deposit_idempotency_replay_and_key_reuse():
    db.init_db()
    user_id = _user("idem-deposit")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G").status_code == 200
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "sav-dep-1"}
            payload = {"goal_name": "G", "amount": 50.0}
            first = client.post("/api/web/v1/plan/savings/deposit",
                                headers=headers, json=payload)
            replay = client.post("/api/web/v1/plan/savings/deposit",
                                 headers=headers, json=payload)
            mismatch = client.post("/api/web/v1/plan/savings/deposit",
                                   headers=headers,
                                   json=dict(payload, amount=75.0))
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        assert mismatch.status_code == 409
        assert len(_rows(user_id)) == 2
    finally:
        db.delete_user_account(user_id)


def test_withdraw_rename_archive_idempotency_replays():
    db.init_db()
    user_id = _user("idem-rest")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G").status_code == 200
            w_headers = {"X-CSRF-Token": "t", "Idempotency-Key": "sav-w-1"}
            w_first = client.post("/api/web/v1/plan/savings/withdraw",
                                  headers=w_headers,
                                  json={"goal_name": "G", "amount": 10.0})
            w_replay = client.post("/api/web/v1/plan/savings/withdraw",
                                   headers=w_headers,
                                   json={"goal_name": "G", "amount": 10.0})
            r_headers = {"X-CSRF-Token": "t", "Idempotency-Key": "sav-r-1"}
            r_first = client.post("/api/web/v1/plan/savings/goals/rename",
                                  headers=r_headers,
                                  json={"old_name": "G", "new_name": "H"})
            r_replay = client.post("/api/web/v1/plan/savings/goals/rename",
                                   headers=r_headers,
                                   json={"old_name": "G", "new_name": "H"})
            # withdraw the rest so the goal is empty enough to archive
            client.post("/api/web/v1/plan/savings/withdraw",
                        headers={"X-CSRF-Token": "t"},
                        json={"goal_name": "H", "amount": 190.0})
            a_headers = {"X-CSRF-Token": "t", "Idempotency-Key": "sav-a-1"}
            a_first = client.post("/api/web/v1/plan/savings/goals/archive",
                                  headers=a_headers, json={"goal_name": "H"})
            a_replay = client.post("/api/web/v1/plan/savings/goals/archive",
                                   headers=a_headers, json={"goal_name": "H"})
        for first, replay in ((w_first, w_replay), (r_first, r_replay),
                              (a_first, a_replay)):
            assert first.status_code == 200, first.json()
            assert replay.status_code == 200, replay.json()
            assert replay.json() == first.json()
        assert len(_rows(user_id, include_deleted=True)) == 3
    finally:
        db.delete_user_account(user_id)


def test_deposit_crash_window_reports_unknown_outcome():
    db.init_db()
    user_id = _user("crash")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G").status_code == 200
        from services import savings_commands as sc
        payload = {"goal_name": "G", "amount": 50.0, "currency": "EUR",
                   "date": None, "notes": "", "target_amount": None}
        with db.get_session() as session:
            db._claim_idempotency(
                session, user_id, sc.DEPOSIT_OPERATION, "sav-crash-1",
                sc.request_hash(payload))
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t", "Idempotency-Key": "sav-crash-1"},
                json={"goal_name": "G", "amount": 50.0})
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert "NEW key" in detail["message"]
        assert len(_rows(user_id)) == 1                # never double-applied
    finally:
        db.delete_user_account(user_id)


def test_oversized_idempotency_key_rejected_with_400():
    db.init_db()
    user_id = _user("long-key")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t",
                         "Idempotency-Key": "k" * 129},   # cap is 128
                json={"goal_name": "G", "amount": 10.0})
        assert response.status_code == 400
        assert (response.json()["detail"]["code"]
                == "IDEMPOTENCY_KEY_INVALID")
        assert _rows(user_id).empty
    finally:
        db.delete_user_account(user_id)


# ── Transport validation ──────────────────────────────────────────────────────

def test_savings_bodies_reject_unknown_fields_and_bad_amounts():
    db.init_db()
    user_id = _user("pydantic")
    try:
        with _client(user_id) as client:
            extra = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "G", "amount": 5.0, "sneaky": 1})
            zero = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "G", "amount": 0})
            raw = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t",
                         "Content-Type": "application/json"},
                content=b'{"goal_name": "G", "amount": NaN}')
        for response in (extra, zero, raw):
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert _rows(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_notes_capped_at_500_chars_on_savings_bodies():
    """PIN (backlog #46): notes are display text — the wire accepts 500
    chars and rejects 501 with a 422 VALIDATION_ERROR whose loc points at
    notes; a rejected body persists NOTHING (and the 5D goal-create cap
    rides the nested initial_deposit.notes field)."""
    db.init_db()
    user_id = _user("notes-cap")
    try:
        _income(user_id, 1000.0)
        at_cap, over = "n" * 500, "n" * 501
        with _client(user_id) as client:
            create_ok = _create(client, goal_name="Capped",
                                deposit_amount=50.0,
                                initial_deposit={"amount": 50.0,
                                                 "notes": at_cap})
            create_over = _create(client, goal_name="TooLong",
                                  deposit_amount=50.0,
                                  initial_deposit={"amount": 50.0,
                                                   "notes": over})
            deposit_over = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Capped", "amount": 5.0, "notes": over})
            withdraw_over = client.post(
                "/api/web/v1/plan/savings/withdraw",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Capped", "amount": 5.0, "notes": over})
        assert create_ok.status_code == 200, create_ok.json()
        for response, loc in (
                (create_over, ("body", "initial_deposit", "notes")),
                (deposit_over, ("body", "notes")),
                (withdraw_over, ("body", "notes"))):
            assert response.status_code == 422, response.json()
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
            locs = [tuple(err["loc"]) for err in
                    response.json()["error"]["details"]]
            assert loc in locs, response.json()
        frame = _rows(user_id)
        assert len(frame) == 1                       # ONLY the capped create
        assert frame.iloc[0]["notes"] == at_cap      # 500 chars persisted
    finally:
        db.delete_user_account(user_id)


def test_deposit_into_name_with_no_live_rows_is_allowed_and_overdraft_guarded():
    """Service parity: depositing under a name with no live rows is the
    documented resurrect path — allowed by the service (pool permitting)."""
    db.init_db()
    user_id = _user("resurrect")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "ArchivedName", "amount": 40.0})
        assert response.status_code == 200, response.json()
        frame = _rows(user_id)
        assert frame.iloc[0]["goal_name"] == "ArchivedName"
        assert frame.iloc[0]["deposited_eur"] == 40.0
    finally:
        db.delete_user_account(user_id)


# ── Gate rework: archive beyond the wire cap ─────────────────────────────────

def _seed_goal_rows(user_id: int, goal_name: str, count: int) -> None:
    """One live deposit row per day — rows per goal are server-side
    unbounded (years of deposits)."""
    for day in range(count):
        cmd.deposit_to_goal(user_id, goal_name, 1.0,
                            entry_date=JAN1 + timedelta(days=day))


def test_archive_with_more_live_rows_than_wire_cap_returns_200():
    """REQUIRED: an 11-live-row goal archives successfully. The wire caps
    affected_ids at 10, so the route must truncate (with the true total in
    the message) instead of 500ing AFTER the write committed."""
    db.init_db()
    user_id = _user("bulk-archive")
    try:
        _income(user_id, 1000.0)
        _seed_goal_rows(user_id, "Bulk", 11)
        assert len(_rows(user_id)) == 11
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/plan/savings/goals/archive",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Bulk"})
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["changed"] is True
        assert body["message"] == "Goal archived. 11 rows affected in total."
        assert len(body["affected_ids"]) == 10        # wire cap, truncated
        assert _rows(user_id).empty                   # actually archived
        assert len(_rows(user_id, include_deleted=True)) == 11
    finally:
        db.delete_user_account(user_id)


def test_archive_over_cap_outcome_replays_instead_of_500ing():
    """REQUIRED: the stored idempotency outcome of an over-cap archive keeps
    ALL row ids, so a same-key retry must render the same truncated 200 —
    never a ValidationError 500 replayed forever."""
    db.init_db()
    user_id = _user("bulk-archive-replay")
    try:
        _income(user_id, 1000.0)
        _seed_goal_rows(user_id, "Bulk", 11)
        with _client(user_id) as client:
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "bulk-1"}
            first = client.post(
                "/api/web/v1/plan/savings/goals/archive",
                headers=headers, json={"goal_name": "Bulk"})
            replay = client.post(
                "/api/web/v1/plan/savings/goals/archive",
                headers=headers, json={"goal_name": "Bulk"})
        assert first.status_code == 200, first.json()
        assert replay.status_code == 200, replay.json()   # NOT 500
        assert replay.json() == first.json()              # byte-identical
        assert len(replay.json()["affected_ids"]) == 10
        assert _rows(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_archive_far_beyond_cap_still_archives():
    """REQUIRED: well past the response cap (25 live rows) the archive stays
    a clean 200 — no input may make a committed mutation 500."""
    db.init_db()
    user_id = _user("bulk-archive-25")
    try:
        _income(user_id, 1000.0)
        _seed_goal_rows(user_id, "Bulk", 25)
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/plan/savings/goals/archive",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Bulk"})
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["message"] == "Goal archived. 25 rows affected in total."
        assert len(body["affected_ids"]) == 10
        assert _rows(user_id).empty
        assert len(_rows(user_id, include_deleted=True)) == 25
    finally:
        db.delete_user_account(user_id)


# ── Gate rework: carried target past posted interest credit rows ─────────────

def _add_posted_credit(user_id: int, goal_name: str, deposited_eur: float,
                       when: date) -> None:
    """A posted interest credit row (accrual_key set, target_eur 0.0).
    db.add_savings drops accrual_key, so insert via the ORM."""
    with db.get_session() as session:
        session.add(db.Savings(
            user_id=user_id, goal_name=goal_name, date=when,
            target_eur=0.0, deposited=deposited_eur, currency="EUR",
            deposited_eur=deposited_eur, interest_rate=2.0, balance_eur=0.0,
            accrual_key=f"savings-interest:{user_id}:{goal_name}:2026-01",
            notes="posted interest"))


def test_target_carries_forward_past_posted_interest_credit_rows():
    """REQUIRED: credit rows carry target_eur = 0.0, so the carried target
    must resolve from the last live row with target_eur > 0 (goal_attrs
    parity) — a deposit/withdraw after a posting keeps the ORIGINAL target
    instead of silently wiping it to 0."""
    db.init_db()
    user_id = _user("credit-target")
    try:
        _income(user_id, 1000.0)
        cmd.deposit_to_goal(user_id, "G", 300.0, entry_date=JAN1,
                            target_eur=500.0, interest_rate=2.0)
        _add_posted_credit(user_id, "G", 0.10, date(2026, 2, 1))
        with _client(user_id) as client:
            deposit = client.post(
                "/api/web/v1/plan/savings/deposit",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "G", "amount": 50.0})
            withdraw = client.post(
                "/api/web/v1/plan/savings/withdraw",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "G", "amount": 10.0})
        assert deposit.status_code == 200, deposit.json()
        assert withdraw.status_code == 200, withdraw.json()
        frame = _rows(user_id)
        dep_row = frame[frame["id"] == deposit.json()["affected_ids"][0]].iloc[0]
        wd_row = frame[frame["id"] == withdraw.json()["affected_ids"][0]].iloc[0]
        assert float(dep_row["target_eur"]) == 500.0   # NOT 0
        assert float(dep_row["interest_rate"]) == 2.0  # credit carries the rate
        assert float(wd_row["target_eur"]) == 500.0
        # 300 (seed) + 0.10 (posted credit) + 50 (deposit) - 10 (withdraw).
        # The implementer's final (never-run) edit drafted the credit at 3.10
        # with this sum at 343.10, then changed the credit to 0.10 without
        # updating the total; the recovered final services post no interest
        # inside deposit/withdraw, so 340.10 is the consistent expectation.
        assert round(float(frame["deposited_eur"].sum()), 2) == 340.10
    finally:
        db.delete_user_account(user_id)


# ── Gate rework: crash-window bump failure never double-moves money ──────────

def _fail_first_bump(monkeypatch) -> dict:
    """db.bump_data_revision raises ONCE (the crash window), then behaves."""
    real_bump = db.bump_data_revision
    state = {"calls": 0}

    def flaky_bump(user_id, *args, **kwargs):
        state["calls"] += 1
        if state["calls"] == 1:
            raise RuntimeError("revision store exploded")
        return real_bump(user_id, *args, **kwargs)

    monkeypatch.setattr(db, "bump_data_revision", flaky_bump)
    return state


def test_deposit_bump_failure_rolls_back_and_same_key_retries_cleanly(monkeypatch):
    """REQUIRED: the revision bump runs INSIDE the deposit's write
    transaction — a bump failure rolls the money row back (nothing
    committed), the claim is released, and the same-key retry executes the
    deposit exactly once."""
    db.init_db()
    user_id = _user("bump-dep")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G",
                           deposit_amount=100.0).status_code == 200
            state = _fail_first_bump(monkeypatch)
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "rb-dep-1"}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/deposit",
                            headers=headers,
                            json={"goal_name": "G", "amount": 25.0})
            assert state["calls"] == 1
            assert len(_rows(user_id)) == 1          # rolled back, not committed
            retry = client.post("/api/web/v1/plan/savings/deposit",
                                headers=headers,
                                json={"goal_name": "G", "amount": 25.0})
        assert retry.status_code == 200, retry.json()
        assert state["calls"] == 2
        frame = _rows(user_id)
        assert len(frame) == 2                       # EXACTLY once, never twice
        assert round(float(frame["deposited_eur"].sum()), 2) == 125.0
    finally:
        db.delete_user_account(user_id)


def test_create_goal_bump_failure_never_double_creates(monkeypatch):
    """REQUIRED: same crash window on create-by-first-deposit — rollback on
    failure, and the same-key retry creates exactly one row."""
    db.init_db()
    user_id = _user("bump-create")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            state = _fail_first_bump(monkeypatch)
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "rb-create-1"}
            payload = {"goal_name": "G", "target_amount": 500.0,
                       "initial_deposit": {"amount": 25.0}}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/goals",
                            headers=headers, json=payload)
            assert len(_rows(user_id)) == 0          # rolled back
            retry = client.post("/api/web/v1/plan/savings/goals",
                                headers=headers, json=payload)
        assert retry.status_code == 200, retry.json()
        frame = _rows(user_id)
        assert len(frame) == 1                       # exactly once
        assert retry.json()["affected_ids"] == [str(frame.iloc[0]["id"])]
    finally:
        db.delete_user_account(user_id)


def test_withdraw_bump_failure_never_double_withdraws(monkeypatch):
    """REQUIRED: same crash window on withdraw — the failed attempt commits
    nothing, the same-key retry withdraws exactly once."""
    db.init_db()
    user_id = _user("bump-wd")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G",
                           deposit_amount=100.0).status_code == 200
            state = _fail_first_bump(monkeypatch)
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "rb-wd-1"}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/withdraw",
                            headers=headers,
                            json={"goal_name": "G", "amount": 25.0})
            assert len(_rows(user_id)) == 1          # rolled back
            retry = client.post("/api/web/v1/plan/savings/withdraw",
                                headers=headers,
                                json={"goal_name": "G", "amount": 25.0})
        assert retry.status_code == 200, retry.json()
        frame = _rows(user_id)
        assert len(frame) == 2
        assert round(float(frame["deposited_eur"].sum()), 2) == 75.0
    finally:
        db.delete_user_account(user_id)


def test_rename_bump_failure_replays_unknown_outcome_never_404(monkeypatch):
    """REQUIRED (rename variant): the rename commits in db's own session, so
    a post-commit bump failure must KEEP the claim — the same-key retry
    surfaces 409 IDEMPOTENCY_UNKNOWN_OUTCOME (never a misleading 404
    GOAL_NOT_FOUND with the claim released), and the rename is applied
    exactly once."""
    db.init_db()
    user_id = _user("bump-ren")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G",
                           deposit_amount=100.0).status_code == 200
            state = _fail_first_bump(monkeypatch)
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "rb-ren-1"}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/goals/rename",
                            headers=headers,
                            json={"old_name": "G", "new_name": "H"})
            assert state["calls"] == 1
            # the rename itself committed despite the failure
            assert set(_rows(user_id)["goal_name"]) == {"H"}
            retry = client.post("/api/web/v1/plan/savings/goals/rename",
                                headers=headers,
                                json={"old_name": "G", "new_name": "H"})
        assert retry.status_code == 409
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert set(_rows(user_id)["goal_name"]) == {"H"}   # renamed once only
        audit = db.get_audit_log(user_id)
        assert len(audit[audit["action"] == "RENAME"]) == 1
    finally:
        db.delete_user_account(user_id)


# ── 5E-0b: a POST-COMMIT failure keeps the claim (never double-moves money) ───

def _fail_delegate_after_commit(monkeypatch, delegate_name) -> dict:
    """services.commands.<delegate_name> runs the REAL delegate (the money
    write COMMITS) and then raises ONCE — the probed commit-then-raise
    window of backlog #43 — then behaves for any later call."""
    real = getattr(cmd, delegate_name)
    state = {"calls": 0}

    def flaky_delegate(*args, **kwargs):
        result = real(*args, **kwargs)     # the write COMMITS here
        state["calls"] += 1
        if state["calls"] == 1:
            raise RuntimeError("post-commit explosion")
        return result

    monkeypatch.setattr(cmd, delegate_name, flaky_delegate)
    return state


def test_deposit_post_commit_failure_keeps_claim_never_double_writes(
        monkeypatch):
    """REQUIRED (backlog #43 probe, deposit): the delegate commits the
    deposit and THEN execute fails — the failure is POST-COMMIT, so the
    claim must stay and the same-key retry must surface 409
    IDEMPOTENCY_UNKNOWN_OUTCOME. The retry never re-executes: exactly ONE
    50.0 row, goal sum unchanged."""
    db.init_db()
    user_id = _user("pc-dep")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G",
                           deposit_amount=100.0).status_code == 200
            state = _fail_delegate_after_commit(monkeypatch, "deposit_to_goal")
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-dep-1"}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/deposit",
                            headers=headers,
                            json={"goal_name": "G", "amount": 50.0})
            # the deposit itself moved the money exactly once
            assert round(float(_rows(user_id)["deposited_eur"].sum()),
                         2) == 150.0
            retry = client.post("/api/web/v1/plan/savings/deposit",
                                headers=headers,
                                json={"goal_name": "G", "amount": 50.0})
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        frame = _rows(user_id)
        assert len(frame) == 2                        # never a second 50.0 row
        assert round(float(frame["deposited_eur"].sum()), 2) == 150.0
    finally:
        db.delete_user_account(user_id)


def test_withdraw_post_commit_failure_keeps_claim_never_double_writes(
        monkeypatch):
    """REQUIRED (backlog #43, withdraw): same post-commit crash window on
    the withdrawal — committed exactly once, same-key retry = 409
    IDEMPOTENCY_UNKNOWN_OUTCOME, sum unchanged by the retry."""
    db.init_db()
    user_id = _user("pc-wd")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G",
                           deposit_amount=100.0).status_code == 200
            state = _fail_delegate_after_commit(monkeypatch,
                                                "withdraw_from_goal")
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-wd-1"}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/withdraw",
                            headers=headers,
                            json={"goal_name": "G", "amount": 25.0})
            assert round(float(_rows(user_id)["deposited_eur"].sum()),
                         2) == 75.0                # withdrawn exactly once
            retry = client.post("/api/web/v1/plan/savings/withdraw",
                                headers=headers,
                                json={"goal_name": "G", "amount": 25.0})
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        frame = _rows(user_id)
        assert len(frame) == 2
        assert round(float(frame["deposited_eur"].sum()), 2) == 75.0
    finally:
        db.delete_user_account(user_id)


def test_create_goal_post_commit_failure_keeps_claim_never_double_writes(
        monkeypatch):
    """REQUIRED (backlog #43, create-by-first-deposit): the auditor's exact
    probe — a forced post-commit raise must never leave room for a same-key
    retry to produce TWO 50.0 rows."""
    db.init_db()
    user_id = _user("pc-create")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            state = _fail_delegate_after_commit(monkeypatch, "deposit_to_goal")
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-create-1"}
            payload = {"goal_name": "PC", "target_amount": 500.0,
                       "initial_deposit": {"amount": 50.0}}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/goals",
                            headers=headers, json=payload)
            assert len(_rows(user_id)) == 1            # goal created once
            retry = client.post("/api/web/v1/plan/savings/goals",
                                headers=headers, json=payload)
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        frame = _rows(user_id)
        assert len(frame) == 1                         # never TWO 50.0 rows
        assert round(float(frame["deposited_eur"].sum()), 2) == 50.0
    finally:
        db.delete_user_account(user_id)


def test_deposit_store_failure_keeps_claim_and_replays_unknown(monkeypatch):
    """REQUIRED (5E-0b): a store_result crash AFTER the deposit committed is
    a post-commit failure — the claim stays result-less and the same-key
    retry surfaces 409 IDEMPOTENCY_UNKNOWN_OUTCOME with exactly ONE deposit
    row; a NEW key is a legitimate new intent."""
    db.init_db()
    user_id = _user("pc-store")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G",
                           deposit_amount=100.0).status_code == 200

            real_store = IdempotencyEngine.store_result
            state = {"calls": 0}

            def exploding_store(self, *args, **kwargs):
                state["calls"] += 1
                if state["calls"] == 1:
                    raise RuntimeError("store explosion")
                return real_store(self, *args, **kwargs)

            monkeypatch.setattr(IdempotencyEngine, "store_result",
                                exploding_store)
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-store-1"}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/savings/deposit",
                            headers=headers,
                            json={"goal_name": "G", "amount": 50.0})
            assert state["calls"] == 1
            retry = client.post("/api/web/v1/plan/savings/deposit",
                                headers=headers,
                                json={"goal_name": "G", "amount": 50.0})
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        frame = _rows(user_id)
        assert len(frame) == 2                         # exactly one deposit
        assert round(float(frame["deposited_eur"].sum()), 2) == 150.0
    finally:
        db.delete_user_account(user_id)


def test_deposit_validation_failure_leaves_key_reusable():
    """PIN (5E-0b counterweight): a PRE-claim validation failure claims
    nothing and releases nothing — the same key is reusable with a different
    payload (no IDEMPOTENCY_KEY_REUSED)."""
    db.init_db()
    user_id = _user("pc-val")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="G",
                           deposit_amount=100.0).status_code == 200
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-val-1"}
            bad = client.post("/api/web/v1/plan/savings/deposit",
                              headers=headers,
                              json={"goal_name": "G", "amount": 25.0,
                                    "currency": "XXX"})
            assert bad.status_code == 422
            assert bad.json()["detail"]["code"] == "UNSUPPORTED_CURRENCY"
            # the SAME key with a DIFFERENT payload is accepted
            good = client.post("/api/web/v1/plan/savings/deposit",
                               headers=headers,
                               json={"goal_name": "G", "amount": 25.0})
        assert good.status_code == 200, good.json()
        frame = _rows(user_id)
        assert len(frame) == 2
        assert round(float(frame["deposited_eur"].sum()), 2) == 125.0
    finally:
        db.delete_user_account(user_id)


# ── Verifier pins ─────────────────────────────────────────────────────────────

def test_get_goals_interest_total_counts_posted_credits_only():
    """PIN: interest_total_eur counts POSTED interest credits (accrual_key
    rows) even when a nonzero pending accrual also exists — pending is
    display-only and must never inflate the posted total."""
    db.init_db()
    user_id = _user("interest-pin")
    try:
        _income(user_id, 1000.0)
        cmd.deposit_to_goal(user_id, "Old", 100.0, entry_date=date(2026, 1, 1),
                            target_eur=400.0, interest_rate=2.0)
        _add_posted_credit(user_id, "Old", 0.10, date(2026, 2, 1))
        frame = db.get_savings(user_id)
        pending = float(frame["pending_interest_eur"].sum())
        assert pending > 0.0    # the pin's premise: pending accrual exists
        with _client(user_id) as client:
            body = client.get("/api/web/v1/plan/savings/goals").json()
        assert body["interest_total_eur"] == 0.10     # posted ONLY
        assert body["goals"][0]["balance_eur"] == 100.10
    finally:
        db.delete_user_account(user_id)


def test_create_goal_target_cap_wire_boundary():
    """PIN: the post-conversion target cap boundary — 1,000,000.01 EUR is a
    service-level MUTATION_REJECTED, exactly 1,000,000 EUR is accepted."""
    db.init_db()
    user_id = _user("cap-boundary")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            over = _create(client, goal_name="Over",
                           target_amount=1_000_000.01, deposit_amount=50.0)
            exact = _create(client, goal_name="Exact",
                            target_amount=1_000_000.0, deposit_amount=50.0)
        assert over.status_code == 422
        assert over.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert exact.status_code == 200, exact.json()
        frame = _rows(user_id)
        assert set(frame["goal_name"]) == {"Exact"}
        assert float(frame.iloc[0]["target_eur"]) == 1_000_000.0
    finally:
        db.delete_user_account(user_id)


def test_rename_case_only_is_legal():
    """PIN: a case-only rename ("Beta" → "beta") is a legal legacy-parity
    rename (200) — the unchanged-name guard is case-SENSITIVE, so nobody
    "fixes" this into a 409 later."""
    db.init_db()
    user_id = _user("case-rename")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _create(client, goal_name="Beta").status_code == 200
            response = client.post(
                "/api/web/v1/plan/savings/goals/rename",
                headers={"X-CSRF-Token": "t"},
                json={"old_name": "Beta", "new_name": "beta"})
        assert response.status_code == 200, response.json()
        assert response.json()["message"] == "Goal renamed."
        assert set(_rows(user_id)["goal_name"]) == {"beta"}
    finally:
        db.delete_user_account(user_id)
