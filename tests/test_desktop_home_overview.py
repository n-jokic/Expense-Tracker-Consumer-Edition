"""NJO-14 — periods, household view, one-tap logging and saved charts on Home."""

from datetime import date, timedelta

import pytest

import db
from desktop_client import code, signed_in
from domain.periods import Period, custom_period, month_period, quarter_period, year_period
from services import home_queries

COFFEE = {"id": "p1", "label": "Coffee", "amount": 3, "currency": "EUR",
          "category": "Dining Out", "subcategory": "", "description": "Coffee"}
CHART = {"title": "One", "recipe": "category_spending", "visualization": "pie", "limit": 5}


@pytest.mark.parametrize("period, before", [
    (month_period("2026-01"), month_period("2025-12")),
    (quarter_period(2026, 1), quarter_period(2025, 4)),
    (quarter_period(2026, 3), quarter_period(2026, 2)),
    (year_period(2026), year_period(2025)),
    (custom_period(date(2026, 3, 11), date(2026, 3, 21)),
     Period(date(2026, 3, 1), date(2026, 3, 11))),
])
def test_previous_period(period, before):
    assert home_queries.previous_period(period) == before


def bill(desktop, due_day, **values):
    db.add_recurring(desktop.user_id, {
        "description": "Rent", "category": "Housing", "amount": 100.0,
        "currency": "EUR", "amount_eur": 100.0, "due_day": due_day,
        "active": True, **values})
    return str(db.get_recurring(desktop.user_id).iloc[-1]["id"])


def test_upcoming_bills_cross_the_month_end_and_skip_paid_ones(desktop):
    rent = bill(desktop, 31)
    bill(desktop, 3, description="Phone")
    bill(desktop, 20, description="Later")
    bill(desktop, 2, description="Not started", start_month="2026-06")
    today = date(2026, 4, 28)

    def upcoming():
        return [(b["name"], b["due"]) for b in home_queries.upcoming_bills(
            db.get_recurring(desktop.user_id), db.get_expenses(desktop.user_id), today)]

    assert upcoming() == [("Rent", date(2026, 4, 30)), ("Phone", date(2026, 5, 3))]
    desktop.expense("Housing", date=today, amount_eur=100.0, rec_template_id=rent)
    assert upcoming() == [("Phone", date(2026, 5, 3))]


def test_fixed_costs_count_from_the_start_month(desktop):
    bill(desktop, 1)
    bill(desktop, 1, start_month="2026-11")
    bill(desktop, 1, start_month="2027-01")
    bill(desktop, 1, active=False)
    assert home_queries.fixed_costs_this_year(
        db.get_recurring(desktop.user_id), date(2026, 5, 1)) == (1400.0, 3)


@pytest.mark.parametrize("period", [
    "0001", "0001-Q1", "0001-01", "1899-12", "0001-01-01..2026-12-28",
    "1000-01-01..3000-01-01", "0001-01-01..9999-12-30", "1970-01-01..2026-12-28"])
@pytest.mark.parametrize("path", ["/home", "/home/overview", "/home/charts"])
def test_a_period_before_1900_or_over_50_years_is_refused(desktop, path, period):
    response = desktop.send("GET", f"{path}?period={period}")
    assert code(response) == (422, "PERIOD_INVALID")


def test_charts_by_category_include_expenses_without_one(desktop):
    desktop.expense("Groceries", date=date(2026, 3, 5), amount_eur=9.0)
    desktop.expense(None, date=date(2026, 3, 6), amount_eur=2.0)
    desktop.post("/home/panels", CHART)
    view = desktop.get("/home/overview?period=2026-03")
    assert [(c["category"], c["amount_eur"]) for c in desktop.get(
        "/home/charts?period=2026-03")["category_totals"]] == [
        ("Groceries", 9.0), ("Uncategorized", 2.0)]
    assert view["panels"][0]["rows"] == [
        {"label": "Groceries", "amount_eur": 9.0},
        {"label": "Uncategorized", "amount_eur": 2.0}]


