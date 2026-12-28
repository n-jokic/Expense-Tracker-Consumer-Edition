"""Ask without an AI provider: right and readable answers (NJO-65)."""

from datetime import date, timedelta

import pytest

import db
from ai.orchestrator import try_deterministic
from ai.router import fast_route, infer_deterministic_args
from services.insight_cards import insight_cards


@pytest.fixture
def user():
    db.init_db()
    uid = int(db.create_user("ask_plain", "ask_plain@example.test", "x", "Ask"))
    yield uid
    db.delete_user_account(uid)


def _spend(user, description, amount, category="Groceries", day=None):
    db.add_expense(user, {"date": day or date.today(), "description": description,
                          "amount": amount, "currency": "EUR", "amount_eur": amount,
                          "category": category})


def _answer(user, question):
    return try_deterministic(user, question)["answer"]


def test_a_shop_question_finds_the_shop(user):
    _spend(user, "Lidl", 64.35)
    _spend(user, "Lidl again", 90.10, day=date.today() - timedelta(days=40))
    _spend(user, "Rent", 800.0, "Housing & Utilities")
    answer = _answer(user, "What did I spend at Lidl?")
    assert "2 matching expenses in all months, €154.45 in total" in answer
    assert "Rent" not in answer
    assert "No matching expenses" in _answer(user, "What did I spend at the bakery?")


@pytest.mark.parametrize("question", [
    "How much did I spend yesterday?", "How much did I spend this week?",
    "How much did I spend this year?", "How much did I spend in 2024?",
    "How much did I spend in the last 3 months?", "How much did I spend since October?"])
def test_a_period_that_is_not_a_month_is_not_answered_with_the_month(question):
    assert fast_route(question) is None


@pytest.mark.parametrize("today, expected", [
    (date(2027, 1, 2), (2026, 12)), (date(2026, 12, 28), (2026, 12))])
def test_a_month_without_a_year_is_the_latest_one(today, expected):
    args = infer_deterministic_args(
        "aggregate_spending", "How much did I spend in December?", today)
    assert (args["year"], args["month"]) == expected
    # A purchase looks forward.
    args = infer_deterministic_args(
        "purchase_scenario", "Can I afford €500 in March?", date(2027, 1, 2))
    assert (args["year"], args["month"]) == (2027, 3)


def test_answers_are_text_and_not_raw_data(user):
    for question in ("What was my biggest expense category?", "Top merchants this month",
                     "How much budget is left?", "Any unusual spending?"):
        assert "{" not in _answer(user, question), question
    _spend(user, "Lidl", 60.0)
    _spend(user, "Cinema", 25.0, "Entertainment")
    db.add_income(user, {"date": date.today(), "source": "Salary", "income_type": "Salary",
                         "actual": 1000.0, "actual_eur": 1000.0, "currency": "EUR"})
    db.add_budget(user, {"year": date.today().year, "month": date.today().month,
                         "category": "Groceries", "subcategory": "", "budgeted": 100.0,
                         "budgeted_eur": 100.0, "currency": "EUR"})
    db.save_settings(user, {"fun_money": 40.0, "fun_categories": ["Entertainment"]})
    for question, text in (
            ("What was my biggest expense category?", "Biggest category: Groceries, €60.00"),
            ("What is my income this month?", "income €1000.00, spent €85.00, net €915.00"),
            ("Top merchants this month", "Lidl €60.00, Cinema €25.00"),
            ("How much budget is left?", "€40.00 left of €100.00"),
            ("Can I afford €300?", "€300.00 fits"),
            ("How much fun money do I have left?", "€15.00 left (€25.00 of €40.00 spent)"),
            ("How much did I spend this month?", "Groceries €60.00, Entertainment €25.00")):
        answer = _answer(user, question)
        assert text in answer and "{" not in answer, question


def test_a_price_is_asked_for(user):
    result = try_deterministic(user, "Can I afford a big purchase?")
    assert result["error"] == "Name a price above 0, for example: Can I afford €500?"


def test_a_goal_without_a_target_is_not_reached(user):
    import pandas as pd

    def goal(name, target):
        db.add_savings(user, {"date": date.today(), "goal_name": name, "deposited": 50.0,
                              "deposited_eur": 50.0, "target": target, "target_eur": target,
                              "currency": "EUR"})
    goal("Open", 0.0)
    goal("Done", 50.0)
    cards = insight_cards(pd.DataFrame(), pd.DataFrame(), db.get_savings(user), {},
                          None, None, pd.DataFrame(), "€{:.2f}".format)
    reached = [text for _, text in cards if "goal reached" in text]
    assert len(reached) == 1 and "Done" in reached[0]


def test_found_expenses_can_be_sent_to_the_page(desktop):
    # The rows hold empty dates (deleted_at), which JSON cannot carry.
    desktop.expense(description="Lidl", amount=64.35, amount_eur=64.35)
    response = desktop.post("/ask", {"question": "What did I spend at Lidl?"})
    assert response.status_code == 200, response.text
    assert "1 matching expense" in response.json()["answer"]
    row = response.json()["tool_calls"][0]["result"]["expenses"][0]
    assert row["description"] == "Lidl" and row["deleted_at"] is None


def test_a_purchase_names_its_month_and_refuses_a_future_one(user):
    today = date.today()
    answer = _answer(user, "Can I afford €500?")
    assert f"income minus spending of {today:%Y-%m}" in answer
    ahead = today.replace(day=1) + timedelta(days=32)
    result = try_deterministic(user, f"Can I afford €500 in {ahead:%B %Y}?")
    assert f"{ahead:%Y-%m} has no complete income" in str(result)
    # Without a year, a month that is over means the next one.
    args = infer_deterministic_args(
        "purchase_scenario", "Can I afford €500 in March?", date(2026, 12, 28))
    assert (args["year"], args["month"]) == (2027, 3)


def test_find_my_shop_purchases_searches_for_the_shop(user):
    _spend(user, "Amazon order", 20.0)
    assert "1 matching expense in all months" in _answer(user, "Find my Amazon purchases")
