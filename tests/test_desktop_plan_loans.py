"""NJO-13 — loans on the desktop Plan page."""

from datetime import date, timedelta

import pytest

import db
import services.finance_queries as fq
from plan_client import PlanClient, code, new_user, signed_in

TODAY = date.today()


class Plan(PlanClient):
    def loan(self, name="Car"):
        return next(i for i in self.items() if i["name"] == name)

    def add(self, **fields):
        response = self.send("POST", "", {
            "name": "Car", "principal": 1200.0, "annual_rate": 0,
            "start_date": TODAY.isoformat(), "term_months": 12,
            "payment_day": TODAY.day, **fields})
        assert response.status_code == 200, response.text
        return self.loan(fields.get("name", "Car"))

    def pay(self, loan, amount, *, key=None, rev=None, day=TODAY):
        return self.send("POST", f"/{loan['id']}/payments",
                         {"amount": amount, "date": day.isoformat()},
                         rev=rev or loan["revision"], key=key)

    def repay(self, loan, principal, fee_type="fixed", fee_value=0.0, **extra):
        return self.send("POST", f"/{loan['id']}/early-repayment", {
            "principal": principal, "fee_type": fee_type, "fee_value": fee_value,
            "date": TODAY.isoformat(), **extra}, rev=loan["revision"])

    def expenses(self):
        return db.get_expenses(self.user_id)


@pytest.fixture()
def plan():
    with signed_in("plan_loans", "/api/web/v1/plan/loans", Plan) as client:
        yield client


def _terms(loan, **changes):
    keys = ("name", "principal", "currency", "annual_rate", "start_date",
            "term_months", "payment_day", "early_repayment_surcharge_type",
            "early_repayment_surcharge_value", "notes")
    return {**{key: loan[key] for key in keys}, **changes}


def test_create_shows_the_schedule_and_prevents_a_duplicate(plan):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 2.0}})
    loan = plan.add(currency="USD")
    assert (loan["principal_eur"], loan["remaining_eur"], loan["remaining"]) == (
        600.0, 600.0, 1200.0)
    assert (loan["monthly_payment_eur"], loan["expected_payment"]) == (50.0, 100.0)
    again = plan.send("POST", "", _terms(loan))
    assert again.json()["changed"] is False
    assert len(plan.items()) == 1


@pytest.mark.parametrize("fields, expected", [
    ({"name": " "}, "MUTATION_REJECTED"),
    ({"currency": "XXX"}, "UNSUPPORTED_CURRENCY"),
    ({"principal": 20_000_000}, "MUTATION_REJECTED"),
    ({"early_repayment_surcharge_type": "percent",
      "early_repayment_surcharge_value": 101}, "MUTATION_REJECTED"),
    ({"term_months": 0}, "VALIDATION_ERROR"),
    ({"payment_day": 32}, "VALIDATION_ERROR"),
])
def test_invalid_terms_change_nothing(plan, fields, expected):
    response = plan.send("POST", "", {
        "name": "Car", "principal": 100, "annual_rate": 1,
        "start_date": TODAY.isoformat(), "term_months": 12, "payment_day": 1,
        **fields})
    assert code(response) == (422, expected)
    assert plan.items() == []


def test_payment_reduces_the_balance_once(plan):
    loan = plan.add()
    first = plan.pay(loan, 100, key="k1")
    assert plan.pay(loan, 100, key="k1").json() == first.json()
    # Another window that has not seen the payment cannot add a second one.
    assert code(plan.pay(loan, 100, key="k2")) == (409, "PLAN_REVISION_CONFLICT")
    paid = plan.loan()
    assert plan.pay(paid, 100).json()["changed"] is False  # same day and amount
    assert (paid["remaining_eur"], len(paid["payments"])) == (1100.0, 1)
    assert plan.pay(paid, 50).json()["changed"] is True
    assert plan.loan()["remaining_eur"] == 1050.0
    assert sorted(plan.expenses()["amount_eur"]) == [50.0, 100.0]
    assert fq.get_debt_summary(plan.user_id)["total_debt_eur"] == 1050.0


