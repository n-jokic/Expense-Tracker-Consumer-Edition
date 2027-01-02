"""NJO-143 — a currency without a rate is never converted 1:1.

Every form and sync refuses such a currency first, so the rows here are written
straight into the database, as an older version could have done."""

from datetime import date

import pytest

import db
import market_data
import services.finance_queries as fq
from desktop_client import code
from domain.money import SUPPORTED_CURRENCIES, find_rate, get_rates, to_display, to_eur
from services.portfolio_commands import CommandError, sell_holding_units
from sync_core import apply_changes, snapshot
from utils import fmt

TODAY = date.today()


def _holding(user_id, **fields):
    return db.add_holding(user_id, {
        "symbol": "7203", "name": "Toyota", "quantity": 10.0, "currency": "JPY",
        "cost_total": 16000.0, "cost_eur": 100.0, "last_price": 2000.0,
        "last_price_date": None, **fields})


def _loan(user_id):
    return db.add_loan(user_id, {
        "name": "Old loan", "principal": 160000.0, "currency": "JPY",
        "principal_eur": 1000.0, "annual_rate": 0.0, "start_date": TODAY,
        "term_months": 10, "payment_day": 1, "status": "active", "notes": ""})


def _purchase(user_id):
    with db.get_session() as session:
        row = db.BigPurchase(user_id=user_id, name="Camera", category="Fun",
                                 price=16000.0, currency="JPY", price_eur=100.0,
                                 status="wishlist")
        session.add(row)
        session.flush()
        return row.id


def test_conversion_without_a_rate_raises():
    rates = get_rates({})
    with pytest.raises(ValueError, match="No exchange rate for JPY"):
        to_eur(10000, "JPY", rates)
    with pytest.raises(ValueError, match="No exchange rate for JPY"):
        to_display(100, "JPY", rates)
    assert find_rate("JPY", rates) is None
    # A row without a currency is in euros, as everywhere in the app.
    assert to_eur(5, "", rates) == to_eur(5, None, rates) == 5
    for currency in SUPPORTED_CURRENCIES:
        assert to_eur(100, currency, rates) == round(100 / rates[currency], 4)


def test_a_display_currency_without_a_rate_shows_euros():
    assert fmt(10, "JPY", get_rates({})) == "€10.00"


def test_portfolio_and_net_worth_use_the_cost_and_mark_the_holding(desktop):
    _holding(desktop.user_id)
    _holding(desktop.user_id, symbol="AAPL", currency="USD", cost_total=108.0)
    db.save_settings(desktop.user_id, {"currency_rates": {"USD": 2.0}})
    expected = {"7203": (100, True), "AAPL": (10000, False)}
    for path in ("/portfolio", "/wealth"):
        assert {row["symbol"]: (row["value_eur"], row["no_rate"])
                for row in desktop.get(path)["holdings"]} == expected
    assert desktop.get("/wealth")["portfolio_eur"] == 10100
    assert fq.get_portfolio_metrics(desktop.user_id)["value"] == 10100
    assert desktop.get("/home/overview")["net_worth_eur"] == (
        desktop.get("/wealth")["net_worth_eur"])


def test_a_holding_with_no_currency_is_in_euros(desktop):
    holding = _holding(desktop.user_id, cost_total=90.0, cost_eur=90.0,
                       quantity=1.0, last_price=95.0)
    with db.get_session() as session:  # the model writes EUR for None
        session.query(db.Holding).filter_by(id=holding).update({"currency": None})
    _holding(desktop.user_id, symbol="AAPL", currency="USD", quantity=1.0,
             last_price=10.8)
    for path in ("/portfolio", "/wealth"):
        assert {row["symbol"]: (round(row["value_eur"], 2), row["no_rate"])
                for row in desktop.get(path)["holdings"]} == {
                    "7203": (95, False), "AAPL": (10, False)}
    assert desktop.get("/wealth")["portfolio_eur"] == 105


