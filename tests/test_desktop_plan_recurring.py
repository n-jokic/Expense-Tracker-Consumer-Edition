"""NJO-13 — recurring templates on the desktop Plan page."""

from datetime import date, timedelta

import pytest

import db
from plan_client import PlanClient, code, new_user, signed_in
from services import alert_emails, finance_queries

URL = "/api/web/v1/plan/recurring"
TODAY = date.today()


class Plan(PlanClient):
    def item(self, description="Gym"):
        return next(i for i in self.items() if i["description"] == description)

    def add(self, **fields):
        body = {"description": "Gym", "category": "Groceries", "amount": 30.0,
                **fields}
        response = self.send("POST", "", body)
        assert response.status_code == 200, response.text
        return self.item(body["description"])


@pytest.fixture()
def plan():
    with signed_in("plan_recurring", URL, Plan) as client:
        yield client


def _body(item, **changes):
    keys = ("description", "category", "subcategory", "amount", "currency",
            "due_day", "start_month", "notes", "active")
    return {**{key: item[key] for key in keys}, **changes}


def test_create_converts_with_the_user_rate_and_prevents_a_duplicate(plan):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 2.0}})
    item = plan.add(currency="USD", due_day=31, start_month="2020-01")
    assert (item["amount"], item["amount_eur"], item["due_day"]) == (30.0, 15.0, 31)
    again = plan.send("POST", "", _body(item))
    assert again.json()["changed"] is False
    assert len(plan.items()) == 1


@pytest.mark.parametrize("last, currency, bill", [
    (13.0, "EUR", (13.0, "EUR")),
    (12.0, "USD", (12.0, "USD")),
    (12.0, "XXX", (9.6, "EUR")),                         # an old row without a rate
    (12.0, "USD ", (12.0, "USD")),
])
def test_a_subscription_from_insights_is_added_with_its_price_now(plan, last, currency, bill):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 1.25}})
    rate = 1.0 if currency == "EUR" else 0.8
    for month in range(1, 7):
        amount = 10.0 if month < 6 else last
        db.add_expense(plan.user_id, {
            "date": date(2026, month, 5), "category": "Groceries", "description": "Netflix",
            "amount": amount, "currency": currency, "amount_eur": amount * rate})
    row, = finance_queries.subscriptions(plan.user_id)
    body = {"description": row["description"], "category": row["category"],
            "amount": row["price"], "currency": row["price_currency"]}
    item = plan.add(**body)
    assert (item["amount"], item["currency"]) == bill
    assert row["amount_eur"] == item["amount_eur"]       # the list shows the same value
    # A new exchange rate does not make a second bill of the same price.
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 1.3}})
    assert plan.send("POST", "", body).json()["changed"] is False


@pytest.mark.parametrize("days, cadence, price, a_year", [
    (7, "weekly", 10.0, 520.0), (91, "quarterly", 30.0, 120.0), (365, "annual", 120.0, 120.0),
])
def test_a_bill_of_another_cadence_counts_the_right_amount_over_a_year(plan, days, cadence, price, a_year):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 1.25}})
    for index in range(4):
        db.add_expense(plan.user_id, {
            "date": date(2026, 6, 5) - timedelta(days=days * index), "category": "Groceries",
            "description": "Netflix", "amount": price, "currency": "USD", "amount_eur": price * 0.8})
    row, = finance_queries.subscriptions(plan.user_id)
    assert (row["cadence"], row["price"], row["amount_eur"]) == (cadence, price, price * 0.8)
    wrong = plan.add(description="Netflix", amount=price, currency="USD")      # saved before NJO-172
    row, = finance_queries.subscriptions(plan.user_id)
    assert [bill["same_price"] for bill in row["bills"]] == [False]
    changed = plan.send("PATCH", f"/{wrong['id']}", _body(
        wrong, amount=row["monthly_price"], currency=row["price_currency"]), rev=wrong["revision"])
    assert changed.status_code == 200, changed.text
    row, = finance_queries.subscriptions(plan.user_id)
    assert [bill["same_price"] for bill in row["bills"]] == [True]
    assert round(finance_queries.get_recurring_monthly_total(plan.user_id), 2) == row["monthly_eur"]
    assert row["monthly_price"] * 12 == pytest.approx(a_year, abs=0.06)         # rounded to cents


def test_the_euros_of_an_average_are_those_of_the_bill(plan):
    rate = 117.19
    db.save_settings(plan.user_id, {"currency_rates": {"RSD": rate}})
    for index in range(4):
        db.add_expense(plan.user_id, {
            "date": date(2026, 6, 5) - timedelta(days=7 * index), "category": "Groceries",
            "description": "Netflix", "amount": 100.0, "currency": "RSD", "amount_eur": 100 / rate})
    row, = finance_queries.subscriptions(plan.user_id)
    bill = plan.add(description="Netflix", amount=row["monthly_price"], currency="RSD")
    assert (row["monthly_price"], row["monthly_eur"]) == (433.33, 3.7)
    assert round(bill["amount_eur"], 2) == 3.7


