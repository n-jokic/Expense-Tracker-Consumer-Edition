"""NJO-14 — edits of savings goals, entries and term deposits on desktop."""

from datetime import date, timedelta

import pytest

import db
import services.finance_queries as fq
from plan_client import PlanClient, code, new_user, signed_in
from services import commands
from services.savings_edit_commands import list_records

TODAY = date.today()
YEAR = timedelta(days=365)


class Savings(PlanClient):
    def income(self, amount=1000.0):
        db.add_income(self.user_id, {
            "date": TODAY, "source": "Salary", "income_type": "Salary",
            "budgeted": amount, "budgeted_eur": amount, "actual": amount,
            "actual_eur": amount, "currency": "EUR", "notes": ""})

    def goal(self, name="Trip", amount=600.0, **fields):
        response = self.send("POST", "/goals", {
            "goal_name": name, "initial_deposit": {"amount": amount}, **fields})
        assert response.status_code == 200, response.text
        return self.goals()[name]

    def goals(self):
        data = self.client.get(self.url + "/goals").json()
        return {goal["goal_name"]: goal for goal in data["goals"]}

    def term(self, amount=400.0, goal="Trip", currency="EUR"):
        response = self.send("POST", "/terms", {
            "goal_name": goal, "name": "CD", "amount": amount,
            "currency": currency, "annual_rate_pct": 3.0,
            "start_date": TODAY.isoformat(),
            "maturity_date": (TODAY + YEAR).isoformat()})
        assert response.status_code == 200, response.text
        return self.terms()[0]

    def terms(self):
        return self.client.get(self.url + "/terms").json()["terms"]

    def edit_term(self, term, *, key=None, **changes):
        keys = ("goal_name", "name", "amount", "currency", "annual_rate",
                "start_date", "maturity_date")
        return self.send("PATCH", f"/terms/{term['id']}",
                         {**{k: term[k] for k in keys}, **changes},
                         rev=term["revision"], key=key)

    def records(self):
        return self.client.get(self.url + "/entries").json()

    def edit_entry(self, entry, *, key=None, **changes):
        keys = ("date", "amount", "currency", "target_eur", "interest_rate",
                "notes")
        return self.send("PATCH", f"/entries/{entry['id']}",
                         {**{k: entry[k] for k in keys}, **changes},
                         rev=entry["revision"], key=key)

    def money(self):
        """Balance per goal, locked principal, unallocated cash."""
        return ({name: goal["balance_eur"] for name, goal in self.goals().items()},
                sum(t["amount_eur"] for t in self.terms() if t["status"] == "active"),
                round(fq.unallocated_funds_eur(self.user_id), 2))


@pytest.fixture()
def savings():
    with signed_in("savings_edits", "/api/web/v1/plan/savings", Savings) as client:
        client.income()
        yield client


def test_goal_edit_sets_target_and_rate_on_every_entry(savings):
    savings.goal(target_amount=100, interest_rate_pct=1)
    savings.send("POST", "/deposit", {"goal_name": "Trip", "amount": 50})
    goal = savings.goals()["Trip"]
    body = {"goal_name": "Trip", "target_eur": 2000, "interest_rate": 2.5}
    first = savings.send("PATCH", "/goals", body, rev=goal["revision"], key="g1")
    assert first.status_code == 200, first.text
    assert savings.send("PATCH", "/goals", body, rev=goal["revision"],
                        key="g1").json() == first.json()
    assert [(e["target_eur"], e["interest_rate"])
            for e in savings.records()["entries"]] == [(2000, 2.5)] * 2
    assert code(savings.send("PATCH", "/goals", body, rev=goal["revision"])) == (
        409, "PLAN_REVISION_CONFLICT")
    assert code(savings.send("PATCH", "/goals", body)) == (
        428, "PLAN_REVISION_REQUIRED")
    cleared = savings.send("PATCH", "/goals", {**body, "target_eur": 0},
                           rev=savings.goals()["Trip"]["revision"])
    assert cleared.status_code == 200
    assert savings.goals()["Trip"]["target_eur"] == 0


def test_goal_keeps_its_target_and_rate_in_the_list_after_a_term(savings):
    savings.goal(target_amount=2000, interest_rate_pct=2)
    savings.term()
    goal = savings.goals()["Trip"]
    assert (goal["target_eur"], goal["interest_rate_pct"]) == (2000, 2)


