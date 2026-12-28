"""research.md L3 — advisor budget proposals apply via ONE audited command.

Covers the server-side command (validation + upsert + revision bump) and the
proposal shape safety.py emits (period pinned at proposal time). All hermetic.
"""

from datetime import date

import pytest

from ai.safety import check_mutation_proposal
from services.commands import CommandError, set_budget
from db import get_budgets, init_db, create_user, delete_user_account, \
    username_exists, get_user_by_username
from auth import hash_password

TEST_USERNAME = "confirm_test_user"
TEST_EMAIL = "confirm_test@example.com"


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"),
                      "Confirm Tester")
    yield uid
    delete_user_account(uid)


def test_set_budget_creates_row_and_revision(test_user):
    res = set_budget(test_user, "Groceries", 250.0)
    assert res.changed is True
    assert isinstance(res.revision, int)
    df = get_budgets(test_user)
    row = df[(df["year"] == date.today().year)
             & (df["month"] == date.today().month)
             & (df["category"] == "Groceries")]
    assert len(row) == 1 and float(row.iloc[0]["budgeted_eur"]) == 250.0


def test_set_budget_upserts_same_scope_once(test_user):
    set_budget(test_user, "Transport", 100.0)
    set_budget(test_user, "Transport", 150.0)
    df = get_budgets(test_user)
    rows = df[(df["category"] == "Transport")
              & (df["year"] == date.today().year)]
    assert len(rows) == 1 and float(rows.iloc[0]["budgeted_eur"]) == 150.0


def test_set_budget_explicit_period(test_user):
    set_budget(test_user, "Dining Out", 80.0, year=2025, month=3)
    df = get_budgets(test_user)
    row = df[(df["year"] == 2025) & (df["month"] == 3)
             & (df["category"] == "Dining Out")]
    assert len(row) == 1


@pytest.mark.parametrize("kwargs", [
    {"category": "Not A Category", "amount_eur": 50.0},
    {"category": "Groceries", "amount_eur": 0.0},
    {"category": "Groceries", "amount_eur": -5.0},
    {"category": "Groceries", "amount_eur": float("nan")},
    {"category": "Groceries", "amount_eur": 2_000_000.0},
    {"category": "Groceries", "amount_eur": 50.0, "month": 13},
])
def test_set_budget_rejects_invalid_input(test_user, kwargs):
    with pytest.raises(CommandError):
        set_budget(test_user, **kwargs)


def test_proposal_pins_current_period_and_fields():
    p = check_mutation_proposal("Set my Groceries budget to 250")
    assert p is not None
    assert p["type"] == "budget_change"
    assert p["category"] == "Groceries"
    assert p["amount_eur"] == pytest.approx(250.0)
    assert p["requires_confirmation"] is True
    today = date.today()
    assert (p["year"], p["month"]) == (today.year, today.month)


def test_non_mutation_questions_get_no_proposal():
    assert check_mutation_proposal("How much did I spend this month?") is None


@pytest.mark.parametrize("text, amount", [
    ("1,200", 1200), ("1.200", 1200), ("1 200", 1200), ("€1,200.50", 1200.5),
    ("1.200,50", 1200.5), ("1,234,567", 1234567), ("350,50", 350.5),
    ("350.5", 350.5), ("350€", 350), ("350 eur", 350), ("350EUR.", 350),
    ("2027", 2027),
])
def test_proposal_reads_the_whole_amount(text, amount):
    p = check_mutation_proposal(f"Set my Dining Out budget to {text}")
    assert (p["type"], p["amount_eur"]) == ("budget_change", amount)


@pytest.mark.parametrize("period, expected", [
    ("", (2026, 12)), ("for this month ", (2026, 12)),
    ("for December ", (2026, 12)), ("for March ", (2027, 3)),
    ("for March 2028 ", (2028, 3)), ("in March for 2028 ", (2028, 3)),
    ("for next month ", (2027, 1)), ("for last month ", (2026, 11)),
])
def test_proposal_reads_the_period(monkeypatch, period, expected):
    import datetime

    class Today(datetime.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 28)

    monkeypatch.setattr(datetime, "date", Today)
    for question in (f"Set my Dining Out budget {period}to 200",
                     f"Set my Dining Out budget to 200 {period}"):
        p = check_mutation_proposal(question)
        assert (p["year"], p["month"], p["amount_eur"]) == (*expected, 200)


@pytest.mark.parametrize("question", [
    "Set my Dining Out budget for 2027 to 200",
    "Set my Dining Out budget for next year to 200",
    "Set my Dining Out budget for March and April to 200",
    "Set my 2028 Dining Out budget for March to 200",
    "Set my Dining Out budget from 100 to 200",
    "Set my Dining Out budget to 2k",
    "Set my Dining Out budget to -50",
    "Set my Dining Out budget to 1,20,300",
    "Set my Dining Out budget to 20000 RSD",
])
def test_unclear_request_is_a_question_and_not_a_proposal(question):
    from ai.orchestrator import try_deterministic

    assert check_mutation_proposal(question)["type"] == "clarification"
    out = try_deterministic(None, question)
    assert out["proposal"] is None and "Please" in out["answer"]


def test_proposal_uses_the_users_own_categories(test_user):
    from ai.orchestrator import try_deterministic
    from db import upsert_user_category

    for name in ("Pets", "Pets & March 2 Trips"):
        upsert_user_category(test_user, name, [])
    for name in ("Pets", "Pets & March 2 Trips"):
        p = try_deterministic(test_user, f"Set my {name} budget to 50")["proposal"]
        assert (p["category"], p["amount_eur"]) == (name, 50)
        assert p["month"] == date.today().month
        set_budget(test_user, category=p["category"], amount_eur=p["amount_eur"],
                   year=p["year"], month=p["month"])


@pytest.mark.parametrize("question, may", [
    ("May I set my groceries budget to 300?", False),
    ("Please may we set the groceries budget to 300", False),
    ("set my groceries budget to 300 for May", True),
    ("set the May groceries budget to 300", True),
    ("set my groceries budget to 300 may 2030", True),
])
def test_may_is_a_month_only_where_it_names_one(question, may):
    """NJO-34"""
    proposal = check_mutation_proposal(question)
    assert proposal["amount_eur"] == 300
    assert proposal["month"] == (5 if may else date.today().month)


def test_may_i_question_uses_the_current_month():
    from ai.router import _extract_month
    today = date(2026, 12, 28)
    assert _extract_month("may i see my spending?", today) == (2026, 12)
    assert _extract_month("may i see my spending in may?", today) == (2026, 5)
