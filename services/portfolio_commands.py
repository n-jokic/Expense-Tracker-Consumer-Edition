
"""
services/portfolio_commands.py — #15 sell-domain commands (FIFO + tax model).

Same unit-of-work discipline as services/commands.py: one logical user
command = one transaction = one audit group = one revision bump. Pages see
only CommandResult / CommandError - never SQLAlchemy.

Locked financial-model decisions implemented here:

* FIFO: sells consume holding_lots oldest-first; each lot carries its own
  buy-date FX rate, so EUR cost basis survives currency drift.
* One audited income leg per sell (source 'Investment sale', idempotent via
  settlement_ref). Its amount is proceeds-net-of-tax minus the consumed EUR
  basis - which makes the canonical invariant move unallocated by EXACTLY
  proceeds - tax (Accept criterion), positive on gains, negative on losses.
* Tax = max(0, realized gain) * rate: losses clamp the tax to zero.
* Residual quantity below 1e-6 after a sell deletes the holding and its
  lots; its price snapshots stay for the value history.
* Unrealized accrual booking is opt-in and deduped per (user, symbol, year)
  via the income settlement_ref.
"""

from __future__ import annotations

from datetime import date as _date

from .commands import (
    CommandError,
    CommandResult,
    ConfirmationRequired,
    _bump,
    _finite_amount,
    _q2,
    _session,
)

# Country presets for the realized-gains default rate / exemption display.
TAX_PRESETS: dict = {
    "none": {"realized_default_rate": 0.0, "exemption_eur": 0.0},
    "DE":   {"realized_default_rate": 0.26375, "exemption_eur": 1000.0},
    "NL":   {"realized_default_rate": 0.056, "exemption_eur": 0.0},
}

#: Below this residual quantity a holding is considered fully sold.
LOT_EPS = 1e-6


def get_tax_model(user_id: int) -> dict:
    """User's tax-model settings with defaults merged in."""
    import db as _db

    raw = (_db.get_settings(user_id) or {}).get("tax_model") or {}
    model = {"country": "none",
             "realized_default_rate": TAX_PRESETS["none"]["realized_default_rate"],
             "exemption_eur": TAX_PRESETS["none"]["exemption_eur"]}
    if isinstance(raw, dict):
        model.update({k: v for k, v in raw.items() if k in model})
    return model


def save_tax_model(user_id: int, patch: dict) -> CommandResult:
    """Merge user-editable tax-model fields into settings (audited bump)."""
    import db as _db

    clean = {k: patch[k] for k in
             ("country", "realized_default_rate", "exemption_eur")
             if k in patch}
    current = get_tax_model(user_id)
    current.update(clean)
    _db.save_settings(user_id, {"tax_model": current})
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=("tax_model",))


def _holding_fx(h, rates: dict) -> float | None:
    """1 EUR = X holding-currency, derived from the stored basis. A holding
    without a cost, for example free shares, uses the latest rate, or None if
    there is none. Rounding can leave a cost below one cent of sold lots."""
    from domain.money import find_rate
    try:
        ce, ct = float(h.cost_eur or 0.0), float(h.cost_total or 0.0)
        if ce >= 0.01 and ct >= 0.01:
            return ct / ce
    except (TypeError, ValueError):
        pass
    return find_rate(h.currency, rates)


def _transaction_key(user_id: int, broker: str, account_ref: str,
                     external_id: str | None, fallback: str) -> str:
    from hashlib import sha256
    identity = (external_id.strip().casefold()
                if external_id else fallback)
    raw = f"{int(user_id)}|{broker.casefold()}|{account_ref.casefold()}|{identity}"
    return sha256(raw.encode("utf-8")).hexdigest()


def _same_buy_identity(existing, *, symbol: str, quantity: float,
                       price: float, trade_date, currency: str, fx_rate: float,
                       fees_eur: float, tax_eur: float, broker: str,
                       account_ref: str, external_id: str | None) -> bool:
    """Only exact retries of a dedupe key are idempotent."""
    def same_number(left, right) -> bool:
        return abs(float(left or 0.0) - float(right or 0.0)) <= 1e-8

    return (
        str(existing.side or "").casefold() == "buy"
        and str(existing.symbol or "").strip().upper() == symbol
        and existing.trade_date == trade_date
        and same_number(existing.quantity, quantity)
        and same_number(existing.price, price)
        and str(existing.currency or "").strip().upper() == currency
        and same_number(existing.fx_rate, fx_rate)
        and same_number(existing.fees_eur, fees_eur)
        and same_number(existing.tax_eur, tax_eur)
        and str(existing.broker or "").strip().casefold() == broker.casefold()
        and str(existing.account_ref or "").strip().casefold() == account_ref.casefold()
        and str(existing.external_id or "").strip().casefold() == str(external_id or "").strip().casefold()
    )