def test_payment_in_a_foreign_currency(plan):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 2.0}})
    plan.pay(plan.add(currency="USD"), 100)
    row = plan.expenses().iloc[0]
    assert (row["amount"], row["currency"], row["amount_eur"]) == (100.0, "USD", 50.0)
    assert plan.loan()["remaining_eur"] == 550.0


def test_overpayment_is_rejected_without_a_write(plan):
    loan = plan.add()
    before = db.get_data_revision(plan.user_id)
    assert code(plan.pay(loan, 1300)) == (422, "MUTATION_REJECTED")
    assert plan.expenses().empty
    assert db.get_data_revision(plan.user_id) == before


def test_early_repayment_adds_the_fee_but_not_to_the_balance(plan):
    response = plan.repay(plan.add(), 200, "percent", 2.5, save_fee_as_default=True)
    assert response.status_code == 200
    loan = plan.loan()
    assert loan["remaining_eur"] == 1000.0
    assert (loan["early_repayment_surcharge_type"],
            loan["early_repayment_surcharge_value"]) == ("percent", 2.5)
    row = plan.expenses().iloc[0]
    assert (row["amount_eur"], row["loan_surcharge_eur"],
            row["loan_payment_type"]) == (205.0, 5.0, "early")


def test_failed_early_repayment_does_not_save_the_fee(plan):
    loan = plan.add()
    response = plan.repay(loan, 5000, "percent", 9, save_fee_as_default=True)
    assert code(response) == (422, "MUTATION_REJECTED")
    assert plan.loan() == loan
    future = plan.send("POST", f"/{loan['id']}/early-repayment", {
        "principal": 1, "fee_type": "fixed", "fee_value": 0,
        "date": (TODAY + timedelta(days=1)).isoformat()}, rev=loan["revision"])
    assert code(future) == (422, "MUTATION_REJECTED")


def test_payoff_archives_the_loan_and_reopen_brings_it_back(plan):
    loan = plan.add()
    early = plan.send("POST", f"/{loan['id']}/archive", rev=loan["revision"])
    assert code(early) == (422, "MUTATION_REJECTED")  # still has a balance
    assert "is paid off" in plan.repay(loan, 1200).json()["message"]
    paid = plan.loan()
    assert (paid["status"], paid["repaid_ratio"]) == ("paid_off", 1.0)
    assert code(plan.pay(paid, 1)) == (422, "MUTATION_REJECTED")
    plan.send("POST", f"/{loan['id']}/reopen", rev=paid["revision"])
    reopened = plan.loan()
    assert reopened["status"] == "active"
    archived = plan.send("POST", f"/{loan['id']}/archive", rev=reopened["revision"])
    assert archived.json()["changed"] is True


def test_last_payment_includes_the_rounded_cents(plan):
    """NJO-190: 3 x 33.34 leaves one cent, which the form adds to the last one."""
    start = date(TODAY.year - 1, 1, 1)
    plan.add(principal=100.03, term_months=3, payment_day=1,
             start_date=start.isoformat())
    for month, expected in ((2, 33.34), (3, 33.34), (4, 33.35)):
        loan = plan.loan()
        assert loan["expected_payment"] == expected
        response = plan.pay(loan, expected, day=date(start.year, month, 1))
    assert "is paid off" in response.json()["message"]
    assert (plan.loan()["remaining_eur"], plan.loan()["payoff_date"]) == (
        0.0, date(start.year, 4, 1).isoformat())


