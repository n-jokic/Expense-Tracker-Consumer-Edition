"""Ask without an AI provider: right and readable answers (NJO-65)."""

from datetime import date, timedelta

import pandas as pd
import pytest

import db
from ai.orchestrator import _deterministic_answer, _execute_tool, try_deterministic
from ai.router import fast_route, infer_deterministic_args
from ai.tool_registry import MUTATION_TOOLS, TOOL_SCHEMAS, TOOLS
from services.finance_queries import month_over_month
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


@pytest.mark.parametrize("question, first, second, category", [
    ("Compare my spending June 2025 vs June 2024", "2025-06-01 2025-07-01", "2024-06-01 2024-07-01", None),
    ("Compare my grocery spending this month vs same month last year",
     "2026-12-01 2027-01-01", "2025-12-01 2026-01-01", "Groceries"),
    ("Compare Dining Out spending Q2 2025 vs Q2 2024",
     "2025-04-01 2025-07-01", "2024-04-01 2024-07-01", "Dining Out"),
    ("How does this month compare to last month?", "2026-12-01 2027-01-01", "2026-11-01 2026-12-01", None),
    ("Is my Travel spending up compared to last quarter?",
     "2026-10-01 2027-01-01", "2026-07-01 2026-10-01", "Travel"),
    ("Compare last 30 days vs previous 30 days", "2026-11-29 2026-12-29", "2026-10-30 2026-11-29", None),
    ("Compare last month vs previous month", "2026-11-01 2026-12-01", "2026-10-01 2026-11-01", None),
    ("Compare June vs May 2025", "2025-06-01 2025-07-01", "2025-05-01 2025-06-01", None),
    ("Was this winter more expensive than last winter for Utilities?",
     "2026-12-01 2027-03-01", "2025-12-01 2026-03-01", "Housing & Utilities"),
    ("Did I spend more on Transport this spring than last spring?",
     "2026-03-01 2026-06-01", "2025-03-01 2025-06-01", "Transport"),
    ("Did I spend more on Healthcare this year than last year?",
     "2026-01-01 2027-01-01", "2025-01-01 2026-01-01", "Health"),
    ("How much more did I spend this month than last month?",
     "2026-12-01 2027-01-01", "2026-11-01 2026-12-01", None),
    ("Compare housing in June last year vs June this year",
     "2025-06-01 2025-07-01", "2026-06-01 2026-07-01", "Housing & Utilities"),
])
def test_a_comparison_uses_the_periods_and_the_category_of_the_question(
        question, first, second, category):
    assert fast_route(question) == "compare_periods"
    args = infer_deterministic_args("compare_periods", question, date(2026, 12, 28))
    assert f"{args['start_a']} {args['end_a']}" == first
    assert f"{args['start_b']} {args['end_b']}" == second
    assert args.get("category") == category


@pytest.mark.parametrize("question", [
    "Compare food vs dining spending", "Compare Lidl this month vs last month",
    "Compare last summer vs last spring", "Did I spend more on rent than on food?", "Compare May vs June last year",
    "Compare 5 June 2025 vs 6 June 2025", "Compare this month vs last year",
    "Compare June, July and August", "How does that compare to groceries?"])
def test_a_comparison_that_is_not_understood_is_left_to_the_planner(question):
    assert fast_route(question) is None


def test_the_answer_names_the_compared_periods(user):
    _spend(user, "Lidl", 30.0, day=date(2024, 6, 3))
    _spend(user, "Lidl", 45.0, day=date(2025, 6, 3))
    _spend(user, "Rent", 800.0, "Housing & Utilities", day=date(2025, 6, 1))
    answer = _answer(user, "Compare my grocery spending June 2024 vs June 2025")
    assert "€30.00 (2024-06-01 to before 2024-07-01) vs €45.00 (2025-06-01 to before 2025-07-01)" in answer