def test_price_refresh_saves_no_euro_value_without_a_rate(desktop, monkeypatch):
    monkeypatch.setattr(market_data, "fetch_price", lambda *_a: 2100.0)
    holding = _holding(desktop.user_id)
    response = desktop.post("/portfolio/prices/refresh", {})
    assert response.status_code == 200, response.text
    assert response.json()["message"] == (
        "Updated 1 of 1 prices. No exchange rate for 7203 (JPY), so the totals "
        "use the cost.")
    db.update_holding(desktop.user_id, holding, {"last_price_date": None})
    assert market_data.refresh_prices_if_due(desktop.user_id) == (1, True)
    assert db.get_holding_prices(desktop.user_id).empty
    # An older version saved the price of a day without its EUR value.
    db.add_holding_price(holding, 1900.0)
    page = desktop.get("/portfolio")
    assert page["holdings"][0]["last_price"] == 2100
    assert (page["value_history"], page["history_estimated"]) == ([], False)


def test_a_buy_or_sale_without_a_rate_is_refused(desktop):
    holding = _holding(desktop.user_id)
    buy = desktop.post("/portfolio/buys", {
        "symbol": "6758", "quantity": 1, "total": 10000, "currency": "JPY",
        "trade_date": TODAY.isoformat()})
    assert code(buy) == (422, "MUTATION_REJECTED")
    assert "JPY" in buy.json()["error"]["message"]
    with pytest.raises(CommandError, match="unsupported currency 'JPY'"):
        sell_holding_units(desktop.user_id, holding, 1, 2000)
    assert db.get_income(desktop.user_id).empty


def test_loans_open_and_refuse_a_payment(desktop):
    loan_id = _loan(desktop.user_id)
    [loan] = desktop.get("/plan/loans")["items"]
    assert loan["remaining_eur"] == 1000
    assert (loan["remaining"], loan["expected_payment"]) == (None, None)
    payment = desktop.post(f"/plan/loans/{loan_id}/payments", {
        "amount": 16000, "date": TODAY.isoformat()}, rev=loan["revision"])
    assert code(payment) == (422, "UNSUPPORTED_CURRENCY")
    assert db.get_expenses(desktop.user_id).empty


def test_purchases_and_forecast_open_with_an_unknown_currency(desktop):
    purchase = _purchase(desktop.user_id)
    desktop.expense()
    db.save_settings(desktop.user_id, {
        "salary_amount": 300000.0, "salary_currency": "JPY",
        "salary_active": True, "default_currency": "JPY"})
    page = desktop.get("/plan/purchases")
    [item] = page["items"]
    assert item["buy_price_eur"] is None
    assert page["hourly_rate_source"] == "none"
    bought = desktop.post(f"/plan/purchases/{purchase}/buy", {},
                          rev=item["revision"])
    assert code(bought) == (422, "UNSUPPORTED_CURRENCY")
    for path in ("/insights/overview", "/insights/cycle", "/income",
                 "/income/setup", "/settings", "/bootstrap"):
        desktop.get(path)


def test_income_in_an_unknown_currency_is_refused(desktop):
    db.save_settings(desktop.user_id, {
        "salary_amount": 300000.0, "salary_currency": "JPY", "salary_active": True})
    fixed = desktop.post("/income/entries", {"income_type": "Salary",
                                     "use_fixed_salary": True})
    assert code(fixed) == (422, "MUTATION_REJECTED")
    # Another income does not need the rate of the old salary.
    salary = desktop.post("/income/entries", {"income_type": "Salary", "amount": 2000,
                                      "currency": "EUR"})
    assert salary.status_code in (200, 201), salary.text
    entry = db.add_income(desktop.user_id, {
        "date": TODAY, "source": "Gift", "income_type": "Other",
        "budgeted": 16000.0, "budgeted_eur": 100.0, "actual": 16000.0,
        "actual_eur": 100.0, "currency": "JPY", "notes": ""})
    row = next(row for row in desktop.get("/income")["entries"]
               if row["id"] == entry)
    edit = desktop.send("PATCH", f"/income/entries/{entry}", {"actual": 17000},
                        rev=row["revision"])
    assert code(edit) == (422, "MUTATION_REJECTED")


