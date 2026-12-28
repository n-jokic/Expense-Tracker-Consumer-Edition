"""NJO-14 — account and category settings on the desktop."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

import db
from auth import hash_password, login_user
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore

API = "/api/web/v1"
CATEGORIES = "/settings/categories"


class Desktop:
    """The signed-in desktop client of one user."""

    def __init__(self, client: TestClient, user_id: int, csrf: str):
        self.client, self.user_id, self.csrf = client, user_id, csrf

    def post(self, path, body, *, rev=None, key=None):
        headers = {"X-CSRF-Token": self.csrf}
        if rev is not None:
            headers["If-Match"] = rev
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.client.post(API + path, json=body, headers=headers)

    def change(self, action, body, **kwargs):
        """A category change with the current revision."""
        rev = self.client.get(API + CATEGORIES).json()["revision"]
        return self.post(CATEGORIES + action, body, **{"rev": rev, **kwargs})

    def names(self):
        return [c["name"] for c in
                self.client.get(API + CATEGORIES).json()["categories"]]

    def expense(self, category="Groceries"):
        return db.add_expense(self.user_id, {
            "date": date(2026, 1, 5), "category": category, "subcategory": "",
            "description": "Shop", "amount": 5.0, "currency": "EUR",
            "amount_eur": 5.0})


@pytest.fixture()
def desktop():
    db.init_db()
    username = "desktop_account"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    user_id = db.create_user(username, f"{username}@example.test",
                             hash_password("test1234"), username)
    app = create_app(session_store=DesktopSessionStore(startup_secret="s"))
    with TestClient(app) as client:
        client.headers["Origin"] = "http://testserver"
        client.post(f"{API}/session/exchange", json={"secret": "s"})
        login = client.post(f"{API}/session/login",
                            json={"username": username, "password": "test1234"})
        assert login.status_code == 200, login.text
        yield Desktop(client, user_id, login.json()["csrf_token"])
    db.delete_user_account(user_id)


def _code(response):
    return response.status_code, response.json()["error"]["code"]


# ── Account ───────────────────────────────────────────────────────────────────

def test_password_change_replays_and_keeps_no_password_hash_in_the_claim(desktop):
    body = {"current_password": "test1234", "new_password": "better5678"}
    first = desktop.post("/account/password", body, key="k1")
    assert first.status_code == 200, first.text
    assert desktop.post("/account/password", body, key="k1").json() == first.json()
    assert login_user("desktop_account", "better5678")[0]
    assert not login_user("desktop_account", "test1234")[0]
    other = desktop.post("/account/password",
                         {**body, "new_password": "third91011"}, key="k1")
    assert _code(other) == (409, "IDEMPOTENCY_KEY_REUSED")


@pytest.mark.parametrize("current, new, message", [
    ("wrong", "better5678", "Current password is incorrect."),
    ("test1234", "short1", "Password must be at least 8 characters."),
    ("test1234", "longenough", "Password must contain at least one number."),
])
def test_rejected_password_change_keeps_the_password(desktop, current, new, message):
    response = desktop.post("/account/password", {
        "current_password": current, "new_password": new})
    assert _code(response) == (422, "MUTATION_REJECTED")
    assert response.json()["error"]["message"] == message
    assert login_user("desktop_account", "test1234")[0]


def test_password_change_signs_out_only_the_other_sessions(desktop):
    def sign_in(username, password):
        client = TestClient(desktop.client.app)
        client.headers["Origin"] = "http://testserver"
        client.post(f"{API}/session/exchange", json={"secret": "s"})
        login = client.post(f"{API}/session/login",
                            json={"username": username, "password": password})
        assert login.status_code == 200, login.text
        return client

    other_name = "desktop_account_other"
    if db.username_exists(other_name):
        db.delete_user_account(db.get_user_by_username(other_name)["id"])
    other_id = db.create_user(other_name, f"{other_name}@example.test",
                              hash_password("test1234"), other_name)
    try:
        second = sign_in("desktop_account", "test1234")
        other_user = sign_in(other_name, "test1234")
        rejected = desktop.post("/account/password", {
            "current_password": "wrong", "new_password": "better5678"})
        assert rejected.status_code == 422
        assert second.get(f"{API}/me").status_code == 200

        changed = desktop.post("/account/password", {
            "current_password": "test1234", "new_password": "better5678"})
        assert changed.status_code == 200, changed.text
        assert _code(second.get(f"{API}/me")) == (401, "UNAUTHENTICATED")
        assert desktop.client.get(f"{API}/me").status_code == 200
        assert desktop.change("", {"name": "Coffee"}).status_code == 200
        assert other_user.get(f"{API}/me").status_code == 200
    finally:
        db.delete_user_account(other_id)


def test_sign_out_allows_a_new_sign_in(desktop):
    client = desktop.client
    out = client.delete(f"{API}/session", headers={"X-CSRF-Token": desktop.csrf})
    assert out.json() == {"authenticated": False}
    assert client.get(f"{API}/settings/categories").status_code == 401
    again = client.post(f"{API}/session/login", json={
        "username": "desktop_account", "password": "test1234"})
    assert again.status_code == 200, again.text


def test_delete_account_needs_the_word_and_ends_every_session(desktop):
    desktop.expense()
    assert _code(desktop.post("/account/delete", {"confirm": "delete"})) == (
        422, "VALIDATION_ERROR")
    assert db.username_exists("desktop_account")
    assert desktop.post("/account/delete", {"confirm": "DELETE"}).status_code == 200
    assert not db.username_exists("desktop_account")
    assert db.get_expenses(desktop.user_id).empty
    assert desktop.client.get(f"{API}/session").json()["authenticated"] is False


@pytest.mark.parametrize("path, body", [
    ("/account/password", {"current_password": "test1234", "new_password": "better5678"}),
    ("/account/delete", {"confirm": "DELETE"}),
    (CATEGORIES, {"name": "Coffee"}),
])
def test_writes_need_the_csrf_token(desktop, path, body):
    desktop.csrf = "wrong"
    assert _code(desktop.post(path, body, rev="x")) == (403, "CSRF_INVALID")
    assert login_user("desktop_account", "test1234")[0]


# ── Categories ────────────────────────────────────────────────────────────────

def test_add_edit_and_reorder(desktop):
    added = desktop.change("", {"name": " Coffee ",
                                "subcategories": ["Beans", "Beans", "Cafe"]})
    assert added.status_code == 200, added.text
    assert desktop.names()[-1] == "Coffee"
    expense = desktop.expense("Coffee")
    assert desktop.change("/edit", {"name": "Coffee", "new_name": "Hot drinks",
                                    "subcategories": ["Tea"]}).status_code == 200
    row = db.get_expenses(desktop.user_id).set_index("id").loc[expense]
    assert row["category"] == "Hot drinks"
    names = desktop.names()
    names.insert(0, names.pop())
    assert desktop.change("/reorder", {"names": names}).status_code == 200
    assert desktop.names() == names
    assert db.effective_taxonomy(desktop.user_id)[1]["Hot drinks"] == ["Tea"]


@pytest.mark.parametrize("deleted", [0, 3])
def test_every_change_keeps_the_order(desktop, deleted):
    for name in desktop.names()[:deleted]:
        assert desktop.change("/delete", {"name": name}).status_code == 200
    before = desktop.client.get(API + CATEGORIES).json()["categories"]
    order = [c["name"] for c in before]
    for category in before:  # an edit that changes nothing
        if not category["reserved"]:
            assert desktop.change("/edit", {
                "name": category["name"], "new_name": category["name"],
                "subcategories": category["subcategories"]}).status_code == 200
    assert desktop.client.get(API + CATEGORIES).json()["categories"] == before

    third = before[2]
    desktop.change("/edit", {"name": third["name"], "new_name": "Renamed",
                             "subcategories": third["subcategories"][::-1]})
    desktop.change("", {"name": "Added", "subcategories": ["B", "A"]})
    after = desktop.client.get(API + CATEGORIES).json()["categories"]
    order[2] = "Renamed"
    assert [c["name"] for c in after] == [*order, "Added"]
    assert after[2]["subcategories"] == third["subcategories"][::-1]
    assert after[-1]["subcategories"] == ["B", "A"]


def test_a_used_category_moves_its_data_first(desktop):
    expense = desktop.expense()
    body = {"name": "Groceries"}
    refused = desktop.change("/delete", body)
    assert _code(refused) == (422, "MUTATION_REJECTED")
    assert "Groceries" in desktop.names()
    assert desktop.change("/delete", {**body, "move_to": "Nope"}).status_code == 422
    assert desktop.change("/delete", {**body, "move_to": "Dining Out"}).status_code == 200
    assert "Groceries" not in desktop.names()
    row = db.get_expenses(desktop.user_id).set_index("id").loc[expense]
    assert row["category"] == "Dining Out"


def test_a_budget_clash_moves_nothing(desktop):
    expense = desktop.expense()
    for category in ("Groceries", "Dining Out"):
        db.add_budget(desktop.user_id, {"year": 2026, "month": 1,
                                        "category": category, "budgeted_eur": 100})
    response = desktop.change("/delete", {"name": "Groceries", "move_to": "Dining Out"})
    assert _code(response) == (422, "MUTATION_REJECTED")
    assert "budget for the same month" in response.json()["error"]["message"]
    row = db.get_expenses(desktop.user_id).set_index("id").loc[expense]
    assert row["category"] == "Groceries"


def test_a_removed_name_can_be_used_again(desktop):
    for _ in range(2):
        assert desktop.change("", {"name": "Coffee"}).status_code == 200
        assert "Coffee" in desktop.names()
        assert desktop.change("/delete", {"name": "Coffee"}).status_code == 200
    renamed = desktop.change("/edit", {"name": "Groceries", "new_name": "Coffee",
                                       "subcategories": []})
    assert renamed.status_code == 200, renamed.text
    assert "Coffee" in desktop.names()


def test_a_rename_keeps_the_fun_and_travel_pools(desktop):
    db.save_settings(desktop.user_id, {
        "travel_categories": ["Travel", "Dining Out › Restaurants"]})
    desktop.change("/edit", {"name": "Dining Out", "new_name": "Eating out",
                             "subcategories": ["Restaurants"]})
    settings = db.get_settings(desktop.user_id)
    assert settings["fun_categories"] == ["Entertainment", "Eating out"]
    assert settings["travel_categories"] == ["Travel", "Eating out › Restaurants"]


@pytest.mark.parametrize("action, body", [
    ("", {"name": "Groceries"}),
    ("", {"name": "Uncategorized"}),
    ("/edit", {"name": "Uncategorized", "new_name": "X", "subcategories": []}),
    ("/edit", {"name": "Groceries", "new_name": "Dining Out", "subcategories": []}),
    ("/delete", {"name": "Nope"}),
    ("/reorder", {"names": ["Groceries"]}),
])
def test_invalid_changes_are_rejected(desktop, action, body):
    before = desktop.client.get(API + CATEGORIES).json()
    assert _code(desktop.change(action, body)) == (422, "MUTATION_REJECTED")
    assert desktop.client.get(API + CATEGORIES).json() == before


def test_reserved_category_cannot_be_deleted(desktop):
    desktop.expense("Uncategorized")
    for move_to in (None, "Groceries"):
        response = desktop.change("/delete", {"name": "Uncategorized",
                                              "move_to": move_to})
        assert _code(response) == (422, "MUTATION_REJECTED")


def test_revision_and_replay(desktop):
    assert _code(desktop.post(CATEGORIES, {"name": "Coffee"})) == (
        428, "CATEGORY_REVISION_REQUIRED")
    old = desktop.client.get(API + CATEGORIES).json()["revision"]
    first = desktop.post(CATEGORIES, {"name": "Coffee"}, rev=old, key="k1")
    assert desktop.post(CATEGORIES, {"name": "Coffee"}, rev=old, key="k1"
                        ).json() == first.json()
    assert _code(desktop.post(CATEGORIES, {"name": "Tea"}, rev=old)) == (
        409, "CATEGORY_REVISION_CONFLICT")
    assert "Tea" not in desktop.names()
