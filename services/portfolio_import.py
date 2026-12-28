"""Pure portfolio CSV parsing and preview helpers."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from dataclasses import dataclass
from datetime import date, datetime

from domain.money import MAX_SAVINGS_TARGET, SUPPORTED_CURRENCIES


REQUIRED = ("trade_date", "side", "symbol", "quantity", "price", "currency")
FIELDS = REQUIRED + ("name", "fees", "tax", "fx_rate", "account_ref", "broker", "external_id")


@dataclass(frozen=True)
class ImportRow:
    data: dict
    row_number: int
    raw: object
    error: str | None = None
    unsupported: bool = False


@dataclass(frozen=True)
class PreviewResult:
    accepted: tuple[ImportRow, ...]
    rejected: tuple[ImportRow, ...]
    unsupported: tuple[ImportRow, ...]
    duplicates: tuple[ImportRow, ...]
    batch_id: str

    @property
    def counts(self):
        return {"accepted": len(self.accepted), "rejected": len(self.rejected),
                "unsupported": len(self.unsupported),
                "duplicates": len(self.duplicates)}


def file_batch_id(source) -> str:
    return hashlib.sha256(_bytes(source)).hexdigest()


def row_dedupe_key(row: dict, *, broker: str = "", account_ref: str = "") -> str:
    broker = str(broker or row.get("broker") or "").strip().casefold()
    account = str(account_ref or row.get("account_ref") or "").strip().casefold()
    external = str(row.get("external_id") or "").strip().casefold()
    if external:
        identity = "external:" + external
    else:
        identity = "row:" + json.dumps(_normalized(row), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{broker}|{account}|{identity}".encode()).hexdigest()


def parse_generic_csv(source, *, broker: str = "generic", account_ref: str = "") -> list[ImportRow]:
    text = _text(source)
    reader = csv.DictReader(io.StringIO(text))
    headers = {str(name or "").strip() for name in (reader.fieldnames or ())}
    missing_headers = [key for key in REQUIRED if key not in headers]
    if missing_headers:
        return [ImportRow({}, 1, reader.fieldnames or [],
                          "missing columns: " + ", ".join(missing_headers))]
    rows = []
    for number, raw in enumerate(reader, 2):
        data = {str(k).strip(): str(v or "").strip() for k, v in raw.items() if k is not None}
        data["broker"] = data.get("broker") or broker
        data["account_ref"] = data.get("account_ref") or account_ref
        rows.append(_validate(data, number, raw))
    return rows


def parse_ibkr_csv(source, *, broker: str = "ibkr", account_ref: str = "") -> list[ImportRow]:
    reader = csv.reader(io.StringIO(_text(source)))
    rows, header = [], None
    aliases = {"date/time": "trade_date", "date": "trade_date", "symbol": "symbol",
               "quantity": "quantity", "t. price": "price", "price": "price",
               "currency": "currency", "comm/fee": "fees", "taxes": "tax",
               "fx rate to base": "fx_rate", "fx rate": "fx_rate",
               "trade id": "external_id", "order id": "external_id", "trade id/order id": "external_id",
               "description": "name",
               "asset category": "asset_category", "buy/sell": "side", "side": "side"}
    for number, fields in enumerate(reader, 1):
        if not fields or not any(str(x).strip() for x in fields):
            continue
        section, kind = fields[0].strip().casefold(), fields[1].strip().casefold() if len(fields) > 1 else ""
        if section == "trades" and kind == "header":
            header = [x.strip().casefold() for x in fields[2:]]
            continue
        if section != "trades" or kind != "data":
            rows.append(ImportRow({}, number, fields, "unsupported IBKR section/row", True))
            continue
        if header is None:
            rows.append(ImportRow({}, number, fields, "Trades data without header", True))
            continue
        raw = dict(zip(header, fields[2:]))
        data = {target: raw.get(source_name, "") for source_name, target in aliases.items()
                if source_name in raw and target not in {"asset_category"}}
        # Prefer a trade ID over an order ID when both are present.
        for key in ("trade id", "trade id/order id", "order id"):
            if raw.get(key, "").strip():
                data["external_id"] = raw[key]
                break
        data.update(broker=broker, account_ref=account_ref)
        side = str(data.get("side", "")).strip().casefold()
        data["side"] = {"bot": "buy", "b": "buy", "sld": "sell",
                        "s": "sell"}.get(side, side)
        if data.get("quantity"):
            try:
                data["quantity"] = str(abs(float(str(data["quantity"]).replace(",", ""))))
            except ValueError:
                pass
        for key in ("fees", "tax"):
            if data.get(key):
                try:
                    data[key] = str(abs(float(str(data[key]).replace(",", ""))))
                except ValueError:
                    pass
        if str(raw.get("asset category", "")).strip().casefold() not in ("", "stock", "stocks"):
            rows.append(ImportRow(data, number, fields, "unsupported IBKR asset category", True))
        else:
            rows.append(_validate(data, number, fields))
    return rows


def preview_portfolio_csv(source, *, format: str = "generic", broker: str = "", account_ref: str = "") -> PreviewResult:
    raw = _bytes(source)
    parsed = (parse_ibkr_csv(raw, broker=broker or "ibkr", account_ref=account_ref)
              if format.casefold() == "ibkr" else
              parse_generic_csv(raw, broker=broker or "generic", account_ref=account_ref))
    accepted, rejected, unsupported, duplicates = [], [], [], []
    seen = {}
    # The app has no exchange rate for these rows, so it skips them. That is
    # safe only if no other row of the file trades the same symbol.
    usable = {row.data["symbol"] for row in parsed
              if row.error is None and row.data["currency"] in SUPPORTED_CURRENCIES}
    for row in parsed:
        if row.error is None and row.data["currency"] not in SUPPORTED_CURRENCIES:
            issue = f"currency {row.data['currency']} is not supported"
            if row.data["symbol"] in usable:
                rejected.append(ImportRow(
                    row.data, row.row_number, row.raw, issue + ", and the file "
                    f"has other trades of {row.data['symbol']}"))
            else:
                unsupported.append(ImportRow(row.data, row.row_number, row.raw,
                                             issue, True))
            continue
        if row.unsupported:
            unsupported.append(row)
        elif row.error is not None:
            rejected.append(row)
        else:
            key = row.data["dedupe_key"]
            prior = seen.get(key)
            if prior is None:
                seen[key] = row
                accepted.append(row)
            elif _normalized(prior.data) == _normalized(row.data):
                duplicates.append(row)
            else:
                rejected.append(ImportRow(row.data, row.row_number, row.raw,
                                          "conflicting duplicate transaction"))
    return PreviewResult(tuple(accepted), tuple(rejected), tuple(unsupported),
                         tuple(duplicates), hashlib.sha256(raw).hexdigest())


def commit_portfolio_import(user_id: int, preview: PreviewResult, session=None):
    """Atomically apply validated buys/sells; unsupported rows remain preview-only.

    With ``session``, the caller commits and bumps the revision."""
    import uuid
    from contextlib import nullcontext
    from datetime import time, timezone

    from db import (_utcnow, Holding, HoldingLot, HoldingPrice, Income,
                    PortfolioTransaction, User, get_session, log_audit)
    from services.commands import CommandError, CommandResult
    from services.portfolio_commands import LOT_EPS, _transaction_key

    if preview.rejected:
        raise CommandError("Fix rejected portfolio rows before importing.")

    rows = []
    for row in preview.accepted:
        checked = _validate(dict(row.data), row.row_number, row.raw)
        if checked.error:
            raise CommandError(f"Row {row.row_number}: {checked.error}")
        rows.append(ImportRow(checked.data, row.row_number, row.raw))
    rows.sort(key=lambda row: (row.data["trade_date"], row.row_number))

    affected = []
    changed = False
    caller_owned = session is not None
    with (nullcontext(session) if caller_owned else get_session()) as session:
        user = session.query(User).filter(User.id == int(user_id)).first()
        if user is None:
            raise CommandError("User not found.")

        for row in rows:
            data = row.data
            broker = str(data.get("broker") or "generic").strip()[:80]
            account = str(data.get("account_ref") or "").strip()[:120]
            external = str(data.get("external_id") or "").strip()[:160] or None
            key = _transaction_key(
                user_id, broker, account, external,
                "import-row:" + str(data["dedupe_key"]))
            existing = session.query(PortfolioTransaction).filter(
                PortfolioTransaction.dedupe_key == key).first()
            if existing is not None:
                if not _same_transaction(existing, data):
                    raise CommandError(
                        f"Row {row.row_number} conflicts with an already imported transaction.")
                affected.append(str(existing.id))
                continue

            symbol = str(data["symbol"]).strip().upper()
            currency = str(data["currency"]).strip().upper()
            quantity = round(float(data["quantity"]), 8)
            price = float(data["price"])
            fx_rate = float(data["fx_rate"])
            fees_eur = round(float(data.get("fees") or 0) / fx_rate, 2)
            tax_eur = round(float(data.get("tax") or 0) / fx_rate, 2)
            gross_eur = round(quantity * price / fx_rate, 2)
            raw_data = {"row_number": row.row_number, "source": row.raw}
            holding = session.query(Holding).filter(
                Holding.user_id == int(user_id), Holding.symbol == symbol,
                Holding.deleted_at.is_(None)).first()

            if data["side"] == "buy":
                if holding is not None and str(holding.currency or "EUR") != currency:
                    raise CommandError(
                        f"Row {row.row_number}: {symbol} already uses {holding.currency}.")
                if holding is None:
                    holding = Holding(
                        id=str(uuid.uuid4()), user_id=user_id, symbol=symbol,
                        name=str(data.get("name") or "").strip()[:120],
                        quantity=0.0, currency=currency, cost_total=0.0,
                        cost_eur=0.0, last_price=0.0)
                    session.add(holding)
                cost_original = round(quantity * price
                                      + float(data.get("fees") or 0)
                                      + float(data.get("tax") or 0), 6)
                cost_eur = round(gross_eur + fees_eur + tax_eur, 2)
                holding.quantity = round(float(holding.quantity or 0) + quantity, 8)
                holding.cost_total = round(float(holding.cost_total or 0) + cost_original, 6)
                holding.cost_eur = round(float(holding.cost_eur or 0) + cost_eur, 6)
                trade_timestamp = datetime.combine(data["trade_date"], time(),
                                                   tzinfo=timezone.utc)
                if (not holding.last_price_date
                        or holding.last_price_date.date() <= data["trade_date"]):
                    holding.last_price = price
                    holding.last_price_date = trade_timestamp
                if data.get("name") and not holding.name:
                    holding.name = str(data["name"]).strip()[:120]
                lot_id = str(uuid.uuid4())
                session.add(HoldingLot(
                    id=lot_id, user_id=user_id, holding_id=holding.id,
                    lot_date=data["trade_date"], quantity=quantity,
                    cost_total=cost_original, cost_eur=cost_eur,
                    rate_at_buy=fx_rate))
                basis_eur = cost_eur
                net_cash_eur = -cost_eur
                allocations = [{"lot_id": lot_id, "quantity": quantity,
                                "cost_eur": cost_eur}]
            else:
                if holding is None:
                    raise CommandError(f"Row {row.row_number}: no open {symbol} holding to sell.")
                if str(holding.currency or "EUR") != currency:
                    raise CommandError(
                        f"Row {row.row_number}: {symbol} already uses {holding.currency}.")
                held = float(holding.quantity or 0)
                if quantity > held + LOT_EPS:
                    raise CommandError(
                        f"Row {row.row_number}: cannot sell {quantity}; only {held} is open.")
                lots = session.query(HoldingLot).filter(
                    HoldingLot.holding_id == holding.id,
                    HoldingLot.quantity > LOT_EPS).order_by(
                        HoldingLot.lot_date.asc().nullslast(),
                        HoldingLot.created_at.asc()).all()
                if not lots and held > LOT_EPS:
                    lot_id = str(uuid.uuid4())
                    legacy = HoldingLot(
                        id=lot_id, user_id=user_id, holding_id=holding.id,
                        lot_date=(holding.created_at.date() if holding.created_at
                                  else data["trade_date"]), quantity=held,
                        cost_total=float(holding.cost_total or 0),
                        cost_eur=float(holding.cost_eur or 0),
                        rate_at_buy=(float(holding.cost_total or 0)
                                     / float(holding.cost_eur or 1)))
                    session.add(legacy)
                    lots = [legacy]
                remaining, basis_eur, basis_original, allocations = quantity, 0.0, 0.0, []
                for lot in lots:
                    if remaining <= LOT_EPS:
                        break
                    before_quantity = float(lot.quantity)
                    take = min(remaining, before_quantity)
                    cost_eur = take * float(lot.cost_eur or 0) / before_quantity
                    cost_original = take * float(lot.cost_total or 0) / before_quantity
                    allocations.append({"lot_id": str(lot.id),
                                        "lot_date": str(lot.lot_date),
                                        "quantity": round(take, 8),
                                        "cost_eur": round(cost_eur, 2)})
                    basis_eur += cost_eur
                    basis_original += cost_original
                    share = take / before_quantity
                    lot.quantity = round(before_quantity - take, 8)
                    lot.cost_eur = round(float(lot.cost_eur or 0) * (1 - share), 6)
                    lot.cost_total = round(float(lot.cost_total or 0) * (1 - share), 6)
                    if lot.quantity <= LOT_EPS:
                        session.delete(lot)
                    remaining -= take
                if remaining > LOT_EPS:
                    raise CommandError(f"Row {row.row_number}: FIFO lots do not cover the sale.")
                basis_eur = round(basis_eur, 2)
                net_cash_eur = round(gross_eur - fees_eur - tax_eur, 2)
                leg_eur = round(net_cash_eur - basis_eur, 2)
                session.add(Income(
                    user_id=user_id, date=data["trade_date"],
                    source="Investment sale", income_type="Investment",
                    budgeted=leg_eur, actual=leg_eur, currency="EUR",
                    budgeted_eur=leg_eur, actual_eur=leg_eur,
                    notes=f"Imported {broker} sale of {quantity} {symbol}",
                    # user-scoped marker: uq_income_settlement_ref is a GLOBAL
                    # unique index, so the user id MUST be part of the marker
                    # (same class as the savings-interest E1 fix in
                    # services.commands.post_monthly_interest). Re-import dedup
                    # is unaffected: it matches PortfolioTransaction.dedupe_key,
                    # never this marker.
                    settlement_ref=f"portfolio-import:{int(user_id)}:{key}"))
                new_quantity = round(held - quantity, 8)
                if new_quantity <= LOT_EPS:
                    session.query(HoldingPrice).filter(
                        HoldingPrice.holding_id == holding.id).delete()
                    session.query(HoldingLot).filter(
                        HoldingLot.holding_id == holding.id).delete()
                    # Keep the row as a tombstone, so paired phones remove it too.
                    holding.quantity = holding.cost_eur = holding.cost_total = 0.0
                    holding.deleted_at = _utcnow()
                else:
                    holding.quantity = new_quantity
                    holding.cost_eur = round(float(holding.cost_eur or 0) - basis_eur, 6)
                    holding.cost_total = round(
                        float(holding.cost_total or 0) - basis_original, 6)

            transaction_id = str(uuid.uuid4())
            session.add(PortfolioTransaction(
                id=transaction_id, user_id=user_id,
                holding_id=str(holding.id), broker=broker, account_ref=account,
                external_id=external, dedupe_key=key,
                import_batch_id=preview.batch_id, side=data["side"],
                trade_date=data["trade_date"], symbol=symbol,
                name=str(data.get("name") or holding.name or "")[:120],
                quantity=quantity, price=price, currency=currency,
                fx_rate=fx_rate, gross_eur=gross_eur, fees_eur=fees_eur,
                tax_eur=tax_eur, net_cash_eur=net_cash_eur,
                basis_eur=basis_eur, lot_allocations=allocations,
                raw_data=raw_data))
            log_audit(session, user_id, "CREATE", "portfolio_transactions",
                      transaction_id, {"import_batch_id": preview.batch_id,
                                       "side": data["side"], "symbol": symbol,
                                       "cash_eur": net_cash_eur})
            affected.append(transaction_id)
            changed = True

        if changed and not caller_owned:
            user.data_revision = int(user.data_revision or 0) + 1

    return CommandResult(changed=changed,
                         revision=(int(user.data_revision) if changed else None),
                         affected_ids=tuple(affected))


def _same_transaction(transaction, row: dict) -> bool:
    fx = float(row["fx_rate"])
    return (
        str(transaction.side) == str(row["side"])
        and str(transaction.symbol) == str(row["symbol"])
        and transaction.trade_date == row["trade_date"]
        and abs(float(transaction.quantity) - float(row["quantity"])) < 1e-8
        and abs(float(transaction.price) - float(row["price"])) < 1e-8
        and str(transaction.currency) == str(row["currency"])
        and abs(float(transaction.fx_rate) - fx) < 1e-8
        and abs(float(transaction.fees_eur) - round(float(row.get("fees") or 0) / fx, 2)) < .01
        and abs(float(transaction.tax_eur) - round(float(row.get("tax") or 0) / fx, 2)) < .01
    )


def _validate(data, number, raw):
    missing = [key for key in REQUIRED if not str(data.get(key, "")).strip()]
    if missing: return ImportRow(data, number, raw, "missing required: " + ", ".join(missing))
    data["side"] = str(data["side"]).strip().casefold()
    if data["side"] not in ("buy", "sell"): return ImportRow(data, number, raw, "side must be buy or sell")
    try:
        data["trade_date"] = _date(data["trade_date"])
        for key in ("quantity", "price"):
            value = float(data.get(key, 0) or 0)
            if not math.isfinite(value) or value <= 0: raise ValueError(key + " must be positive and finite")
            data[key] = value
        raw_fx = data.get("fx_rate", "")
        if not str(raw_fx).strip() and str(data["currency"]).strip().upper() != "EUR":
            raise ValueError("fx_rate is required for non-EUR trades")
        data["fx_rate"] = float(raw_fx or 1)
        if not math.isfinite(data["fx_rate"]) or data["fx_rate"] <= 0:
            raise ValueError("fx_rate must be positive and finite")
        for key in ("fees", "tax"):
            value = float(data.get(key, 0) or 0)
            if not math.isfinite(value) or value < 0: raise ValueError(key + " must be nonnegative and finite")
            data[key] = value
        total = data["quantity"] * data["price"] + data["fees"] + data["tax"]
        if total / data["fx_rate"] > MAX_SAVINGS_TARGET:
            raise ValueError(f"the trade is above {MAX_SAVINGS_TARGET:,.0f} EUR")
    except (TypeError, ValueError) as exc:
        return ImportRow(data, number, raw, str(exc))
    data["symbol"], data["currency"] = str(data["symbol"]).strip().upper(), str(data["currency"]).strip().upper()
    data["dedupe_key"] = row_dedupe_key(data)
    return ImportRow(data, number, raw)


def _date(value):
    value = str(value).strip()
    for parser in (date.fromisoformat, lambda v: datetime.strptime(v, "%m/%d/%Y").date()):
        try: return parser(value[:10])
        except ValueError: pass
    raise ValueError("invalid trade_date")


def _normalized(row):
    return {key: (row.get(key).isoformat() if isinstance(row.get(key), date) else row.get(key, ""))
            for key in FIELDS}


def _bytes(source):
    if hasattr(source, "read"): source = source.read()
    return source.encode("utf-8") if isinstance(source, str) else bytes(source)


def _text(source):
    return _bytes(source).decode("utf-8-sig")