def test_overview_follows_the_period(desktop):
    desktop.expense(date=date(2026, 2, 5), amount_eur=40.0)
    desktop.expense(date=date(2026, 3, 5), amount_eur=10.0)
    db.add_income(desktop.user_id, {
        "date": date(2026, 3, 1), "source": "Job", "income_type": "Salary",
        "actual": 200.0, "currency": "EUR", "actual_eur": 200.0})
    db.add_savings(desktop.user_id, {
        "date": date(2026, 3, 2), "goal_name": "Car", "target_eur": 0.0,
        "deposited": 50.0, "currency": "EUR", "deposited_eur": 50.0,
        "interest_rate": 0.0, "notes": ""})
    march = desktop.get("/home/overview?period=2026-03")
    assert (march["income_eur"], march["expenses_eur"], march["previous_expenses_eur"],
            march["saved_eur"], march["after_funding_eur"], march["savings_rate_pct"]) == (
        200, 10, 40, 50, 140, 25)
    assert march["allocation"] == {"unallocated_eur": 100, "received_eur": 200,
                                   "spent_eur": 50, "allocated_eur": 50}
    both = desktop.get("/home/overview?period=2026-02-05..2026-03-05")
    assert both["expenses_eur"] == 50
    kpis = {k["key"]: k["value"] for k in desktop.get("/home?period=2026-Q1")["kpis"]}
    assert (kpis["income"], kpis["expenditure"]) == (200, 50)
    assert not both["in_household"] and both["debt_free_date"] is None


def test_left_to_spend_uses_the_same_budget_as_plan(desktop):
    today = date.today()
    db.add_budget(desktop.user_id, {"year": today.year, "month": today.month,
                                    "category": "Groceries", "subcategory": "", "budgeted_eur": 100.0})
    desktop.expense("Groceries", date=today, amount_eur=30.0)
    desktop.expense("Transport", date=today, amount_eur=20.0)
    # Without an overall budget only the budgeted categories count.
    for overall, budget, spent in ((0.0, 100, 30), (500.0, 500, 50)):
        db.save_settings(desktop.user_id, {"monthly_budget": overall})
        month = desktop.get("/home/overview?period=2020-01")["month_plan"]
        plan = desktop.get("/plan?period=current")
        assert (month["budgets_eur"], month["spent_eur"]) == (budget, spent)
        assert plan["budget_remaining_eur"] == budget - spent


def test_attention_warns_before_the_budget_is_used_up(desktop):
    for category, limit in (("Groceries", 100.0), ("Transport", 10.0)):
        db.add_budget(desktop.user_id, {"year": 2026, "month": 3, "category": category,
                                        "subcategory": "", "budgeted_eur": limit})
    desktop.expense("Groceries", date=date(2026, 3, 5), amount_eur=95.0)
    desktop.expense("Transport", date=date(2026, 3, 5), amount_eur=15.0)
    items = desktop.get("/home?period=2026-03")["attention_items"]
    assert [(i["category"], i["amount_eur"]) for i in items] == [
        ("Transport", 5), ("Groceries", 5)]
    assert items[1]["message"] == "Close to the budget, left to spend"


def test_household_view_pools_the_members(desktop):
    assert code(desktop.client.get("/api/web/v1/home/household")) == (404, "HOUSEHOLD_NOT_FOUND")
    _, invite = db.create_household(desktop.user_id, "Home")
    desktop.expense("Groceries", date=date(2026, 3, 5), amount_eur=10.0)
    with signed_in("desktop_home_other") as other:
        db.join_household(other.user_id, invite)
        other.expense("Travel", date=date(2026, 3, 6), amount_eur=30.0)
        other.expense("Travel", date=date(2026, 4, 6), amount_eur=99.0)
        view = desktop.get("/home/household?period=2026-03")
        assert (view["spending_eur"], view["member_count"]) == (40, 2)
        assert view["category_totals"][0] == {"category": "Travel", "amount_eur": 30}
        assert desktop.get("/home/overview")["in_household"]


