"""services/portfolio_actions.py — portfolio reads and writes for the desktop
Wealth page (NJO-14): buy, sell, remove, broker import and price refresh.

The FIFO and import rules stay in portfolio_commands.py and
portfolio_import.py. Every write here goes through ``run_plan_command``."""

from __future__ import annotations

import csv
import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

from domain.money import find_rate
from services.day_rates import latest_rate_note, rates_of_day
from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, rejected, run_plan_command,
                                    user_rates)
from services.portfolio_commands import (LOT_EPS, record_portfolio_buy,
                                         sell_holding_units)
from services.portfolio_import import (PreviewResult, commit_portfolio_import,
                                       preview_portfolio_csv)


def _holding_revision(row) -> str:
    """Digest of a holding without its quote: a price refresh, which can run
    in the background, must not make an open sale form out of date."""
    return canonical_request_hash({
        name: getattr(row, name) for name in
        ("id", "symbol", "name", "quantity", "currency", "cost_total",
         "cost_eur")})


def _live_holding(session, user_id: int, holding_id: str, if_match: str | None):
    from db import Holding

    holding = (session.query(Holding)
               .filter(Holding.id == holding_id,
                       Holding.user_id == int(user_id),
                       Holding.deleted_at.is_(None)).first())
    if holding is None:
        raise PlanCommandError(404, "HOLDING_NOT_FOUND", "Holding not found.")
    check_revision(if_match, _holding_revision(holding), "PORTFOLIO")
    return holding


def portfolio(user_id: int) -> dict:
    """Open holdings with their lots, all trades, and the value per day."""
    from db import (Holding, HoldingLot, HoldingPrice, PortfolioTransaction,
                    get_session)

    rates = user_rates(user_id)
    with get_session() as session:
        rows = (session.query(Holding)
                .filter(Holding.user_id == int(user_id),
                        Holding.deleted_at.is_(None))
                .order_by(Holding.symbol).all())
        holdings = {}
        for row in rows:
            quantity = float(row.quantity or 0.0)
            price = float(row.last_price or 0.0)
            rate = find_rate(row.currency, rates)
            holdings[row.id] = {
                "id": row.id, "symbol": row.symbol or "", "name": row.name or "",
                "quantity": quantity, "currency": row.currency or "EUR",
                "cost_eur": float(row.cost_eur or 0.0), "last_price": price,
                "last_price_date": (row.last_price_date.date()
                                    if row.last_price_date else None),
                "value_eur": (quantity * price / rate if price > 0 and rate
                              else float(row.cost_eur or 0.0)),
                "no_rate": rate is None,
                "latest_rate": rate, "lots": [],
                "revision": _holding_revision(row)}
        lots = (session.query(HoldingLot)
                .filter(HoldingLot.user_id == int(user_id),
                        HoldingLot.quantity > 1e-9)
                .order_by(HoldingLot.lot_date.asc().nullslast(),
                          HoldingLot.created_at).all())
        for lot in lots:
            if lot.holding_id in holdings:
                holdings[lot.holding_id]["lots"].append({
                    "date": lot.lot_date, "quantity": float(lot.quantity),
                    "cost_eur": float(lot.cost_eur or 0.0),
                    "rate": float(lot.rate_at_buy or 1.0)})

        trade_rows = (session.query(PortfolioTransaction)
                      .filter(PortfolioTransaction.user_id == int(user_id))
                      .order_by(PortfolioTransaction.trade_date.desc(),
                                PortfolioTransaction.created_at.desc()).all())
        sold_on: dict[str, date] = {}
        for trade in trade_rows:
            if trade.side == "sell":
                sold_on.setdefault(trade.holding_id, trade.trade_date)
        # Only a full sale deletes the lots. A holding that the user removed
        # keeps them, and stays out of the history.
        sold = (session.query(Holding)
                .filter(Holding.user_id == int(user_id),
                        Holding.deleted_at.is_not(None),
                        Holding.id.in_(list(sold_on)),
                        ~session.query(HoldingLot.id)
                        .filter(HoldingLot.holding_id == Holding.id).exists())
                .all())
        sold_ids = {row.id for row in sold}
        no_rate = {row.id for row in [*rows, *sold]
                   if find_rate(row.currency, rates) is None}
        snapshots: dict[str, dict[date, HoldingPrice]] = {}
        for snapshot in (session.query(HoldingPrice)
                         .filter(HoldingPrice.holding_id.in_(
                             [*holdings, *sold_ids]))):
            if snapshot.holding_id in no_rate and not (
                    (snapshot.value_eur or 0.0) > 0 and snapshot.quantity):
                continue  # the EUR value of this day is unknown
            snapshots.setdefault(snapshot.holding_id, {})[snapshot.date] = snapshot
        days = {day for prices in snapshots.values() for day in prices}
        days |= {sold_on[id] for id in snapshots if id in sold_ids}
        values = dict.fromkeys(sorted(days), 0.0)

        # A day without a price uses the last known price and the quantity of
        # that day. A snapshot without its own EUR value is estimated with the
        # exchange rate of today.
        estimated = False
        for row in [*rows, *sold]:
            prices = snapshots.get(row.id, {})
            changes = [(trade.trade_date, trade.quantity if trade.side == "buy"
                        else -trade.quantity)
                       for trade in trade_rows if trade.holding_id == row.id]
            unit_value = priced_quantity = None
            for day in values:
                if row.id in sold_ids and day >= sold_on[row.id]:
                    break
                snapshot = prices.get(day)
                if snapshot is None and unit_value is None:
                    continue
                quantity = float(row.quantity or 0.0) - sum(
                    change for traded, change in changes if traded > day)
                if quantity <= LOT_EPS:
                    # The trades do not explain a position that has a price.
                    quantity = priced_quantity or float(row.quantity or 0.0)
                if snapshot is not None:
                    if (snapshot.value_eur or 0.0) > 0 and snapshot.quantity:
                        quantity = float(snapshot.quantity)
                        unit_value = float(snapshot.value_eur) / quantity
                    else:
                        unit_value = (float(snapshot.price or 0.0)
                                      / find_rate(row.currency, rates))
                        estimated = True
                    priced_quantity = quantity
                values[day] += quantity * unit_value

        trades = [{
            "id": row.id, "date": row.trade_date, "side": row.side,
            "symbol": row.symbol, "quantity": float(row.quantity or 0.0),
            "price": float(row.price or 0.0), "currency": row.currency or "EUR",
            "fees_eur": float(row.fees_eur or 0.0),
            "tax_eur": float(row.tax_eur or 0.0),
            "net_cash_eur": float(row.net_cash_eur or 0.0),
            "basis_eur": float(row.basis_eur or 0.0),
            "broker": row.broker or "", "external_id": row.external_id,
        } for row in trade_rows]
    return {"holdings": list(holdings.values()), "trades": trades,
            "value_history": [{"date": day, "value_eur": round(value, 2)}
                              for day, value in values.items()],
            "history_estimated": estimated}


