from datetime import date

import pytest

import db
from auth import hash_password
from services.commands import CommandError, create_opening_snapshot, preview_opening_snapshot
from services.finance_queries import unallocated_breakdown


@pytest.fixture()
def user():
    name = "opening_snapshot_user"
    db.init_db()
    if db.username_exists(name):
        db.delete_user_account(db.get_user_by_username(name)["id"])
    uid = db.create_user(name, "opening-snapshot@example.com", hash_password("test1234"), "Opening")
    yield uid
    db.delete_user_account(uid)


def _payload(**updates):
    value = {
        "idempotency_key": "onboarding-opening-v1",
        "as_of": date(2026, 8, 23),
        "unallocated_cash_eur": 250.0,
        "savings_goals": [{
            "name": "Emergency", "liquid_balance_eur": 500.0,
            "target_eur": 3000.0, "interest_rate_pct": 2.0,
        }],
        "term_deposits": [{
            "goal_name": "Emergency", "name": "Six month term",
            "amount_eur": 200.0, "annual_rate_pct": 3.0,
            "start_date": date(2026, 8, 23), "maturity_date": date(2027, 2, 23),
        }],
        "loans": [{
            "name": "Car", "outstanding_eur": 1000.0,
            "annual_rate_pct": 5.0, "remaining_months": 24, "payment_day": 10,
        }],
        "holdings": [{
            "symbol": "VWCE.DE", "name": "All World", "quantity": 4.0,
            "cost_eur": 400.0, "current_value_eur": 440.0,
        }],
    }
    value.update(updates)
    return value


def test_mixed_opening_snapshot_is_atomic_and_reconciles(user):
    preview = preview_opening_snapshot(_payload())
    assert preview["opening_adjustment_eur"] == 350.0

    result = create_opening_snapshot(user, _payload())

    assert result.changed
    assert unallocated_breakdown(user)["unallocated_eur"] == 250.0
    savings = db.get_savings(user)
    assert savings["deposited_eur"].sum() == 500.0
    assert len(db.get_savings_accounts(user)) == 1
    assert len(db.get_loans(user)) == 1
    holdings = db.get_holdings(user)
    assert len(holdings) == 1
    assert len(db.get_holding_lots(user, holdings.iloc[0]["id"])) == 1
    assert len(db.get_holding_prices(user)) == 1
    with db.get_session() as session:
        assert session.query(db.User).filter(db.User.id == user).one().onboarding_complete


def test_snapshot_retry_is_noop_and_changed_payload_is_rejected(user):
    first = create_opening_snapshot(user, _payload())
    second = create_opening_snapshot(user, _payload())

    assert first.changed and not second.changed
    assert second.revision is None
    assert len(db.get_income(user)) == 1
    assert len(db.get_savings(user)) == 2
    with pytest.raises(CommandError, match="different opening snapshot"):
        create_opening_snapshot(user, _payload(unallocated_cash_eur=251.0))


def test_snapshot_preserves_existing_rows_and_adds_opening_cash(user):
    original_id = db.add_income(user, {
        "date": date(2026, 8, 1), "source": "Existing", "income_type": "Other",
        "actual": 100.0, "actual_eur": 100.0, "budgeted": 100.0,
        "budgeted_eur": 100.0, "currency": "EUR", "notes": "keep",
    })

    create_opening_snapshot(user, _payload(
        unallocated_cash_eur=50.0, savings_goals=[], term_deposits=[], loans=[], holdings=[]))

    assert original_id in set(db.get_income(user)["id"])
    assert unallocated_breakdown(user)["unallocated_eur"] == 150.0


def test_validation_and_late_failure_leave_no_partial_snapshot(user, monkeypatch):
    bad = _payload(term_deposits=[{
        "goal_name": "Missing", "name": "Invalid", "amount_eur": 10.0,
        "annual_rate_pct": 1.0, "start_date": date(2026, 1, 1),
        "maturity_date": date(2027, 1, 1),
    }])
    with pytest.raises(CommandError, match="unknown savings goal"):
        create_opening_snapshot(user, bad)
    assert db.get_income(user).empty

    real_audit = db.log_audit

    def fail_on_holding(session, user_id, action, table_name, record_id, details, ip=None):
        if table_name == "holdings":
            raise RuntimeError("late failure")
        return real_audit(session, user_id, action, table_name, record_id, details, ip)

    monkeypatch.setattr(db, "log_audit", fail_on_holding)
    with pytest.raises(RuntimeError, match="late failure"):
        create_opening_snapshot(user, _payload())

    assert db.get_income(user).empty
    assert db.get_savings(user).empty
    assert db.get_savings_accounts(user).empty
    assert db.get_loans(user).empty
    assert db.get_holdings(user).empty