@pytest.mark.parametrize("from_the_bill", [0, 1, 3, 4])      # payments logged from a bill with the full price
@pytest.mark.parametrize("days, price, average", [(7, 10.0, 43.33), (91, 30.0, 10.0), (365, 120.0, 10.0)])
def test_a_logged_average_is_not_a_payment_of_the_subscription(plan, days, price, average, from_the_bill):
    bill = plan.add(description="Netflix", amount=price)

    def expense(ago, amount, template):
        db.add_expense(plan.user_id, {
            "date": TODAY - timedelta(days=ago), "category": "Groceries", "description": "Netflix",
            "amount": amount, "currency": "EUR", "amount_eur": amount, "rec_template_id": template})

    for index in range(4):
        expense(5 + days * index, price, bill["id"] if index < from_the_bill else None)
    before, = finance_queries.subscriptions(plan.user_id)
    assert (before["price"], before["monthly_price"]) == (price, average)
    changed = plan.send("PATCH", f"/{bill['id']}", _body(bill, amount=average), rev=bill["revision"])
    assert changed.status_code == 200, changed.text
    for ago in (0, 3, 33):
        expense(ago, average, bill["id"])
        after, = finance_queries.subscriptions(plan.user_id)
        named, = after.pop("bills")
        assert named["same_price"] is True
        assert after == {key: value for key, value in before.items() if key != "bills"}


@pytest.mark.parametrize("amount, logged", [(12.5, True), (10.0, False)])
def test_only_a_logged_amount_near_the_average_is_left_out(plan, amount, logged):
    bill = plan.add(description="Netflix", amount=10.0)          # the average of 30.00 each quarter
    for index in range(1, 6):
        db.add_expense(plan.user_id, {
            "date": TODAY - timedelta(days=91 * index), "category": "Groceries", "description": "Netflix",
            "amount": 30.0, "currency": "EUR", "amount_eur": 30.0,
            "rec_template_id": bill["id"] if index == 5 else None})
    db.add_expense(plan.user_id, {
        "date": TODAY, "category": "Groceries", "description": "Netflix", "amount": amount,
        "currency": "EUR", "amount_eur": amount, "rec_template_id": bill["id"] if logged else None})
    row, = finance_queries.subscriptions(plan.user_id)
    assert (row["months_seen"], row["price"], row["last_date"]) == (6, amount, TODAY)


@pytest.mark.parametrize("monthly, yearly, yearly_is_logged", [(2.99, 99.0, False), (50.0, 250.0, True)])
def test_a_yearly_fee_of_the_same_payee_does_not_hide_the_monthly_payment(
        plan, monthly, yearly, yearly_is_logged):
    bill = plan.add(description="Netflix", amount=monthly)
    for index in range(29):
        yearly_now = index % 12 == 3
        amounts = [monthly] if not yearly_now else [yearly] if yearly_is_logged else [monthly, yearly]
        for amount in amounts:
            db.add_expense(plan.user_id, {
                "date": TODAY - timedelta(days=round(30.4 * index)), "category": "Groceries",
                "description": "Netflix", "amount": amount, "currency": "EUR", "amount_eur": amount,
                "rec_template_id": bill["id"] if amount == monthly or yearly_is_logged else None})
    row, = finance_queries.subscriptions(plan.user_id)
    assert (row["cadence"], row["price"]) == ("monthly", monthly)
    assert [named["same_price"] for named in row["bills"]] == [True]


def test_a_logged_monthly_payment_is_a_payment_of_the_subscription(plan):
    bill = plan.add(description="Netflix", amount=10.0)
    for index in range(1, 7):
        amount, template = (10.0, None) if index < 5 else (3.33, bill["id"])     # 1/3, but the rest is monthly
        db.add_expense(plan.user_id, {
            "date": TODAY - timedelta(days=30 * index), "category": "Groceries", "description": "Netflix",
            "amount": amount, "currency": "EUR", "amount_eur": amount, "rec_template_id": template})
    plan.send("POST", f"/{bill['id']}/log", {"amount": 13.0, "date": TODAY.isoformat()}, rev=bill["revision"])
    row, = finance_queries.subscriptions(plan.user_id)
    assert (row["months_seen"], row["price"], row["last_date"]) == (7, 13.0, TODAY)


@pytest.mark.parametrize("sentence", [      # as InsightsPage.tsx writes it
    "Average of 10.00 EUR each week.", "Average of 1300.50 RSD every 3 months.", "Average of 120.00 EUR each year."])