def buy(user_id: int, fields: dict, *,
        idempotency_key: str | None = None) -> PlanOutcome:
    """Record a buy. ``total`` is the full amount paid, fees included."""
    def execute(session, rates):
        rate = find_rate(fields["currency"],
                         {**rates, **rates_of_day(fields["trade_date"])})
        if rate is None:
            raise rejected(f"Currency {fields['currency']!r} is not supported.")
        result = record_portfolio_buy(
            int(user_id), symbol=fields["symbol"], name=fields["name"].strip(),
            quantity=fields["quantity"],
            price=fields["total"] / fields["quantity"],
            currency=fields["currency"],
            fx_rate=rate,
            trade_date=fields["trade_date"], session=session)
        note = latest_rate_note(fields["currency"], fields["trade_date"])
        return (True, result.affected_ids,
                f"{fields['symbol'].strip().upper()} buy recorded.{f' {note}' if note else ''}")

    return run_plan_command(
        user_id, "portfolio.buy", fields, idempotency_key,
        prepare=lambda: user_rates(user_id), execute=execute)


def sell(user_id: int, holding_id: str, fields: dict, *, if_match: str | None,
         confirmed: bool = False,
         idempotency_key: str | None = None) -> PlanOutcome:
    def execute(session, _prepared):
        holding = _live_holding(session, user_id, holding_id, if_match)
        note = latest_rate_note(holding.currency or "EUR", fields["sell_date"])
        result = sell_holding_units(
            int(user_id), holding_id, fields["quantity"], fields["price"],
            sell_date=fields["sell_date"],
            withheld_tax_eur=fields["withheld_tax_eur"],
            reference=str(uuid.uuid4()), confirmed=confirmed, session=session)
        return True, result.affected_ids, (
            f"Sold {fields['quantity']:g} {holding.symbol}. The net proceeds are now "
            f"unallocated cash.{f' {note}' if note else ''}")

    return run_plan_command(
        user_id, "portfolio.sell",
        {"id": holding_id, "confirmed": confirmed, **fields},
        idempotency_key, prepare=lambda: None, execute=execute)


