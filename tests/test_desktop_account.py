"""NJO-14 — account and category settings on the desktop."""

from collections import defaultdict, deque
from datetime import date

import pytest
from fastapi.testclient import TestClient

import auth
import db
from auth import hash_password, login_user
from desktop_client import API, code as _code

CATEGORIES = "/settings/categories"


def change(desktop, action, body, **kwargs):
    """A category change with the current revision."""
    rev = desktop.get(CATEGORIES)["revision"]
    return desktop.post(CATEGORIES + action, body, **{"rev": rev, **kwargs})


def names(desktop):
    return [c["name"] for c in desktop.get(CATEGORIES)["categories"]]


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
        assert change(desktop, "", {"name": "Coffee"}).status_code == 200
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
    for body in ({"confirm": "delete", "current_password": "test1234"},
                 {"confirm": "DELETE"}):
        assert _code(desktop.post("/account/delete", body)) == (
            422, "VALIDATION_ERROR")
    wrong = desktop.post("/account/delete", {
        "confirm": "DELETE", "current_password": "wrong"})
    assert _code(wrong) == (422, "MUTATION_REJECTED")
    assert db.username_exists("desktop_account")
    assert desktop.post("/account/delete", {
        "confirm": "DELETE", "current_password": "test1234"}).status_code == 200
    assert not db.username_exists("desktop_account")
    assert db.get_expenses(desktop.user_id).empty
    assert desktop.client.get(f"{API}/session").json()["authenticated"] is False


@pytest.mark.parametrize("path, body", [
    ("/account/password", {"new_password": "better5678"}),
    ("/account/delete", {"confirm": "DELETE"}),
])
def test_wrong_passwords_are_limited_like_the_sign_in(
        desktop, monkeypatch, path, body):
    monkeypatch.setattr(auth, "_attempts", defaultdict(deque))
    for _ in range(auth.MAX_ATTEMPTS):
        response = desktop.post(path, {**body, "current_password": "wrong"})
        assert "incorrect" in response.json()["error"]["message"]
    response = desktop.post(path, {**body, "current_password": "test1234"})
    assert response.status_code == 422
    assert "Too many attempts" in response.json()["error"]["message"]
    assert not login_user("desktop_account", "test1234")[0]
    assert db.username_exists("desktop_account")


@pytest.mark.parametrize("path, body", [
    ("/account/password", {"current_password": "test1234", "new_password": "better5678"}),
    ("/account/delete", {"confirm": "DELETE", "current_password": "test1234"}),
    (CATEGORIES, {"name": "Coffee"}),
])
def test_writes_need_the_csrf_token(desktop, path, body):
    desktop.csrf = "wrong"
    assert _code(desktop.post(path, body, rev="x")) == (403, "CSRF_INVALID")
    assert login_user("desktop_account", "test1234")[0]


# ── Categories ────────────────────────────────────────────────────────────────

def test_add_edit_and_reorder(desktop):
    added = change(desktop, "", {"name": " Coffee ",
                                "subcategories": ["Beans", "Beans", "Cafe"]})
    assert added.status_code == 200, added.text
    assert names(desktop)[-1] == "Coffee"
    expense = desktop.expense("Coffee")
    assert change(desktop, "/edit", {"name": "Coffee", "new_name": "Hot drinks",
                                    "subcategories": ["Tea"]}).status_code == 200
    row = db.get_expenses(desktop.user_id).set_index("id").loc[expense]
    assert row["category"] == "Hot drinks"
    order = names(desktop)
    order.insert(0, order.pop())
    assert change(desktop, "/reorder", {"names": order}).status_code == 200
    assert names(desktop) == order
    assert db.effective_taxonomy(desktop.user_id)[1]["Hot drinks"] == ["Tea"]


@pytest.mark.parametrize("deleted", [0, 3])
def test_every_change_keeps_the_order(desktop, deleted):
    for name in names(desktop)[:deleted]:
        assert change(desktop, "/delete", {"name": name}).status_code == 200
    before = desktop.get(CATEGORIES)["categories"]
    order = [c["name"] for c in before]
    for category in before:  # an edit that changes nothing
        if not category["reserved"]:
            assert change(desktop, "/edit", {
                "name": category["name"], "new_name": category["name"],
                "subcategories": category["subcategories"]}).status_code == 200
    assert desktop.get(CATEGORIES)["categories"] == before

    third = before[2]
    change(desktop, "/edit", {"name": third["name"], "new_name": "Renamed",
                             "subcategories": third["subcategories"][::-1]})
    change(desktop, "", {"name": "Added", "subcategories": ["B", "A"]})
    after = desktop.get(CATEGORIES)["categories"]
    order[2] = "Renamed"
    assert [c["name"] for c in after] == [*order, "Added"]
    assert after[2]["subcategories"] == third["subcategories"][::-1]
    assert after[-1]["subcategories"] == ["B", "A"]


