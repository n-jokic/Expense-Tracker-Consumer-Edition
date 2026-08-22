"""
Sync v3 (mobile Phase 2): whitelist extension for loans + holdings.

Covers validation of the new int/datetime field specs, business guards
(status enums, ranges, non-blank keys), server-side EUR recompute for the
derived principal_eur / cost_eur, snapshot inclusion, and conflict-path
apply_record_fields for the two new tables.
"""

from datetime import date, datetime

import pytest

from db import (
    init_db, create_user, delete_user_account, username_exists,
    get_user_by_username, get_loans, get_holdings, apply_record_fields,
)
from auth import hash_password
from sync_core import (
    SYNC_MODELS, validate_fields, create_record, apply_changes, snapshot,
)

TEST_USERNAME = "sync_v3_user"
TEST_EMAIL = "sync_v3@example.com"


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"), "V3")
    yield uid
    delete_user_account(uid)


def test_whitelist_includes_loans_and_holdings():
    assert "loans" in SYNC_MODELS and "holdings" in SYNC_MODELS


def test_validate_loan_ok_and_guards(test_user):
    clean, errs = validate_fields("loans", {
        "name": "Car", "principal": 5000.0, "currency": "EUR",
        "annual_rate": 4.9, "start_date": "2026-01-15",
        "term_months": 36, "payment_day": 15,
    }, rates={"EUR": 1.0})
    assert errs == []
    assert clean["principal_eur"] == pytest.approx(5000.0)
    bad, errs2 = validate_fields("loans", {"status": "zombie"}, rates=None)
    assert any("unknown status" in e for e in errs2)
    _, errs3 = validate_fields("loans", {"term_months": 0}, rates=None)
    assert any("term_months" in e for e in errs3)
    _, errs4 = validate_fields("loans", {"payment_day": 29}, rates=None)
    assert any("payment_day" in e for e in errs4)
    _, errs5 = validate_fields("loans", {"early_repayment_surcharge_type": "pct"}, rates=None)
    assert any("surcharge type" in e for e in errs5)


def test_loan_create_recomputes_principal_eur(test_user):
    ok, rid = create_record(test_user, "loans", "v3-loan-1", {
        "name": "Bike", "principal": 100.0, "currency": "USD",
        "principal_eur": -1.0,
    })
    assert ok and rid == "v3-loan-1"
    loans = get_loans(test_user)
    row = loans[loans["id"] == "v3-loan-1"].iloc[0]
    assert float(row["principal_eur"]) > 90  # recomputed via user rates


def test_validate_holding_symbol_required(test_user):
    _, errs = validate_fields("holdings", {"symbol": "   "}, rates=None)
    assert any("symbol" in e for e in errs)
    clean, errs2 = validate_fields("holdings", {
        "symbol": "vwce.de", "quantity": 10.0, "cost_total": 2000.0,
        "currency": "USD", "last_price_date": "2026-01-15T10:30:00",
    }, rates={"EUR": 1.0})
    assert errs2 == []
    assert clean["cost_eur"] == pytest.approx(2000.0)
    assert isinstance(clean["last_price_date"], datetime)


def test_holding_snapshot_and_apply_record_fields(test_user):
    ok, rid = create_record(test_user, "holdings", "v3-hold-1", {
        "symbol": "AAPL", "quantity": 2.0, "cost_total": 500.0,
        "currency": "USD", "cost_eur": 450.0,
    })
    assert ok
    out, _trunc = snapshot(test_user, since=None)
    assert "holdings" in out and "loans" in out
    rows = [r for r in out["holdings"] if r["id"] == "v3-hold-1"]
    assert len(rows) == 1
    ok2 = apply_record_fields(
        test_user, "holdings", rid, {"cost_total": 600.0, "cost_eur": 540.0})
    assert ok2 is True
    held = get_holdings(test_user)
    row = held[held["id"] == rid].iloc[0]
    assert float(row["cost_total"]) == 600.0




def test_budgets_validation_and_snapshot(test_user):
    clean, errs = validate_fields("budgets", {
        "year": 2026, "month": 1, "category": "Groceries",
        "subcategory": "", "budgeted_eur": 200.0,
    }, rates=None)
    assert errs == [] and clean['year'] == 2026
    _, errs2 = validate_fields("budgets", {"month": 13}, rates=None)
    assert any("month" in e for e in errs2)
    _, errs3 = validate_fields("budgets", {"year": 1900}, rates=None)
    assert any("year" in e for e in errs3)
    _, errs4 = validate_fields("budgets", {"budgeted_eur": -5}, rates=None)
    assert any("budgeted_eur" in e for e in errs4)
    out, _t = snapshot(test_user, since=None)
    assert "budgets" in out and "recurring" in out


def test_recurring_validation_nullable_and_recompute(test_user):
    clean, errs = validate_fields("recurring", {
        "category": "Housing & Utilities", "description": "Rent",
        "amount": 800.0, "currency": "EUR", "amount_eur": -1.0,
        "due_day": None, "start_month": "2026-01", "active": True,
    }, rates={"EUR": 1.0})
    assert errs == []
    assert clean["amount_eur"] == pytest.approx(800.0)
    assert clean["due_day"] is None  # explicit null lands as null
    _, errs2 = validate_fields("recurring", {"start_month": "2026-13"}, rates=None)
    assert any("start_month" in e for e in errs2)
    _, errs3 = validate_fields("recurring", {"due_day": 32}, rates=None)
    assert any("due_day" in e for e in errs3)
    _, errs4 = validate_fields("recurring", {"category": "Nope"}, rates=None)
    assert any("unknown category" in e for e in errs4)

def test_apply_changes_end_to_end_loan(test_user):
    changes = [{"table": "loans", "action": "create", "id": "v3-l2",
                "fields": {"name": "Mortgage", "principal": 100000.0,
                           "currency": "EUR", "annual_rate": 3.5,
                           "term_months": 240}}]
    result = apply_changes(test_user, changes=changes)
    loans = get_loans(test_user)
    assert not loans.empty and "v3-l2" in set(loans["id"])
