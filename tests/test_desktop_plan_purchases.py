"""NJO-13 — planned purchases on the desktop Plan page."""

from datetime import date

import pytest

import db
from plan_client import PlanClient, code, new_user, signed_in

TODAY = date.today()
INPUT_KEYS = ("name", "category", "price", "currency", "usage_hours",
              "importance", "status", "notes", "funding_source",
              "funding_goal_ref")


class Plan(PlanClient):
    def page(self):
        return self.client.get(self.url).json()

    def item(self, name="Laptop"):
        return next(i for i in self.items() if i["name"] == name)

    def add(self, **fields):
        name = fields.get("name", "Laptop")
        response = self.send("POST", "", {
            "name": name, "category": "Shopping", "price": 1000.0, **fields})
        assert response.status_code == 200, response.text
        return self.item(name)

    def edit(self, item, **changes):
        return self.send("PATCH", f"/{item['id']}", {
            **{key: item[key] for key in INPUT_KEYS}, **changes},
            rev=item["revision"])

    def act(self, item, action, *, key=None):
        return self.send("POST", f"/{item['id']}/{action}",
                         rev=item["revision"], key=key)

    def expenses(self):
        return db.get_expenses(self.user_id)

    def goal_eur(self, name):
        frame = db.get_savings(self.user_id)
        return frame[frame["goal_name"] == name]["deposited_eur"].sum()


@pytest.fixture()
def plan():
    with signed_in("plan_purchases", "/api/web/v1/plan/purchases", Plan) as client:
        db.add_income(client.user_id, {
            "date": TODAY, "income_type": "Hourly", "hours": 100.0,
            "actual": 5000.0, "actual_eur": 5000.0, "currency": "EUR"})
        yield client


def _deposit(plan, goal, amount):
    db.add_savings(plan.user_id, {
        "goal_name": goal, "date": TODAY, "target_eur": 2000.0,
        "deposited": amount, "currency": "EUR", "deposited_eur": amount,
        "interest_rate": 0.0, "balance_eur": amount, "notes": ""})


def test_create_shows_work_hours_and_prevents_a_duplicate(plan):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 2.0}})
    item = plan.add(currency="USD", usage_hours=30, funding_source="unallocated")
    assert (item["price_eur"], item["work_hours"]) == (500.0, 10.0)
    assert item["quadrant"] == "Quick wins"
    assert item["funding_summary"] == "Funding: unallocated funds"
    assert plan.page()["hourly_rate_source"] == "income"
    again = plan.send("POST", "", {"name": " Laptop ", "category": "Shopping",
                                   "price": 5.0})
    assert again.json()["changed"] is False
    assert len(plan.items()) == 1


def test_a_repeated_create_makes_one_item_and_one_goal(plan):
    body = {"name": "Bike", "category": "Shopping", "price": 800.0,
            "funding_source": "new_goal", "new_goal_name": "Bike fund",
            "new_goal_target_eur": 800.0}
    first = plan.send("POST", "", body, key="same")
    second = plan.send("POST", "", body, key="same")
    assert first.json() == second.json()
    page = plan.page()
    assert [goal["name"] for goal in page["goals"]] == ["Bike fund"]
    assert page["items"][0]["funding_goal_ref"] == page["goals"][0]["ref"]
    assert page["items"][0]["funding_summary"].endswith("€0.00 of €800.00 saved")


def test_a_rejected_goal_leaves_no_item_behind(plan):
    _deposit(plan, "Trip", 100.0)
    clash = plan.send("POST", "", {
        "name": "Bike", "category": "Shopping", "price": 800.0,
        "funding_source": "new_goal", "new_goal_name": "trip"})
    assert code(clash) == (422, "MUTATION_REJECTED")
    missing = plan.send("POST", "", {
        "name": "Bike", "category": "Shopping", "price": 800.0,
        "funding_source": "savings_goal", "funding_goal_ref": "nothing"})
    assert code(missing) == (422, "MUTATION_REJECTED")
    assert plan.items() == []