def test_a_used_category_moves_its_data_first(desktop):
    expense = desktop.expense()
    body = {"name": "Groceries"}
    refused = change(desktop, "/delete", body)
    assert _code(refused) == (422, "MUTATION_REJECTED")
    assert "Groceries" in names(desktop)
    assert change(desktop, "/delete", {**body, "move_to": "Nope"}).status_code == 422
    assert change(desktop, "/delete", {**body, "move_to": "Dining Out"}).status_code == 200
    assert "Groceries" not in names(desktop)
    row = db.get_expenses(desktop.user_id).set_index("id").loc[expense]
    assert row["category"] == "Dining Out"


def test_a_planned_purchase_counts_as_use(desktop):
    """NJO-38"""
    db.add_big_purchase(desktop.user_id, {"name": "Freezer", "category": "Groceries"})
    body = {"name": "Groceries"}
    assert _code(change(desktop, "/delete", body)) == (422, "MUTATION_REJECTED")
    assert change(desktop, "/delete", {**body, "move_to": "Dining Out"}).status_code == 200
    assert set(db.get_big_purchases(desktop.user_id)["category"]) == {"Dining Out"}


def test_a_budget_clash_moves_nothing(desktop):
    expense = desktop.expense()
    for category in ("Groceries", "Dining Out"):
        db.add_budget(desktop.user_id, {"year": 2026, "month": 1,
                                        "category": category, "budgeted_eur": 100})
    response = change(desktop, "/delete", {"name": "Groceries", "move_to": "Dining Out"})
    assert _code(response) == (422, "MUTATION_REJECTED")
    assert "budget for the same month" in response.json()["error"]["message"]
    row = db.get_expenses(desktop.user_id).set_index("id").loc[expense]
    assert row["category"] == "Groceries"


def test_a_removed_name_can_be_used_again(desktop):
    for _ in range(2):
        assert change(desktop, "", {"name": "Coffee"}).status_code == 200
        assert "Coffee" in names(desktop)
        assert change(desktop, "/delete", {"name": "Coffee"}).status_code == 200
    renamed = change(desktop, "/edit", {"name": "Groceries", "new_name": "Coffee",
                                       "subcategories": []})
    assert renamed.status_code == 200, renamed.text
    assert "Coffee" in names(desktop)


def test_a_rename_keeps_the_fun_and_travel_pools(desktop):
    db.save_settings(desktop.user_id, {
        "travel_categories": ["Travel", "Dining Out › Restaurants"]})
    change(desktop, "/edit", {"name": "Dining Out", "new_name": "Eating out",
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
    before = desktop.get(CATEGORIES)
    assert _code(change(desktop, action, body)) == (422, "MUTATION_REJECTED")
    assert desktop.get(CATEGORIES) == before


def test_reserved_category_cannot_be_deleted(desktop):
    desktop.expense("Uncategorized")
    for move_to in (None, "Groceries"):
        response = change(desktop, "/delete", {"name": "Uncategorized",
                                              "move_to": move_to})
        assert _code(response) == (422, "MUTATION_REJECTED")


def test_revision_and_replay(desktop):
    assert _code(desktop.post(CATEGORIES, {"name": "Coffee"})) == (
        428, "CATEGORY_REVISION_REQUIRED")
    old = desktop.get(CATEGORIES)["revision"]
    first = desktop.post(CATEGORIES, {"name": "Coffee"}, rev=old, key="k1")
    assert desktop.post(CATEGORIES, {"name": "Coffee"}, rev=old, key="k1"
                        ).json() == first.json()
    assert _code(desktop.post(CATEGORIES, {"name": "Tea"}, rev=old)) == (
        409, "CATEGORY_REVISION_CONFLICT")
    assert "Tea" not in names(desktop)