def test_a_bill_with_an_average_does_not_ask_to_be_logged(plan, sentence):
    plan.add(description="Gym", amount=30.0, due_day=TODAY.day, notes="Average gym each year.")
    bill = plan.add(description="Netflix", amount=10.0, due_day=TODAY.day)
    db.add_expense(plan.user_id, {                       # the payment itself
        "date": TODAY, "category": "Groceries", "description": "Netflix",
        "amount": 120.0, "currency": "EUR", "amount_eur": 120.0})
    assert bill["state"] == "due"

    def home():
        body = plan.client.get("/api/web/v1/home/overview").json()
        month = body["month_plan"]
        return month["reserve_eur"], month["unpaid_bills"], [due["name"] for due in body["upcoming_bills"]]

    def emails():
        settings = {**db.get_settings(plan.user_id), "bill_reminder_days": 0}
        return [mail.subject for mail in alert_emails.due_emails(plan.user_id, settings, TODAY)]

    assert home() == (40.0, 2, ["Gym", "Netflix"])
    assert emails() == ["Bill Reminder: Gym", "Bill Reminder: Netflix"]
    changed = plan.send("PATCH", f"/{bill['id']}", _body(
        bill, notes=f"Detected from your spending. {sentence}"), rev=bill["revision"])
    assert changed.status_code == 200, changed.text
    assert (plan.item("Netflix")["state"], plan.item("Gym")["state"]) == ("average", "due")
    assert home() == (30.0, 1, ["Gym"])
    assert emails() == ["Bill Reminder: Gym"]
    # It still counts in the monthly total and in the fixed costs.
    assert finance_queries.get_recurring_monthly_total(plan.user_id) == 40.0
    assert plan.client.get("/api/web/v1/home/overview").json()["bill_count"] == 2


def test_insights_name_the_bills_of_a_subscription(plan):
    for month in range(1, 7):
        db.add_expense(plan.user_id, {
            "date": date(2026, month, 5), "category": "Groceries", "description": "NETFLIX #12",
            "amount": 10.0 if month < 6 else 13.0, "currency": "EUR",
            "amount_eur": 10.0 if month < 6 else 13.0})

    def bills():
        row, = finance_queries.subscriptions(plan.user_id)
        return [(bill["description"], bill["amount"], bill["same_price"]) for bill in row["bills"]]

    assert bills() == []
    old = plan.add(description="Netflix", amount=10.0)
    plan.add(description="Netflix kids", amount=5.0)     # another subscription
    removed = plan.add(description="netflix", amount=8.0)
    plan.send("DELETE", f"/{removed['id']}", rev=removed["revision"])
    assert bills() == [("Netflix", 10.0, False)]
    changed = plan.send("PATCH", f"/{old['id']}", _body(old, amount=13.0), rev=old["revision"])
    assert changed.status_code == 200, changed.text
    assert bills() == [("Netflix", 13.0, True)]
    with signed_in("plan_recurring_other", URL, Plan) as other:
        other.add(description="Netflix", amount=9.0)
        assert bills() == [("Netflix", 13.0, True)]


@pytest.mark.parametrize("fields, expected", [
    ({"category": "Nope"}, "MUTATION_REJECTED"),
    ({"subcategory": "Nope"}, "MUTATION_REJECTED"),
    ({"currency": "XXX"}, "UNSUPPORTED_CURRENCY"),
    ({"amount": 2_000_000}, "MUTATION_REJECTED"),
    ({"description": "  "}, "MUTATION_REJECTED"),
    ({"due_day": 32}, "VALIDATION_ERROR"),
    ({"start_month": "2026-13"}, "VALIDATION_ERROR"),
])
def test_invalid_template_changes_nothing(plan, fields, expected):
    before = db.get_data_revision(plan.user_id)
    response = plan.send("POST", "", {
        "description": "Gym", "category": "Groceries", "amount": 30, **fields})
    assert code(response) == (422, expected)
    assert plan.items() == []
    assert db.get_data_revision(plan.user_id) == before


def test_log_uses_the_actual_amount_once_per_month(plan):
    item = plan.add(notes="card")
    assert item["state"] == "due"
    body = {"amount": 34.5, "date": TODAY.isoformat()}
    first = plan.send("POST", f"/{item['id']}/log", body, rev=item["revision"], key="k1")
    replay = plan.send("POST", f"/{item['id']}/log", body, rev=item["revision"], key="k1")
    assert first.json() == replay.json()
    # A second window with another key and amount must not charge again.
    other = plan.send("POST", f"/{item['id']}/log", {**body, "amount": 40},
                      rev=item["revision"], key="k2")
    assert other.json()["changed"] is False
    expenses = db.get_expenses(plan.user_id)
    assert list(expenses["amount_eur"]) == [34.5]
    row = expenses.iloc[0]
    assert (row["rec_template_id"], bool(row["recurring"]), row["notes"]) == (
        item["id"], True, "card")
    assert plan.item()["state"] == "logged"