@pytest.mark.parametrize("fields", [
    {"category": "No such category"}, {"price": 0}, {"price": 1e12},
    {"currency": "XXX"}, {"importance": 6}, {"usage_hours": -1},
    {"name": "  "}, {"status": "bought"}, {"unknown": 1}])
def test_invalid_input_is_rejected(plan, fields):
    response = plan.send("POST", "", {
        "name": "Laptop", "category": "Shopping", "price": 10.0, **fields})
    assert response.status_code == 422
    assert plan.items() == []


def test_edit_replaces_the_fields_and_rejects_a_stale_client(plan):
    item = plan.add()
    assert plan.edit(item, price=1200.0, status="saving",
                     importance=5).status_code == 200
    changed = plan.item()
    assert (changed["price_eur"], changed["status"], changed["importance"]) == (
        1200.0, "saving", 5)
    assert code(plan.edit(item, price=1.0)) == (409, "PLAN_REVISION_CONFLICT")
    assert code(plan.act(item, "buy")) == (409, "PLAN_REVISION_CONFLICT")
    no_revision = plan.send("DELETE", f"/{item['id']}")
    assert code(no_revision) == (428, "PLAN_REVISION_REQUIRED")
    assert plan.item() == changed
    assert plan.expenses().empty


def test_the_eur_value_moves_only_with_the_price(plan):
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 2.0}})
    item = plan.add(currency="USD")
    db.save_settings(plan.user_id, {"currency_rates": {"USD": 4.0}})
    plan.edit(item, notes="Blue")
    item = plan.item()
    assert (item["price_eur"], item["buy_price_eur"]) == (500.0, 250.0)
    # Buying uses the current rates, as the legacy page does.
    plan.act(item, "buy")
    assert plan.expenses()["amount_eur"].tolist() == [250.0]


def test_buy_twice_logs_one_expense_and_refund_reverses_it(plan):
    item = plan.add(status="saving")
    first = plan.act(item, "buy", key="buy")
    second = plan.act(item, "buy", key="buy")
    assert first.status_code == 200, first.text
    assert first.json() == second.json()
    assert code(plan.act(item, "buy")) == (409, "PLAN_REVISION_CONFLICT")
    assert plan.expenses()["amount_eur"].tolist() == [1000.0]
    bought = plan.item()
    assert (bought["status"], bought["work_hours"]) == ("bought", None)
    assert code(plan.act(bought, "buy")) == (422, "MUTATION_REJECTED")
    assert plan.act(bought, "refund").status_code == 200
    assert plan.expenses().empty
    assert plan.item()["status"] == "saving"
    assert code(plan.act(plan.item(), "refund")) == (422, "MUTATION_REJECTED")


def test_buy_from_a_goal_debits_it_and_a_refund_restores_it(plan):
    _deposit(plan, "Laptop fund", 1000.0)
    ref = plan.page()["goals"][0]["ref"]
    item = plan.add(funding_source="savings_goal", funding_goal_ref=ref)
    assert plan.act(item, "buy").status_code == 200
    # The purchase used all the money, so the goal is archived with it.
    assert plan.page()["goals"] == []
    plan.act(plan.item(), "refund")
    assert plan.goal_eur("Laptop fund") == 1000.0
    assert plan.item()["funding_goal_ref"] == ref
    assert plan.act(plan.item(), "buy").status_code == 200


def test_buy_without_enough_money_writes_nothing(plan):
    _deposit(plan, "Laptop fund", 100.0)
    ref = plan.page()["goals"][0]["ref"]
    item = plan.add(funding_source="savings_goal", funding_goal_ref=ref)
    assert code(plan.act(item, "buy", key="k")) == (422, "INSUFFICIENT_FUNDS")
    rich = plan.add(name="House", price=9000.0)
    assert code(plan.act(rich, "buy")) == (422, "INSUFFICIENT_FUNDS")
    assert plan.item() == item
    assert plan.expenses().empty
    # The rejected key stays free: the same click works after a deposit.
    _deposit(plan, "Laptop fund", 900.0)
    assert plan.act(item, "buy", key="k").status_code == 200