@pytest.mark.parametrize("amount, balance, words", [
    (550, 50, "150.00 € taken from Trip"),
    (100, 500, "300.00 € returned to Trip"),
    (400, 200, "updated."),
])
def test_term_amount_edit_moves_the_difference(savings, amount, balance, words):
    savings.goal(target_amount=2000, interest_rate_pct=2)
    term = savings.term()
    response = savings.edit_term(term, amount=amount, name="Bond",
                                 annual_rate=4, key="t1")
    assert response.status_code == 200, response.text
    assert words in response.json()["message"]
    assert savings.edit_term(term, amount=amount, name="Bond", annual_rate=4,
                             key="t1").json() == response.json()
    assert savings.money() == ({"Trip": balance}, amount, 400.0)
    edited = savings.terms()[0]
    assert (edited["name"], edited["annual_rate"]) == ("Bond", 4)
    goal = savings.goals()["Trip"]
    assert (goal["target_eur"], goal["interest_rate_pct"]) == (2000, 2)
    # Settling pays the new amount back, so nothing is lost or created.
    assert savings.send("POST", f"/terms/{term['id']}/settle", {}).json()["changed"]
    assert savings.money() == ({"Trip": 600.0}, 0, 400.0)


def test_term_edit_rejections_change_nothing(savings):
    savings.goal()
    term = savings.term()
    before = savings.money()
    assert code(savings.edit_term(term, amount=601)) == (422, "INSUFFICIENT_FUNDS")
    assert code(savings.edit_term(term, name=" ")) == (422, "MUTATION_REJECTED")
    assert code(savings.edit_term(term, maturity_date=term["start_date"])) == (
        422, "MUTATION_REJECTED")
    assert code(savings.edit_term(term, currency="XXX")) == (
        422, "UNSUPPORTED_CURRENCY")
    assert code(savings.edit_term(term, goal_name="Nope")) == (404, "GOAL_NOT_FOUND")
    assert savings.edit_term(term, amount=500).status_code == 200
    assert code(savings.edit_term(term, amount=450)) == (
        409, "PLAN_REVISION_CONFLICT")
    assert savings.money() == ({"Trip": 100.0}, 500, before[2])
    savings.send("POST", f"/terms/{term['id']}/settle", {})
    assert code(savings.edit_term(savings.terms()[0], amount=10)) == (
        422, "MUTATION_REJECTED")


def test_term_can_move_to_another_goal(savings):
    savings.goal()
    savings.goal("House", 300.0)
    term = savings.term()
    assert savings.edit_term(term, goal_name="House", amount=500).status_code == 200
    # The extra 100 comes from the goal that now owns the term.
    assert savings.money() == ({"Trip": 200.0, "House": 200.0}, 500, 100.0)
    savings.send("POST", f"/terms/{term['id']}/settle", {})
    assert savings.money() == ({"Trip": 200.0, "House": 700.0}, 0, 100.0)


def test_term_eur_value_follows_the_rate_only_when_the_amount_changes(savings):
    db.save_settings(savings.user_id, {"currency_rates": {"USD": 2.0}})
    savings.goal()
    term = savings.term(400, currency="USD")
    assert (term["amount"], term["amount_eur"]) == (400, 200)
    db.save_settings(savings.user_id, {"currency_rates": {"USD": 4.0}})
    savings.edit_term(term, name="Renamed")
    assert savings.money()[:2] == ({"Trip": 400.0}, 200)
    savings.edit_term(savings.terms()[0], amount=800, name="Same value")
    assert savings.money()[:2] == ({"Trip": 400.0}, 200)
    savings.edit_term(savings.terms()[0], amount=1200)
    assert savings.money()[:2] == ({"Trip": 300.0}, 300)


def test_entries_of_a_term_edit_are_protected(savings):
    savings.goal()
    savings.edit_term(savings.term(), amount=300)
    credit = next(e for e in savings.records()["entries"] if e["amount"] == 100)
    assert credit["owner"] == "term deposit"
    assert code(savings.send("DELETE", f"/entries/{credit['id']}",
                             rev=credit["revision"])) == (422, "MUTATION_REJECTED")
    assert code(savings.edit_entry(credit, amount=5)) == (422, "MUTATION_REJECTED")
    assert code(savings.edit_entry(credit, notes="x")) == (422, "MUTATION_REJECTED")
    assert savings.edit_entry(credit, target_eur=50).status_code == 200


