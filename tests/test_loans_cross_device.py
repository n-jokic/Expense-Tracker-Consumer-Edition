"""Loans edited on the desktop Plan page and on a phone (NJO-13)."""

from datetime import date

import pytest

import db
from services import loan_commands
from services.plan_commands import PlanCommandError
from test_sync_loans_holdings import DELETED_AT, _row, phone, user  # noqa: F401

TODAY = date.today()
TERMS = {"name": "Car", "principal": 1200.0, "currency": "EUR",
         "annual_rate": 0.0, "start_date": TODAY, "term_months": 12,
         "payment_day": 31, "early_repayment_surcharge_type": "percent",
         "early_repayment_surcharge_value": 2.0, "notes": "From the PC"}


def _loan(user):
    [loan] = loan_commands.list_loans(user)
    return loan


def _pay(user, loan, amount):
    return loan_commands.pay_loan(user, loan["id"], amount=amount,
                                  entry_date=TODAY, if_match=loan["revision"])


@pytest.mark.parametrize("terms", [
    {}, {"currency": "USD"}, {"principal": 2_000_000.0}])
def test_a_phone_edit_keeps_the_terms_from_the_desktop(user, phone, terms):
    loan_commands.save_loan(user, {**TERMS, **terms})
    before = _loan(user)
    result = phone()(("loans", before["id"], {"name": "Phone name"}))
    assert result["conflicts"] == []
    after = _loan(user)
    assert after.pop("revision") != before.pop("revision")
    assert after == {**before, "name": "Phone name"}


def test_a_stale_desktop_window_cannot_overwrite_a_phone_edit(user, phone):
    loan_commands.save_loan(user, TERMS)
    before = _loan(user)
    phone()(("loans", before["id"], {"name": "Phone name"}))
    with pytest.raises(PlanCommandError) as edit:
        loan_commands.save_loan(user, TERMS, loan_id=before["id"],
                                if_match=before["revision"])
    with pytest.raises(PlanCommandError) as payment:
        _pay(user, before, 100.0)
    assert (edit.value.status, payment.value.status) == (409, 409)
    assert _loan(user)["name"] == "Phone name"
    assert db.get_expenses(user).empty


def test_a_stale_phone_edit_conflicts_with_a_desktop_edit(user, phone):
    loan_commands.save_loan(user, TERMS)
    sync, loan = phone(), _loan(user)
    sync()
    loan_commands.save_loan(user, {**TERMS, "name": "PC name"},
                            loan_id=loan["id"], if_match=loan["revision"])
    result = sync(("loans", loan["id"], {"name": "Phone name"}))
    assert result["conflicts"] == [{"id": loan["id"], "table": "loans"}]
    assert _loan(user)["name"] == "PC name"


def test_a_desktop_payment_reaches_the_phone_and_its_deletion_comes_back(
        user, phone):
    loan_commands.save_loan(user, TERMS)
    sync = phone()
    sync()
    _pay(user, _loan(user), 100.0)
    [expense] = [row for row in sync()["snapshot"]["expenses"] if row["loan_id"]]
    assert expense["amount_eur"] == 100.0
    paid = _loan(user)
    assert paid["remaining_eur"] == 1100.0
    sync(("expenses", expense["id"],
          {"is_deleted": True, "deleted_at": DELETED_AT}))
    assert _loan(user)["remaining_eur"] == 1200.0
    # The window that still shows the payment is out of date.
    with pytest.raises(PlanCommandError) as stale:
        _pay(user, paid, 100.0)
    assert stale.value.status == 409


def test_a_loan_from_the_phone_can_be_paid_off_on_the_desktop(user, phone):
    sync = phone()
    sync(("loans", "p1", {"name": "Phone", "principal": 100.0,
                          "currency": "EUR", "principal_eur": 100.0}))
    assert _loan(user)["start_date"] is None
    _pay(user, _loan(user), 100.0)
    assert _row(sync(), "loans", "p1")["status"] == "paid_off"


def test_deletion_wins_on_both_sides(user, phone):
    loan_commands.save_loan(user, TERMS)
    sync, loan = phone(), _loan(user)
    sync(("loans", loan["id"], {"name": "Car", "deleted_at": DELETED_AT}))
    with pytest.raises(PlanCommandError) as payment:
        _pay(user, loan, 100.0)
    assert payment.value.status == 404
    assert db.get_expenses(user).empty

    loan_commands.save_loan(user, TERMS)
    loan = _loan(user)
    sync()
    loan_commands.delete_loan(user, loan["id"], if_match=loan["revision"])
    result = sync(("loans", loan["id"], {"name": "Phone name"}))
    assert result["conflicts"] == [{"id": loan["id"], "table": "loans"}]
    assert loan_commands.list_loans(user) == []