# (current, previous, percentage). NJO-84: rounded once from the exact totals.
@pytest.mark.parametrize("current, previous, shown", [
    (280.0, 290.0, "-3.4%"),       # -3.448: -3.5 when -3.45 is rounded again
    (290.0, 280.0, "3.6%"),        # 3.571
    (1034.6, 1000.0, "3.5%"),      # 3.46: "4%" when 3.5 is rounded again
    (100.0, 100.0, "0.0%"),
    (99.99, 100.0, "0.0%"),        # not "-0.0%"
    (1002.5, 1000.0, "0.2%"),      # an exact half goes to the even digit
    (1007.5, 1000.0, "0.8%"),
    (0.0, 50.0, "-100.0%"),
    (50.0, 0.0, None),             # no percentage of zero
    (0.0, 0.0, None),
])
def test_insights_and_ask_show_the_same_percentage(user, current, previous, shown):
    today = date.today()
    last_month = today.replace(day=1) - timedelta(days=1)
    _spend(user, "Rent", 1.0, "Housing & Utilities", day=date(2020, 1, 1))
    for amount, day in ((current, today), (previous, last_month)):
        if amount:
            _spend(user, "Lidl", amount, day=day)
    expenses = db.get_expenses(user)
    insights = month_over_month(expenses, "amount_eur", today.year, today.month)
    answer = _answer(user, "Compare this month vs last month")
    difference = f"difference €{current - previous:.2f}"
    cards = [text for _, text in insight_cards(
        expenses, pd.DataFrame(), pd.DataFrame(), {}, None, None,
        pd.DataFrame(), "€{:.2f}".format)]
    if shown is None:
        assert f"{difference}. Based on" in answer
        assert not any("%" in text for text in cards)
        return
    assert f"{difference} ({shown}). Based on" in answer
    assert f"{insights['change_pct']:.1f}%" == shown
    if current != previous:
        more = "more" if current > previous else "less"
        assert f"**{shown.strip('-')} {more}** than last month" in cards[0]
    if current and current != previous:
        up = "up" if current > previous else "down"
        assert f"{up} {shown.strip('-')} vs last month" in cards[1]


def test_a_comparison_keeps_its_order_and_its_exact_values(user):
    _spend(user, "Lidl", 290.0, day=date(2025, 5, 3))
    _spend(user, "Lidl", 280.0, day=date(2025, 6, 3))
    may, june = ("2025-05-01", "2025-06-01"), ("2025-06-01", "2025-07-01")
    down = TOOLS["compare_periods"](user, *june, *may)
    assert (down["total_eur"], down["previous_eur"], down["difference_eur"],
            down["change_pct"], down["change_pct_display"]) == (280.0, 290.0, -10.0, -3.45, -3.4)
    assert down["_provenance"]["currency_basis"] == "EUR"
    assert down["_provenance"]["period"] == "2025-06-01..2025-07-01"
    assert "€-10.00 (-3.4%)" in _answer(user, "Compare June 2025 vs May 2025")
    # The first period of the question stays first.
    assert "€10.00 (3.6%)" in _answer(user, "Compare May 2025 vs June 2025")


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


def _regular(user, description, amounts, category="Entertainment"):
    for index, amount in enumerate(reversed(amounts)):
        _spend(user, description, amount, category, date.today() - timedelta(days=30 * index))


def test_the_budget_runway_counts_only_the_spending_of_the_budget(user):
    assert "No budget is set" in _answer(user, "What is my budget runway?")
    today = date.today()
    db.add_budget(user, {"year": today.year, "month": today.month, "category": "Groceries",
                         "subcategory": "", "budgeted": 100.0, "budgeted_eur": 100.0,
                         "currency": "EUR"})
    assert "€100.00 left of €100.00. There is no spending to estimate from yet" in _answer(user, "What is my budget runway?")
    _spend(user, "Lidl", 10.0)
    _spend(user, "Rent", 800.0, "Housing & Utilities")
    days = int(90 / (10 / today.day))
    answer = _answer(user, "What is my budget runway?")
    assert "€90.00 left of €100.00" in answer and f"lasts about {days} more day" in answer
    # An overall budget counts all spending.
    db.save_settings(user, {"monthly_budget": 1000.0})
    assert "€190.00 left of €1000.00" in _answer(user, "What is my budget runway?")
    _spend(user, "Flight", 200.0, "Travel")
    assert "used up: €1010.00 spent of €1000.00" in _answer(user, "What is my budget runway?")