def record_portfolio_buy(user_id: int, *, symbol: str, quantity: float,
                         price: float, trade_date, currency: str = "EUR",
                         fx_rate: float = 1.0, fees: float = 0.0,
                         tax: float = 0.0, name: str = "",
                         broker: str = "manual", account_ref: str = "",
                         external_id: str | None = None,
                         import_batch_id: str | None = None,
                         dedupe_key: str | None = None,
                         raw_data: dict | None = None,
                         session=None) -> CommandResult:
    """Record one buy as immutable evidence, one FIFO lot, and one projection.

    With ``session``, the caller owns the transaction: it commits and bumps
    the revision (also in sell_holding_units)."""
    import uuid
    from datetime import datetime, time, timezone
    from domain.money import SUPPORTED_CURRENCIES
    from db import Holding, HoldingLot, PortfolioTransaction, log_audit

    sym = str(symbol or "").strip().upper()
    if not sym or len(sym) > 40:
        raise CommandError("symbol must be 1 to 40 characters")
    qty = round(_finite_amount(quantity, "Quantity"), 8)
    unit_price = _finite_amount(price, "Price")
    fx = _finite_amount(fx_rate, "FX rate")
    fee = _finite_amount(fees, "Fees")
    tax_amount = _finite_amount(tax, "Tax")
    if qty <= 0 or unit_price <= 0 or fx <= 0:
        raise CommandError("quantity, price, and FX rate must be greater than 0")
    if fee < 0 or tax_amount < 0:
        raise CommandError("fees and tax must not be negative")
    cur = str(currency or "EUR").strip().upper()
    if cur not in SUPPORTED_CURRENCIES:
        raise CommandError(f"unsupported currency {cur!r}")
    day = trade_date or _date.today()
    broker_name = str(broker or "manual").strip()[:80] or "manual"
    account = str(account_ref or "").strip()[:120]
    ext = str(external_id).strip()[:160] if external_id not in (None, "") else None
    key = dedupe_key or _transaction_key(
        user_id, broker_name, account, ext, "manual:" + str(uuid.uuid4()))
    gross_original = qty * unit_price
    gross_eur = _q2(gross_original / fx)
    fees_eur = _q2(fee / fx)
    tax_eur = _q2(tax_amount / fx)
    cost_original = round(gross_original + fee + tax_amount, 6)
    cost_eur = _q2(gross_eur + fees_eur + tax_eur)

    s = session or _session()
    try:
        existing = s.query(PortfolioTransaction).filter(
            PortfolioTransaction.dedupe_key == key).first()
        if existing is not None:
            if int(existing.user_id) != int(user_id):
                raise CommandError("portfolio transaction key collision")
            if not _same_buy_identity(
                    existing, symbol=sym, quantity=qty, price=unit_price,
                    trade_date=day, currency=cur, fx_rate=fx,
                    fees_eur=fees_eur, tax_eur=tax_eur,
                    broker=broker_name, account_ref=account, external_id=ext):
                raise CommandError("portfolio transaction key conflicts with existing transaction")
            return CommandResult(changed=False, revision=None,
                                 affected_ids=(str(existing.id),))
        holding = (s.query(Holding).filter(
            Holding.user_id == user_id, Holding.symbol == sym,
            Holding.deleted_at.is_(None)).first())
        if holding is not None and str(holding.currency or "EUR") != cur:
            raise CommandError(f"{sym} already exists in {holding.currency}; split-currency symbols are not supported")
        if holding is None:
            holding = Holding(
                id=str(uuid.uuid4()), user_id=user_id, symbol=sym,
                name=str(name or "").strip()[:120], quantity=0.0,
                currency=cur, cost_total=0.0, cost_eur=0.0,
                last_price=0.0,
            )
            s.add(holding)
        holding.quantity = round(float(holding.quantity or 0.0) + qty, 8)
        holding.cost_total = round(float(holding.cost_total or 0.0) + cost_original, 6)
        holding.cost_eur = round(float(holding.cost_eur or 0.0) + cost_eur, 6)
        trade_timestamp = datetime.combine(day, time(), tzinfo=timezone.utc)
        quote_day = (holding.last_price_date.date()
                     if hasattr(holding.last_price_date, "date")
                     else holding.last_price_date)
        if quote_day is None or quote_day <= day:
            holding.last_price = unit_price
            holding.last_price_date = trade_timestamp
        if name and not holding.name:
            holding.name = str(name).strip()[:120]
        lot_id = str(uuid.uuid4())
        tx_id = str(uuid.uuid4())
        s.add(HoldingLot(
            id=lot_id, user_id=user_id, holding_id=holding.id, lot_date=day,
            quantity=qty, cost_total=cost_original, cost_eur=cost_eur,
            rate_at_buy=fx,
        ))
        s.add(PortfolioTransaction(
            id=tx_id, user_id=user_id, holding_id=holding.id,
            broker=broker_name, account_ref=account, external_id=ext,
            dedupe_key=key, import_batch_id=import_batch_id,
            side="buy", trade_date=day, symbol=sym,
            name=str(name or holding.name or "")[:120], quantity=qty,
            price=unit_price, currency=cur, fx_rate=fx,
            gross_eur=gross_eur, fees_eur=fees_eur, tax_eur=tax_eur,
            net_cash_eur=-cost_eur, basis_eur=cost_eur,
            lot_allocations=[{"lot_id": lot_id, "quantity": qty,
                              "cost_eur": cost_eur}], raw_data=raw_data,
        ))
        log_audit(s, user_id, "CREATE", "portfolio_transactions", tx_id,
                  {"side": "buy", "symbol": sym, "quantity": qty,
                   "cash_eur": -cost_eur, "lot_id": lot_id})
        if session is None:
            s.commit()
        holding_id = str(holding.id)
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    return CommandResult(changed=True, revision=None if session else _bump(user_id),
                         affected_ids=(tx_id, holding_id, lot_id))