def test_one_tap_logs_in_the_currency_of_the_button(desktop):
    rev = desktop.get("/home/presets")["revision"]
    body = {"presets": [{**COFFEE, "currency": "RSD", "amount": 234}]}
    assert code(desktop.post("/home/presets", body)) == (428, "PRESETS_REVISION_REQUIRED")
    first = desktop.post("/home/presets", body, rev=rev, key="k1")
    assert first.status_code == 200, first.text
    assert desktop.post("/home/presets", body, rev=rev, key="k1").json() == first.json()
    assert code(desktop.post("/home/presets", body, rev=rev)) == (409, "PRESETS_REVISION_CONFLICT")

    logged = desktop.post("/home/presets/p1/log", {}, key="tap")
    assert logged.status_code == 200, logged.text
    assert logged.json()["undo_token"]
    desktop.post("/home/presets/p1/log", {}, key="tap")
    assert desktop.post("/home/presets/p1/log", {"amount": 468}).status_code == 200
    rows = db.get_expenses(desktop.user_id)
    assert sorted(rows["amount"]) == [234, 468]
    assert rows["amount_eur"].sum() == pytest.approx(6, rel=0.05)
    assert set(rows["date"].dt.date) == {date.today()}
    assert code(desktop.post("/home/presets/none/log", {})) == (404, "PRESET_NOT_FOUND")


@pytest.mark.parametrize("change", [
    {"category": "Nope"}, {"subcategory": "Nope"}, {"currency": "XXX"},
    {"amount": -1}, {"label": ""}])
def test_invalid_buttons_are_rejected(desktop, change):
    rev = desktop.get("/home/presets")["revision"]
    assert desktop.post("/home/presets", {"presets": [{**COFFEE, **change}]},
                        rev=rev).status_code == 422
    assert [p["id"] for p in desktop.get("/home/presets")["presets"]] == [
        "coffee", "lunch", "transit"]


def test_saved_charts_follow_the_period_and_can_be_moved_and_removed(desktop):
    desktop.expense("Groceries", date=date(2026, 3, 5), amount_eur=10.0)
    saved = desktop.post("/home/panels", CHART, key="add")
    assert saved.status_code == 200, saved.text
    assert desktop.post("/home/panels", CHART, key="add").json() == saved.json()
    assert desktop.post("/home/panels", CHART).json()["changed"] is False
    first = saved.json()["affected_ids"][0]
    second = desktop.post("/home/panels", {
        **CHART, "title": "Two", "recipe": "spending_trend",
        "visualization": "line"}).json()["affected_ids"][0]
    view = desktop.get("/home/overview?period=2026-03")
    assert [p["rows"] for p in view["panels"]] == [
        [{"label": "Groceries", "amount_eur": 10}], [{"label": "2026-03", "amount_eur": 10}]]
    assert desktop.get("/home/overview?period=2026-04")["panels"][0]["rows"] == []

    move, rev = f"/home/panels/{second}/move", view["panels_revision"]
    assert code(desktop.post(move, {"direction": "up"})) == (428, "PANELS_REVISION_REQUIRED")
    done = desktop.post(move, {"direction": "up"}, rev=rev, key="k1")
    assert done.json()["changed"], done.text
    assert desktop.post(move, {"direction": "up"}, rev=rev, key="k1").json() == done.json()
    assert code(desktop.send("DELETE", f"/home/panels/{first}", rev=rev)) == (
        409, "PANELS_REVISION_CONFLICT")
    view = desktop.get("/home/overview")
    assert [p["id"] for p in view["panels"]] == [second, first]
    rev = view["panels_revision"]
    assert not desktop.post(move, {"direction": "up"}, rev=rev).json()["changed"]
    assert desktop.send("DELETE", f"/home/panels/{first}", rev=rev).status_code == 200
    assert code(desktop.send("DELETE", f"/home/panels/{first}", rev=rev)) == (404, "PANEL_NOT_FOUND")
    assert [p["id"] for p in desktop.get("/home/overview")["panels"]] == [second]


@pytest.mark.parametrize("change", [
    {"recipe": "sql"}, {"visualization": "line"}, {"limit": 99},
    {"title": "<b>x</b>"}, {"title": " "}])
def test_only_known_charts_can_be_saved(desktop, change):
    assert code(desktop.post("/home/panels", {**CHART, **change})) == (422, "MUTATION_REJECTED")
    assert desktop.get("/home/overview")["panels"] == []


def test_at_most_eight_charts(desktop):
    for i in range(8):
        assert desktop.post("/home/panels", {**CHART, "title": f"C{i}"}).json()["changed"]
    assert code(desktop.post("/home/panels", CHART)) == (422, "MUTATION_REJECTED")