def test_a_one_tap_button_in_an_unknown_currency_is_refused(desktop):
    db.save_settings(desktop.user_id, {"quick_presets": [{
        "id": "ramen", "label": "Ramen", "amount": 500, "currency": "JPY"}]})
    [preset] = desktop.get("/home/presets")["presets"]
    assert preset["currency"] == "JPY"
    logged = desktop.post("/home/presets/ramen/log", {})
    assert logged.status_code == 422
    assert "JPY" in logged.json()["error"]["message"]
    assert db.get_expenses(desktop.user_id).empty


@pytest.mark.parametrize("table, row, change, eur", [
    ("income", {"date": TODAY, "source": "Gift", "income_type": "Other",
                "budgeted": 1600.0, "budgeted_eur": 10.0, "actual": 1600.0,
                "actual_eur": 10.0, "currency": "JPY"},
     {"actual": 3200, "actual_eur": 20}, "actual_eur"),
    ("expenses", {"date": TODAY, "category": "Groceries", "description": "Tea",
                  "amount": 1600.0, "amount_eur": 10.0, "currency": "JPY"},
     {"amount": 3200, "amount_eur": 20}, "amount_eur"),
    ("trips", {"name": "Kyoto", "envelope_amount": 1600.0, "envelope_eur": 10.0,
               "envelope_currency": "JPY"},
     {"envelope_amount": 3200, "envelope_eur": 20}, "envelope_eur"),
])
def test_a_conflict_on_an_unknown_currency_stays_open(desktop, table, row, change, eur):
    record_id = {"income": db.add_income, "expenses": db.add_expense,
                 "trips": db.add_trip}[table](desktop.user_id, row)
    conflict = db.add_sync_conflict(desktop.user_id, table, record_id, change, {})
    with pytest.raises(ValueError, match="No exchange rate for JPY"):
        db.resolve_sync_conflict_atomic(desktop.user_id, conflict, "device")
    assert [c["id"] for c in db.get_sync_conflicts(desktop.user_id)] == [conflict]
    [saved] = snapshot(desktop.user_id)[0][table]
    assert saved[eur] == 10


@pytest.mark.parametrize("fields", [
    {"envelope_amount": 10000, "envelope_currency": "JPY"},
    {"envelope_currency": "JPY"},
])
def test_sync_refuses_an_unknown_envelope_currency(desktop, fields):
    result = apply_changes(desktop.user_id, [
        {"table": "trips", "id": "trip-jpy", "fields": {"name": "Kyoto", **fields}},
        # The local currency of a trip is only a note, so it can be any code.
        {"table": "trips", "id": "trip-eur", "fields": {
            "name": "Osaka", "envelope_amount": 100, "envelope_currency": "usd",
            "dest_currency": "JPY"}},
        {"table": "trips", "id": "trip-blank", "fields": {
            "name": "Rome", "envelope_amount": 100, "envelope_currency": "  "}}])
    assert [(row["id"], row["error"]) for row in result["failed"]] == [
        ("trip-jpy", "unknown currency JPY")]
    trips = {trip["id"]: trip for trip in snapshot(desktop.user_id)[0]["trips"]}
    assert trips.pop("trip-blank")["envelope_eur"] == 100
    [trip] = trips.values()
    assert (trip["id"], trip["envelope_currency"], trip["dest_currency"]) == (
        "trip-eur", "USD", "JPY")
    assert trip["envelope_eur"] == round(100 / 1.08, 4)


def test_settings_name_the_currencies_with_a_built_in_rate(desktop):
    others = [c for c in SUPPORTED_CURRENCIES if c != "EUR"]
    assert desktop.get("/settings")["default_rates"] == others
    db.save_settings(desktop.user_id, {"currency_rates": {"USD": 1.2, "GBP": 0}})
    assert desktop.get("/settings")["default_rates"] == [
        c for c in others if c != "USD"]
    db.save_settings(desktop.user_id, {
        "currency_rates": ["broken"], "rates_updated_at": db._utcnow()})
    assert desktop.get("/settings")["default_rates"] == others
    # A downloaded rate can be equal to the built-in one.
    db.save_settings(desktop.user_id, {
        "currency_rates": {c: get_rates({})[c] for c in others if c != "BGN"},
        "rates_updated_at": db._utcnow()})
    assert desktop.get("/settings")["default_rates"] == ["BGN"]