def sell_holding_units(user_id: int, holding_id: str, qty: float,
                       price_per_unit: float, *, sell_date=None,
                       tax_rate=None, withheld_tax_eur=None,
                       reference: str | None = None,
                       confirmed: bool = False,
                       session=None) -> CommandResult:
    """Sell qty units at price_per_unit (holding currency), FIFO oldest-first.

    Legs (one txn): consume lots, shrink/delete the holding, book ONE income
    row for (net proceeds - consumed EUR basis). Raises CommandError on
    oversell or non-positive price. A price more than 10% off the stored last
    price (when one exists) needs ``confirmed``. The proceeds use the exchange
    rate of the sale day, or the latest one if that day has none.

    Without ``reference``, a second sale of the same holding, day, quantity
    and price is a retry and changes nothing. A caller that detects retries
    itself passes a unique ``reference``.
    """
    import db as _db
    from db import (Holding, HoldingLot, Income, PortfolioTransaction,
                    log_audit)
    from domain.money import SUPPORTED_CURRENCIES, find_rate, get_rates
    from services.day_rates import rates_of_day

    qty = round(_finite_amount(qty, "Quantity"), 8)
    price = _finite_amount(price_per_unit, "Price")
    if qty <= LOT_EPS:
        raise CommandError("quantity must be greater than 0.000001")
    if price <= 0:
        raise CommandError("price must be greater than 0")
    day = sell_date or _date.today()
    ref = ("sell:" + str(holding_id) + ":" + str(day) + ":" +
           str(qty) + ":" + str(price))
    if reference:
        ref = "sell:" + str(holding_id) + ":" + reference
    transaction_key = _transaction_key(user_id, "manual", "", None, ref)

    s = session or _session()
    try:
        existing_tx = s.query(PortfolioTransaction).filter(
            PortfolioTransaction.dedupe_key == transaction_key).first()
        existing_income = s.query(Income).filter(
            Income.settlement_ref == ref).first()
        if existing_tx is not None or existing_income is not None:
            return CommandResult(changed=False, revision=None,
                                 affected_ids=(str(holding_id),))

        h = s.query(Holding).filter(
            Holding.id == str(holding_id),
            Holding.user_id == user_id).first()
        if h is None:
            raise CommandError("holding not found")

        held = float(h.quantity or 0.0)
        if qty > held + 1e-9:
            raise CommandError("cannot sell " + str(qty)
                               + " - you hold " + str(round(held, 4)))
        last = float(h.last_price or 0.0)
        if last > 0 and abs(price - last) / last > 0.10 and not confirmed:
            raise ConfirmationRequired(
                f"The price {price:,.4f} is more than 10% away from the last "
                f"known price {last:,.4f}.")

        _db.ensure_holding_lots_backfilled(user_id, session=s)
        lots = (s.query(HoldingLot)
                .filter(HoldingLot.holding_id == str(holding_id),
                        HoldingLot.quantity > LOT_EPS)
                .order_by(HoldingLot.lot_date.asc().nullslast(),
                          HoldingLot.created_at.asc()).all())

        if (h.currency or "EUR") not in SUPPORTED_CURRENCIES:
            raise CommandError(f"unsupported currency {h.currency!r}")
        # The lots keep the EUR cost that their buys had, so the gain holds the currency gain.
        fx_sell = find_rate(h.currency, {
            **get_rates(_db.get_settings(user_id, session=s)), **rates_of_day(day)})
        if fx_sell is None:
            raise CommandError(f"there is no exchange rate for {h.currency}")
        remaining = qty
        c_eur = c_orig = 0.0
        allocations = []
        for lot in lots:
            if remaining <= LOT_EPS:
                break
            take = min(remaining, float(lot.quantity))
            share = take / float(lot.quantity)
            c_orig += take * float(lot.cost_total) / float(lot.quantity)
            c_eur += take * float(lot.cost_eur) / float(lot.quantity)
            allocations.append({
                "lot_id": str(lot.id), "lot_date": str(lot.lot_date),
                "quantity": round(take, 8),
                "cost_eur": _q2(take * float(lot.cost_eur) / float(lot.quantity)),
            })
            lot.quantity = round(float(lot.quantity) - take, 8)
            lot.cost_total = round(float(lot.cost_total) * (1 - share), 6)
            lot.cost_eur = round(float(lot.cost_eur) * (1 - share), 6)
            if lot.quantity <= LOT_EPS:
                s.delete(lot)
            remaining -= take
        c_eur = _q2(c_eur)

        proceeds_eur = _q2(qty * price / fx_sell)
        gain_eur = proceeds_eur - c_eur
        if withheld_tax_eur is None:
            rate = (get_tax_model(user_id)["realized_default_rate"]
                    if tax_rate is None else max(0.0, min(float(tax_rate), 1.0)))
            tax_eur = _q2(max(0.0, gain_eur) * rate)
        else:
            tax_eur = _q2(_finite_amount(withheld_tax_eur, "Withheld tax"))
            if tax_eur < 0 or tax_eur > proceeds_eur:
                raise CommandError("withheld tax must be between 0 and gross proceeds")
        leg_eur = _q2(proceeds_eur - tax_eur - c_eur)

        s.add(Income(
            user_id=user_id, date=day, source="Investment sale",
            income_type="Investment", budgeted=leg_eur, actual=leg_eur,
            currency="EUR", budgeted_eur=leg_eur, actual_eur=leg_eur,
            notes=("Sold " + str(qty) + " " + str(h.symbol) + " @ "
                   + format(price, ",.4f") + " - proceeds "
                   + format(proceeds_eur, ",.2f") + " - tax "
                   + format(tax_eur, ",.2f") + " - basis "
                   + format(c_eur, ",.2f")),
            settlement_ref=ref))

        transaction_id = __import__("uuid").uuid4()
        s.add(PortfolioTransaction(
            id=str(transaction_id), user_id=user_id, holding_id=str(holding_id),
            broker="manual", account_ref="", dedupe_key=transaction_key,
            side="sell", trade_date=day, symbol=str(h.symbol),
            name=str(h.name or ""), quantity=qty, price=price,
            currency=str(h.currency or "EUR"), fx_rate=fx_sell,
            gross_eur=proceeds_eur, fees_eur=0.0, tax_eur=tax_eur,
            net_cash_eur=_q2(proceeds_eur - tax_eur), basis_eur=c_eur,
            lot_allocations=allocations,
        ))
        log_audit(s, user_id, "CREATE", "portfolio_transactions",
                  str(transaction_id), {"side": "sell", "symbol": str(h.symbol),
                                        "quantity": qty, "cash_eur": proceeds_eur - tax_eur})

        new_qty = round(held - qty, 8)
        if new_qty <= LOT_EPS:
            s.query(HoldingLot).filter(
                HoldingLot.holding_id == str(holding_id)).delete()
            log_audit(s, user_id, "DELETE", "holdings", str(holding_id),
                      {"fully_sold": True})
            # Keep the row as a tombstone, so paired phones remove it too.
            h.quantity = h.cost_eur = h.cost_total = 0.0
            h.deleted_at = _db._utcnow()
        else:
            h.quantity = new_qty
            h.cost_eur = round(float(h.cost_eur or 0.0) - c_eur, 6)
            h.cost_total = round(float(h.cost_total or 0.0) - c_orig, 6)
            log_audit(s, user_id, "UPDATE", "holdings", str(holding_id),
                      {"sold_qty": qty, "price": price,
                       "basis_eur_removed": c_eur,
                       "tax_eur": tax_eur, "ref": ref})
        if session is None:
            s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    return CommandResult(changed=True, revision=None if session else _bump(user_id),
                         affected_ids=(str(holding_id),))