def test_entry_edit_trash_and_restore(savings):
    savings.goal()
    entry = savings.records()["entries"][0]
    edited = savings.edit_entry(entry, amount=250, notes="fixed", key="e1")
    assert edited.status_code == 200, edited.text
    assert savings.edit_entry(entry, amount=250, notes="fixed",
                              key="e1").json() == edited.json()
    assert code(savings.edit_entry(entry, amount=1)) == (
        409, "PLAN_REVISION_CONFLICT")
    assert savings.money() == ({"Trip": 250.0}, 0, 750.0)
    entry = savings.records()["entries"][0]
    assert (entry["notes"], entry["balance_eur"]) == ("fixed", 250)
    assert savings.send("DELETE", f"/entries/{entry['id']}",
                        rev=entry["revision"]).json()["changed"]
    assert code(savings.edit_entry(entry)) == (404, "SAVINGS_ENTRY_NOT_FOUND")
    data = savings.records()
    assert (data["entries"], len(data["trash"])) == ([], 1)
    assert savings.send("POST", f"/rows/{entry['id']}/restore").json()["changed"]
    assert savings.money() == ({"Trip": 250.0}, 0, 750.0)


def test_entry_currency_edit_converts_once(savings):
    db.save_settings(savings.user_id, {"currency_rates": {"USD": 2.0}})
    savings.goal()
    entry = savings.records()["entries"][0]
    savings.edit_entry(entry, currency="USD")
    entry = savings.records()["entries"][0]
    assert (entry["amount"], entry["currency"], entry["amount_eur"]) == (
        600, "USD", 300)
    db.save_settings(savings.user_id, {"currency_rates": {"USD": 4.0}})
    savings.edit_entry(entry, notes="same money")
    assert savings.records()["entries"][0]["amount_eur"] == 300
    assert code(savings.edit_entry(savings.records()["entries"][0],
                                   amount=9_000_000)) == (422, "MUTATION_REJECTED")


def test_trashed_term_is_listed_and_restorable(savings):
    savings.goal()
    term = savings.term()
    savings.send("POST", f"/terms/{term['id']}/settle", {})
    savings.send("POST", f"/terms/{term['id']}/archive", {})
    assert [t["name"] for t in savings.records()["term_trash"]] == ["CD"]
    assert savings.send("POST", f"/terms/{term['id']}/restore", {}).json()["changed"]
    assert savings.records()["term_trash"] == []


def test_progress_and_interest_are_counted_once_per_goal(savings):
    savings.goal(target_amount=1000, interest_rate_pct=3.65,
                 initial_deposit={"amount": 300, "date": (TODAY - timedelta(99)).isoformat()})
    savings.send("POST", "/deposit", {"goal_name": "Trip", "amount": 100})
    savings.send("POST", "/deposit", {"goal_name": "Trip", "amount": 50})
    goal = savings.records()["goals"][0]
    # 300 € at 0.01 % per day for 99 days, then one day at 450 €.
    assert goal["interest_eur"] == pytest.approx(3.02, abs=0.01)
    assert goal["average_entry_eur"] == 150
    assert (goal["target_eur"], goal["months_to_goal"] > 0) == (1000, True)
    assert date.fromisoformat(goal["projected_date"]) > TODAY


def test_users_cannot_read_or_change_each_other(savings):
    savings.goal()
    term, entry = savings.term(), savings.records()["entries"][-1]
    other = new_user("savings_edits_other")
    try:
        assert list_records(other)["entries"] == []
        db.add_income(other, {"date": TODAY, "source": "S", "income_type": "Salary",
                              "budgeted": 9, "budgeted_eur": 9, "actual": 9,
                              "actual_eur": 9, "currency": "EUR", "notes": ""})
        commands.deposit_to_goal(other, "Own", 5.0)
        foreign = {**list_records(other)["entries"][0], "date": TODAY.isoformat()}
        assert code(savings.edit_entry(foreign, amount=1)) == (
            404, "SAVINGS_ENTRY_NOT_FOUND")
        assert code(savings.send("PATCH", "/goals", {
            "goal_name": "Own", "target_eur": 1, "interest_rate": 0},
            rev="x")) == (404, "GOAL_NOT_FOUND")
    finally:
        db.delete_user_account(other)
    assert savings.edit_term({**term, "id": "nope"}).status_code == 404
    assert savings.edit_entry(entry, notes="mine").status_code == 200
