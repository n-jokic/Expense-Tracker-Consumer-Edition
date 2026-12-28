"""Desktop Activity page: full log form, history, trash and restore (NJO-44)."""

import pytest

import db
from plan_client import code, signed_in

EXPENSES = "/expenses"


@pytest.fixture
def activity():
    with signed_in("activity_history", "/api/web/v1/activity") as client:
        db.save_settings(client.user_id, {"currency_rates": {"USD": 2.0}})
        yield client


def add(client, description="Lunch", amount=10.0, **fields):
    body = {"description": description, "amount": amount,
            "category": "Groceries", "date": "2026-08-10", **fields}
    response = client.send("POST", EXPENSES, body)
    assert response.status_code == 200, response.text
    return response.json()["affected_ids"][0]


def history(client, **params):
    response = client.client.get(client.url + "/history", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def names(page):
    return [item["description"] for item in page["items"]]


def test_the_server_converts_a_foreign_amount_and_keeps_all_fields(activity):
    add(activity, "Museum", 30.0, currency="USD", notes="two tickets")
    [row] = history(activity)["items"]
    assert (row["amount"], row["currency"], row["amount_eur"]) == (30.0, "USD", 15.0)
    assert (row["date"], row["notes"]) == ("2026-08-10", "two tickets")


def test_an_expense_without_any_amount_is_rejected(activity):
    response = activity.send("POST", EXPENSES, {"description": "Lunch"})
    assert code(response) == (422, "MUTATION_REJECTED")


def test_a_retry_after_a_rate_change_replays_the_first_result(activity):
    body = {"description": "Museum", "amount": 30.0, "currency": "USD"}
    first = activity.send("POST", EXPENSES, body, key="k1")
    db.save_settings(activity.user_id, {"currency_rates": {"USD": 3.0}})
    assert activity.send("POST", EXPENSES, body, key="k1").json() == first.json()
    assert history(activity)["total"] == 1


def test_a_duplicate_is_rejected_only_when_the_client_asks_for_it(activity):
    add(activity, "Lidl  weekly shop")
    body = {"description": "lidl weekly SHOP", "amount": 10.0,
            "date": "2026-08-10", "reject_duplicate": True}
    assert code(activity.send("POST", EXPENSES, body, key="k1")) == (
        409, "DUPLICATE_EXPENSE")
    assert activity.send("POST", EXPENSES, {**body, "date": "2026-08-11"}
                         ).status_code == 200
    assert activity.send("POST", EXPENSES, {**body, "reject_duplicate": False}
                         ).status_code == 200


def test_recurring_saves_one_linked_template(activity):
    first = add(activity, "Internet", 30.0, currency="USD", recurring=True)
    add(activity, "Internet", 30.0, currency="USD", recurring=True,
        date="2026-09-10")
    templates = db.get_recurring(activity.user_id)
    assert len(templates) == 1
    template = templates.iloc[0]
    assert (template["amount"], template["amount_eur"]) == (30.0, 15.0)
    row = db.get_expenses(activity.user_id).set_index("id").loc[first]
    assert row["recurring"] and row["rec_template_id"] == template["id"]


def test_a_suggestion_is_stored_as_feedback_once(activity):
    body = {"description": "Lunch", "amount": 9.0, "category": "Groceries",
            "suggestion": {"source": "keywords", "category": "Transport",
                           "confidence": 0.7}}
    for _ in range(2):
        assert activity.send("POST", EXPENSES, body, key="k1").status_code == 200
    row = db.get_expenses(activity.user_id).iloc[0]
    assert row["suggest_category"] == "Transport"
    assert not row["suggest_accepted"]
    [event] = db.get_ml_feedback(activity.user_id)
    assert (event["predicted_category"], event["selected_category"]) == (
        "Transport", "Groceries")


def test_history_filters_and_pages_over_all_months(activity):
    add(activity, "Lidl", date="2024-01-05")
    add(activity, "Bus (city)", category="Transport", date="2026-02-05")
    add(activity, "Lidl abroad", currency="USD", date="2026-03-05")
    assert names(history(activity)) == ["Lidl abroad", "Bus (city)", "Lidl"]
    assert names(history(activity, search="lidl")) == ["Lidl abroad", "Lidl"]
    assert names(history(activity, search="(")) == ["Bus (city)"]
    assert names(history(activity, category=["Transport"])) == ["Bus (city)"]
    assert names(history(activity, category=["Transport", "Groceries"],
                         currency=["USD"])) == ["Lidl abroad"]
    page = history(activity, limit=2, offset=2)
    assert (page["total"], page["offset"], names(page)) == (3, 2, ["Lidl"])
    # An offset past the end (the list got shorter) gives the last page.
    assert history(activity, limit=2, offset=40) == page
    assert history(activity, search="nothing")["items"] == []


def test_an_edit_needs_the_current_revision(activity):
    expense_id = add(activity)
    path = f"{EXPENSES}/{expense_id}"
    seen = history(activity)["items"][0]["revision"]
    assert code(activity.send("PATCH", path, {"notes": "x"})) == (
        428, "ACTIVITY_REVISION_REQUIRED")
    edit = {"date": "2026-08-12", "category": "Transport", "subcategory": "",
            "currency": "USD", "notes": "x"}
    saved = activity.send("PATCH", path, edit, rev=seen, key="e1")
    assert saved.status_code == 200, saved.text
    # The retry replays, although the revision is old now.
    assert activity.send("PATCH", path, edit, rev=seen, key="e1"
                         ).json() == saved.json()
    [row] = history(activity)["items"]
    assert (row["date"], row["category"], row["amount"], row["amount_eur"]) == (
        "2026-08-12", "Transport", 10.0, 5.0)
    for method, body in (("PATCH", {"notes": "y"}), ("DELETE", None)):
        assert code(activity.send(method, path, body, rev=seen)) == (
            409, "ACTIVITY_REVISION_CONFLICT")
    assert history(activity)["items"] == [row]


def test_trash_is_all_or_nothing_and_restore_brings_a_row_back(activity):
    for name in ("One", "Two", "Three"):
        add(activity, name)
    items = [{"id": row["id"], "revision": row["revision"]}
             for row in history(activity)["items"]
             if row["description"] != "Three"]
    stale = [items[0], {**items[1], "revision": "old"}]
    assert code(activity.send("POST", f"{EXPENSES}/trash", {"items": stale})) == (
        409, "ACTIVITY_REVISION_CONFLICT")
    assert history(activity)["total"] == 3

    trashed = activity.send("POST", f"{EXPENSES}/trash", {"items": items}, key="t1")
    assert trashed.json()["changed"], trashed.text
    assert activity.send("POST", f"{EXPENSES}/trash", {"items": items}, key="t1"
                         ).json() == trashed.json()
    assert names(history(activity)) == ["Three"]
    deleted = history(activity, deleted=True)
    assert sorted(names(deleted)) == ["One", "Two"]

    row = deleted["items"][0]
    path = f"{EXPENSES}/{row['id']}/restore"
    assert code(activity.send("POST", path)) == (428, "ACTIVITY_REVISION_REQUIRED")
    assert code(activity.send("POST", path, rev="old")) == (
        409, "ACTIVITY_REVISION_CONFLICT")
    assert activity.send("POST", path, rev=row["revision"]).json()["changed"]
    assert history(activity)["total"] == 2
    assert history(activity, deleted=True)["total"] == 1


def test_another_user_cannot_see_or_trash_the_rows(activity):
    add(activity)
    [row] = history(activity)["items"]
    with signed_in("activity_history_other", activity.url) as other:
        assert history(other)["total"] == 0
        body = {"items": [{"id": row["id"], "revision": row["revision"]}]}
        assert code(other.send("POST", f"{EXPENSES}/trash", body)) == (
            422, "MUTATION_REJECTED")
    assert history(activity)["total"] == 1