def scale_holding_lots(session, holding, new: dict) -> None:
    """Bring the lots to a quantity or cost that a sync sets on the holding, so that a
    sale uses it (NJO-180). Call it before the new values are written. The lots keep
    their dates and their share; a holding without lots gets one at its first sale."""
    import db as _db

    new = {name: float(new[name] or 0.0) for name in ("quantity", "cost_total", "cost_eur")
           if name in new}
    if all(abs(value - float(getattr(holding, name) or 0.0)) <= 1e-6
           for name, value in new.items()):
        return
    lots = session.query(_db.HoldingLot).filter(_db.HoldingLot.holding_id == holding.id)
    if lots.count() == 0:
        return
    _db.ensure_holding_lots_backfilled(holding.user_id, session, holding.id)
    lots = lots.all()
    units = [float(lot.quantity) for lot in lots]
    for name, value in new.items():
        parts = [float(getattr(lot, name) or 0.0) for lot in lots]
        if sum(parts) <= 0:
            parts = units
        for lot, part in zip(lots, parts):
            setattr(lot, name, round(value * part / sum(parts), 8))
    for lot in lots:
        if lot.quantity <= LOT_EPS:
            session.delete(lot)
        elif lot.cost_total > 0 and lot.cost_eur > 0:
            lot.rate_at_buy = round(lot.cost_total / lot.cost_eur, 6)