def remove(user_id: int, holding_id: str, *, if_match: str | None,
           idempotency_key: str | None = None) -> PlanOutcome:
    """Remove a holding without a sale. Its trades stay in the trade list."""
    from db import log_audit

    def execute(session, _prepared):
        holding = _live_holding(session, user_id, holding_id, if_match)
        holding.deleted_at = datetime.now(timezone.utc)
        log_audit(session, int(user_id), "DELETE", "holdings", holding_id, {})
        return True, (holding_id,), f"{holding.symbol} removed."

    return run_plan_command(
        user_id, "portfolio.remove", {"id": holding_id}, idempotency_key,
        prepare=lambda: None, execute=execute)


def refresh_prices(user_id: int, *,
                   idempotency_key: str | None = None) -> PlanOutcome:
    """Fetch a quote for every open holding, then save them together."""
    import db as db_module
    from market_data import fetch_price

    def prepare():
        # The network calls must not hold the write lock.
        symbols = sorted(set(db_module.get_holdings(int(user_id))["symbol"]))
        if not symbols:
            raise rejected("Add a holding before you fetch prices.")
        with ThreadPoolExecutor(max_workers=8) as pool:
            prices = dict(zip(symbols, pool.map(fetch_price, symbols)))
        if not any(prices.values()):
            raise PlanCommandError(
                503, "PRICES_UNAVAILABLE",
                "Could not fetch prices. The last known prices are kept.")
        return prices, user_rates(user_id)

    def execute(session, prepared):
        prices, rates = prepared
        holdings = (session.query(db_module.Holding)
                    .filter(db_module.Holding.user_id == int(user_id),
                            db_module.Holding.deleted_at.is_(None)).all())
        updated, missing, no_rate = [], [], []
        for holding in holdings:
            price = prices.get(holding.symbol)
            if not price:
                missing.append(holding.symbol)
                continue
            db_module.update_holding(int(user_id), holding.id, {
                "last_price": price,
                "last_price_date": datetime.now(timezone.utc)}, session=session)
            updated.append(holding.id)
            rate = find_rate(holding.currency, rates)
            if rate is None:
                no_rate.append(f"{holding.symbol} ({holding.currency})")
                continue
            db_module.add_holding_price(
                holding.id, price, quantity=holding.quantity or 0.0,
                rate=rate, session=session)
        message = f"Updated {len(updated)} of {len(holdings)} prices."
        if missing:
            message += f" No price found for {', '.join(missing)}."
        if no_rate:
            message += (f" No exchange rate for {', '.join(no_rate)}, so the "
                        "totals use the cost.")
        return bool(updated), tuple(updated), message

    return run_plan_command(
        user_id, "portfolio.refresh_prices", {}, idempotency_key,
        prepare=prepare, execute=execute)


def _parse(content: str, file_format: str, account_ref: str) -> PreviewResult:
    try:
        return preview_portfolio_csv(content, format=file_format,
                                     account_ref=account_ref)
    except csv.Error as exc:
        raise rejected(f"This file is not a valid CSV file: {exc}") from exc


def preview_import(content: str, file_format: str, account_ref: str) -> dict:
    preview = _parse(content, file_format, account_ref)
    accepted, cash = [], 0.0
    for row in preview.accepted:
        data = row.data
        costs = data["fees"] + data["tax"]
        gross = data["quantity"] * data["price"]
        cash += (-(gross + costs) if data["side"] == "buy"
                 else gross - costs) / data["fx_rate"]
        accepted.append({
            "row": row.row_number, "date": data["trade_date"],
            **{key: data[key] for key in ("side", "symbol", "quantity", "price",
                                          "currency", "fees", "tax", "fx_rate")}})
    return {"accepted": accepted, "cash_change_eur": round(cash, 2),
            "duplicates": len(preview.duplicates),
            **{kind: [{"row": row.row_number, "issue": row.error or ""}
                      for row in getattr(preview, kind)]
               for kind in ("rejected", "unsupported")}}


def commit_import(user_id: int, content: str, file_format: str,
                  account_ref: str, *,
                  idempotency_key: str | None = None) -> PlanOutcome:
    """Import all accepted trades of the file, or nothing."""
    from db import PortfolioTransaction

    def execute(session, preview):
        if not preview.accepted:
            raise rejected("This file has no trades to import.")
        trades = session.query(PortfolioTransaction).filter(
            PortfolioTransaction.user_id == int(user_id))
        before = trades.count()
        result = commit_portfolio_import(int(user_id), preview, session=session)
        added = trades.count() - before
        message = (f"Imported {added} trades." if added else
                   "This file was already imported. Nothing changed.")
        if added and added < len(preview.accepted):
            message += (f" {len(preview.accepted) - added} were already "
                        "imported before.")
        return result.changed, result.affected_ids, message

    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return run_plan_command(
        user_id, "portfolio.import",
        {"file": digest, "format": file_format, "account_ref": account_ref},
        idempotency_key,
        prepare=lambda: _parse(content, file_format, account_ref),
        execute=execute)
