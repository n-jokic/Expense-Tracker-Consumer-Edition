"""NJO-13 — moves between categories, and the arrangement of the category
groups, for recurring templates and planned purchases."""

import pytest

import db
from plan_client import PlanClient, code, signed_in

PLAN = "/api/web/v1/plan"
AREAS = pytest.mark.parametrize("path,area,name_field", [
    ("/recurring", "recurring", "description"),
    ("/purchases", "big_purchases", "name")])


class Plan(PlanClient):
    def page(self, path):
        return self.client.get(self.url + path).json()

    def add(self, path, name_field, name, category, **fields):
        amount = "price" if path == "/purchases" else "amount"
        response = self.send("POST", path, {
            name_field: name, "category": category, amount: 10.0, **fields})
        assert response.status_code == 200, response.text
        return next(i for i in self.page(path)["items"] if i[name_field] == name)

    def reorder(self, path, category, items, *, rev=None, key=None):
        return self.send("POST", path + "/reorder",
                         {"category": category, "ids": [i["id"] for i in items]},
                         rev=rev or self.page(path)["order_revision"], key=key)

    def layout(self, area, order, collapsed=(), *, rev, key=None):
        return self.send("POST", f"/layout/{area}", {
            "group_order": list(order), "collapsed_groups": list(collapsed)},
            rev=rev, key=key)


@pytest.fixture()
def plan():
    with signed_in("plan_layout", PLAN, Plan) as client:
        yield client


@AREAS
def test_an_item_moves_to_a_place_in_another_category(plan, path, area, name_field):
    a = plan.add(path, name_field, "A", "Shopping")
    b = plan.add(path, name_field, "B", "Shopping")
    c = plan.add(path, name_field, "C", "Groceries")
    old = plan.page(path)["order_revision"]
    assert plan.reorder(path, "Shopping", [a, c, b], key="k").status_code == 200
    items = plan.page(path)["items"]
    assert [(i[name_field], i["category"]) for i in items] == [
        ("A", "Shopping"), ("C", "Shopping"), ("B", "Shopping")]
    assert code(plan.reorder(path, "Groceries", [c], rev=old)) == (
        409, "PLAN_REVISION_CONFLICT")


@AREAS
def test_a_wrong_move_changes_nothing(plan, path, area, name_field):
    a = plan.add(path, name_field, "A", "Shopping")
    b = plan.add(path, name_field, "B", "Shopping")
    c = plan.add(path, name_field, "C", "Groceries")
    before = plan.page(path)
    for category, items in (
            ("Shopping", [a, c]),               # B is missing
            ("Shopping", [a, b, c, c]),         # twice
            ("Shopping", [a, b, {"id": "x"}]),  # unknown
            ("No such category", [c])):
        assert code(plan.reorder(path, category, items)) == (
            422, "MUTATION_REJECTED")
    assert plan.page(path) == before


def test_a_moved_template_keeps_only_a_subcategory_that_exists(plan):
    taxonomy = db.effective_taxonomy(plan.user_id)[1]
    source, target = [name for name, subs in taxonomy.items() if subs][:2]
    sub = next(s for s in taxonomy[source] if s not in taxonomy[target])
    item = plan.add("/recurring", "description", "A", source, subcategory=sub)
    plan.reorder("/recurring", target, [item])
    [moved] = plan.page("/recurring")["items"]
    assert (moved["category"], moved["subcategory"]) == (target, "")


def test_a_bought_item_cannot_move(plan):
    db.add_income(plan.user_id, {"actual": 100.0, "actual_eur": 100.0,
                                 "income_type": "Salary", "currency": "EUR"})
    item = plan.add("/purchases", "name", "A", "Shopping")
    bought = plan.send("POST", f"/purchases/{item['id']}/buy", rev=item["revision"])
    assert bought.status_code == 200, bought.text
    assert code(plan.reorder("/purchases", "Groceries", [item])) == (
        422, "MUTATION_REJECTED")


@AREAS
def test_the_layout_is_saved_and_a_stale_window_cannot_replace_it(
        plan, path, area, name_field):
    plan.add(path, name_field, "A", "Shopping")
    plan.add(path, name_field, "B", "Groceries")
    natural = [i["category"] for i in plan.page(path)["items"]]
    turned = natural[::-1]
    rev = plan.page(path)["layout_revision"]
    first = plan.layout(area, turned, turned[:1], rev=rev, key="k")
    assert first.status_code == 200, first.text
    assert plan.layout(area, turned, turned[:1], rev=rev, key="k").json() == first.json()
    page = plan.page(path)
    assert [i["category"] for i in page["items"]] == turned
    assert page["collapsed_groups"] == turned[:1]
    assert code(plan.layout(area, natural, rev=rev)) == (
        409, "PLAN_REVISION_CONFLICT")
    assert code(plan.send("POST", f"/layout/{area}", {
        "group_order": [], "collapsed_groups": []})) == (
        428, "PLAN_REVISION_REQUIRED")
    assert code(plan.layout(area, ["Shopping"] * 2, rev=page["layout_revision"])) == (
        422, "MUTATION_REJECTED")
    assert plan.page(path) == page


def test_the_layout_is_shared_with_the_legacy_page_and_keeps_other_areas(plan):
    from ui.layout_state import load_layout, set_area_ids
    db.save_settings(plan.user_id, {"ui_layout": {"custom_panels": [{"id": "p"}]}})
    set_area_ids(plan.user_id, "recurring", "group_order", ["Shopping", "Groceries"])
    plan.add("/recurring", "description", "A", "Groceries")
    plan.add("/recurring", "description", "B", "Shopping")
    page = plan.page("/recurring")
    assert [i["category"] for i in page["items"]] == ["Shopping", "Groceries"]
    plan.layout("recurring", ["Groceries", "Shopping"], ["Shopping"],
                rev=page["layout_revision"])
    plan.layout("big_purchases", ["Shopping"],
                rev=plan.page("/purchases")["layout_revision"])
    stored = load_layout(plan.user_id)
    assert stored["recurring"] == {"group_order": ["Groceries", "Shopping"],
                                   "collapsed_groups": ["Shopping"]}
    assert stored["custom_panels"] == [{"id": "p"}]


def test_a_malformed_stored_layout_counts_as_empty(plan):
    db.save_settings(plan.user_id, {"ui_layout": {
        "recurring": {"group_order": [1, None], "collapsed_groups": None}}})
    assert plan.page("/recurring")["collapsed_groups"] == []