def test_deleting_the_expense_makes_the_bill_due_again(plan):
    item = plan.add()
    body = {"amount": 30, "date": TODAY.isoformat()}
    plan.send("POST", f"/{item['id']}/log", body, rev=item["revision"])
    db.soft_delete_expense(plan.user_id, db.get_expenses(plan.user_id).iloc[0]["id"])
    assert plan.item()["state"] == "due"
    assert plan.send("POST", f"/{item['id']}/log", body,
                     rev=item["revision"]).json()["changed"] is True


def test_edit_keeps_past_logs_and_the_stored_eur_value(plan):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 2.0}})
    item = plan.add(currency="USD")
    plan.send("POST", f"/{item['id']}/log",
              {"amount": 30, "date": TODAY.isoformat()}, rev=item["revision"])
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 3.0}})
    renamed = plan.send("PATCH", f"/{item['id']}", _body(item, description="Pool"),
                        rev=item["revision"])
    assert renamed.status_code == 200
    pool = plan.item("Pool")
    assert pool["amount_eur"] == 15.0  # the amount did not change
    plan.send("PATCH", f"/{item['id']}", _body(pool, amount=60), rev=pool["revision"])
    assert plan.item("Pool")["amount_eur"] == 20.0
    expense = db.get_expenses(plan.user_id).iloc[0]
    assert (expense["description"], expense["amount_eur"]) == ("Gym", 15.0)


def test_stale_client_cannot_overwrite_remove_or_log(plan):
    item = plan.add()
    plan.send("PATCH", f"/{item['id']}", _body(item, amount=50), rev=item["revision"])
    log = {"amount": 30, "date": TODAY.isoformat()}
    for method, path, body in (("PATCH", "", _body(item, amount=10)),
                               ("DELETE", "", None), ("POST", "/log", log)):
        path = f"/{item['id']}{path}"
        stale = plan.send(method, path, body, rev=item["revision"], key="same")
        assert code(stale) == (409, "PLAN_REVISION_CONFLICT")
        assert code(plan.send(method, path, body)) == (428, "PLAN_REVISION_REQUIRED")
    assert plan.item()["amount"] == 50.0
    assert db.get_expenses(plan.user_id).empty
    # The rejection released the key, so the same key works after a reload.
    retry = plan.send("POST", f"/{item['id']}/log", log,
                      rev=plan.item()["revision"], key="same")
    assert retry.json()["changed"] is True


def test_remove_and_bring_back(plan):
    item = plan.add()
    assert plan.send("DELETE", f"/{item['id']}", rev=item["revision"]).status_code == 200
    removed = plan.item()
    assert removed["state"] == "inactive"
    log = plan.send("POST", f"/{item['id']}/log",
                    {"amount": 1, "date": TODAY.isoformat()}, rev=removed["revision"])
    assert code(log) == (422, "MUTATION_REJECTED")
    plan.send("PATCH", f"/{item['id']}", _body(removed, active=True),
              rev=removed["revision"])
    assert plan.item()["state"] == "due"


def test_future_template_is_upcoming(plan):
    assert plan.add(start_month=f"{TODAY.year + 1}-01")["state"] == "upcoming"


def test_reorder_checks_the_order_the_client_saw(plan):
    first, second = plan.add(description="A"), plan.add(description="B")
    revision = plan.client.get(URL).json()["order_revision"]
    body = {"category": "Groceries", "ids": [second["id"], first["id"]]}
    assert plan.send("POST", "/reorder", body, rev=revision).status_code == 200
    assert [i["description"] for i in plan.items()] == ["B", "A"]
    assert code(plan.send("POST", "/reorder", body, rev=revision)) == (
        409, "PLAN_REVISION_CONFLICT")
    fresh = plan.client.get(URL).json()["order_revision"]
    partial = plan.send("POST", "/reorder", {**body, "ids": [first["id"]]}, rev=fresh)
    assert code(partial) == (422, "MUTATION_REJECTED")


def test_another_users_template_is_not_found(plan):
    other = new_user("plan_recurring_other")
    try:
        foreign = db.add_recurring(other, {"description": "X", "amount": 1,
                                           "amount_eur": 1, "category": "Groceries"})
        response = plan.send("DELETE", f"/{foreign}", rev="x")
        assert code(response) == (404, "RECURRING_NOT_FOUND")
    finally:
        db.delete_user_account(other)


def test_writes_need_a_csrf_token(plan):
    plan.csrf = "wrong"
    assert code(plan.send("POST", "", {"description": "Gym", "category": "Groceries",
                                        "amount": 1})) == (403, "CSRF_INVALID")
