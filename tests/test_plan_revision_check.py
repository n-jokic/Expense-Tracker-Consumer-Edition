"""The nine budget and savings actions check the revision that the page
showed (NJO-55): no revision = 428, an old one = 409, and nothing is written."""

from datetime import date, timedelta

import pytest

import db
from tests.desktop_client import code

BUDGET = {"year": 2026, "month": 8, "category": "Groceries", "subcategory": "",
          "amount": 100.0, "currency": "EUR"}
SAVINGS = "/plan/savings"


def _budget(desktop):
    return desktop.get("/plan/budgets?all_months=true")["rows"][0]


def _goal(desktop):
    return desktop.get(f"{SAVINGS}/goals")["goals"][0]


def _records(desktop):
    return desktop.get(f"{SAVINGS}/entries")


def _add(desktop, path, body, **kwargs):
    response = desktop.post(path, body, **kwargs)
    assert response.status_code == 200, response.text


def _deposit(desktop, name="Trip", amount=50.0):
    _add(desktop, f"{SAVINGS}/deposit", {"goal_name": name, "amount": amount})


def _term(desktop):
    _deposit(desktop, amount=500.0)
    start = date.today()
    _add(desktop, f"{SAVINGS}/terms", {
        "goal_name": "Trip", "name": "CD", "amount": 400.0, "currency": "EUR",
        "annual_rate_pct": 3.0, "start_date": start.isoformat(),
        "maturity_date": (start + timedelta(days=365)).isoformat()})
    return desktop.get(f"{SAVINGS}/terms")["terms"][0]


def _change(desktop, model, row_id, **fields):
    """Another client changes the row."""
    with db.get_session() as session:
        row = session.query(model).filter_by(id=row_id).one()
        for name, value in fields.items():
            setattr(row, name, value)


# Each case prepares the data and returns the request, the revision that the
# page shows, and a change that another client makes afterwards.

def upsert_budget(desktop):
    _add(desktop, "/plan/budgets", BUDGET, rev="new")
    row = _budget(desktop)
    return ("POST", "/plan/budgets", {**BUDGET, "amount": 70.0}, row["revision"],
            lambda: _change(desktop, db.Budget, row["id"], budgeted_eur=250.0))


def create_budget(desktop):
    return ("POST", "/plan/budgets", BUDGET, "new",
            lambda: db.add_budget(desktop.user_id, {
                "year": 2026, "month": 8, "category": "Groceries",
                "budgeted_eur": 250.0}))


def delete_budget(desktop):
    _add(desktop, "/plan/budgets", BUDGET, rev="new")
    row = _budget(desktop)
    return ("DELETE", f"/plan/budgets/{row['id']}", None, row["revision"],
            lambda: _change(desktop, db.Budget, row["id"], budgeted_eur=250.0))


def overall_budget(desktop):
    revision = desktop.get("/plan/budgets")["overall_budget_revision"]
    return ("POST", "/plan/budgets/overall", {"amount": 900.0, "currency": "EUR"},
            revision, lambda: db.save_settings(desktop.user_id,
                                               {"monthly_budget": 1200.0}))


def rename_goal(desktop):
    _deposit(desktop)
    return ("POST", f"{SAVINGS}/goals/rename",
            {"old_name": "Trip", "new_name": "Voyage"}, _goal(desktop)["revision"],
            lambda: _deposit(desktop))


def archive_goal(desktop):
    _deposit(desktop)
    entry = _records(desktop)["entries"][0]
    return ("POST", f"{SAVINGS}/goals/archive", {"goal_name": "Trip"},
            _goal(desktop)["revision"],
            lambda: _change(desktop, db.Savings, entry["id"], deposited_eur=80.0))