def test_writes_need_the_csrf_token(desktop):
    desktop.csrf = "wrong"
    for path, body in (("/home/presets", {"presets": [COFFEE]}),
                       ("/home/presets/coffee/log", {}),
                       ("/home/panels", CHART),
                       ("/home/layout", {"part": "dash_recent", "folded": True}),
                       ("/home/panels/x/move", {"direction": "up"})):
        assert code(desktop.post(path, body, rev="x")) == (403, "CSRF_INVALID")


def test_buttons_beyond_the_desktop_limits_can_be_read_and_repaired(desktop):
    db.save_settings(desktop.user_id, {"quick_presets": [
        {**COFFEE, "label": "L" * 90, "description": "D" * 300, "amount": 2_000_000},
        {**COFFEE, "id": "text", "amount": "abc"},
        {**COFFEE, "id": "endless", "amount": "inf"}, "no button"]})
    view = desktop.get("/home/presets")
    (button,) = view["presets"]
    assert (len(button["label"]), len(button["description"])) == (60, 240)
    assert desktop.post("/home/presets/p1/log", {}).status_code == 422
    assert desktop.post("/home/presets", {"presets": [{**button, "amount": 20}]},
                        rev=view["revision"]).status_code == 200
    assert desktop.post("/home/presets/p1/log", {}).status_code == 200


def test_a_folded_part_stays_folded(desktop):
    # A part of the old app stays in the list.
    db.save_settings(desktop.user_id, {"ui_layout": {
        "dashboard": {"collapsed": ["dash_auto_alloc"]}}})
    chart = desktop.post("/home/panels", CHART).json()["affected_ids"][0]
    before = desktop.get("/home/layout")
    body = {"part": f"custom_{chart}", "folded": True}

    assert code(desktop.post("/home/layout", body)) == (428, "LAYOUT_REVISION_REQUIRED")
    assert desktop.post("/home/layout", body, key="f", rev=before["revision"]).json()["changed"]
    assert desktop.post("/home/layout", body, key="f", rev=before["revision"]).json()["changed"]
    after = desktop.get("/home/layout")
    assert after["folded"] == ["dash_auto_alloc", f"custom_{chart}"]
    assert [p["id"] for p in desktop.get("/home/overview")["panels"]] == [chart]

    assert code(desktop.post("/home/layout", {**body, "folded": False},
                             rev=before["revision"])) == (409, "LAYOUT_REVISION_CONFLICT")
    assert code(desktop.post("/home/layout", {"part": "other", "folded": True},
                             rev=after["revision"])) == (404, "PANEL_NOT_FOUND")
    assert desktop.post("/home/layout", {**body, "folded": False},
                        rev=after["revision"]).status_code == 200
    assert desktop.get("/home/layout")["folded"] == ["dash_auto_alloc"]


def test_the_ai_and_model_status(desktop, monkeypatch):
    import llm
    from crypto import encrypt_str

    def status():
        return desktop.get("/home/overview")["intelligence"]

    assert status() == (
        "Deterministic services ready · optional AI provider not configured · "
        "categorizer keyword rules · 10 more labelled expense(s) to train · "
        "forecast fallback · requires 6+ consecutive months with no gaps · "
        "anomaly scan needs 20 expenses")

    for month in (1, 2, 3, 4, 5, 7):
        for day in (1, 2, 3, 4):
            desktop.expense("Travel", date=date(2026, month, day))
    text = status()
    assert "categorizer keyword rules · forecast fallback" in text  # June is missing
    assert text.endswith("anomaly scan ready")
    desktop.expense("Travel", date=date(2026, 6, 1))
    assert "forecast ready" in status()

    db.save_settings(desktop.user_id, {
        "ai_provider": "api", "ai_api_model": "some-model",
        "ai_api_key_enc": encrypt_str("test-key")})
    assert status().startswith("Cloud API model ready (some-model) · ")
    monkeypatch.setattr(llm, "find_bundled_model", lambda: "")
    db.save_settings(desktop.user_id, {"ai_provider": "local", "ai_local_model": ""})
    assert status().startswith("Local Gemma configured but unavailable — Choose a GGUF")
    db.save_settings(desktop.user_id, {"ai_local_model": "missing.gguf"})
    assert status().startswith("Local Gemma unavailable — ")
