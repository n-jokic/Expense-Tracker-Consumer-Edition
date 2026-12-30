"""NJO-14 — fun money, own milestones and awards on the desktop."""

from datetime import date

import pytest

import db
import rates
from desktop_client import code, signed_in
from services import daily_jobs, day_rates

GOAL = {"title": "Log one", "metric": "expenses_count", "target": 1, "reward_eur": 20}


def save_fun(desktop, body, **kwargs):
    rev = desktop.get("/rewards")["fun_money"]["revision"]
    return desktop.post("/rewards/fun-money", body, **{"rev": rev, **kwargs})


def test_fun_money_counts_an_own_category(desktop):
    db.upsert_user_category(desktop.user_id, "Board games", [])
    desktop.expense("Board games", date=date.today(), amount_eur=30.0)
    body = {"amount_eur": 100, "categories": ["Board games"]}
    first = save_fun(desktop, body, key="k1")
    assert first.status_code == 200, first.text
    assert save_fun(desktop, body, key="k1").json() == first.json()
    fun = desktop.get("/rewards")["fun_money"]
    assert (fun["base_eur"], fun["categories"], fun["spent_eur"]) == (
        100, ["Board games"], 30)
    db.soft_delete_user_category(desktop.user_id, "Board games")
    assert "Board games" in desktop.get("/rewards")["fun_money"]["category_options"]
    assert save_fun(desktop, {**body, "amount_eur": 0}).status_code == 200


@pytest.mark.parametrize("body, status", [
    ({"amount_eur": 10, "categories": []}, "MUTATION_REJECTED"),
    ({"amount_eur": 10, "categories": ["Nope"]}, "MUTATION_REJECTED"),
    ({"amount_eur": -1, "categories": ["Groceries"]}, "VALIDATION_ERROR"),
])
def test_invalid_fun_money_is_rejected(desktop, body, status):
    assert code(save_fun(desktop, body)) == (422, status)
    assert db.get_settings(desktop.user_id)["fun_money"] == 0


def test_a_stale_fun_money_form_changes_nothing(desktop):
    body = {"amount_eur": 10, "categories": ["Groceries"]}
    old = desktop.get("/rewards")["fun_money"]["revision"]
    assert code(desktop.post("/rewards/fun-money", body)) == (428, "REWARDS_REVISION_REQUIRED")
    assert save_fun(desktop, body).status_code == 200
    assert code(save_fun(desktop, {**body, "amount_eur": 99}, rev=old)) == (
        409, "REWARDS_REVISION_CONFLICT")
    assert db.get_settings(desktop.user_id)["fun_money"] == 10


def test_a_milestone_is_won_once_and_pays_next_month(desktop):
    first = desktop.post("/rewards/milestones", GOAL, key="k1")
    assert first.status_code == 200, first.text
    assert desktop.post("/rewards/milestones", GOAL, key="k1").json() == first.json()
    assert code(desktop.post("/rewards/milestones", GOAL)) == (422, "MUTATION_REJECTED")
    assert desktop.post("/rewards/check").json() == {"awarded": []}

    desktop.expense()
    awarded = desktop.post("/rewards/check").json()["awarded"]
    assert {"Log one", "First Step"} <= {a["title"] for a in awarded}
    total = sum(a["reward_eur"] for a in awarded)
    assert desktop.post("/rewards/check").json() == {"awarded": []}
    rewards = desktop.get("/rewards")
    today = date.today()
    month = f"{today.year + today.month // 12}-{today.month % 12 + 1:02d}"
    assert rewards["fun_money"]["queued_bonuses"] == [{"month": month, "amount_eur": total}]
    assert rewards["custom_milestones"][0]["achieved_at"]
    assert all(b["earned_at"] for b in rewards["badges"] if b["earned"])


def test_the_background_check_awards_too(desktop, monkeypatch):
    monkeypatch.setattr(db, "backup_db", lambda: None)
    monkeypatch.setattr(rates, "fetch_live_rates", lambda: None)
    monkeypatch.setattr(day_rates, "update_history", lambda: None)
    desktop.expense()
    daily_jobs.run_due_jobs()
    assert "first_expense" in db.get_earned_milestone_ids(desktop.user_id)


def test_delete_a_milestone(desktop):
    desktop.post("/rewards/milestones", GOAL)
    item = desktop.get("/rewards")["custom_milestones"][0]
    path = f"/rewards/milestones/{item['id']}"
    assert code(desktop.send("DELETE", path)) == (428, "REWARDS_REVISION_REQUIRED")
    with signed_in("desktop_rewards_other") as other:
        assert code(other.send("DELETE", path, rev=item["revision"])) == (
            404, "MILESTONE_NOT_FOUND")
    first = desktop.send("DELETE", path, rev=item["revision"], key="k1")
    assert first.status_code == 200, first.text
    assert desktop.send("DELETE", path, rev=item["revision"], key="k1").json() == first.json()
    assert desktop.get("/rewards")["custom_milestones"] == []


@pytest.mark.parametrize("change", [
    {"title": "  "}, {"metric": "nope"}, {"target": 0}, {"reward_eur": -1}])
def test_invalid_milestones_are_rejected(desktop, change):
    assert desktop.post("/rewards/milestones", {**GOAL, **change}).status_code == 422
    assert desktop.get("/rewards")["custom_milestones"] == []


def test_writes_need_the_csrf_token(desktop):
    desktop.csrf = "wrong"
    for path, body in (("/rewards/check", None), ("/rewards/milestones", GOAL),
                       ("/rewards/fun-money", {"amount_eur": 1, "categories": ["Groceries"]})):
        assert code(desktop.post(path, body, rev="x")) == (403, "CSRF_INVALID")