def test_savings_progress_uses_the_goal_of_the_question(user):
    assert "No savings goal found" in _answer(user, "When will I reach my goal?")
    today = date.today()
    for name, deposited, target, day in (
            ("Trip", 100.0, 1000.0, today - timedelta(days=40)), ("Trip", 100.0, 1000.0, today),
            ("Trip Japan", 50.0, 50.0, today), ("Boat", 30.0, 0.0, today)):
        db.add_savings(user, {"date": day, "goal_name": name, "deposited": deposited,
                              "deposited_eur": deposited, "target": target, "target_eur": target,
                              "currency": "EUR"})
    trip = "Trip: €200.00 of €1000.00, reached in about 8 months"
    japan = "Trip Japan: €50.00 of €50.00, goal reached"
    boat = "Boat: €30.00 saved, no target is set"
    for question, shown in (("Savings progress for trip", {trip}),
                            ("Savings progress for Trip Japan", {japan}),
                            ("Savings progress for Trip and Boat", {trip, japan, boat}),
                            ("When will I reach my goal?", {trip, japan, boat})):
        answer = _answer(user, question)
        assert {text for text in (trip, japan, boat) if text in answer} == shown, question


def test_price_changes_are_named_and_a_stable_price_is_not_one(user):
    _regular(user, "Gym", [20.0] * 6, "Health")
    assert "No clear price change in 1 regular payment," in _answer(user, "Subscription price increases")
    _regular(user, "Netflix", [10.0, 10.0, 10.0, 13.0, 13.0, 13.0])
    answer = _answer(user, "Subscription price increases")
    changed = date.today() - timedelta(days=60)
    assert f"Netflix from €10.00 to €13.00 on {changed}" in answer and "Gym" not in answer


def test_a_price_change_in_the_last_payment_is_named_but_not_a_bill_that_varies(user):
    _regular(user, "Power company", [52.0, 48.0, 61.0, 55.0, 47.0, 66.0], "Housing & Utilities")
    _regular(user, "Netflix", [10.0] * 5 + [13.0])
    for index in range(6):  # the same price in dollars, at a different rate each month
        amount = 10.0 if index else 12.0
        db.add_expense(user, {"date": date.today() - timedelta(days=30 * index), "description": "Github",
                              "amount": amount, "currency": "USD",
                              "amount_eur": amount * (0.8 + index / 20), "category": "Entertainment"})
    result = try_deterministic(user, "Subscription price increases")
    answer = result["answer"]
    assert result["tool_calls"][0]["result"]["_provenance"]["currency_basis"] == "EUR and USD"
    assert f"Netflix from €10.00 to €13.00 on {date.today()}" in answer
    assert f"Github from 10.00 USD to 12.00 USD on {date.today()}" in answer
    assert "Power" not in answer and "last 12 payments" in answer


def test_unusual_expenses_are_listed(user):
    for index in range(40):
        _spend(user, "Lidl", 10.0 + index % 5, day=date.today() - timedelta(days=3 * index))
    _spend(user, "Lidl", 950.0)
    answer = _answer(user, "Any unusual spending?")
    assert f"{date.today()} Lidl €950.00 (" in answer and "{" not in answer


def test_every_report_has_a_text(user):
    arguments = {"search_transactions": {"query": "Lidl"}, "project_savings": {"goal_name": "Trip"},
                 "budget_runway": {"period_start": date.today().replace(day=1).isoformat()},
                 "loan_scenario": {"principal_eur": 1000, "annual_rate_pct": 5, "term_months": 12,
                                   "extra_monthly_eur": 50},
                 "compare_periods": {"start_a": "2026-02-01", "end_a": "2026-03-01",
                                     "start_b": "2026-01-01", "end_b": "2026-02-01"}}
    month = {"year": date.today().year, "month": date.today().month}
    for tool in TOOLS.keys() - MUTATION_TOOLS:
        args = dict(arguments.get(tool, {}))
        args.update({key: month[key] for key in TOOL_SCHEMAS[tool]["required"] if key in month})
        if tool == "purchase_scenario":
            args["purchase_eur"] = 5
        result, error = _execute_tool(tool, args, user)
        assert error is None, (tool, error)
        text = _deterministic_answer(tool, result)
        assert "{" not in text and "no text for it" not in text, (tool, text)


def test_price_changes_can_be_sent_to_the_page(desktop):
    # Next to a changed price, a stable one had NaN as its narrative, which JSON cannot carry.
    _regular(desktop.user_id, "Netflix", [10.0, 10.0, 10.0, 13.0, 13.0, 13.0])
    _regular(desktop.user_id, "Gym", [20.0] * 6, "Health")
    response = desktop.post("/ask", {"question": "Subscription price increases"})
    assert response.status_code == 200, response.text
    rows = {row["description"]: row for row in response.json()["tool_calls"][0]["result"]["subscriptions"]}
    assert rows["Gym"]["price_change_narrative"] is None
    assert "increased from €10.00 to €13.00" in rows["Netflix"]["price_change_narrative"]