def restore_row(desktop):
    _deposit(desktop)
    entry = _records(desktop)["entries"][0]
    assert desktop.send("DELETE", f"{SAVINGS}/entries/{entry['id']}",
                        rev=entry["revision"]).status_code == 200
    trashed = _records(desktop)["trash"][0]
    return ("POST", f"{SAVINGS}/rows/{entry['id']}/restore", {},
            trashed["revision"],
            lambda: _change(desktop, db.Savings, entry["id"], deposited_eur=80.0))


def settle_term(desktop):
    term = _term(desktop)
    return ("POST", f"{SAVINGS}/terms/{term['id']}/settle", {}, term["revision"],
            lambda: _change(desktop, db.SavingsAccount, term["id"],
                            annual_rate=9.0))


def archive_term(desktop):
    term = _term(desktop)
    path = f"{SAVINGS}/terms/{term['id']}"
    _add(desktop, f"{path}/settle", {}, rev=term["revision"])
    term = desktop.get(f"{SAVINGS}/terms")["terms"][0]
    return ("POST", f"{path}/archive", {}, term["revision"],
            lambda: _change(desktop, db.SavingsAccount, term["id"], name="Bond"))


def restore_term(desktop):
    _, path, _, revision, _ = archive_term(desktop)
    _add(desktop, path, {}, rev=revision)
    term = _records(desktop)["term_trash"][0]
    return ("POST", path.replace("/archive", "/restore"), {}, term["revision"],
            lambda: _change(desktop, db.SavingsAccount, term["id"], name="Bond"))


@pytest.fixture()
def desktop(desktop):
    """Signed in, with unallocated money for the savings."""
    db.add_income(desktop.user_id, {
        "date": date.today(), "source": "Salary", "income_type": "Salary",
        "budgeted": 1000.0, "budgeted_eur": 1000.0, "actual": 1000.0,
        "actual_eur": 1000.0, "currency": "EUR", "notes": ""})
    return desktop


ACTIONS = [upsert_budget, create_budget, delete_budget, overall_budget,
           rename_goal, archive_goal, restore_row, settle_term, archive_term,
           restore_term]


@pytest.mark.parametrize("action", ACTIONS)
def test_action_needs_the_current_revision(desktop, action):
    method, path, body, revision, change = action(desktop)
    before = db.get_data_revision(desktop.user_id)
    assert code(desktop.send(method, path, body, key="k")) == (
        428, "PLAN_REVISION_REQUIRED")
    change()
    changed = db.get_data_revision(desktop.user_id)
    assert code(desktop.send(method, path, body, rev=revision, key="k")) == (
        409, "PLAN_REVISION_CONFLICT")
    # Nothing was written, and the key is free again.
    assert db.get_data_revision(desktop.user_id) == changed >= before
    assert code(desktop.send(method, path, body, rev=revision, key="k")) == (
        409, "PLAN_REVISION_CONFLICT")


@pytest.mark.parametrize("action", ACTIONS)
def test_action_runs_once_with_the_current_revision(desktop, action):
    method, path, body, revision, _change_elsewhere = action(desktop)
    first = desktop.send(method, path, body, rev=revision, key="k")
    assert first.status_code == 200, first.text
    assert first.json()["changed"] is True
    # The first attempt moved the revision; the same key still replays.
    again = desktop.send(method, path, body, rev=revision, key="k")
    assert (again.status_code, again.json()) == (200, first.json())


def test_a_changed_budget_keeps_the_value_of_the_other_client(desktop):
    method, path, body, revision, change = upsert_budget(desktop)
    change()
    desktop.send(method, path, body, rev=revision)
    assert _budget(desktop)["budgeted_eur"] == 250.0
    fresh = _budget(desktop)["revision"]
    assert desktop.send(method, path, body, rev=fresh).status_code == 200
    assert _budget(desktop)["budgeted_eur"] == 70.0


def test_a_budget_can_be_created_again_after_a_delete(desktop):
    method, path, _, revision, _ = delete_budget(desktop)
    assert desktop.send(method, path, rev=revision).status_code == 200
    _add(desktop, "/plan/budgets", BUDGET, rev="new")
