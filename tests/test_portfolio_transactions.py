from datetime import date

import pytest

import db
from auth import hash_password
from services.commands import CommandError
from services.finance_queries import unallocated_funds_eur
from services.portfolio_commands import record_portfolio_buy, sell_holding_units


@pytest.fixture()
def user():
    name = "portfolio_transaction_user"
    db.init_db()
    if db.username_exists(name):
        db.delete_user_account(db.get_user_by_username(name)["id"])
    uid = db.create_user(name, "portfolio-transactions@example.com",
                         hash_password("test1234"), "Portfolio Transactions")
    db.add_income(uid, {
        "date": date(2026, 1, 1), "source": "Opening cash", "income_type": "Other",
        "actual": 5000.0, "actual_eur": 5000.0, "budgeted": 5000.0,
        "budgeted_eur": 5000.0, "currency": "EUR", "notes": "",
    })
    yield uid
    db.delete_user_account(uid)


def test_buy_creates_transaction_lot_projection_and_exact_cash_effect(user):
    before = unallocated_funds_eur(user)
    result = record_portfolio_buy(
        user, symbol="VWCE.DE", name="All World", quantity=4, price=100,
        fees=2, currency="EUR", fx_rate=1, trade_date=date(2026, 2, 1),
        broker="generic", external_id="buy-1", account_ref="main")

    assert result.changed
    holding = db.get_holdings(user).iloc[0]
    assert holding["quantity"] == pytest.approx(4)
    assert holding["cost_eur"] == pytest.approx(402)
    lot = db.get_holding_lots(user, holding["id"]).iloc[0]
    assert lot["cost_eur"] == pytest.approx(402)
    tx = db.get_portfolio_transactions(user).iloc[0]
    assert tx["side"] == "buy"
    assert tx["net_cash_eur"] == pytest.approx(-402)
    assert unallocated_funds_eur(user) - before == pytest.approx(-402)

    retry = record_portfolio_buy(
        user, symbol="VWCE.DE", name="All World", quantity=4, price=100,
        fees=2, currency="EUR", fx_rate=1, trade_date=date(2026, 2, 1),
        broker="generic", external_id="buy-1", account_ref="main")
    assert not retry.changed
    assert len(db.get_portfolio_transactions(user)) == 1


def test_backdated_buy_preserves_newer_holding_quote(user):
    record_portfolio_buy(
        user, symbol="AAPL", quantity=1, price=120, currency="EUR", fx_rate=1,
        trade_date=date(2026, 2, 1), broker="generic", external_id="newer")
    record_portfolio_buy(
        user, symbol="AAPL", quantity=1, price=100, currency="EUR", fx_rate=1,
        trade_date=date(2026, 1, 1), broker="generic", external_id="older")

    holding = db.get_holdings(user).iloc[0]
    assert holding["last_price"] == pytest.approx(120)
    assert holding["last_price_date"].date() == date(2026, 2, 1)


@pytest.mark.parametrize("changes", [
    {"quantity": 2},
    {"price": 101},
    {"fees": 1},
    {"fx_rate": 2},
])
def test_same_dedupe_key_with_changed_payload_is_rejected_atomically(user, changes):
    baseline = dict(
        symbol="AAPL", quantity=1, price=100, fees=0, currency="EUR", fx_rate=1,
        trade_date=date(2026, 1, 1), broker="generic", account_ref="main",
        external_id="conflict-1")
    record_portfolio_buy(user, **baseline)
    before_holding = db.get_holdings(user).iloc[0]
    before_cash = unallocated_funds_eur(user)

    changed = dict(baseline)
    changed.update(changes)
    with pytest.raises(CommandError, match="conflicts"):
        record_portfolio_buy(user, **changed)

    holding = db.get_holdings(user).iloc[0]
    assert len(db.get_portfolio_transactions(user)) == 1
    assert holding["quantity"] == pytest.approx(before_holding["quantity"])
    assert holding["cost_eur"] == pytest.approx(before_holding["cost_eur"])
    assert holding["last_price"] == pytest.approx(before_holding["last_price"])
    assert unallocated_funds_eur(user) == pytest.approx(before_cash)


def test_multiple_buys_keep_trade_level_fx_and_aggregate_projection(user):
    record_portfolio_buy(
        user, symbol="AAPL", quantity=2, price=100, fees=2, currency="USD",
        fx_rate=2, trade_date=date(2026, 1, 1), broker="generic", external_id="a1")
    record_portfolio_buy(
        user, symbol="AAPL", quantity=1, price=120, fees=0, currency="USD",
        fx_rate=1.5, trade_date=date(2026, 2, 1), broker="generic", external_id="a2")

    holding = db.get_holdings(user).iloc[0]
    assert holding["quantity"] == pytest.approx(3)
    assert holding["cost_total"] == pytest.approx(322)
    assert holding["cost_eur"] == pytest.approx(181)
    lots = db.get_holding_lots(user, holding["id"]).sort_values("lot_date")
    assert list(lots["rate_at_buy"]) == pytest.approx([2, 1.5])


def test_sell_records_fifo_evidence_even_after_full_position_closes(user):
    record_portfolio_buy(
        user, symbol="VOO", quantity=2, price=100, currency="EUR", fx_rate=1,
        trade_date=date(2026, 1, 1), broker="generic", external_id="voo-buy")
    holding_id = str(db.get_holdings(user).iloc[0]["id"])
    sell_holding_units(user, holding_id, 2, 105, sell_date=date(2026, 3, 1), tax_rate=0)

    assert db.get_holdings(user).empty
    transactions = db.get_portfolio_transactions(user).sort_values("trade_date")
    assert list(transactions["side"]) == ["buy", "sell"]
    sale = transactions.iloc[-1]
    assert sale["basis_eur"] == pytest.approx(200)
    assert sale["net_cash_eur"] == pytest.approx(210)
    assert sale["lot_allocations"][0]["quantity"] == pytest.approx(2)


def test_manual_sale_records_explicit_withholding_as_evidence(user):
    record_portfolio_buy(
        user, symbol="TAX", quantity=2, price=100, currency="EUR", fx_rate=1,
        trade_date=date(2026, 1, 1), external_id="tax-buy")
    holding_id = str(db.get_holdings(user).iloc[0]["id"])
    before = unallocated_funds_eur(user)
    sell_holding_units(user, holding_id, 1, 105, sell_date=date(2026, 2, 1),
                       withheld_tax_eur=7)
    sale = db.get_portfolio_transactions(user).sort_values("trade_date").iloc[-1]
    assert sale["tax_eur"] == pytest.approx(7)
    assert sale["net_cash_eur"] == pytest.approx(98)
    assert unallocated_funds_eur(user) - before == pytest.approx(98)


def test_same_day_sales_with_different_prices_are_separate_executions(user):
    record_portfolio_buy(
        user, symbol="SAME", quantity=2, price=100, currency="EUR", fx_rate=1,
        trade_date=date(2026, 1, 1), external_id="same-buy")
    holding_id = str(db.get_holdings(user).iloc[0]["id"])

    sell_holding_units(user, holding_id, 1, 100,
                       sell_date=date(2026, 2, 1), tax_rate=0)
    sell_holding_units(user, holding_id, 1, 109,
                       sell_date=date(2026, 2, 1), tax_rate=0)

    sales = db.get_portfolio_transactions(user)
    assert len(sales[sales["side"] == "sell"]) == 2
    assert db.get_holdings(user).empty