def test_funding_changes_and_survives_a_missing_goal(plan):
    _deposit(plan, "Fund", 100.0)
    _deposit(plan, "Fund", 50.0)
    ref = plan.page()["goals"][0]["ref"]
    item = plan.add()
    assert item["funding_source"] is None
    plan.edit(item, funding_source="savings_goal", funding_goal_ref=ref)
    item = plan.item()
    assert "Fund — €150.00" in item["funding_summary"]
    plan.edit(item, funding_source="unallocated", funding_goal_ref=None)
    assert plan.item()["funding_source"] == "unallocated"
    plan.edit(plan.item(), funding_source="savings_goal", funding_goal_ref=ref)
    for row_id in db.get_savings(plan.user_id)["id"]:
        db.soft_delete_savings(plan.user_id, row_id)
    item = plan.item()
    assert "no longer exists" in item["funding_summary"]
    assert plan.edit(item, notes="Still editable").status_code == 200
    assert code(plan.act(plan.item(), "buy")) == (422, "MUTATION_REJECTED")
    plan.edit(plan.item(), funding_source=None, funding_goal_ref=None)
    assert plan.item()["funding_source"] is None


def test_a_bought_item_keeps_its_status_expense_and_funding(plan):
    plan.act(plan.add(), "buy")
    bought = plan.item()
    assert code(plan.edit(bought, status="wishlist")) == (422, "MUTATION_REJECTED")
    assert code(plan.edit(bought, funding_source=None)) == (422, "MUTATION_REJECTED")
    assert plan.edit(bought, name="Old laptop", price=5.0).status_code == 200
    assert plan.expenses()["amount_eur"].tolist() == [1000.0]
    item = plan.item("Old laptop")
    assert plan.send("DELETE", f"/{item['id']}",
                     rev=item["revision"]).status_code == 200
    assert plan.items() == []
    assert plan.expenses()["amount_eur"].tolist() == [1000.0]


def test_reorder_in_a_category(plan):
    first, second = plan.add(name="A"), plan.add(name="B")
    ids = [second["id"], first["id"]]
    body = {"category": "Shopping", "ids": ids}
    order = plan.page()["order_revision"]
    assert plan.send("POST", "/reorder", body, rev=order).status_code == 200
    assert [i["id"] for i in plan.items()] == ids
    assert code(plan.send("POST", "/reorder", body, rev=order)) == (
        409, "PLAN_REVISION_CONFLICT")
    assert code(plan.send("POST", "/reorder", {**body, "ids": ids[:1]},
                          rev=plan.page()["order_revision"])) == (
        422, "MUTATION_REJECTED")


def test_the_matrix_uses_the_median_of_the_open_items(plan):
    plan.add(name="Cheap", price=100.0, usage_hours=40)
    plan.add(name="Dear", price=3000.0, usage_hours=2)
    page = plan.page()
    assert (page["median_work_hours"], page["median_usage_hours"]) == (31.0, 21.0)
    assert {i["name"]: i["quadrant"] for i in page["items"]} == {
        "Cheap": "Quick wins", "Dear": "Reconsider"}


def test_another_user_cannot_touch_the_item(plan):
    other = new_user("plan_purchases_other")
    try:
        purchase_id = db.add_big_purchase(other, {"name": "Theirs", "price": 5.0,
                                                  "price_eur": 5.0})
        for action in ("buy", "refund"):
            response = plan.send("POST", f"/{purchase_id}/{action}", rev="x")
            assert code(response) == (404, "PURCHASE_NOT_FOUND")
        assert len(db.get_big_purchases(other)) == 1
    finally:
        db.delete_user_account(other)