@pytest.mark.parametrize("early", [False, True])
def test_form_amounts_close_a_loan_before_its_due_day(plan, early):
    """NJO-192: both forms include the interest that the payment books. The
    loan starts today, so its first due day is next month."""
    loan = plan.add(principal=100, annual_rate=12, term_months=1)
    assert (loan["remaining"], loan["payoff_amount"], loan["expected_payment"]) == (
        100.0, 101.0, 101.0)
    response = (plan.repay(loan, loan["payoff_amount"]) if early
                else plan.pay(loan, loan["expected_payment"]))
    assert "is paid off" in response.json()["message"]
    assert plan.loan()["remaining_eur"] == 0.0


def test_deleting_the_payment_expense_restores_the_balance(plan):
    plan.pay(plan.add(), 100)
    db.soft_delete_expense(plan.user_id, plan.expenses().iloc[0]["id"])
    assert plan.loan()["remaining_eur"] == 1200.0


def test_edit_keeps_payments_and_the_stored_eur_value(plan):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 2.0}})
    plan.pay(plan.add(currency="USD"), 100)
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 4.0}})
    loan = plan.loan()
    plan.send("PATCH", f"/{loan['id']}", _terms(loan, name="Van", term_months=24),
              rev=loan["revision"])
    van = plan.loan("Van")
    assert (van["principal_eur"], van["remaining_eur"]) == (600.0, 550.0)
    assert van["monthly_payment_eur"] == 25.0


def test_stale_client_cannot_change_the_loan(plan):
    loan = plan.add()
    plan.pay(loan, 100)
    for method, path, body in (
            ("PATCH", "", _terms(loan, principal=1)), ("DELETE", "", None),
            ("POST", "/archive", None), ("POST", "/reopen", None)):
        path = f"/{loan['id']}{path}"
        assert code(plan.send(method, path, body, rev=loan["revision"])) == (
            409, "PLAN_REVISION_CONFLICT")
        assert code(plan.send(method, path, body)) == (428, "PLAN_REVISION_REQUIRED")
    assert plan.loan()["principal"] == 1200.0


def test_delete_keeps_the_payments_as_expenses(plan):
    plan.pay(plan.add(), 100)
    loan = plan.loan()
    assert plan.send("DELETE", f"/{loan['id']}", rev=loan["revision"]).status_code == 200
    assert plan.items() == []
    assert len(plan.expenses()) == 1
    assert code(plan.pay(loan, 1)) == (404, "LOAN_NOT_FOUND")


def test_overdue_after_the_due_day_until_a_payment(plan):
    from services.loan_commands import list_loans
    db.add_loan(plan.user_id, {"name": "Car", "principal": 1200, "principal_eur": 1200,
                               "start_date": date(2026, 1, 1), "term_months": 12,
                               "payment_day": 31})
    def overdue(day):
        return list_loans(plan.user_id, today=day)[0]["overdue"]
    assert [overdue(date(2026, 2, 28)), overdue(date(2026, 3, 30))] == [False, False]
    assert overdue(date(2026, 4, 30)) is False
    db.add_loan(plan.user_id, {"name": "B", "principal": 1200, "principal_eur": 1200,
                               "start_date": date(2026, 1, 1), "payment_day": 10})
    assert list_loans(plan.user_id, today=date(2026, 2, 11))[1]["overdue"] is True
    assert list_loans(plan.user_id, today=date(2026, 1, 5))[1]["overdue"] is False


def test_a_phone_loan_without_a_start_date_can_be_paid(plan):
    db.add_loan(plan.user_id, {"name": "Phone", "principal": 500,
                               "principal_eur": 500})
    loan = plan.loan("Phone")
    assert loan["start_date"] is None
    assert plan.pay(loan, 100).status_code == 200
    assert plan.loan("Phone")["remaining_eur"] == 400.0


def test_another_users_loan_is_not_found(plan):
    other = new_user("plan_loans_other")
    try:
        foreign = db.add_loan(other, {"name": "X", "principal": 1, "principal_eur": 1})
        assert code(plan.pay({"id": foreign, "revision": "x"}, 1)) == (
            404, "LOAN_NOT_FOUND")
    finally:
        db.delete_user_account(other)
