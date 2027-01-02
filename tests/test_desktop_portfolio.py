"""NJO-14 — portfolio on the desktop Wealth page: buy, sell, remove, broker
import, price refresh and the read model."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import db
import market_data
import services.finance_queries as fq
from plan_client import PlanClient, code, new_user, signed_in
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore

TODAY = date.today()
HEADER = ("external_id,trade_date,side,symbol,name,quantity,price,currency,"
          "fees,tax,fx_rate,account_ref,broker\n")


class Portfolio(PlanClient):
    def read(self):
        response = self.client.get(self.url)
        assert response.status_code == 200, response.text
        return response.json()

    def holding(self, symbol="VWCE"):
        return next((h for h in self.read()["holdings"]
                     if h["symbol"] == symbol), None)

    def buy(self, symbol="VWCE", quantity=10.0, total=1000.0, *, key=None,
            **fields):
        return self.send("POST", "/buys", {
            "symbol": symbol, "quantity": quantity, "total": total,
            "currency": "EUR", "trade_date": TODAY.isoformat(), **fields},
            key=key)

    def sell(self, holding, quantity, price, *, key=None, **fields):
        return self.send("POST", f"/holdings/{holding['id']}/sell", {
            "quantity": quantity, "price": price,
            "sell_date": TODAY.isoformat(), **fields},
            rev=holding["revision"], key=key)

    def load(self, action, content, file_format="generic", *, key=None):
        return self.send("POST", action, {
            "content": content, "format": file_format}, key=key)

    def cash(self):
        return round(fq.unallocated_funds_eur(self.user_id), 2)


@pytest.fixture
def portfolio():
    with signed_in("portfolio_actions_user", "/api/web/v1/portfolio",
                   Portfolio) as client:
        db.add_income(client.user_id, {
            "date": TODAY, "source": "Salary", "income_type": "Salary",
            "budgeted": 5000.0, "budgeted_eur": 5000.0, "actual": 5000.0,
            "actual_eur": 5000.0, "currency": "EUR", "notes": ""})
        yield client


def quotes(monkeypatch, prices):
    monkeypatch.setattr(market_data, "fetch_price", prices.get)


def test_buy_adds_a_lot_and_takes_the_cash_once(portfolio):
    first = portfolio.buy(" vwce ", key="buy-1", name="All-World")
    assert first.status_code == 200, first.text
    assert portfolio.buy(" vwce ", key="buy-1", name="All-World").json() == first.json()
    assert portfolio.buy(total=1100, quantity=10).status_code == 200
    data = portfolio.read()
    [holding] = data["holdings"]
    assert (holding["symbol"], holding["name"], holding["quantity"]) == (
        "VWCE", "All-World", 20)
    assert holding["cost_eur"] == 2100
    assert holding["value_eur"] == pytest.approx(20 * 110)
    assert [lot["cost_eur"] for lot in holding["lots"]] == [1000, 1100]
    assert [trade["net_cash_eur"] for trade in data["trades"]] == [-1100, -1000]
    assert portfolio.cash() == 2900


def test_buy_in_another_currency_uses_the_rate_of_the_user(portfolio):
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 1.25}})
    assert portfolio.buy("AAPL", 4, 500, currency="USD").status_code == 200
    holding = portfolio.holding("AAPL")
    assert (holding["cost_eur"], holding["value_eur"], holding["latest_rate"]) == (
        400, 400, 1.25)
    assert code(portfolio.buy("AAPL", 1, 100)) == (422, "MUTATION_REJECTED")
    assert code(portfolio.buy("X", 1, 1, currency="JPY")) == (
        422, "MUTATION_REJECTED")
    assert portfolio.buy("X", 0, 1).status_code == 422


def test_sell_is_fifo_and_moves_the_net_proceeds_to_cash(portfolio):
    portfolio.buy(quantity=10, total=1000,
                  trade_date=(TODAY - timedelta(30)).isoformat())
    portfolio.buy(quantity=10, total=1100)
    holding = portfolio.holding()
    sale = portfolio.sell(holding, 15, 115, withheld_tax_eur=25, key="sell-1")
    assert sale.status_code == 200, sale.text
    # A retry with the old revision must replay, not fail.
    assert portfolio.sell(holding, 15, 115, withheld_tax_eur=25,
                          key="sell-1").json() == sale.json()
    left = portfolio.holding()
    assert (left["quantity"], left["cost_eur"]) == (5, 550)
    assert [lot["quantity"] for lot in left["lots"]] == [5]
    assert portfolio.cash() == 5000 - 2100 + 15 * 115 - 25
    assert portfolio.read()["trades"][0]["basis_eur"] == 1550


def test_free_shares_are_sold_with_the_latest_rate(portfolio):
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 1.25}})
    db.add_holding(portfolio.user_id, {"symbol": "GIFT", "quantity": 4.0,
                                       "currency": "USD", "last_price": 50.0})
    holding = portfolio.holding("GIFT")
    assert (holding["cost_eur"], holding["value_eur"], holding["latest_rate"]) == (0, 160, 1.25)
    assert portfolio.sell(holding, 1, 50).status_code == 200
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 2}})
    assert portfolio.sell(portfolio.holding("GIFT"), 3, 50, withheld_tax_eur=5).status_code == 200
    assert [(trade["net_cash_eur"], trade["basis_eur"], trade["tax_eur"])
            for trade in portfolio.read()["trades"]] == [(70, 0, 5), (40, 0, 0)]
    assert portfolio.cash() == 5000 + 110
    sales = db.get_income(portfolio.user_id).query("source == 'Investment sale'")
    assert sorted(sales["actual_eur"]) == [40, 70]


@pytest.mark.parametrize("day,eur,note", [
    (TODAY, 400, ""),                      # the latest rate, as the page shows it
    (TODAY - timedelta(20), 250, ""),      # the rate of that day
    (TODAY - timedelta(18), 250, ""),      # a weekend: the last earlier day
    (TODAY - timedelta(21), 400, f" There is no USD exchange rate for {TODAY - timedelta(21)}, "
                                 "so the EUR value uses the latest rate."),
], ids=["today", "earlier day", "weekend", "no rate"])
def test_a_sale_uses_the_exchange_rate_of_its_day(portfolio, day, eur, note):
    """NJO-183: before, the average rate of the buys (1.0) gave 500 EUR on every day."""
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 1.0}})
    portfolio.buy("AAPL", 10, 1000, currency="USD")
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 1.25}})
    with db.get_session() as s:
        s.query(db.DailyRate).delete()
        s.add(db.DailyRate(day=TODAY - timedelta(20), currency="USD", rate=2.0))
    try:
        holding = portfolio.holding("AAPL")
        assert (holding["cost_eur"], holding["value_eur"]) == (1000, 800)
        sale = portfolio.sell(holding, 5, 100, sell_date=day.isoformat())
        assert sale.json()["message"] == (
            "Sold 5 AAPL. The net proceeds are now unallocated cash." + note)
        # The cost of the sold units stays the euros of their buys.
        trade = next(t for t in portfolio.read()["trades"] if t["side"] == "sell")
        assert (trade["net_cash_eur"], trade["basis_eur"]) == (eur, 500)
        [profit] = db.get_income(portfolio.user_id).query("source == 'Investment sale'")["actual_eur"]
        assert profit == eur - 500
        assert portfolio.holding("AAPL")["cost_eur"] == 500
        assert portfolio.cash() == 5000 - 1000 + eur
    finally:
        with db.get_session() as s:
            s.query(db.DailyRate).delete()


def test_a_buy_uses_the_exchange_rate_of_its_day(portfolio):
    """Otherwise a sale on the same day shows a profit that nobody made (NJO-183)."""
    day = (TODAY - timedelta(20)).isoformat()
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 1.25}})
    with db.get_session() as s:
        s.query(db.DailyRate).delete()
        s.add(db.DailyRate(day=TODAY - timedelta(20), currency="USD", rate=1.0))
    try:
        buy = portfolio.buy("AAPL", 10, 1000, currency="USD", trade_date=day)
        assert buy.json()["message"] == "AAPL buy recorded."
        assert portfolio.sell(portfolio.holding("AAPL"), 10, 100, sell_date=day).status_code == 200
        assert portfolio.cash() == 5000
        early = (TODAY - timedelta(21)).isoformat()
        buy = portfolio.buy("AAPL", 10, 1000, currency="USD", trade_date=early)
        assert buy.json()["message"].endswith("so the EUR value uses the latest rate.")
        assert portfolio.holding("AAPL")["cost_eur"] == 800
    finally:
        with db.get_session() as s:
            s.query(db.DailyRate).delete()


def test_a_rounding_rest_of_a_sold_lot_gives_no_exchange_rate(portfolio):
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 1.25}})
    db.add_holding(portfolio.user_id, {
        "symbol": "GIFT", "quantity": 4.0, "currency": "USD", "last_price": 50.0,
        "cost_total": 0.000001, "cost_eur": 0.01})
    assert portfolio.sell(portfolio.holding("GIFT"), 1, 50).status_code == 200
    assert portfolio.cash() == 5000 - 0.01 + 40


def test_two_equal_sales_on_one_day_both_count(portfolio):
    portfolio.buy()
    for _ in range(2):
        assert portfolio.sell(portfolio.holding(), 2, 100).status_code == 200
    assert portfolio.holding()["quantity"] == 6
    assert portfolio.cash() == 4400


def test_a_small_fraction_can_be_sold_completely(portfolio):
    portfolio.buy("BTC", 0.12345678, 1000)
    holding = portfolio.holding("BTC")
    sale = portfolio.sell(holding, holding["quantity"], holding["last_price"])
    assert sale.status_code == 200, sale.text
    assert portfolio.holding("BTC") is None
    assert portfolio.cash() == 5000


def test_rejected_sales_change_nothing(portfolio):
    portfolio.buy()
    holding = portfolio.holding()
    assert code(portfolio.sell(holding, 0.0000005, 100)) == (
        422, "MUTATION_REJECTED")
    assert code(portfolio.sell(holding, 11, 100)) == (422, "MUTATION_REJECTED")
    assert code(portfolio.sell(holding, 1, 150)) == (
        422, "CONFIRMATION_REQUIRED")
    assert code(portfolio.sell(holding, 1, 100, withheld_tax_eur=101)) == (
        422, "MUTATION_REJECTED")
    assert portfolio.holding() == holding
    assert code(portfolio.sell({**holding, "revision": None}, 1, 100)) == (
        428, "PORTFOLIO_REVISION_REQUIRED")
    portfolio.buy()
    assert code(portfolio.sell(holding, 1, 100)) == (
        409, "PORTFOLIO_REVISION_CONFLICT")


def test_remove_releases_the_invested_cash(portfolio):
    portfolio.buy()
    holding = portfolio.holding()
    path = f"/holdings/{holding['id']}"
    assert code(portfolio.send("DELETE", path, rev="old")) == (
        409, "PORTFOLIO_REVISION_CONFLICT")
    assert portfolio.send("DELETE", path, rev=holding["revision"]).status_code == 200
    assert portfolio.read()["holdings"] == []
    assert portfolio.cash() == 5000
    assert len(portfolio.read()["trades"]) == 1
    assert code(portfolio.sell(holding, 1, 100)) == (404, "HOLDING_NOT_FOUND")


def test_refresh_saves_prices_and_one_point_per_day(portfolio, monkeypatch):
    db.save_settings(portfolio.user_id, {"currency_rates": {"USD": 2.0}})
    assert code(portfolio.send("POST", "/prices/refresh")) == (
        422, "MUTATION_REJECTED")
    portfolio.buy()
    portfolio.buy("AAPL", 4, 400, currency="USD")
    quotes(monkeypatch, {})
    assert code(portfolio.send("POST", "/prices/refresh")) == (
        503, "PRICES_UNAVAILABLE")
    quotes(monkeypatch, {"VWCE": 120.0})
    response = portfolio.send("POST", "/prices/refresh")
    assert response.json()["message"] == (
        "Updated 1 of 2 prices. No price found for AAPL.")
    quotes(monkeypatch, {"VWCE": 130.0, "AAPL": 150.0})
    assert portfolio.send("POST", "/prices/refresh").status_code == 200
    data = portfolio.read()
    assert [h["value_eur"] for h in data["holdings"]] == [300, 1300]
    assert data["value_history"] == [
        {"date": TODAY.isoformat(), "value_eur": 1600}]
    assert data["history_estimated"] is False
    # The history keeps the quantity of that day.
    portfolio.sell(portfolio.holding(), 5, 130)
    assert portfolio.read()["value_history"][0]["value_eur"] == 1600


def test_a_price_refresh_keeps_an_open_sale_valid(portfolio, monkeypatch):
    portfolio.buy()
    holding = portfolio.holding()
    quotes(monkeypatch, {"VWCE": 101.0})
    portfolio.send("POST", "/prices/refresh")
    assert portfolio.sell(holding, 1, 101).status_code == 200


def test_sign_in_refreshes_old_prices(portfolio, monkeypatch):
    asked = []
    monkeypatch.setattr(market_data, "maybe_refresh_in_background", asked.append)
    app = create_app(session_store=DesktopSessionStore(startup_secret="s"))
    with TestClient(app) as client:
        client.headers["Origin"] = "http://testserver"
        client.post("/api/web/v1/session/exchange", json={"secret": "s"})
        assert client.post("/api/web/v1/session/login", json={
            "username": "portfolio_actions_user",
            "password": "test1234"}).status_code == 200
    assert asked == [portfolio.user_id]


def test_old_snapshots_are_estimated_and_a_rebuy_starts_a_new_history(portfolio):
    portfolio.buy()
    holding = portfolio.holding()
    db.add_holding_price(holding["id"], 90.0, when=TODAY - timedelta(3))
    data = portfolio.read()
    assert (data["value_history"][0]["value_eur"], data["history_estimated"]) == (
        900, True)
    portfolio.send("DELETE", f"/holdings/{holding['id']}",
                   rev=holding["revision"])
    portfolio.buy()
    assert portfolio.read()["value_history"] == []


DAYS = [TODAY - timedelta(back) for back in range(10, 5, -1)]
AAA = dict(zip(DAYS, (100, 105, 110, 112, 115)))
BBB = dict(zip(DAYS, (100, 100, None, 98, 97)))


def two_holdings(portfolio):
    """10 AAA and 10 BBB with a price on 5 days; BBB has none on day 3."""
    for symbol, prices in (("AAA", AAA), ("BBB", BBB)):
        portfolio.buy(symbol, trade_date=DAYS[0].isoformat())
        holding = portfolio.holding(symbol)
        for day, price in prices.items():
            if price:
                db.add_holding_price(holding["id"], price, when=day,
                                     quantity=10, rate=1)


def history(portfolio):
    return {date.fromisoformat(point["date"]): point["value_eur"]
            for point in portfolio.read()["value_history"]}


EXPECTED = dict(zip(DAYS, (2000, 2050, 2100, 2100, 2120)))


def test_history_keeps_the_last_price_and_the_sold_shares(portfolio):
    two_holdings(portfolio)
    assert history(portfolio) == EXPECTED
    sold = TODAY - timedelta(3)
    portfolio.sell(portfolio.holding("BBB"), 10, 97, sell_date=sold.isoformat())
    # The sale day is a day of its own; AAA keeps its last price there.
    assert history(portfolio) == {**EXPECTED, sold: 1150}
    portfolio.sell(portfolio.holding("AAA"), 10, 105)
    assert history(portfolio) == {**EXPECTED, sold: 1150, TODAY: 0}


def test_history_after_an_imported_full_sale(portfolio):
    two_holdings(portfolio)
    sold = TODAY - timedelta(3)
    assert portfolio.load("/import", HEADER
                          + f"1,{sold},sell,BBB,,10,97,EUR,0,0,,,\n").status_code == 200
    assert portfolio.holding("BBB") is None
    assert history(portfolio) == {**EXPECTED, sold: 1150}


def test_history_counts_nothing_from_a_backdated_full_sale_on(portfolio):
    two_holdings(portfolio)
    portfolio.sell(portfolio.holding("BBB"), 10, 97,
                   sell_date=DAYS[3].isoformat())
    assert list(history(portfolio).values()) == [2000, 2050, 2100, 1120, 1150]


def test_history_uses_the_quantity_of_a_day_without_a_price(portfolio):
    two_holdings(portfolio)
    aaa = portfolio.holding("AAA")["id"]
    after = [TODAY - timedelta(back) for back in (4, 3, 2)]
    for day in after:
        db.add_holding_price(aaa, 115, when=day, quantity=10, rate=1)
    portfolio.sell(portfolio.holding("BBB"), 4, 97, sell_date=after[1].isoformat())
    portfolio.buy("BBB", 2, 194, trade_date=after[2].isoformat())
    assert history(portfolio) == {**EXPECTED, after[0]: 1150 + 970,
                                  after[1]: 1150 + 6 * 97,
                                  after[2]: 1150 + 8 * 97}
    # A full sale and a new buy of the symbol: a second holding.
    before = history(portfolio)
    portfolio.sell(portfolio.holding("BBB"), 8, 97,
                   sell_date=(TODAY - timedelta(1)).isoformat())
    portfolio.buy("BBB", 5, 500)
    db.add_holding_price(portfolio.holding("BBB")["id"], 100, quantity=5, rate=1)
    assert history(portfolio) == {**before, TODAY - timedelta(1): 1150,
                                  TODAY: 1150 + 500}


def test_a_removed_holding_stays_out_of_the_history(portfolio):
    two_holdings(portfolio)
    portfolio.sell(portfolio.holding("BBB"), 4, 97)
    holding = portfolio.holding("BBB")
    assert portfolio.send("DELETE", f"/holdings/{holding['id']}",
                          rev=holding["revision"]).status_code == 200
    assert list(history(portfolio).values()) == [1000, 1050, 1100, 1120, 1150]


def test_a_holding_deleted_on_the_phone_stays_out_of_the_history(portfolio):
    two_holdings(portfolio)
    portfolio.sell(portfolio.holding("BBB"), 4, 97)
    # The phone deletes a holding with zero amounts.
    db.update_holding(portfolio.user_id, portfolio.holding("BBB")["id"], {
        "quantity": 0.0, "cost_total": 0.0, "cost_eur": 0.0,
        "deleted_at": db._utcnow()})
    assert list(history(portfolio).values()) == [1000, 1050, 1100, 1120, 1150]


def test_a_holding_without_a_price_counts_at_its_cost(portfolio):
    portfolio.buy()
    db.add_holding(portfolio.user_id, {
        "symbol": "FUND", "quantity": 5, "currency": "USD",
        "cost_total": 600, "cost_eur": 500})
    assert portfolio.holding("FUND")["value_eur"] == 500
    wealth = portfolio.client.get("/api/web/v1/wealth").json()
    assert wealth["portfolio_eur"] == 1500
    assert [row["value_eur"] for row in wealth["holdings"]] == [500, 1000]
    assert portfolio.read()["value_history"] == []


def test_import_previews_then_commits_all_or_nothing(portfolio):
    trades = (HEADER
              + "1,2026-01-02,buy,MSFT,Microsoft,10,100,EUR,5,0,,,\n"
              + "2,2026-02-02,sell,MSFT,,4,150,EUR,1,10,,,\n"
              + "2,2026-02-02,sell,MSFT,,4,150,EUR,1,10,,,\n")
    preview = portfolio.load("/import/preview", trades).json()
    assert len(preview["accepted"]) == 2
    assert (preview["duplicates"], preview["cash_change_eur"]) == (1, -416)
    before = portfolio.cash()
    result = portfolio.load("/import", trades, key="import-1")
    assert result.json()["message"] == "Imported 2 trades."
    assert portfolio.load("/import", trades, key="import-1").json() == result.json()
    assert portfolio.cash() == before - 416
    assert "Nothing changed" in portfolio.load("/import", trades).json()["message"]
    more = trades + "3,2026-03-02,buy,MSFT,,1,100,EUR,0,0,,,\n"
    assert portfolio.load("/import", more).json()["message"] == (
        "Imported 1 trades. 2 were already imported before.")

    state = portfolio.read()
    oversold = (HEADER + "8,2026-04-01,buy,NEW,,1,10,EUR,0,0,,,\n"
                + "9,2026-04-02,sell,MSFT,,999,100,EUR,0,0,,,\n")
    assert code(portfolio.load("/import", oversold)) == (422, "MUTATION_REJECTED")
    rejected = HEADER + "10,not-a-date,buy,NEW,,1,10,EUR,0,0,,,\n"
    assert portfolio.load("/import/preview", rejected).json()["rejected"] == [
        {"row": 2, "issue": "invalid trade_date"}]
    huge = HEADER + "11,2026-01-02,buy,NEW,,1e300,1e300,EUR,0,0,,,\n"
    assert len(portfolio.load("/import/preview", huge).json()["rejected"]) == 1
    assert code(portfolio.load("/import", rejected)) == (422, "MUTATION_REJECTED")
    assert code(portfolio.load("/import", HEADER)) == (422, "MUTATION_REJECTED")
    assert portfolio.read() == state


def test_import_reads_an_ibkr_file(portfolio):
    content = (
        "Statement,Data,Title,Activity\n"
        "Trades,Header,Asset Category,Currency,Symbol,Date/Time,Quantity,"
        "T. Price,Comm/Fee,Buy/Sell,Trade ID\n"
        'Trades,Data,Stocks,EUR,ASML,"2026-01-02, 10:00:00",2,600,-1,BUY,77\n')
    preview = portfolio.load("/import/preview", content, "ibkr").json()
    assert [row["symbol"] for row in preview["accepted"]] == ["ASML"]
    assert len(preview["unsupported"]) == 1
    assert portfolio.load("/import", content, "ibkr").status_code == 200
    assert portfolio.holding("ASML")["cost_eur"] == 1201


def test_a_far_price_needs_a_confirmation(portfolio):
    portfolio.buy()
    holding = portfolio.holding()
    body = {"quantity": 1, "price": 150, "sell_date": TODAY.isoformat()}
    path = f"/holdings/{holding['id']}/sell"
    refused = portfolio.send("POST", path, body, rev=holding["revision"], key="s")
    assert "last known price 100.0000" in refused.json()["error"]["message"]
    assert portfolio.send("POST", path + "?confirmed=true", body,
                          rev=holding["revision"], key="s").status_code == 200
    assert portfolio.cash() == 4000 + 150


def test_import_skips_a_currency_without_a_rate(portfolio):
    buy = "2026-01-02,buy,{},,{},100,{},0,0,{},,\n"
    rows = "1," + buy.format("7203", 10, "JPY", 160) + "2," + buy.format(
        "MSFT", 1, "EUR", "")
    preview = portfolio.load("/import/preview", HEADER + rows).json()
    assert [row["symbol"] for row in preview["accepted"]] == ["MSFT"]
    assert preview["unsupported"] == [
        {"row": 2, "issue": "currency JPY is not supported"}]
    assert preview["cash_change_eur"] == -100
    assert portfolio.load("/import", HEADER + rows).status_code == 200
    assert [h["symbol"] for h in portfolio.read()["holdings"]] == ["MSFT"]
    # A skipped trade of a symbol that is also imported would leave a wrong
    # quantity, so the file is refused.
    mixed = HEADER + rows + "3," + buy.format("7203", 1, "EUR", "")
    assert len(portfolio.load("/import/preview", mixed).json()["rejected"]) == 1
    assert code(portfolio.load("/import", mixed)) == (422, "MUTATION_REJECTED")


def test_a_long_imported_symbol_does_not_break_the_wealth_page(portfolio):
    row = "1,2026-01-02,buy," + "L" * 60 + ",,1,10,EUR,0,0,,,\n"
    assert portfolio.load("/import", HEADER + row).status_code == 200
    assert portfolio.client.get("/api/web/v1/wealth").status_code == 200


def test_writes_need_csrf_and_the_own_holding(portfolio):
    portfolio.buy()
    other = new_user("portfolio_actions_other")
    try:
        from services.portfolio_commands import record_portfolio_buy
        record_portfolio_buy(other, symbol="VWCE", quantity=1, price=1,
                             trade_date=TODAY)
        foreign = str(db.get_holdings(other).iloc[0]["id"])
        assert len(portfolio.read()["holdings"]) == 1
        for method, path, body in (
                ("DELETE", f"/holdings/{foreign}", None),
                ("POST", f"/holdings/{foreign}/sell", {
                    "quantity": 1, "price": 1, "sell_date": TODAY.isoformat()})):
            assert code(portfolio.send(method, path, body, rev="x")) == (
                404, "HOLDING_NOT_FOUND")
    finally:
        db.delete_user_account(other)
    portfolio.csrf = "wrong"
    assert portfolio.buy().status_code == 403