def unrealized_accrual_eur(user_id: int, rate=None) -> float:
    """Projected annual accrual: SUM(max(0, value - cost) * rate).

    Simplified preset model - ignores Vorabpauschale basis mechanics
    (documented upgrade path)."""
    import db as _db
    from domain.money import get_rates

    rate = (get_tax_model(user_id)["realized_default_rate"]
            if rate is None else max(0.0, float(rate)))
    rates = get_rates(_db.get_settings(user_id))
    total = 0.0
    for h in _db.get_holdings(user_id).itertuples(index=False):
        cost = float(getattr(h, "cost_eur", 0.0) or 0.0)
        fx = _holding_fx(h, rates)
        if fx is None:
            continue  # without a rate it counts at cost, so there is no gain
        value = (float(getattr(h, "quantity", 0.0) or 0.0)
                 * float(getattr(h, "last_price", 0.0) or 0.0) / fx)
        total += max(0.0, value - cost) * rate
    return round(total, 2)


def book_unrealized_tax_accrual(user_id: int, year: int, *,
                                rate=None) -> CommandResult:
    """Opt-in: book this year's projected accrual per holding, once.

    Deduped per (user, symbol, year) via settlement_ref; nudges each
    holding's EUR cost basis up by its booked accrual."""
    from db import Holding, Income, get_settings, log_audit
    from domain.money import get_rates

    year = int(year)
    rate = (get_tax_model(user_id)["realized_default_rate"]
            if rate is None else max(0.0, float(rate)))
    rates = get_rates(get_settings(user_id))
    s = _session()
    booked = []
    try:
        holdings = s.query(Holding).filter(
            Holding.user_id == user_id,
            Holding.deleted_at.is_(None)).all()
        for h in holdings:
            ref = "accrual:" + str(h.id) + ":" + str(year)
            dup = s.query(Income).filter(
                Income.settlement_ref == ref,
                Income.is_deleted.isnot(True)).first()
            if dup is not None:
                continue
            fx = _holding_fx(h, rates)
            if fx is None:
                continue  # without a rate it counts at cost, so there is no gain
            value = (float(h.quantity or 0.0)
                     * float(h.last_price or 0.0) / fx)
            accrual = _q2(max(0.0, value - float(h.cost_eur or 0.0)) * rate)
            if accrual <= 0:
                continue
            s.add(Income(
                user_id=user_id, date=_date(year, 12, 31),
                source="Holding accrual " + str(h.symbol) + " " + str(year),
                income_type="Investment", budgeted=accrual, actual=accrual,
                currency="EUR", budgeted_eur=accrual, actual_eur=accrual,
                notes=("Opt-in unrealized-tax accrual for " + str(year)
                       + " (basis nudge)"),
                settlement_ref=ref))
            h.cost_eur = round(float(h.cost_eur or 0.0) + accrual, 6)
            h.cost_total = round(float(h.cost_total or 0.0) + accrual * fx, 6)
            log_audit(s, user_id, "UPDATE", "holdings", str(h.id),
                      {"accrual_year": year, "accrual_eur": accrual,
                       "ref": ref})
            booked.append(str(h.symbol))
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    if not booked:
        return CommandResult(changed=False, revision=None, affected_ids=())
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=tuple(booked))
