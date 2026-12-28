"""NJO-13 — recurring templates on the desktop Plan page."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

import db
from auth import hash_password
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore

URL = "/api/web/v1/plan/recurring"
TODAY = date.today()


class Plan:
    """The signed-in desktop client of one user."""

    def __init__(self, client: TestClient, user_id: int, csrf: str):
        self.client, self.user_id, self.csrf = client, user_id, csrf

    def send(self, method, path, body=None, *, rev=None, key=None):
        headers = {"X-CSRF-Token": self.csrf}
        if rev is not None:
            headers["If-Match"] = rev
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.client.request(method, URL + path, json=body, headers=headers)

    def items(self):
        return self.client.get(URL).json()["items"]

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
    db.init_db()
    username = "plan_recurring"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    user_id = db.create_user(username, f"{username}@example.test",
                             hash_password("test1234"), username)
    app = create_app(session_store=DesktopSessionStore(startup_secret="s"))
    with TestClient(app) as client:
        client.headers["Origin"] = "http://testserver"
        client.post("/api/web/v1/session/exchange", json={"secret": "s"})
        login = client.post("/api/web/v1/session/login",
                            json={"username": username, "password": "test1234"})
        assert login.status_code == 200, login.text
        yield Plan(client, user_id, login.json()["csrf_token"])
    db.delete_user_account(user_id)


def _code(response):
    return response.status_code, response.json()["error"]["code"]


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


@pytest.mark.parametrize("fields, code", [
    ({"category": "Nope"}, "MUTATION_REJECTED"),
    ({"subcategory": "Nope"}, "MUTATION_REJECTED"),
    ({"currency": "XXX"}, "UNSUPPORTED_CURRENCY"),
    ({"amount": 2_000_000}, "MUTATION_REJECTED"),
    ({"description": "  "}, "MUTATION_REJECTED"),
    ({"due_day": 32}, "VALIDATION_ERROR"),
    ({"start_month": "2026-13"}, "VALIDATION_ERROR"),
])
def test_invalid_template_changes_nothing(plan, fields, code):
    before = db.get_data_revision(plan.user_id)
    response = plan.send("POST", "", {
        "description": "Gym", "category": "Groceries", "amount": 30, **fields})
    assert _code(response) == (422, code)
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
        assert _code(stale) == (409, "PLAN_REVISION_CONFLICT")
        assert _code(plan.send(method, path, body)) == (428, "PLAN_REVISION_REQUIRED")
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
    assert _code(log) == (422, "MUTATION_REJECTED")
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
    assert _code(plan.send("POST", "/reorder", body, rev=revision)) == (
        409, "PLAN_REVISION_CONFLICT")
    fresh = plan.client.get(URL).json()["order_revision"]
    partial = plan.send("POST", "/reorder", {**body, "ids": [first["id"]]}, rev=fresh)
    assert _code(partial) == (422, "MUTATION_REJECTED")


def test_another_users_template_is_not_found(plan):
    username = "plan_recurring_other"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    other = db.create_user(username, f"{username}@example.test",
                           hash_password("test1234"), username)
    try:
        foreign = db.add_recurring(other, {"description": "X", "amount": 1,
                                           "amount_eur": 1, "category": "Groceries"})
        response = plan.send("DELETE", f"/{foreign}", rev="x")
        assert _code(response) == (404, "RECURRING_NOT_FOUND")
    finally:
        db.delete_user_account(other)


def test_writes_need_a_csrf_token(plan):
    plan.csrf = "wrong"
    assert _code(plan.send("POST", "", {"description": "Gym", "category": "Groceries",
                                        "amount": 1})) == (403, "CSRF_INVALID")
