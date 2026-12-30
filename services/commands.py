"""
services/commands.py — Unit-of-Work mutation services (Streamlit-free).

One logical user command = one transaction = one audit group = one revision
bump. Return CommandResult so pages know nothing about SQLAlchemy.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CommandResult:
    changed: bool
    revision: int | None
    affected_ids: tuple[str, ...]
    rejected: int = 0


@dataclass(frozen=True)
class ItemMove:
    id: str
    group: str  # e.g. category name
    position: int


def _bump(user_id: int) -> int:
    from db import bump_data_revision
    return int(bump_data_revision(user_id))


def reorder_recurring_items(user_id: int, moves: list[ItemMove]) -> CommandResult:
    """Reorder recurring templates (+ optional category moves) in one transaction."""
    if not moves:
        return CommandResult(changed=False, revision=None, affected_ids=())
    from db import get_engine, known_taxonomy, Recurring, log_audit
    from sqlalchemy.orm import sessionmaker
    engine = get_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    s = Session()
    affected: list[str] = []
    try:
        for mv in moves:
            obj = s.query(Recurring).filter(
                Recurring.id == mv.id, Recurring.user_id == user_id).first()
            if obj is None:
                continue
            updates: dict = {"sort_order": int(mv.position)}
            if str(obj.category) != str(mv.group):
                updates["category"] = str(mv.group)
                cur_sub = str(getattr(obj, "subcategory", "") or "")
                if cur_sub and cur_sub not in known_taxonomy(user_id, s).get(mv.group, ()):
                    updates["subcategory"] = ""
            changed = False
            for k, v in updates.items():
                if hasattr(obj, k) and getattr(obj, k) != v:
                    setattr(obj, k, v)
                    changed = True
                elif hasattr(obj, k) and getattr(obj, k) == v and k == "sort_order":
                    # sort_order still counts as needing persist if object dirty tracking differs
                    pass
            # Always persist sort_order; apply category/subcategory if needed
            for k, v in updates.items():
                if hasattr(obj, k):
                    setattr(obj, k, v)
            log_audit(s, user_id, "UPDATE", "recurring", mv.id, updates)
            affected.append(mv.id)
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    rev = _bump(user_id) if affected else None
    return CommandResult(changed=bool(affected), revision=rev, affected_ids=tuple(affected))


def reorder_big_purchases(user_id: int, moves: list[ItemMove]) -> CommandResult:
    if not moves:
        return CommandResult(changed=False, revision=None, affected_ids=())
    from db import get_engine, BigPurchase, log_audit
    from sqlalchemy.orm import sessionmaker
    engine = get_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    s = Session()
    affected: list[str] = []
    try:
        for mv in moves:
            obj = s.query(BigPurchase).filter(
                BigPurchase.id == mv.id, BigPurchase.user_id == user_id).first()
            if obj is None:
                continue
            updates: dict = {"sort_order": int(mv.position)}
            if str(obj.category) != str(mv.group):
                updates["category"] = str(mv.group)
            for k, v in updates.items():
                if hasattr(obj, k):
                    setattr(obj, k, v)
            log_audit(s, user_id, "UPDATE", "big_purchases", mv.id, updates)
            affected.append(mv.id)
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    rev = _bump(user_id) if affected else None
    return CommandResult(changed=bool(affected), revision=rev, affected_ids=tuple(affected))


def _is_valid_expense_numeric(obj, k, v) -> bool:
    """Reject non-finite / out-of-range floats for money-style columns.

    Guards the shared expense ledger against inf/NaN poisoning: any float-typed
    field that the batch editor surfaces must be finite and within the money
    cap before it is written to a SQLite REAL column (otherwise every downstream
    .sum() becomes inf/NaN).
    """
    from math import isfinite
    from utils import MAX_AMOUNT
    if not hasattr(obj, k):
        return False
    cur = getattr(obj, k, None)
    # Only validate columns whose current stored value is numeric (float/int);
    # this scopes the guard to amount / amount_eur / loan_surcharge_eur on
    # Expense without affecting string/boolean columns.
    if not isinstance(cur, (int, float)):
        return True
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return isfinite(f) and abs(f) <= MAX_AMOUNT


def bulk_update_expenses(user_id: int, updates: list[dict]) -> CommandResult:
    """Each dict: {"id": str, "fields": dict}. One transaction, one revision bump.

    Rows carrying an invalid (non-finite or over-cap) numeric field are rejected
    (counted in CommandResult.rejected) rather than persisted, so the ledger
    can never be poisoned by inf/NaN amounts surfaced through the batch editor.
    """
    if not updates:
        return CommandResult(changed=False, revision=None, affected_ids=(), rejected=0)
    from db import get_engine, Expense, log_audit
    from sqlalchemy.orm import sessionmaker
    engine = get_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    s = Session()
    affected: list[str] = []
    rejected = 0
    try:
        for item in updates:
            eid = str(item.get("id") or "")
            fields = dict(item.get("fields") or {})
            if not eid or not fields:
                continue
            obj = s.query(Expense).filter(Expense.id == eid, Expense.user_id == user_id).first()
            if obj is None:
                continue
            skipped: dict = {}
            for k, v in fields.items():
                if (hasattr(obj, k)
                        and isinstance(getattr(obj, k, None), (int, float))
                        and not _is_valid_expense_numeric(obj, k, v)):
                    # Drop the invalid value so it is never persisted; the row
                    # is still committed for its valid co-edits, but counted as
                    # rejected to surface the problem to the UI.
                    skipped[k] = v
                    continue
                if hasattr(obj, k):
                    setattr(obj, k, v)
            rejected += len(skipped)
            if skipped:
                safe_fields = {k: v for k, v in fields.items() if k not in skipped}
            else:
                safe_fields = fields
            if safe_fields:
                log_audit(s, user_id, "UPDATE", "expenses", eid, safe_fields)
            affected.append(eid)
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    rev = _bump(user_id) if affected else None
    return CommandResult(changed=bool(affected), revision=rev, affected_ids=tuple(affected), rejected=rejected)


def bulk_soft_delete_expenses(user_id: int, ids: list[str]) -> CommandResult:
    if not ids:
        return CommandResult(changed=False, revision=None, affected_ids=())
    from datetime import datetime, timezone
    from db import get_engine, Expense, log_audit
    from sqlalchemy.orm import sessionmaker
    engine = get_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    s = Session()
    affected: list[str] = []
    now = datetime.now(timezone.utc)
    try:
        for eid in ids:
            obj = s.query(Expense).filter(Expense.id == str(eid), Expense.user_id == user_id).first()
            if obj is None:
                continue
            obj.is_deleted = True
            obj.deleted_at = now
            log_audit(s, user_id, "DELETE", "expenses", str(eid), {"soft": True})
            affected.append(str(eid))
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    rev = _bump(user_id) if affected else None
    return CommandResult(changed=bool(affected), revision=rev, affected_ids=tuple(affected))


# ── FIN-04: zero-sum atomic savings / term-account commands ──────────────────
#
# Every money movement here is ONE transaction writing ALL of its legs:
#   * deposits/withdrawals validate against the canonical unallocated-funds
#     invariant / posted goal principal BEFORE anything is written;
#   * opening a term account debits its goal exactly once (zero-sum);
#   * settling a term account credits principal + realized interest exactly
#     once and books the interest as an income row in the same transaction;
#   * idempotency is enforced by partial unique indexes (db: accrual_key /
#     settlement_ref) plus in-transaction pre-checks.
# Rejections raise CommandError subclasses — pages catch and show st.error;
# nothing is silently clamped or swallowed.


class CommandError(Exception):
    """A user command was rejected before any write happened."""


class IdempotencyConflict(CommandError):
    """A retry key was reused with a different mutation payload."""


class UndoConflict(CommandError):
    """An undo token no longer matches the expense state it was issued for."""


class DuplicateExpense(CommandError):
    """The same day, description and EUR amount is already booked."""


class InsufficientFunds(CommandError):
    """Requested amount exceeds the available pool / spendable principal."""


class ConfirmationRequired(CommandError):
    """Allowed, but only after the user confirms the effect in the message."""


def _q2(v) -> float:
    """Quantize to cents (half-up)."""
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal(str(float(v))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _finite_amount(v, name: str) -> float:
    from math import isfinite
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise CommandError(f"{name} must be a number.")
    if not isfinite(f):
        raise CommandError(f"{name} must be a finite number.")
    return f


def _expense_amount(v, field: str) -> float:
    from domain.validation import validate_amount

    try:
        return validate_amount(_q2(validate_amount(v, field=field)),
                              field=field)
    except ValueError as exc:
        raise CommandError(str(exc)) from exc


def _expense_currency(v) -> str:
    from domain.validation import validate_currency

    if v is not None and not isinstance(v, str):
        raise CommandError("currency must be a supported code")
    try:
        return validate_currency(v or "EUR")
    except (AttributeError, TypeError, ValueError) as exc:
        raise CommandError(str(exc)) from exc


def _expense_to_eur(user_id: int, amount: float, currency: str,
                    day=None) -> float:
    """Convert with the rate of ``day``; without a day, or without a rate of
    that day, with the latest rate."""
    from db import get_settings
    from domain.money import get_rates, to_eur
    from services.day_rates import rates_of_day

    try:
        converted = to_eur(amount, currency,
                           {**get_rates(get_settings(int(user_id)) or {}),
                            **rates_of_day(day)})
    except (TypeError, ValueError) as exc:
        raise CommandError(str(exc)) from exc
    return _expense_amount(converted, "amount_eur")


def _synchronize_expense_money(user_id: int, obj, updates: dict) -> dict:
    """Keep original amount/currency authoritative without rewriting history."""
    if not {"amount", "amount_eur", "currency", "date"}.intersection(updates):
        return updates

    values = dict(updates)
    current_currency = _expense_currency(getattr(obj, "currency", "EUR"))
    currency = _expense_currency(values.get("currency", current_currency))
    amount_supplied = "amount" in values
    eur_supplied = "amount_eur" in values
    day = values.get("date", obj.date)
    if (currency == current_currency
            and (day == obj.date or currency == "EUR")
            and values.get("amount", obj.amount) == obj.amount
            and values.get("amount_eur", obj.amount_eur) == obj.amount_eur):
        return updates  # the EUR value stays, also after a rate change

    if currency == "EUR":
        if eur_supplied and not amount_supplied:
            amount = values["amount_eur"]
        elif amount_supplied:
            amount = values["amount"]
        else:
            amount = _expense_amount(getattr(obj, "amount", 0), "amount")
        derived = _expense_to_eur(user_id, amount, currency)
        if eur_supplied and values["amount_eur"] != derived:
            raise CommandError("amount_eur must match amount and currency conversion.")
        values["amount"] = amount
        values["amount_eur"] = derived
    elif amount_supplied:
        derived = _expense_to_eur(user_id, values["amount"], currency, day)
        if eur_supplied and values["amount_eur"] != derived:
            raise CommandError("amount_eur must match amount and currency conversion.")
        values["amount_eur"] = derived
    elif eur_supplied and (currency != current_currency
                           or values["amount_eur"] != obj.amount_eur):
        raise CommandError(
            "amount is required to change the EUR value of a non-EUR expense.")
    else:
        current_amount = _expense_amount(getattr(obj, "amount", 0), "amount")
        values["amount_eur"] = _expense_to_eur(user_id, current_amount,
                                                currency, day)

    if "currency" in values:
        values["currency"] = currency
    return values


def _date_intent(value, resolved):
    return None if value is None or value == "" else resolved


def _unallocated_eur_in_session(s, user_id: int) -> float:
    """Canonical invariant computed INSIDE the command transaction (ORM sums),
    so validation and write see the same snapshot."""
    import sqlalchemy as sa
    from decimal import Decimal
    from db import Income, Expense, Savings, SavingsAccount, Loan, Holding

    def _sum(model, col):
        val = s.query(sa.func.coalesce(sa.func.sum(getattr(model, col)), 0.0)).filter(
            getattr(model, "user_id") == user_id,
            getattr(model, "is_deleted").isnot(True)).scalar()
        return Decimal(str(float(val or 0.0)))

    inflows = _sum(Income, "actual_eur")
    outflows = _sum(Expense, "amount_eur")
    sav_alloc = _sum(Savings, "deposited_eur")
    term_alloc = Decimal(str(float(s.query(
        sa.func.coalesce(sa.func.sum(SavingsAccount.amount_eur), 0.0))
        .filter(SavingsAccount.user_id == user_id,
                SavingsAccount.is_deleted.isnot(True),
                SavingsAccount.status != "closed")
        .scalar() or 0.0)))
    hold_alloc = Decimal(str(float(s.query(
        sa.func.coalesce(sa.func.sum(Holding.cost_eur), 0.0))
        .filter(Holding.user_id == user_id,
                Holding.deleted_at.is_(None))
        .scalar() or 0.0)))
    financing = Decimal(str(float(s.query(
        sa.func.coalesce(sa.func.sum(Loan.principal_eur), 0.0))
        .filter(Loan.user_id == user_id,
                Loan.deleted_at.is_(None))
        .scalar() or 0.0)))
    total = inflows + financing - outflows - (sav_alloc + term_alloc + hold_alloc)
    return float(total.quantize(Decimal("0.01")))


def _goal_principal_eur(s, user_id: int, goal_name: str) -> float:
    """Posted principal of one goal = net sum of its non-deleted deposits."""
    import sqlalchemy as sa
    from db import Savings
    val = s.query(sa.func.coalesce(sa.func.sum(Savings.deposited_eur), 0.0)).filter(
        Savings.user_id == user_id,
        Savings.goal_name == goal_name,
        Savings.is_deleted.isnot(True)).scalar()
    return round(float(val or 0.0), 2)


def _confirm_negative(s, user_id: int, goal: str, before: tuple[float, float],
                      confirmed: bool) -> None:
    """Ask before a change of an entry makes a balance negative, or more
    negative. ``before`` holds the goal balance and the unallocated cash."""
    s.flush()
    after = (_goal_principal_eur(s, user_id, goal),
             _unallocated_eur_in_session(s, user_id))
    problems = [f"{what} would be {new:,.2f} €"
                for what, old, new in zip((f"the balance of {goal}",
                                           "the unallocated cash"), before, after)
                if new < -0.005 and new < old - 0.005]
    if problems and not confirmed:
        text = " and ".join(problems)
        raise ConfirmationRequired(f"After this change, {text}.")


def _session():
    from db import get_engine
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


def preview_opening_snapshot(payload: dict) -> dict:
    """Validate and normalize one additive opening snapshot without writing."""
    import json
    import math
    import re
    from datetime import date as _date, datetime as _datetime
    from hashlib import sha256
    from domain.money import MAX_SAVINGS_TARGET

    def _name(value, label):
        if value is None or (isinstance(value, float) and not math.isfinite(value)):
            raise CommandError(f"{label} must not be empty.")
        result = str(value).strip()
        if not result or len(result) > 120:
            raise CommandError(f"{label} must be 1 to 120 characters.")
        return result

    def _date_value(value, label):
        if isinstance(value, _datetime):
            return value.date()
        if isinstance(value, _date):
            return value
        try:
            return _datetime.strptime(str(value), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            raise CommandError(f"{label} must be a valid YYYY-MM-DD date.")

    def _money(value, label, *, positive=False, signed=False):
        amount = _finite_amount(value, label)
        # Before the rounding, which fails for very large numbers.
        if abs(amount) > MAX_SAVINGS_TARGET:
            raise CommandError(f"{label} exceeds the {MAX_SAVINGS_TARGET:,.0f} EUR limit.")
        amount = _q2(amount)
        if positive and amount <= 0:
            raise CommandError(f"{label} must be greater than 0.")
        if not signed and amount < 0:
            raise CommandError(f"{label} must not be negative.")
        return amount

    def _rate(value, label):
        rate = _finite_amount(value, label)
        if not 0 <= rate <= 100:
            raise CommandError(f"{label} must be between 0 and 100.")
        return round(rate, 6)

    def _integer(value, label, low, high):
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            raise CommandError(f"{label} must be a whole number.")
        if not math.isfinite(numeric) or not numeric.is_integer() or not low <= numeric <= high:
            raise CommandError(f"{label} must be a whole number from {low} to {high}.")
        return int(numeric)

    data = dict(payload or {})
    key = str(data.get("idempotency_key") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", key):
        raise CommandError("Opening snapshot idempotency key is invalid.")
    as_of = _date_value(data.get("as_of") or _date.today(), "As-of date")
    if as_of > _date.today():
        raise CommandError("As-of date must not be in the future.")
    cash = _money(data.get("unallocated_cash_eur", 0), "Unallocated cash", signed=True)

    def _rows(key):
        value = data.get(key) or []
        if not isinstance(value, list) or len(value) > 200:
            raise CommandError(f"{key} must be a list with at most 200 rows.")
        if any(not isinstance(row, dict) for row in value):
            raise CommandError(f"Every {key} row must be an object.")
        return value

    goals = []
    goal_names = set()
    for raw in _rows("savings_goals"):
        raw = dict(raw or {})
        name = _name(raw.get("name"), "Savings goal name")
        folded = name.casefold()
        if folded in goal_names:
            raise CommandError(f"Duplicate savings goal {name!r}.")
        goal_names.add(folded)
        goals.append({
            "name": name,
            "liquid_balance_eur": _money(raw.get("liquid_balance_eur", 0), f"{name} liquid balance"),
            "target_eur": _money(raw.get("target_eur", 0), f"{name} target"),
            "interest_rate_pct": _rate(raw.get("interest_rate_pct", 0), f"{name} interest rate"),
        })

    terms = []
    term_names = set()
    for raw in _rows("term_deposits"):
        raw = dict(raw or {})
        goal_name = _name(raw.get("goal_name"), "Term savings goal")
        if goal_name.casefold() not in goal_names:
            raise CommandError(f"Term deposit references unknown savings goal {goal_name!r}.")
        name = _name(raw.get("name"), "Term deposit name")
        duplicate_key = (goal_name.casefold(), name.casefold())
        if duplicate_key in term_names:
            raise CommandError(f"Duplicate term deposit {name!r} under {goal_name!r}.")
        term_names.add(duplicate_key)
        start = _date_value(raw.get("start_date") or as_of, f"{name} start date")
        maturity = _date_value(raw.get("maturity_date"), f"{name} maturity date")
        if maturity <= start:
            raise CommandError(f"{name} maturity date must be after its start date.")
        terms.append({
            "goal_name": goal_name, "name": name,
            "amount_eur": _money(raw.get("amount_eur"), f"{name} amount", positive=True),
            "annual_rate_pct": _rate(raw.get("annual_rate_pct", 0), f"{name} annual rate"),
            "start_date": start, "maturity_date": maturity,
        })

    loans = []
    loan_names = set()
    for raw in _rows("loans"):
        raw = dict(raw or {})
        name = _name(raw.get("name"), "Loan name")
        if name.casefold() in loan_names:
            raise CommandError(f"Duplicate loan {name!r}.")
        loan_names.add(name.casefold())
        loans.append({
            "name": name,
            "outstanding_eur": _money(raw.get("outstanding_eur"), f"{name} balance", positive=True),
            "annual_rate_pct": _rate(raw.get("annual_rate_pct", 0), f"{name} annual rate"),
            "remaining_months": _integer(raw.get("remaining_months"), f"{name} remaining months", 1, 600),
            "payment_day": _integer(raw.get("payment_day", 1), f"{name} payment day", 1, 31),
        })

    holdings = []
    symbols = set()
    for raw in _rows("holdings"):
        raw = dict(raw or {})
        symbol = _name(raw.get("symbol"), "Holding symbol").upper()
        if symbol in symbols:
            raise CommandError(f"Duplicate holding symbol {symbol!r}.")
        symbols.add(symbol)
        quantity = round(_finite_amount(raw.get("quantity"), f"{symbol} quantity"), 8)
        if quantity <= 0 or quantity > 1_000_000_000:
            raise CommandError(f"{symbol} quantity must be within (0, 1000000000].")
        current = raw.get("current_value_eur", 0)
        if current is None or (isinstance(current, float) and math.isnan(current)):
            current = 0
        holdings.append({
            "symbol": symbol, "name": str(raw.get("name") or "").strip()[:120],
            "quantity": quantity,
            "cost_eur": _money(raw.get("cost_eur", 0), f"{symbol} cost basis"),
            "current_value_eur": _money(current, f"{symbol} current value"),
        })

    goals.sort(key=lambda row: row["name"].casefold())
    terms.sort(key=lambda row: (row["goal_name"].casefold(), row["name"].casefold()))
    loans.sort(key=lambda row: row["name"].casefold())
    holdings.sort(key=lambda row: row["symbol"])
    liquid_total = _q2(sum(row["liquid_balance_eur"] for row in goals))
    term_total = _q2(sum(row["amount_eur"] for row in terms))
    loan_total = _q2(sum(row["outstanding_eur"] for row in loans))
    holding_total = _q2(sum(row["cost_eur"] for row in holdings))
    adjustment = _q2(cash + liquid_total + term_total + holding_total - loan_total)
    normalized = {
        "idempotency_key": key, "as_of": as_of,
        "unallocated_cash_eur": cash, "savings_goals": goals,
        "term_deposits": terms, "loans": loans, "holdings": holdings,
        "opening_adjustment_eur": adjustment,
        "totals": {"liquid_savings_eur": liquid_total, "term_deposits_eur": term_total,
                   "loan_principal_eur": loan_total, "holding_cost_eur": holding_total},
    }
    serialized = json.dumps(normalized, sort_keys=True, separators=(",", ":"),
                            default=lambda value: value.isoformat())
    normalized["payload_hash"] = sha256(serialized.encode("utf-8")).hexdigest()
    return normalized


def create_opening_snapshot(user_id: int, payload: dict,
                            session=None) -> CommandResult:
    """Atomically add one retry-safe opening position and complete onboarding.

    With ``session`` the caller commits and bumps the data revision."""
    import uuid
    from datetime import datetime, time, timezone
    from hashlib import sha256
    from db import (Holding, HoldingLot, HoldingPrice, Income, Loan, Savings,
                    PortfolioTransaction, SavingsAccount, User, log_audit)

    preview = preview_opening_snapshot(payload)
    marker_prefix = (f"opening-snapshot:{int(user_id)}:"
                     f"{preview['idempotency_key']}:")
    marker = marker_prefix + preview["payload_hash"]
    s = session or _session()
    affected = []
    try:
        existing = (s.query(Income).filter(
            Income.user_id == user_id,
            Income.settlement_ref.startswith(marker_prefix, autoescape=True)).first())
        if existing is not None:
            if existing.settlement_ref == marker:
                if session is None:
                    s.rollback()
                return CommandResult(changed=False, revision=None,
                                     affected_ids=(str(existing.id),))
            raise CommandError("This onboarding key already committed a different opening snapshot.")
        user = s.query(User).filter(User.id == user_id).first()
        if user is None:
            raise CommandError("User not found.")

        income_id = str(uuid.uuid4())
        adjustment = preview["opening_adjustment_eur"]
        s.add(Income(
            id=income_id, user_id=user_id, date=preview["as_of"],
            source="Opening balance adjustment", income_type="Other",
            budgeted=adjustment, actual=adjustment, currency="EUR",
            budgeted_eur=adjustment, actual_eur=adjustment,
            notes="Created by the confirmed opening snapshot.",
            settlement_ref=marker,
        ))
        log_audit(s, user_id, "CREATE", "income", income_id,
                  {"opening_snapshot": True, "actual_eur": adjustment})
        affected.append(income_id)

        terms_by_goal = {}
        for term in preview["term_deposits"]:
            terms_by_goal.setdefault(term["goal_name"].casefold(), []).append(term)
        for goal in preview["savings_goals"]:
            goal_terms = terms_by_goal.get(goal["name"].casefold(), [])
            running = _q2(goal["liquid_balance_eur"]
                          + sum(term["amount_eur"] for term in goal_terms))
            savings_id = str(uuid.uuid4())
            s.add(Savings(
                id=savings_id, user_id=user_id, date=preview["as_of"],
                goal_name=goal["name"], target_eur=goal["target_eur"],
                deposited=running, currency="EUR", deposited_eur=running,
                interest_rate=goal["interest_rate_pct"], balance_eur=running,
                notes="Opening savings position",
            ))
            log_audit(s, user_id, "CREATE", "savings", savings_id,
                      {"opening_snapshot": True, "goal": goal["name"],
                       "deposited_eur": running})
            affected.append(savings_id)
            for term in goal_terms:
                running = _q2(running - term["amount_eur"])
                debit_id = str(uuid.uuid4())
                account_id = str(uuid.uuid4())
                s.add(Savings(
                    id=debit_id, user_id=user_id, date=preview["as_of"],
                    goal_name=goal["name"], target_eur=goal["target_eur"],
                    deposited=-term["amount_eur"], currency="EUR",
                    deposited_eur=-term["amount_eur"],
                    interest_rate=goal["interest_rate_pct"], balance_eur=running,
                    notes=f"Opening term allocation: {term['name']}",
                ))
                s.add(SavingsAccount(
                    id=account_id, user_id=user_id, goal_name=goal["name"],
                    name=term["name"], amount=term["amount_eur"], currency="EUR",
                    amount_eur=term["amount_eur"], annual_rate=term["annual_rate_pct"],
                    start_date=term["start_date"], maturity_date=term["maturity_date"],
                    status="active", notes="Opening term position",
                ))
                log_audit(s, user_id, "CREATE", "savings", debit_id,
                          {"opening_snapshot": True, "term_account_id": account_id,
                           "deposited_eur": -term["amount_eur"]})
                log_audit(s, user_id, "CREATE", "savings_accounts", account_id,
                          {"opening_snapshot": True, "amount_eur": term["amount_eur"]})
                affected.extend((debit_id, account_id))

        for loan in preview["loans"]:
            loan_id = str(uuid.uuid4())
            s.add(Loan(
                id=loan_id, user_id=user_id, name=loan["name"],
                principal=loan["outstanding_eur"], currency="EUR",
                principal_eur=loan["outstanding_eur"],
                annual_rate=loan["annual_rate_pct"], start_date=preview["as_of"],
                term_months=loan["remaining_months"], payment_day=loan["payment_day"],
                status="active", notes="Opening outstanding balance",
            ))
            log_audit(s, user_id, "CREATE", "loans", loan_id,
                      {"opening_snapshot": True,
                       "principal_eur": loan["outstanding_eur"]})
            affected.append(loan_id)

        price_timestamp = datetime.combine(preview["as_of"], time(), tzinfo=timezone.utc)
        for holding in preview["holdings"]:
            holding_id = str(uuid.uuid4())
            lot_id = str(uuid.uuid4())
            transaction_id = str(uuid.uuid4())
            price = (holding["current_value_eur"] / holding["quantity"]
                     if holding["current_value_eur"] > 0 else 0.0)
            s.add(Holding(
                id=holding_id, user_id=user_id, symbol=holding["symbol"],
                name=holding["name"], quantity=holding["quantity"], currency="EUR",
                cost_total=holding["cost_eur"], cost_eur=holding["cost_eur"],
                last_price=price,
                last_price_date=price_timestamp if price > 0 else None,
            ))
            s.add(HoldingLot(
                id=lot_id, user_id=user_id, holding_id=holding_id,
                lot_date=preview["as_of"], quantity=holding["quantity"],
                cost_total=holding["cost_eur"], cost_eur=holding["cost_eur"],
                rate_at_buy=1.0,
            ))
            transaction_key = sha256(
                f"{marker}|holding|{holding['symbol']}".encode("utf-8")).hexdigest()
            s.add(PortfolioTransaction(
                id=transaction_id, user_id=user_id, holding_id=holding_id,
                broker="opening_snapshot", account_ref="", dedupe_key=transaction_key,
                import_batch_id=preview["payload_hash"], side="buy",
                trade_date=preview["as_of"], symbol=holding["symbol"],
                name=holding["name"], quantity=holding["quantity"],
                price=(holding["cost_eur"] / holding["quantity"]), currency="EUR",
                fx_rate=1.0, gross_eur=holding["cost_eur"], fees_eur=0.0,
                tax_eur=0.0, net_cash_eur=-holding["cost_eur"],
                basis_eur=holding["cost_eur"],
                lot_allocations=[{"lot_id": lot_id,
                                  "quantity": holding["quantity"],
                                  "cost_eur": holding["cost_eur"]}],
            ))
            if price > 0:
                s.add(HoldingPrice(
                    holding_id=holding_id, date=preview["as_of"], price=price,
                    quantity=holding["quantity"], rate=1.0,
                    value_eur=holding["current_value_eur"],
                ))
            log_audit(s, user_id, "CREATE", "holdings", holding_id,
                      {"opening_snapshot": True, "symbol": holding["symbol"],
                       "cost_eur": holding["cost_eur"]})
            log_audit(s, user_id, "CREATE", "holding_lots", lot_id,
                      {"opening_snapshot": True, "holding_id": holding_id})
            log_audit(s, user_id, "CREATE", "portfolio_transactions",
                      transaction_id, {"opening_snapshot": True,
                                       "side": "buy", "symbol": holding["symbol"]})
            affected.extend((holding_id, lot_id, transaction_id))

        user.onboarding_complete = True
        revision = None
        if session is None:
            user.data_revision = int(user.data_revision or 0) + 1
            revision = int(user.data_revision)
        log_audit(s, user_id, "UPDATE", "users", str(user_id),
                  {"onboarding_complete": True, "opening_snapshot": True,
                   "payload_hash": preview["payload_hash"]})
        if session is None:
            s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    return CommandResult(changed=True, revision=revision,
                         affected_ids=tuple(affected))


def deposit_to_goal(user_id: int, goal_name: str, amount_eur: float, *,
                    entry_date=None, target_eur: float = 0.0,
                    deposited: float | None = None, currency: str = "EUR",
                    interest_rate: float = 0.0, notes: str = "",
                    income_id: str | None = None) -> CommandResult:
    """Move money from unallocated funds into a goal (one transaction).

    Rejects InsufficientFunds when amount exceeds the canonical unallocated
    pool. amount_eur is quantized to cents before validation. ``income_id`` is
    the income that an automatic deposit is made from."""
    from datetime import date as _date
    from db import IncomeAllocation, Savings, bump_data_revision, log_audit
    amount = _q2(_finite_amount(amount_eur, "Amount"))
    if amount <= 0:
        raise CommandError("Deposit must be greater than 0.")
    s = _session()
    try:
        available = _unallocated_eur_in_session(s, user_id)
        if amount > available + 0.005:
            raise InsufficientFunds(
                f"Insufficient funds: {amount:.2f} € requested, "
                f"{available:.2f} € unallocated.")
        row = Savings(
            user_id=user_id, goal_name=goal_name,
            date=entry_date or _date.today(),
            target_eur=float(target_eur or 0.0),
            deposited=float(deposited if deposited is not None else amount),
            currency=currency, deposited_eur=amount,
            interest_rate=float(interest_rate or 0.0),
            balance_eur=0.0, notes=notes or "",
        )
        s.add(row)
        s.flush()
        rid = row.id
        if income_id is not None:
            s.add(IncomeAllocation(record_id=rid, income_id=income_id,
                                   user_id=user_id))
        log_audit(s, user_id, "CREATE", "savings", rid,
                  {"goal": goal_name, "deposited_eur": amount})
        # The revision bump rides the WRITE transaction (5A-2 receipt shape):
        # a bump failure now rolls the money row back with it instead of
        # committing the row and failing afterwards — which would leave a
        # committed write behind a released idempotency claim.
        revision = bump_data_revision(int(user_id), session=s)
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=revision, affected_ids=(rid,))


def withdraw_from_goal(user_id: int, goal_name: str, amount_eur: float, *,
                       entry_date=None, target_eur: float = 0.0,
                       currency: str = "EUR", interest_rate: float | None = None,
                       notes: str = "",
                       deposited: float | None = None) -> CommandResult:
    """Move money from a goal back to unallocated funds (negative deposit row).

    Rejects when amount exceeds the goal's POSTED principal (deposits minus
    withdrawals; posted interest credits count once they exist). No clamp:
    overdrafts are prevented by this validation, not masked on read.
    interest_rate defaults to the goal's current rate so the accrual chain
    keeps its earning configuration across withdrawals.
    deposited defaults to None = legacy behavior (stored as -amount_eur);
    callers moving NATIVE money pass deposited=-native_amount so the
    (deposited, currency, deposited_eur) triple stays consistent for sync
    (savings (deposited, deposited_eur) is a derived pair)."""
    from datetime import date as _date
    from db import Savings, bump_data_revision, log_audit
    amount = _q2(_finite_amount(amount_eur, "Amount"))
    if amount <= 0:
        raise CommandError("Withdrawal must be greater than 0.")
    s = _session()
    try:
        principal = _goal_principal_eur(s, user_id, goal_name)
        if amount > principal + 0.005:
            raise InsufficientFunds(
                f"Withdrawal exceeds spendable goal principal: "
                f"{amount:.2f} € requested, {principal:.2f} € available.")
        if interest_rate is None:
            last = (s.query(Savings.interest_rate)
                    .filter(Savings.user_id == user_id,
                            Savings.goal_name == goal_name,
                            Savings.is_deleted.isnot(True),
                            Savings.deposited_eur > 0)
                    .order_by(Savings.date.desc(), Savings.created_at.desc())
                    .first())
            rate = float(last[0]) if last and last[0] is not None else 0.0
        else:
            rate = float(interest_rate)
        row = Savings(
            user_id=user_id, goal_name=goal_name,
            date=entry_date or _date.today(),
            target_eur=float(target_eur or 0.0),
            deposited=float(deposited if deposited is not None else -amount),
            currency=currency, deposited_eur=-amount,
            interest_rate=rate,
            balance_eur=0.0, notes=notes or "Withdrawal",
        )
        s.add(row)
        s.flush()
        rid = row.id
        log_audit(s, user_id, "CREATE", "savings", rid,
                  {"goal": goal_name, "withdrawn_eur": amount})
        # In-transaction revision bump (5A-2 receipt shape): see
        # deposit_to_goal — a bump failure rolls the withdrawal back too.
        revision = bump_data_revision(int(user_id), session=s)
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=revision, affected_ids=(rid,))


def open_term_from_goal(user_id: int, goal_name: str, name: str,
                        amount_eur: float, annual_rate: float,
                        start_date, maturity_date, *,
                        currency: str = "EUR", amount: float | None = None,
                        target_eur: float = 0.0, interest_rate: float = 0.0,
                        notes: str = "",
                        deposited: float | None = None) -> CommandResult:
    """Open a fixed-term deposit funded FROM a goal — zero-sum in one txn.

    Writes BOTH legs atomically: the active SavingsAccount row and the
    matching negative goal debit row. Rejects when the goal principal is too
    small, dates are inverted, or rate/name invalid.
    deposited defaults to None = legacy behavior (the debit stores -amount_eur
    in the NATIVE field); callers moving NATIVE money pass deposited=-native
    so the goal debit's (deposited, currency, deposited_eur) triple stays
    consistent for sync (REQUIRED-B, backlog #38 fix #1 — savings
    (deposited, deposited_eur) is a _DERIVED_PAIRS entry)."""
    from db import Savings, SavingsAccount, log_audit
    if not str(name or "").strip():
        raise CommandError("The term account needs a name.")
    amt = _q2(_finite_amount(amount_eur, "Amount"))
    if amt <= 0:
        raise CommandError("Term amount must be greater than 0.")
    rate = _finite_amount(annual_rate, "Annual rate")
    if rate < 0 or rate > 100:
        raise CommandError("Annual rate must be between 0 and 100.")
    if maturity_date <= start_date:
        raise CommandError("Maturity date must be after the start date.")
    s = _session()
    try:
        principal = _goal_principal_eur(s, user_id, goal_name)
        if amt > principal + 0.005:
            raise InsufficientFunds(
                f"Goal '{goal_name}' holds {principal:.2f} € — "
                f"cannot lock {amt:.2f} € into a term deposit.")
        acc = SavingsAccount(
            user_id=user_id, goal_name=goal_name, name=str(name).strip(),
            amount=float(amount if amount is not None else amt),
            currency=currency, amount_eur=amt, annual_rate=rate,
            start_date=start_date, maturity_date=maturity_date,
            status="active", notes=notes or "",
        )
        s.add(acc)
        s.flush()
        debit = Savings(
            user_id=user_id, goal_name=goal_name,
            date=start_date, target_eur=float(target_eur or 0.0),
            deposited=float(deposited if deposited is not None else -amt),
            currency=currency, deposited_eur=-amt,
            interest_rate=float(interest_rate or 0.0),
            balance_eur=0.0,
            notes=f"Term opened: {str(name).strip()} ({acc.id[:8]})",
        )
        s.add(debit)
        s.flush()
        aid = acc.id
        log_audit(s, user_id, "CREATE", "savings_accounts", aid,
                  {"goal": goal_name, "amount_eur": amt, "annual_rate": rate,
                   "debit_row": debit.id})
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=_bump(user_id), affected_ids=(aid,))


def settle_term_account(user_id: int, account_id: str, *,
                        realized_interest_eur: float,
                        payout_date=None,
                        deposited: float | None = None,
                        check=None) -> CommandResult:
    """Withdraw a term deposit into its goal — principal + realized interest,
    exactly once, in ONE transaction.

    Legs (all same txn): credit principal to goal, book realized interest as
    an income row (source 'Term interest'), credit the interest to the goal,
    close the account. Idempotent: a retry finds the settlement_ref rows and
    returns changed=False instead of re-crediting.
    deposited defaults to None = legacy behavior (the principal credit stores
    amount_eur in the NATIVE field); callers moving NATIVE money pass
    deposited=native_principal so the credit's (deposited, currency,
    deposited_eur) triple stays consistent for sync (REQUIRED-B, backlog #38
    fix #2).

    ``check(session)`` runs first in the transaction and may raise."""
    from datetime import date as _date
    from db import Savings, SavingsAccount, Income, log_audit
    interest = _q2(max(_finite_amount(realized_interest_eur, "Realized interest"), 0.0))
    ref = f"term-settle:{account_id}"
    s = _session()
    try:
        if check is not None:
            check(s)
        acc = s.query(SavingsAccount).filter(
            SavingsAccount.id == str(account_id),
            SavingsAccount.user_id == user_id).first()
        if acc is None:
            return CommandResult(changed=False, revision=None, affected_ids=())
        existing_income = s.query(Income).filter(
            Income.settlement_ref == ref,
            Income.is_deleted.isnot(True)).first()
        if existing_income is not None or str(acc.status) == "closed":
            # Already settled (crash-retry or double click) — no-op.
            s.rollback()
            return CommandResult(changed=False, revision=None,
                                 affected_ids=(str(account_id),))
        principal = _q2(float(acc.amount_eur or 0.0))
        goal = str(acc.goal_name)
        pay_day = payout_date or _date.today()
        # The payout earns the rate of the goal, not the rate of the term: a
        # deposit sets the rate for the whole goal from its date on.
        # A payout in the past takes the rate of that day.
        last_deposit = (s.query(Savings.interest_rate)
                        .filter(Savings.user_id == user_id,
                                Savings.goal_name == goal,
                                Savings.is_deleted.isnot(True),
                                Savings.date <= pay_day,
                                Savings.deposited_eur > 0)
                        .order_by(Savings.date.desc(), Savings.created_at.desc())
                        .first())
        goal_rate = float(last_deposit.interest_rate or 0.0) if last_deposit else 0.0

        principal_credit = Savings(
            user_id=user_id, goal_name=goal, date=pay_day,
            deposited=float(deposited if deposited is not None else principal),
            currency=str(acc.currency or "EUR"),
            deposited_eur=principal, interest_rate=goal_rate,
            balance_eur=0.0, notes=f"Term settlement: {acc.name}",
            settlement_ref=f"{ref}:p",
        )
        s.add(principal_credit)
        if interest > 0:
            s.add(Income(
                user_id=user_id, date=pay_day, source="Term interest",
                income_type="Investment", budgeted=interest, actual=interest,
                currency="EUR", budgeted_eur=interest, actual_eur=interest,
                notes=f"Realized interest from {acc.name}", settlement_ref=ref,
            ))
            s.add(Savings(
                user_id=user_id, goal_name=goal, date=pay_day,
                deposited=interest, currency="EUR", deposited_eur=interest,
                interest_rate=goal_rate,
                balance_eur=0.0, notes=f"Term interest: {acc.name}",
                settlement_ref=f"{ref}:i",
            ))
        acc.status = "closed"
        s.flush()
        log_audit(s, user_id, "UPDATE", "savings_accounts", str(account_id),
                  {"settled": True, "principal_eur": principal,
                   "interest_eur": interest, "ref": ref})
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=(str(account_id),))


def post_monthly_interest(user_id: int, *, asof=None) -> CommandResult:
    """Post accrued savings interest for all goals up to `asof` (default:
    end of the previous month) — the locked daily-accrual/monthly-payout model.

    For every goal: pending = ACT/365 daily accrual on the POSTED balance
    since the last event (deposit, withdrawal, or earlier posting). Pending
    ≥ €0.01 books TWO rows in one txn per goal: an income row
    (source 'Savings interest', settlement_ref = accrual marker) and a goal
    credit row (accrual_key = marker). Unique indexes make reruns no-ops.
    Already-posted accrual is subtracted from EVERY marker row regardless of
    its date, and a negative remainder against a later-dated posting is a
    no-op: an out-of-order earlier `asof` can neither re-book accrual a
    later posting already consumed (repeatable income inflation — the
    pre-2026-10 date-bounded filter let each distinct past month double-book)
    nor book a phantom clawback for the posting's own terminal day; a genuine
    shortfall still claws back at the next in-order posting, where every
    marker row is dated ≤ asof."""
    from datetime import date as _date, timedelta
    from decimal import Decimal
    import sqlalchemy as sa
    import finance as fin
    from db import Savings, Income, log_audit
    if asof is None:
        today = _date.today()
        asof = today.replace(day=1) - timedelta(days=1)
    marker_month = f"{asof.year}-{asof.month:02d}"
    s = _session()
    affected: list[str] = []
    try:
        goals = [g for (g,) in s.query(Savings.goal_name).filter(
            Savings.user_id == user_id,
            Savings.is_deleted.isnot(True),
            Savings.goal_name.isnot(None)).distinct().all()]
        for goal in goals:
            # user-scoped marker: the accrual/settlement unique indexes are
            # global, so the user id MUST be part of the key (two users may
            # share a goal name). Old-format rows without a user segment
            # still count toward `due` via posted_val — no migration needed.
            marker = f"savings-interest:{user_id}:{goal}:{marker_month}"
            already = s.query(Savings).filter(
                Savings.user_id == user_id,
                Savings.accrual_key == marker).first()
            if already is not None:
                continue
            rows = s.query(Savings.date, Savings.deposited_eur,
                           Savings.interest_rate).filter(
                Savings.user_id == user_id,
                Savings.goal_name == goal,
                Savings.is_deleted.isnot(True)).all()
            timeline_rows = [
                {"date": r[0], "deposited_eur": r[1], "interest_rate": r[2]}
                for r in rows]
            accrued = Decimal(str(fin.goal_balance_timeline(
                timeline_rows, asof=asof)["accrued_interest_eur"]))
            # interest already posted for this goal — sum EVERY marker row,
            # with NO date bound: the accrual walk is cumulative, so an
            # earlier-`asof` window must still see a later-dated posting
            # that already consumed its accrual (a `date <= asof` filter
            # made out-of-order calls re-book interest under each month's
            # fresh marker — live-confirmed double-book, security gate).
            posted_val = s.query(
                sa.func.coalesce(sa.func.sum(Savings.deposited_eur), 0.0)).filter(
                Savings.user_id == user_id,
                Savings.goal_name == goal,
                Savings.accrual_key.isnot(None),
                Savings.is_deleted.isnot(True)).scalar()
            due = float(accrued - Decimal(str(float(posted_val or 0.0))))
            if abs(due) < 0.01:
                continue
            if due < 0:
                # The posting's own window carries a +1 terminal day the
                # earlier walk cannot see (its segment stops at the posting
                # date), so `due` lands a hair negative when a later-dated
                # posting already covers this window — that is coverage,
                # not an over-post: skip. WITHOUT a later-dated marker row
                # a negative `due` is a genuine in-order clawback (balance
                # cut after posting) and stays booked as before.
                later_posted = s.query(Savings.id).filter(
                    Savings.user_id == user_id,
                    Savings.goal_name == goal,
                    Savings.accrual_key.isnot(None),
                    Savings.is_deleted.isnot(True),
                    Savings.date > asof).first()
                if later_posted is not None:
                    continue
            # goal's current earning rate (latest deposit row) — carried onto
            # the credit row so future accrual keeps its configuration
            last_rate = (s.query(Savings.interest_rate)
                         .filter(Savings.user_id == user_id,
                                 Savings.goal_name == goal,
                                 Savings.is_deleted.isnot(True),
                                 Savings.deposited_eur > 0)
                         .order_by(Savings.date.desc(), Savings.created_at.desc())
                         .first())
            rate = float(last_rate[0]) if last_rate and last_rate[0] is not None else 0.0
            s.add(Income(
                user_id=user_id, date=asof, source="Savings interest",
                income_type="Investment", budgeted=due, actual=due,
                currency="EUR", budgeted_eur=due, actual_eur=due,
                notes=f"Accrued interest {marker_month} — {goal}",
                settlement_ref=marker,
            ))
            credit = Savings(
                user_id=user_id, goal_name=goal, date=asof,
                deposited=due, currency="EUR", deposited_eur=due,
                interest_rate=rate, balance_eur=0.0,
                notes=f"Interest posted {marker_month}", accrual_key=marker,
            )
            s.add(credit)
            s.flush()
            log_audit(s, user_id, "CREATE", "savings", credit.id,
                      {"accrual": marker, "interest_eur": due})
            affected.append(credit.id)
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    rev = _bump(user_id) if affected else None
    return CommandResult(changed=bool(affected), revision=rev,
                         affected_ids=tuple(affected))


def soft_delete_goal_checked(user_id: int, goal_name: str) -> CommandResult:
    """Soft-delete a savings goal — blocked while it still holds value.

    A non-empty goal (posted principal ≠ 0 or active term accounts) must be
    withdrawn/settled first: deletion must never silently release or destroy
    allocated money."""
    from datetime import datetime, timezone
    from db import bump_data_revision, get_engine, Savings, SavingsAccount, log_audit
    from sqlalchemy.orm import sessionmaker
    s = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        principal = _goal_principal_eur(s, user_id, goal_name)
        active_terms = s.query(SavingsAccount).filter(
            SavingsAccount.user_id == user_id,
            SavingsAccount.goal_name == goal_name,
            SavingsAccount.status == "active",
            SavingsAccount.is_deleted.isnot(True)).count()
        if abs(principal) > 0.005 or active_terms:
            raise CommandError(
                f"Goal '{goal_name}' is not empty "
                f"({principal:.2f} € principal, {active_terms} active term "
                "accounts). Withdraw the money or settle the terms first.")
        now = datetime.now(timezone.utc)
        rows = s.query(Savings).filter(
            Savings.user_id == user_id,
            Savings.goal_name == goal_name,
            Savings.is_deleted.isnot(True)).all()
        affected: list[str] = []
        for row in rows:
            row.is_deleted = True
            row.deleted_at = now
            log_audit(s, user_id, "DELETE", "savings", row.id,
                      {"soft": True, "goal_delete": True})
            affected.append(row.id)
        # In-transaction revision bump (5A-2 receipt shape): see
        # deposit_to_goal — a bump failure rolls the soft-deletes back too.
        revision = bump_data_revision(int(user_id), session=s) \
            if affected else None
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=bool(affected), revision=revision,
                         affected_ids=tuple(affected))


def archive_goal_checked(user_id: int, goal_name: str, *,
                         check=None) -> CommandResult:
    """Desktop Plan archive: soft-delete every live row of one goal.

    Differs from soft_delete_goal_checked (the service-parity delete, which
    refuses a goal that still holds principal): the Plan archive is allowed
    on an UNCONFIGURED deposit-name (no live row stamps a target_eur > 0 —
    the resurrect-path parity: names are cheap) and on a fully-withdrawn
    configured goal; a CONFIGURED goal that still holds principal, or one
    with active term accounts, must be settled first.

    ``check(session)`` runs first in the transaction and may raise."""
    from datetime import datetime, timezone
    from db import bump_data_revision, get_engine, Savings, SavingsAccount, log_audit
    from sqlalchemy.orm import sessionmaker
    s = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        if check is not None:
            check(s)
        principal = _goal_principal_eur(s, user_id, goal_name)
        configured = s.query(Savings.id).filter(
            Savings.user_id == user_id,
            Savings.goal_name == goal_name,
            Savings.is_deleted.isnot(True),
            Savings.target_eur > 0).first() is not None
        active_terms = s.query(SavingsAccount).filter(
            SavingsAccount.user_id == user_id,
            SavingsAccount.goal_name == goal_name,
            SavingsAccount.status == "active",
            SavingsAccount.is_deleted.isnot(True)).count()
        if (configured and abs(principal) > 0.005) or active_terms:
            raise CommandError(
                f"Goal '{goal_name}' is not empty "
                f"({principal:.2f} € principal, {active_terms} active term "
                "accounts). Withdraw the money or settle the terms first.")
        now = datetime.now(timezone.utc)
        rows = s.query(Savings).filter(
            Savings.user_id == user_id,
            Savings.goal_name == goal_name,
            Savings.is_deleted.isnot(True)).all()
        affected: list[str] = []
        for row in rows:
            row.is_deleted = True
            row.deleted_at = now
            log_audit(s, user_id, "DELETE", "savings", row.id,
                      {"soft": True, "goal_delete": True})
            affected.append(row.id)
        # In-transaction revision bump (5A-2 receipt shape): see
        # deposit_to_goal — a bump failure rolls the soft-deletes back too.
        revision = bump_data_revision(int(user_id), session=s) \
            if affected else None
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=bool(affected), revision=revision,
                         affected_ids=tuple(affected))


def soft_delete_account_checked(user_id: int, account_id: str, *,
                                check=None) -> CommandResult:
    """Soft-delete a term account — blocked while active with value.

    Settle (withdraw) first: deleting an active account would otherwise make
    its principal vanish from the allocations without returning it anywhere.

    ``check(session)`` runs first in the transaction and may raise."""
    from datetime import datetime, timezone
    from db import get_engine, SavingsAccount, log_audit
    from sqlalchemy.orm import sessionmaker
    s = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        if check is not None:
            check(s)
        acc = s.query(SavingsAccount).filter(
            SavingsAccount.id == str(account_id),
            SavingsAccount.user_id == user_id).first()
        if acc is None:
            return CommandResult(changed=False, revision=None, affected_ids=())
        if str(acc.status) == "active" and abs(float(acc.amount_eur or 0.0)) > 0.005:
            raise CommandError(
                f"'{acc.name}' is an active term holding "
                f"{float(acc.amount_eur):.2f} €. Withdraw (settle) it first — "
                "deleting it would lose track of the money.")
        acc.is_deleted = True
        acc.deleted_at = datetime.now(timezone.utc)
        log_audit(s, user_id, "DELETE", "savings_accounts", str(account_id),
                  {"soft": True})
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=(str(account_id),))


# ── E4 (R3): row-level money-safety guards for savings rows ──────────────────
#
# The savings page edits/trashes ONE Savings row at a time. Rows that are a
# leg of another money flow ("system legs") must never be re-amounted or
# trashed from the row editor: deleting a term-open debit releases the
# allocation while the term account still holds the money; deleting a posted
# interest credit leaves its income twin live, inflates unallocated funds by
# the interest and burns the accrual-marker month; deleting a wishlist debit
# or a settlement credit breaks the paired ledger the owning flow still
# tracks. The owning flows keep their own compensating commands (settle,
# refund, withdraw) — the row editor just REJECTS, naming the owner.


def _system_leg_owner(s, user_id: int, row) -> str | None:
    """Name the money flow owning a Savings system-leg row (None = user row).

    System legs are written — and reversed — ONLY by their owning commands:
      * accrual_key 'savings-interest:...'  — monthly interest posting;
      * settlement_ref 'term-settle:...'    — term settlement credits;
      * settlement_ref 'term-edit:...'      — goal debits and credits of an
        edited term amount;
      * settlement_ref 'wishlist-buy:...'   — wishlist buy/refund debits
        (refund tombstones keep the prefix: restoring one would double-count
        the reversal);
      * term ALLOCATION debits (no marker): the open_term_from_goal debit
        whose notes embed the funded account's id prefix — resolved while the
        account exists, trashed or not (the debit must stay guarded even after
        its account is settled and trashed) — and create_opening_snapshot's
        'Opening term allocation: <name>' debit, which embeds no id at all.
    """
    import re
    from db import SavingsAccount
    accrual = str(getattr(row, "accrual_key", "") or "")
    if accrual:
        return "monthly interest posting"
    ref = str(getattr(row, "settlement_ref", "") or "")
    if ref.startswith("term-settle:"):
        return "term settlement"
    if ref.startswith("term-edit:"):
        return "term deposit"
    if ref.startswith("wishlist-buy:"):
        return "wishlist buy/refund"
    if ref:
        return "an automated money flow"
    if float(row.deposited_eur or 0.0) < 0:
        notes = str(row.notes or "")
        if notes.startswith("Opening term allocation:"):
            return "term deposit"
        m = re.search(r"\(([0-9a-fA-F]{8})\)\s*$", notes)
        if m and s.query(SavingsAccount).filter(
                SavingsAccount.user_id == user_id,
                SavingsAccount.id.like(f"{m.group(1)}%")).first() is not None:
            return "term deposit"
    return None


def soft_delete_savings_row_checked(user_id: int, savings_id: str,
                                    session=None, *,
                                    confirmed: bool = False) -> CommandResult:
    """Soft-delete ONE savings row from the page's row editor — reject system
    legs (E4/R3): trashing a leg of another money flow would release or
    double-count money the owning flow still tracks. Ordinary deposits and
    withdrawals move to the trash exactly as the page intends.

    With ``session``, the caller owns the transaction: it commits and bumps
    the revision (also in update_savings_row_checked)."""
    from datetime import datetime, timezone
    from db import Savings, log_audit
    s = session or _session()
    try:
        row = s.query(Savings).filter(
            Savings.id == str(savings_id),
            Savings.user_id == user_id).first()
        if row is None:
            return CommandResult(changed=False, revision=None, affected_ids=())
        owner = _system_leg_owner(s, user_id, row)
        if owner == "term deposit":
            raise CommandError(
                "This row is the allocation debit for a term deposit — it is "
                "owned by the term deposit flow and cannot be moved to trash "
                "(the term account still holds the money). Withdraw (settle) "
                "the term deposit instead.")
        if owner is not None:
            raise CommandError(
                f"This row is a system ledger row owned by the {owner} flow — "
                "it cannot be moved to trash here (its paired ledger legs "
                "would go out of sync). Reverse it through the owning flow.")
        before = (_goal_principal_eur(s, user_id, row.goal_name),
                  _unallocated_eur_in_session(s, user_id))
        row.is_deleted = True
        row.deleted_at = datetime.now(timezone.utc)
        _confirm_negative(s, user_id, row.goal_name, before, confirmed)
        log_audit(s, user_id, "DELETE", "savings", str(row.id),
                  {"soft": True, "row_delete": True})
        if session is None:
            s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    return CommandResult(changed=True, revision=None if session else _bump(user_id),
                         affected_ids=(str(row.id),))


_ROW_MONEY_FIELDS = {"deposited": "amount", "deposited_eur": "amount",
                     # R2: date feeds goal_balance_timeline / posted_val
                     # (backdating a credit inflates the next month's due);
                     # interest_rate is the in-flight accrual rate.
                     "date": "date", "interest_rate": "interest rate"}
_ROW_MARKER_FIELDS = {"accrual_key": "accrual marker",
                      "settlement_ref": "settlement reference"}


def update_savings_row_checked(user_id: int, savings_id: str,
                               updates: dict, session=None, *,
                               confirmed: bool = False) -> CommandResult:
    """Edit ONE savings row from the page's row editor — system legs keep the
    fields their owning flow depends on (E4/R3 + rework R1/R2).

    A row owned by another money flow rejects CHANGES to: the amount fields
    (``deposited`` / ``deposited_eur``), ``date`` (timeline / posted_val
    input), ``interest_rate`` (in-flight accrual rate) and its marker columns
    (``accrual_key`` / ``settlement_ref`` — never strippable through the
    setattr path). Notes-classified term allocation debits additionally
    reject ``notes`` changes (the note is what identifies the funded account);
    marker-classified legs may keep harmless notes edits. Submitting stored
    values unchanged passes (dialog round-trips). Ordinary rows keep the
    previous editor semantics: every supplied field is applied."""
    from datetime import datetime as _datetime
    from db import Savings, log_audit
    s = session or _session()
    try:
        row = s.query(Savings).filter(
            Savings.id == str(savings_id),
            Savings.user_id == user_id).first()
        if row is None:
            raise CommandError("Savings entry not found.")
        clean = dict(updates or {})
        owner = _system_leg_owner(s, user_id, row)
        if owner is not None:
            owned = ("This row is a system ledger row owned by another money "
                     "flow (term deposit allocation, term settlement, "
                     "wishlist buy/refund or interest posting)")
            for fields in (_ROW_MARKER_FIELDS, _ROW_MONEY_FIELDS):
                for k, what in fields.items():
                    if k not in clean:
                        continue
                    if k in _ROW_MARKER_FIELDS:
                        changed = (str(clean[k] or "")
                                   != str(getattr(row, k, None) or ""))
                    elif k == "date":
                        new_d = clean[k]
                        if isinstance(new_d, _datetime):
                            new_d = new_d.date()
                        changed = new_d != row.date
                    else:
                        try:
                            new_f = float(clean[k])
                        except (TypeError, ValueError):
                            raise CommandError(f"{k} must be a number.")
                        changed = (abs(new_f - float(getattr(row, k) or 0.0))
                                   > 0.005)
                    if changed:
                        raise CommandError(
                            f"{owned} — its {what} cannot be edited here. "
                            "Reverse it through the owning flow.")
                    clean.pop(k)   # identical value: nothing to write
            if owner == "term deposit" and "notes" in clean:
                # R1: the note is the classification anchor for term
                # allocation debits — erasing it would drop the row out of
                # every money-safety guard.
                if str(clean["notes"] or "") != str(row.notes or ""):
                    raise CommandError(
                        "This row is the allocation debit for a term deposit "
                        "— its note is what identifies the funded term "
                        "account and cannot be edited here.")
                clean.pop("notes")
        if not clean:
            return CommandResult(changed=False, revision=None,
                                 affected_ids=(str(savings_id),))
        before = (_goal_principal_eur(s, user_id, row.goal_name),
                  _unallocated_eur_in_session(s, user_id))
        for k, v in clean.items():
            if hasattr(row, k):
                setattr(row, k, v)
        _confirm_negative(s, user_id, row.goal_name, before, confirmed)
        log_audit(s, user_id, "UPDATE", "savings", str(savings_id), clean)
        if session is None:
            s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    return CommandResult(changed=True, revision=None if session else _bump(user_id),
                         affected_ids=(str(savings_id),))


def restore_savings_row_checked(user_id: int, savings_id: str, *,
                                confirmed: bool = False,
                                check=None) -> CommandResult:
    """Restore ONE trashed savings row — reject system legs (E4 rework R3):
    the owning flow's compensating command already booked the reversal
    (e.g. a refund tombstones its wishlist debit), so resurrecting the leg
    would double-count it. Ordinary trashed rows restore exactly as the page
    intends.

    ``check(session)`` runs first in the transaction and may raise."""
    from db import Savings, bump_data_revision, log_audit
    s = _session()
    try:
        if check is not None:
            check(s)
        row = s.query(Savings).filter(
            Savings.id == str(savings_id),
            Savings.user_id == user_id).first()
        if row is None:
            s.rollback()
            return CommandResult(changed=False, revision=None, affected_ids=())
        owner = _system_leg_owner(s, user_id, row)
        if owner is not None:
            raise CommandError(
                f"This row is a system ledger row owned by the {owner} flow — "
                "it cannot be restored from the trash here (its reversal is "
                "already booked; restoring it would double-count the leg).")
        before = (_goal_principal_eur(s, user_id, row.goal_name),
                  _unallocated_eur_in_session(s, user_id))
        row.is_deleted = False
        row.deleted_at = None
        _confirm_negative(s, user_id, row.goal_name, before, confirmed)
        log_audit(s, user_id, "RESTORE", "savings", str(row.id),
                  {"row_restore": True})
        # In-transaction revision bump (5A-2 receipt shape): see
        # deposit_to_goal — a bump failure rolls the restore back too.
        revision = bump_data_revision(int(user_id), session=s)
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=revision,
                         affected_ids=(str(row.id),))


def restore_savings_account_checked(user_id: int, account_id: str, *,
                                    check=None) -> CommandResult:
    """Restore ONE trashed term account — the FIN-04 delete guard, mirrored
    (E4 follow-up). soft_delete_account_checked only allows trashing an
    account that holds no locked value (settled/closed or ~zero amount), so
    restore must refuse the rest: an ACTIVE account with value sitting in the
    trash has its money counted as spendable goal principal (the term
    allocation no longer counts it) — resurrecting it would re-lock money the
    goal may already have paid out. The linked goal must still exist too: an
    account restored under a deleted goal would hold value against a ledger
    that is gone. Valid restores get the usual one-txn write + audit +
    revision bump; unknown ids are a changed=False no-op.

    ``check(session)`` runs first in the transaction and may raise."""
    from db import Savings, SavingsAccount, log_audit
    s = _session()
    try:
        if check is not None:
            check(s)
        acc = s.query(SavingsAccount).filter(
            SavingsAccount.id == str(account_id),
            SavingsAccount.user_id == user_id).first()
        if acc is None:
            s.rollback()
            return CommandResult(changed=False, revision=None, affected_ids=())
        if acc.is_deleted is not True:
            # Not in the trash — nothing to restore (idempotent retry).
            s.rollback()
            return CommandResult(changed=False, revision=None, affected_ids=())
        goal = str(acc.goal_name or "")
        goal_exists = (s.query(Savings.id).filter(
            Savings.user_id == user_id,
            Savings.goal_name == goal,
            Savings.is_deleted.isnot(True)).first() is not None)
        if not goal_exists:
            raise CommandError(
                f"The goal '{goal}' of term deposit '{acc.name}' no longer "
                "exists — it cannot be restored from the trash (its money "
                "would be orphaned). Restore the goal's entries first.")
        if str(acc.status) == "active" and abs(float(acc.amount_eur or 0.0)) > 0.005:
            raise CommandError(
                f"'{acc.name}' is an active term holding "
                f"{float(acc.amount_eur):.2f} € — it cannot be restored from "
                "the trash (restoring it would re-lock money its goal has "
                "already released). Withdraw (settle) it through the term "
                "flow first.")
        acc.is_deleted = False
        acc.deleted_at = None
        log_audit(s, user_id, "RESTORE", "savings_accounts", str(acc.id),
                  {"account_restore": True})
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=(str(acc.id),))


# ── FIN-08: atomic loan payments, payoff invariant, archive flow ─────────────
#
# A loan payment is ONE transaction writing every leg: the linked expense row
# (the single cash-outflow representation — the surcharge is INCLUSIVE inside
# amount_eur and is never added on top), the schedule-derived principal/
# interest split (pinned into the audit details for reporting), and — when the
# payoff invariant is met — the paid_off status flip. Rejections raise
# CommandError subclasses before anything is written; nothing is clamped or
# swallowed. Archiving flips the status exactly once and keeps every payment
# row; reopening restores the active calculations.

EUR_TOLERANCE = 0.01  # locked money equality tolerance (€0.01)


class LoanError(CommandError):
    """Base class for loan command rejections."""


class LoanNotFound(LoanError):
    """The loan id does not exist for this user."""


class LoanArchived(LoanError):
    """The loan is archived (paid_off); new payments are rejected."""


class LoanOverpayment(LoanError):
    """The principal component exceeds the remaining balance beyond €0.01."""


class LoanNotPaidOff(LoanError):
    """Archive requested while the computed remaining balance is above €0.01."""


def _loan_in_session(s, user_id: int, loan_id: str):
    # Soft-deleted loans are excluded: every caller is a mutation entry point
    # (record_loan_payment / archive_loan / reopen_loan) that must treat a
    # deleted loan exactly like an unknown one (E2 parity with the deleted_at
    # filters in _unallocated_eur_in_session and db.get_loans).
    from db import Loan
    return s.query(Loan).filter(
        Loan.id == str(loan_id), Loan.user_id == user_id,
        Loan.deleted_at.is_(None)).first()


def _loan_history_records(s, user_id: int, loan_id: str) -> list[dict]:
    """Non-deleted payment expenses of a loan as loan_schedule inputs.

    Each record carries date / amount_eur / surcharge_eur read back from the
    stored columns; the schedule derives the principal component itself
    (total − surcharge), so history reconstruction never needs extra columns.
    """
    from db import Expense
    rows = (s.query(Expense.date, Expense.amount_eur, Expense.loan_surcharge_eur)
            .filter(Expense.user_id == user_id,
                    Expense.loan_id == str(loan_id),
                    Expense.is_deleted.isnot(True))
            .all())
    records = []
    for d, amt, surch in rows:
        if d is None:
            continue
        records.append({
            "date": d,
            "amount_eur": float(amt or 0.0),
            "surcharge_eur": max(float(surch or 0.0), 0.0),
        })
    records.sort(key=lambda r: r["date"])
    return records


def _loan_schedule_for(s_loan, payments: list, asof) -> dict:
    import finance as fin
    from datetime import date as _date
    start = s_loan.start_date or _date.today()
    return fin.loan_schedule(
        float(s_loan.principal_eur or 0.0), float(s_loan.annual_rate or 0.0),
        int(s_loan.term_months or 1), start, int(s_loan.payment_day or 1),
        payments, asof=asof)


def record_loan_payment(user_id: int, loan_id: str, amount_eur: float, date, *,
                        interest_component: float | None = None,
                        surcharge_eur: float = 0.0,
                        payment_type: str = "regular",
                        currency: str = "EUR",
                        amount: float | None = None,
                        notes: str = "",
                        income_id: str | None = None,
                        session=None) -> CommandResult:
    """Log one loan payment atomically (expense + split + payoff flip).

    ``income_id`` is the income that an automatic payment is made from.

    Writes in ONE transaction: the linked expense row (loan_id set; the single
    cash-outflow representation — amount_eur INCLUDES any early-repayment
    surcharge), an audit entry pinning the schedule-derived split, and — when
    the principal component reaches the remaining balance within EUR_TOLERANCE
    — the paid_off status flip with its own audit entry. One revision bump.

    The split comes from finance.loan_schedule when interest_component is not
    given: interest = balance_before · monthly rate, capped at the money
    available for principal (amount − surcharge); principal takes the rest, so
    principal + interest + surcharge == amount_eur cent-exact.

    With ``session``, the caller owns the transaction: it commits and bumps
    the revision (also in archive_loan and reopen_loan).

    Raises CommandError subclasses: LoanNotFound, LoanArchived (paying a
    paid-off loan), LoanOverpayment (principal beyond balance + tolerance),
    and generic CommandError for invalid amounts/types.
    """
    import finance as fin
    from datetime import date as _date
    from db import Expense, IncomeAllocation, log_audit
    total = _q2(_finite_amount(amount_eur, "Payment amount"))
    if total <= 0:
        raise CommandError("Payment must be greater than 0.")
    surcharge = _q2(max(_finite_amount(surcharge_eur, "Surcharge"), 0.0))
    available = _q2(total - surcharge)
    if surcharge > total or available < 0:
        # The surcharge is INCLUSIVE metadata inside amount_eur — it can never
        # exceed the total payment (a fee-only payment, available == 0, is ok).
        raise CommandError("Surcharge cannot exceed the payment amount.")
    if payment_type not in {"regular", "early"}:
        raise CommandError("Payment type must be 'regular' or 'early'.")
    s = session or _session()
    try:
        loan = _loan_in_session(s, user_id, loan_id)
        if loan is None:
            raise LoanNotFound(f"Loan {loan_id} not found.")
        if str(loan.status) != "active":
            raise LoanArchived(
                f"'{loan.name}' is archived (paid off) — reopen it before "
                "logging new payments.")
        history = _loan_history_records(s, user_id, loan_id)
        split = fin.loan_payment_split(
            float(loan.principal_eur or 0.0), float(loan.annual_rate or 0.0),
            int(loan.term_months or 1), loan.start_date or _date.today(),
            int(loan.payment_day or 1), history, date, total, surcharge)
        bal_before = float(split["balance_before"])
        if interest_component is None:
            ic = float(split["interest_eur"])
        else:
            ic = _q2(_finite_amount(interest_component, "Interest component"))
            if ic < -EUR_TOLERANCE or ic > available + EUR_TOLERANCE:
                raise CommandError(
                    "Interest component must be between 0 and the payment "
                    "amount minus surcharge.")
            ic = min(max(ic, 0.0), max(available, 0.0))
        principal_component = _q2(max(available, 0.0) - ic)
        if available > bal_before + EUR_TOLERANCE:
            raise LoanOverpayment(
                f"Payment exceeds the remaining balance: "
                f"{principal_component:.2f} € principal vs "
                f"{bal_before:.2f} € outstanding on '{loan.name}' "
                f"(tolerance {EUR_TOLERANCE:.2f} €).")
        pays_off = bool(split["pays_off"])
        label = ("early repayment" if payment_type == "early" else "payment")
        exp = Expense(
            user_id=user_id, date=date,
            category="Loans & Debt", subcategory="Loan Repayment",
            description=f"{loan.name} {label}",
            amount=float(amount) if amount is not None else total,
            currency=str(currency or "EUR"),
            amount_eur=total, recurring=False,
            loan_id=str(loan_id), loan_payment_type=payment_type,
            loan_surcharge_eur=surcharge,
            notes=notes or (
                f"Loan {label}: principal {principal_component:.2f} + "
                f"interest {ic:.2f}"
                + (f" + fee {surcharge:.2f}" if surcharge > 0 else "")),
        )
        s.add(exp)
        s.flush()
        eid = exp.id
        if income_id is not None:
            s.add(IncomeAllocation(record_id=eid, income_id=income_id,
                                   user_id=user_id))
        log_audit(s, user_id, "CREATE", "expenses", eid, {
            "loan_id": str(loan_id), "payment_type": payment_type,
            "amount_eur": total, "surcharge_eur": surcharge,
            "principal_eur": principal_component, "interest_eur": ic,
            "balance_before": bal_before,
        })
        flipped = False
        if pays_off:
            loan.status = "paid_off"
            flipped = True
            log_audit(s, user_id, "UPDATE", "loans", str(loan.id),
                      {"status": "paid_off", "payoff_expense": eid,
                       "remaining_eur": round(bal_before - principal_component, 2)})
        if session is None:
            s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    affected = (eid, str(loan_id)) if flipped else (eid,)
    return CommandResult(changed=True, revision=None if session else _bump(user_id),
                         affected_ids=affected)


def archive_loan(user_id: int, loan_id: str, session=None) -> CommandResult:
    """Archive a fully paid loan (status → paid_off, history retained).

    Gated on the payoff invariant: the canonically computed remaining balance
    (from the recorded payment history via loan_schedule) must be within
    EUR_TOLERANCE of zero. Idempotent: archiving an already archived loan is
    a no-op (changed=False) — the status flips exactly once. Hard delete is
    never involved; all payment/audit history stays intact.
    """
    from datetime import date as _date
    from db import log_audit
    s = session or _session()
    try:
        loan = _loan_in_session(s, user_id, loan_id)
        if loan is None:
            raise LoanNotFound(f"Loan {loan_id} not found.")
        if str(loan.status) != "active":
            return CommandResult(changed=False, revision=None,
                                 affected_ids=(str(loan_id),))
        sched = _loan_schedule_for(
            loan, _loan_history_records(s, user_id, loan_id), _date.today())
        remaining = float(sched["remaining_balance"])
        if remaining > EUR_TOLERANCE:
            raise LoanNotPaidOff(
                f"'{loan.name}' still has {remaining:.2f} € outstanding — "
                "it can only be archived once the remaining balance is within "
                f"{EUR_TOLERANCE:.2f} €.")
        loan.status = "paid_off"
        log_audit(s, user_id, "UPDATE", "loans", str(loan.id),
                  {"status": "paid_off", "archived": True,
                   "remaining_eur": remaining})
        if session is None:
            s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    return CommandResult(changed=True, revision=None if session else _bump(user_id),
                         affected_ids=(str(loan_id),))


def reopen_loan(user_id: int, loan_id: str, session=None) -> CommandResult:
    """Reopen an archived loan (status → active); calculations resume.

    Idempotent on already-active loans. Audited + one revision bump."""
    from db import log_audit
    s = session or _session()
    try:
        loan = _loan_in_session(s, user_id, loan_id)
        if loan is None:
            raise LoanNotFound(f"Loan {loan_id} not found.")
        if str(loan.status) == "active":
            return CommandResult(changed=False, revision=None,
                                 affected_ids=(str(loan_id),))
        loan.status = "active"
        log_audit(s, user_id, "UPDATE", "loans", str(loan.id),
                  {"status": "active", "reopened": True})
        if session is None:
            s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        if session is None:
            s.close()
    return CommandResult(changed=True, revision=None if session else _bump(user_id),
                         affected_ids=(str(loan_id),))


# ── OCR-02: atomic multi-item receipt save ───────────────────────────────────

class ReceiptItemsError(CommandError):
    """Bulk receipt-save rejection (validation happens before any write)."""


def save_receipt_items(user_id: int, items: list[dict], *, entry_date=None,
                       currency: str = "EUR", category: str = "",
                       subcategory: str = "", notes: str = "",
                       source_total_eur: float | None = None,
                       merchant: str | None = None) -> CommandResult:
    """Persist reviewed receipt line items as expenses in ONE transaction.

    Every item must carry description/amount_eur (already converted by the
    page); validation of ALL items happens before ANY write, and any
    mid-transaction failure rolls the whole batch back — the receipt is
    saved completely or not at all. The revision bump happens INSIDE the
    same transaction (session-scoped), so a bump failure rolls the rows
    back too. The source receipt total is retained in each row's notes and
    in the audit group details.

    Rows MAY additionally carry a native ``amount`` in the batch
    ``currency``: when present it is stored as ``amount`` alongside
    ``currency`` with ``amount_eur`` kept as the EUR figure (a consistent
    amount/currency/amount_eur triple). When absent (legacy Streamlit
    caller), ``amount`` equals ``amount_eur`` exactly as before.
    """
    if not items:
        raise ReceiptItemsError("No reviewed items to save.")
    from utils import MAX_AMOUNT

    clean: list[tuple[str, float, float | None]] = []
    for idx, it in enumerate(items):
        desc = str(it.get("description") or "").strip()
        amt = float(it.get("amount_eur") or 0.0)
        native = it.get("amount")
        native_amt = float(native) if native is not None else None
        if not desc:
            raise ReceiptItemsError(f"Item {idx + 1} has no description.")
        if amt <= 0:
            raise ReceiptItemsError(f"Item {idx + 1} ({desc}) has no amount.")
        if amt > MAX_AMOUNT:
            raise ReceiptItemsError(
                f"Item {idx + 1} ({desc}) exceeds the per-expense limit.")
        if native_amt is not None and not 0 < native_amt <= MAX_AMOUNT:
            raise ReceiptItemsError(
                f"Item {idx + 1} ({desc}) has an invalid native amount.")
        clean.append((desc, round(amt, 2), native_amt))

    suffix = ""
    if source_total_eur is not None:
        suffix = f" [receipt total {float(source_total_eur):.2f}]"
    base_notes = " ".join(str(notes or "").split())

    import uuid

    from db import Expense, bump_data_revision, log_audit
    s = _session()
    ids: list[str] = []
    revision: int | None = None
    try:
        for desc, amt, native_amt in clean:
            row_notes = f"{base_notes}{suffix}".strip()
            kwargs = dict(
                id=str(uuid.uuid4()), user_id=user_id,
                date=entry_date,
                category=category, subcategory=subcategory,
                description=desc,
                amount=(amt if native_amt is None else native_amt),
                currency=currency,
                amount_eur=amt, recurring=False,
                notes=row_notes,
            )
            exp = Expense(**kwargs)
            # Optional richer columns only when the model has them.
            if hasattr(exp, "entry_date") and entry_date is not None:
                exp.entry_date = entry_date
            if hasattr(exp, "suggest_source"):
                exp.suggest_source = "ocr"
            if hasattr(exp, "suggest_merchant"):
                exp.suggest_merchant = ((merchant or "").strip().lower()) or None
            s.add(exp)
            ids.append(exp.id)
        log_audit(s, user_id, "BULK_CREATE", "expenses", ",".join(ids), {
            "source": "receipt_review",
            "items": len(clean),
            "source_total_eur": source_total_eur,
        })
        # Session-scoped bump: rows + audit + revision commit atomically, so
        # a revision failure can never leave committed rows behind.
        revision = int(bump_data_revision(user_id, session=s))
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    return CommandResult(changed=True, revision=revision,
                         affected_ids=tuple(ids))


# ── D2 (item 11): %-auto-allocation of freshly logged income ─────────────────

def plan_auto_allocation(income_amount_eur: float, targets: list,
                         pool_eur: float) -> dict:
    """Pure split preview for %-auto-allocation (phone parity twin).

    Applies the SAME math as apply_auto_allocations without any side
    effects: percent split of the income across targets, pro-rata scaling
    when the request exceeds the unallocated pool (never overdrawn), and
    half-cent skips. Returns {"enabled", "requested", "scale", "scaled",
    "entries": [{type, ref, pct, amount_eur}], "skipped": [...]}.
    """
    summary = {"enabled": False, "requested": 0.0, "scale": 1.0,
               "scaled": False, "entries": [], "skipped": []}
    rules_ok = isinstance(targets, list)
    if not rules_ok:
        return summary
    usable = [t for t in targets
              if isinstance(t, dict) and float(t.get("pct") or 0.0) > 0]
    if not usable:
        return summary
    summary["enabled"] = True
    total_pct = sum(float(t["pct"]) for t in usable)
    requested = _q2(income_amount_eur * total_pct / 100.0)
    summary["requested"] = requested
    scale = 1.0
    if requested > pool_eur + 0.005 and requested > 0:
        scale = max(0.0, pool_eur) / requested
        summary["scaled"] = True
    summary["scale"] = scale
    for t in usable:
        ttype = str(t.get("type"))
        tref = str(t.get("ref"))
        pct = float(t["pct"])
        amount = _q2(income_amount_eur * pct / 100.0 * scale)
        entry = {"type": ttype, "ref": tref, "pct": pct, "amount_eur": amount}
        if amount < 0.005:
            summary["skipped"].append(entry)
            continue
        summary["entries"].append(entry)
    return summary


def apply_auto_allocations(user_id: int, *, income_amount_eur: float,
                           income_date, income_id: str | None = None) -> dict:
    """Split fresh income into goals/loans by user-defined %-rules.

    Rules live in user_settings.auto_alloc_rules:
      {"enabled": true, "targets": [{"type": "goal" or "loan",
       "ref": str, "pct": float}, ...]}

    * goal targets deposit via deposit_to_goal (pool-validating);
    * loan targets move REAL money as early repayments, capped at the
      remaining balance;
    * when requests exceed the unallocated pool every target scales down
      pro-rata (the pool is never overdrawn);
    * a per-target failure is recorded and NEVER aborts the income save;
    * ``income_id`` links each deposit and payment to its income, which is
      what undo_auto_allocations needs.

    Returns a display summary dict; only raises on programming errors.
    """
    import db
    import pandas as _pd
    import finance as fin
    from services import finance_queries as fq
    from services.savings_commands import _goal_target_and_rate
    summary = {"enabled": False, "applied": [], "skipped": [],
               "errors": [], "scaled": False}
    rules = db.get_settings(user_id).get("auto_alloc_rules") or {}
    if not isinstance(rules, dict) or not rules.get("enabled"):
        return summary
    pool = fq.unallocated_funds_eur(user_id)
    # Single source of truth for split/scale/skip math (phone previews use
    # plan_auto_allocation directly):
    plan = plan_auto_allocation(income_amount_eur,
                                rules.get("targets") or [], pool)
    if not plan["enabled"]:
        return summary
    summary["enabled"] = True
    summary["scaled"] = plan["scaled"]
    for entry in plan["entries"]:
        ttype = str(entry["type"])
        tref = str(entry["ref"])
        pct = float(entry["pct"])
        amount = float(entry["amount_eur"])
        try:
            if ttype == "goal":
                # The newest deposit defines the goal's target and rate, so a
                # deposit without them would reset both to 0.
                target, rate = _goal_target_and_rate(user_id, tref)
                res = deposit_to_goal(user_id, goal_name=tref,
                                      amount_eur=amount,
                                      entry_date=income_date,
                                      target_eur=target, interest_rate=rate,
                                      income_id=income_id)
                if not getattr(res, "changed", True):
                    raise CommandError("deposit was not applied")
                entry["detail"] = "deposited to goal"
                summary["applied"].append(entry)
            elif ttype == "loan":
                loans_df = db.get_loans(user_id)
                loan = None
                if not loans_df.empty:
                    m = loans_df[loans_df["id"].astype(str) == tref]
                    if not m.empty:
                        loan = m.iloc[0].to_dict()
                if loan is None:
                    raise LoanNotFound(f"Loan {tref} not found.")
                if str(loan.get("status")) != "active":
                    raise CommandError("loan is not active")
                pay_df = db.get_loan_payments(user_id, tref)
                payments = []
                for _, p in pay_df.iterrows():
                    if _pd.isna(p.get("date")):
                        continue
                    payments.append({
                        "date": p["date"].date(),
                        "amount_eur": float(p.get("amount_eur") or 0.0),
                        "surcharge_eur": float(p.get("loan_surcharge_eur") or 0.0)})
                start_d = (loan["start_date"].date()
                           if not _pd.isna(loan.get("start_date"))
                           else income_date)
                sched = fin.loan_schedule(
                    float(loan.get("principal_eur") or 0.0),
                    float(loan.get("annual_rate") or 0.0),
                    int(loan.get("term_months") or 0),
                    start_d, int(loan.get("payment_day") or 1),
                    payments, income_date)
                remaining = float(sched["remaining_balance"])
                capped = min(amount, max(0.0, remaining))
                if capped < 0.005:
                    entry["amount_eur"] = 0.0
                    summary["skipped"].append(entry)
                    continue
                entry["amount_eur"] = capped
                record_loan_payment(user_id, tref, capped, income_date,
                                    surcharge_eur=0.0,
                                    payment_type="early",
                                    notes="auto-allocation from income",
                                    income_id=income_id)
                entry["detail"] = "early repayment"
                summary["applied"].append(entry)
            else:
                raise CommandError("unknown target type: " + ttype)
        except Exception as exc:
            entry["error"] = str(exc)
            summary["errors"].append(entry)
    return summary


def income_allocations(s, user_id: int, income_ids: list[str]) -> dict[str, list]:
    """The active deposits (Savings) and loan payments (Expense) that were made
    automatically from each income."""
    from db import Expense, IncomeAllocation, Savings
    found: dict[str, list] = {}
    for model in (Savings, Expense):
        for income_id, row in s.query(IncomeAllocation.income_id, model).join(
                model, model.id == IncomeAllocation.record_id).filter(
                IncomeAllocation.user_id == user_id,
                IncomeAllocation.income_id.in_(income_ids),
                model.user_id == user_id, model.is_deleted.isnot(True)):
            found.setdefault(income_id, []).append(row)
    return found


def undo_auto_allocations(s, user_id: int, income_id: str) -> int:
    """Move the automatic deposits and loan payments of one income to the
    trash, inside the caller's transaction. Returns how many.

    All or nothing: when a goal no longer holds the deposited money, this
    raises CommandError and the caller must roll back. A loan that such a
    payment had paid off becomes active again."""
    from db import Savings, _soft_delete_expense_in_session, _utcnow, log_audit
    rows = income_allocations(s, user_id, [income_id]).get(income_id, [])
    for row in rows:
        if isinstance(row, Savings):
            row.is_deleted = True
            row.deleted_at = _utcnow()
            s.flush()
            if _goal_principal_eur(s, user_id, row.goal_name) < -EUR_TOLERANCE:
                raise CommandError(
                    f"The deposit to '{row.goal_name}' cannot be undone, because "
                    "the goal no longer holds that money. Nothing was deleted.")
            table = "savings"
        else:
            _soft_delete_expense_in_session(s, user_id, row.id)
            loan = _loan_in_session(s, user_id, row.loan_id)
            if loan is not None and loan.status == "paid_off":
                loan.status = "active"
                log_audit(s, user_id, "UPDATE", "loans", str(loan.id),
                          {"status": "active", "reopened": True})
            table = "expenses"
        log_audit(s, user_id, "DELETE", table, str(row.id),
                  {"soft": True, "undo_income": income_id})
    return len(rows)


def validate_budget_change(user_id: int, category: str, amount_eur: float,
                           year: int | None = None, month: int | None = None
                           ) -> tuple[int, int, str, float]:
    """Checked ``(year, month, category, amount)`` of one budget change.
    Raises CommandError on any invalid input."""
    import math

    from datetime import date as _date

    # #16: budgets may target any category in the user's effective taxonomy,
    # including freshly added custom ones — the static CAT_LIST no longer rules.
    from db import effective_taxonomy as _eff_tax

    cat = str(category or "").strip()
    if cat not in _eff_tax(user_id)[0]:
        raise CommandError(f"unknown budget category: {cat!r}")
    try:
        amount = float(amount_eur)
    except (TypeError, ValueError):
        raise CommandError("budget amount must be numeric")
    # ponytail: flat 1M ceiling instead of utils.MAX_AMOUNT coupling — tighten if proposals ever near it
    if not math.isfinite(amount) or amount <= 0 or amount > 1_000_000:
        raise CommandError("budget amount must be within (0, 1000000]")
    today = _date.today()
    try:
        yr = int(year) if year else today.year
        mo = int(month) if month else today.month
    except (TypeError, ValueError):
        raise CommandError("budget period must be a valid year/month")
    if not (2000 <= yr <= 2100 and 1 <= mo <= 12):
        raise CommandError("budget period out of range")
    return yr, mo, cat, round(amount, 2)


def set_budget(user_id: int, category: str, amount_eur: float,
               year: int | None = None, month: int | None = None) -> CommandResult:
    """Apply one confirmed budget change from an advisor proposal (L3).

    Every field is re-validated server-side; db.add_budget upserts and
    audit-logs in a single transaction, then the shared data revision is
    bumped so open browser sessions refresh. Raises CommandError on any
    invalid input — callers must never trust the stored proposal blindly."""
    from db import add_budget as _db_add

    yr, mo, cat, amount = validate_budget_change(
        user_id, category, amount_eur, year=year, month=month)
    _db_add(user_id, {"year": yr, "month": mo, "category": cat,
                      "subcategory": "", "budgeted_eur": amount})
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=(f"{yr}-{mo:02d}:{cat}",))



# ── Reversible agent mutations (#26 E2) ──────────────────────────────────────
# Wrappers around the db writers that add validation, an agent-marked audit
# row, an undo token, and (for MCP callers) command-layer parity. Expense
# inverses carry an optimistic state check; legacy callers still receive a
# harmless no-op when they submit the same undo token twice.

AGENT_SOURCE = "agent"
MAX_AMOUNT_EUR = 1_000_000
DEFAULT_CONFIRM_THRESHOLD_EUR = 500.0
MAX_AGENT_MUTATIONS_PER_DAY = 20


@dataclass(frozen=True)
class CommandResultWithUndo(CommandResult):
    undo_token: object | None = None
    note: str | None = None  # says that the latest rate was used, not the day's


def _audit_via(user_id: int, action: str, table: str, obj_id: str,
               details: dict) -> None:
    from db import get_session, log_audit
    with get_session() as s:
        log_audit(s, user_id, action, table, str(obj_id), details)


def _as_date(v):
    from datetime import date as _date, datetime as _dt
    if v is None or v == "":
        return _date.today()
    if isinstance(v, _dt):
        return v.date()
    if isinstance(v, _date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return _dt.strptime(s, fmt).date()
        except ValueError:
            continue
    raise CommandError(f"could not parse date {s!r} — use YYYY-MM-DD.")


def _resolve_category(user_id: int, category, subcategory) -> tuple:
    """Unknown/garbage categories map through the user's taxonomy instead of
    being rejected — the agent should not fail a booking over naming."""
    import db as _db
    from domain.validation import map_unknown_category
    cats = _db.effective_taxonomy(int(user_id))[1]
    cat = str(category or "").strip()
    sub = str(subcategory or "").strip()
    if cat and cat in cats:
        if sub and sub not in cats.get(cat, []):
            sub = ""
        return cat, sub
    return map_unknown_category(cat or sub, cats)


def _expense_request_hash(payload: dict) -> str:
    import hashlib
    import json
    from datetime import date, datetime

    def _default(value):
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        raise TypeError(f"unsupported request value: {type(value).__name__}")

    encoded = json.dumps(payload, default=_default, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _command_result_from_raw(raw: dict) -> CommandResultWithUndo:
    from services.undo import UndoToken, register_token

    token = None
    if raw.get("undo_token"):
        token = register_token(UndoToken.from_dict(raw["undo_token"]))
    return CommandResultWithUndo(
        changed=bool(raw.get("changed")),
        revision=raw.get("revision"),
        affected_ids=tuple(str(value) for value in (raw.get("affected_ids") or ())),
        rejected=int(raw.get("rejected", 0) or 0),
        undo_token=token,
        note=raw.get("note"),
    )


def _replay_expense_if_present(user_id: int, operation: str,
                               payload: dict,
                               idempotency_key: str | None
                               ) -> CommandResultWithUndo | None:
    """Replay a committed result before validations that depend on live FX."""
    if idempotency_key is None:
        return None
    import db as _db

    try:
        raw = _db.get_mutation_idempotency_result(
            int(user_id), operation, idempotency_key,
            _expense_request_hash(payload))
    except _db.IdempotencyConflict as exc:
        raise IdempotencyConflict(str(exc)) from exc
    except ValueError as exc:
        raise CommandError(str(exc)) from exc
    return _command_result_from_raw(raw) if raw is not None else None


def _atomic_expense(user_id: int, operation: str, payload: dict,
                    idempotency_key: str | None, mutate) -> CommandResultWithUndo:
    import db as _db

    if idempotency_key is not None:
        try:
            _db._normalize_idempotency_key(idempotency_key)
            _db._idempotency_operation(operation)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
    try:
        raw = _db.run_expense_mutation(
            int(user_id), operation, idempotency_key,
            _expense_request_hash(payload), mutate)
    except _db.IdempotencyConflict as exc:
        raise IdempotencyConflict(str(exc)) from exc
    except _db.ExpenseMutationConflict as exc:
        raise UndoConflict("Undo rejected because the expense changed during the action.") from exc
    return _command_result_from_raw(raw)


def _timestamp_for_undo(value) -> str | None:
    return value.isoformat() if value is not None and hasattr(value, "isoformat") else None


def _same_expense_timestamp(actual, expected) -> bool:
    if expected is None:
        return True
    from datetime import datetime, timezone

    def _normal(value):
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    try:
        return _normal(actual) == _normal(expected)
    except (TypeError, ValueError):
        return False


def _check_expense_undo_state(obj, expected_updated_at=None,
                              expected_is_deleted=None) -> None:
    if (expected_updated_at is not None
            and not _same_expense_timestamp(obj.updated_at, expected_updated_at)):
        raise UndoConflict("Undo rejected because the expense changed after this action.")
    if (expected_is_deleted is not None
            and bool(obj.is_deleted) != bool(expected_is_deleted)):
        raise UndoConflict("Undo rejected because the expense state changed after this action.")


def _check_expense_revision(obj, if_match: str | None) -> None:
    """``if_match`` is the row revision the client saw; None skips the check
    (agent callers, which have no such value)."""
    if if_match is not None:
        from services.plan_commands import check_revision, row_revision
        check_revision(if_match, row_revision(obj), "ACTIVITY")


def _recurring_for_expense(session, user_id: int, row: dict) -> str:
    """Id of the active template for this expense; a new one if none matches."""
    from db import Recurring, log_audit

    for other in session.query(Recurring).filter(
            Recurring.user_id == int(user_id), Recurring.active.is_(True),
            Recurring.is_deleted.isnot(True),
            Recurring.description == row["description"],
            Recurring.category == row["category"],
            Recurring.currency == row["currency"]):
        if round(other.amount or 0.0, 2) == round(row["amount"], 2):
            return other.id
    values = {key: row[key] for key in (
        "category", "subcategory", "description", "amount", "currency",
        "notes")}
    values["amount_eur"] = _expense_to_eur(user_id, row["amount"], row["currency"])
    template = Recurring(user_id=int(user_id), active=True, **values)
    session.add(template)
    session.flush()
    log_audit(session, int(user_id), "CREATE", "recurring", template.id, values)
    return template.id


def add_expense(user_id: int, *, description: str,
                amount_eur: float | None = None,
                category=None, subcategory: str = "",
                date=None, notes: str = "", currency: str = "EUR",
                amount: float | None = None,
                via: str = AGENT_SOURCE, dry_run: bool = False,
                idempotency_key: str | None = None,
                recurring: bool = False, reject_duplicate: bool = False,
                suggestion: dict | None = None
                ) -> CommandResultWithUndo:
    """Book an expense with validation + undo token (soft-delete inverse).

    With ``amount`` and no ``amount_eur``, the user's rates give the EUR
    value. ``recurring`` also saves a recurring template. ``suggestion`` is
    the category guess the user saw (source, category, confidence); keeping
    or changing it is feedback for the categorizer."""
    from services.day_rates import latest_rate_note
    from services.undo import make_undo_token

    if amount_eur is None and amount is None:
        raise CommandError("amount is required.")
    ae = (_expense_amount(amount_eur, "amount_eur")
          if amount_eur is not None else None)
    cur = _expense_currency(currency)
    amt = (_expense_amount(amount, "amount") if amount is not None
           else (ae if cur == "EUR" else None))
    desc = str(description or "").strip()
    if not desc:
        raise CommandError("description must not be empty.")
    d = _as_date(date)
    cat, sub = _resolve_category(user_id, category, subcategory)
    request = {
        "date": _date_intent(date, d), "category": cat,
        "subcategory": sub, "description": desc, "amount": amt,
        "currency": cur, "amount_eur": ae, "notes": str(notes or ""),
    }
    # Only when used, so that the hash of an older stored request still matches.
    for name, value in (("recurring", recurring),
                        ("reject_duplicate", reject_duplicate),
                        ("suggestion", suggestion)):
        if value:
            request[name] = value
    if not dry_run:
        replay = _replay_expense_if_present(
            int(user_id), "expense.create", request, idempotency_key)
        if replay is not None:
            return replay

    if amount is None:
        if cur != "EUR":
            raise CommandError("amount is required for non-EUR expenses.")
    else:
        converted = _expense_to_eur(user_id, amt, cur, d)
        if ae is not None and converted != ae:
            raise CommandError("amount_eur must match amount and currency conversion.")
        ae = converted
    row = {"date": d, "category": cat, "subcategory": sub,
           "description": desc, "amount": amt, "currency": cur,
           "amount_eur": ae, "notes": str(notes or "")}
    if suggestion:
        row.update({
            "suggest_source": suggestion["source"],
            "suggest_category": suggestion["category"],
            "suggest_confidence": suggestion.get("confidence") or None,
            "suggest_accepted": suggestion["category"] == cat})
    if dry_run:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    booked = []

    def mutate(session):
        from db import Expense, _add_expense_in_session, log_audit
        if reject_duplicate:
            def same_text(value):
                return " ".join(str(value or "").split()).lower()

            for other in session.query(Expense).filter(
                    Expense.user_id == int(user_id), Expense.date == d,
                    Expense.is_deleted.isnot(True)):
                if (same_text(other.description) == same_text(desc)
                        and other.currency == cur
                        and round(other.amount or 0.0, 2) == round(amt, 2)):
                    raise DuplicateExpense(
                        f"{desc} with the same amount is already booked on {d}.")
        if recurring:
            row["recurring"] = True
            row["rec_template_id"] = _recurring_for_expense(
                session, user_id, row)
        obj = _add_expense_in_session(session, int(user_id), row)
        token = make_undo_token(
            "delete_expense",
            {"user_id": int(user_id), "expense_id": obj.id,
             "expected_updated_at": _timestamp_for_undo(obj.updated_at),
             "expected_is_deleted": False},
            f"Undo expense {amt:.2f} EUR — {desc[:40]}",
            single_use=(via == "desktop"))
        log_audit(session, int(user_id), "AGENT", "expenses", obj.id,
                  {"via": via, "command": "add_expense", "amount_eur": ae})
        booked.append(obj.id)
        return {"changed": True, "affected_ids": [obj.id],
                "undo_token": token.to_dict(), "note": latest_rate_note(cur, d)}

    result = _atomic_expense(int(user_id), "expense.create", request,
                             idempotency_key, mutate)
    if suggestion and booked:  # not on a replay
        from db import record_ml_feedback
        record_ml_feedback(int(user_id), {
            "expense_id": booked[0], "raw_description": desc,
            "predicted_category": suggestion["category"],
            "predicted_confidence": suggestion.get("confidence") or None,
            "selected_category": cat})
    return result


def add_income(user_id: int, *, source: str, amount_eur: float,
               income_type: str = "Other", date=None, notes: str = "",
               currency: str = "EUR", amount: float | None = None,
               via: str = AGENT_SOURCE, dry_run: bool = False
               ) -> CommandResultWithUndo:
    from db import add_income as _db_add
    from services.undo import make_undo_token, register_token

    ae = _q2(_finite_amount(amount_eur, "amount"))
    if ae <= 0 or ae > MAX_AMOUNT_EUR:
        raise CommandError("amount must be within (0, 1000000] EUR.")
    cur = str(currency or "EUR").upper()
    amt = _q2(float(amount)) if amount is not None else ae
    src = str(source or "").strip()
    if not src:
        raise CommandError("source must not be empty.")
    d = _as_date(date)
    row = {"date": d, "source": src, "income_type": str(income_type or "Other"),
           "hours": None, "rate": None, "budgeted": amt, "actual": amt,
           "currency": cur, "budgeted_eur": ae, "actual_eur": ae,
           "notes": str(notes or "")}
    if dry_run:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    iid = _db_add(int(user_id), row)
    _audit_via(user_id, "AGENT", "income", iid,
               {"via": via, "command": "add_income", "amount_eur": amt})
    rev = _bump(user_id)
    token = register_token(make_undo_token(
        "delete_income", {"user_id": int(user_id), "income_id": iid},
        f"Undo income {amt:.2f} EUR — {src[:40]}"))
    return CommandResultWithUndo(changed=True, revision=rev,
                                 affected_ids=(iid,), undo_token=token)


_EXP_SNAPSHOT_KEYS = ("date", "category", "subcategory", "description",
                      "amount", "currency", "amount_eur", "notes")


def _update_expense_command(user_id: int, expense_id: str, updates: dict,
                            via: str = AGENT_SOURCE,
                            dry_run: bool = False,
                            idempotency_key: str | None = None,
                            expected_updated_at=None,
                            expected_is_deleted=None,
                            _operation: str | None = None,
                            _idempotency_payload: dict | None = None,
                            _trusted_snapshot: bool = False,
                            if_match: str | None = None
                            ) -> CommandResultWithUndo:
    """Edit an expense; the undo token re-applies the previous values."""
    from services.day_rates import latest_rate_note
    from services.undo import make_undo_token

    clean: dict = {}
    for k in _EXP_SNAPSHOT_KEYS:
        if k not in updates:
            continue
        v = updates[k]
        if k in ("amount", "amount_eur"):
            v = _expense_amount(v, k)
        if k == "currency":
            v = _expense_currency(v)
        if k == "date":
            v = _as_date(v)
        if k in ("category", "subcategory"):
            cat, sub = _resolve_category(
                user_id, v if k == "category" else None,
                v if k == "subcategory" else None)
            v = cat if k == "category" else sub
        clean[k] = v
    if "category" in updates and "subcategory" in updates:
        category, subcategory = _resolve_category(
            user_id, updates["category"], updates["subcategory"])
        clean["category"] = category
        clean["subcategory"] = subcategory
    if not clean:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    if dry_run:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    inverse = _operation == "expense.undo"
    request_updates = dict(clean)
    if "date" in updates:
        request_updates["date"] = _date_intent(updates.get("date"), clean["date"])
    payload = _idempotency_payload or {
        "expense_id": str(expense_id), "updates": request_updates}

    def mutate(session):
        from db import Expense, _update_expense_in_session, log_audit
        obj = session.query(Expense).filter(
            Expense.id == str(expense_id), Expense.user_id == int(user_id)).first()
        if obj is None:
            if expected_updated_at is not None or expected_is_deleted is not None:
                raise UndoConflict("Undo rejected because the expense no longer exists.")
            raise CommandError("Expense not found (or already deleted).")
        _check_expense_undo_state(obj, expected_updated_at, expected_is_deleted)
        _check_expense_revision(obj, if_match)
        if obj.is_deleted:
            raise CommandError("Expense not found (or already deleted).")
        if _trusted_snapshot and {
                "amount", "amount_eur", "currency"}.intersection(clean):
            effective = dict(clean)
            for key in ("amount", "amount_eur", "currency"):
                value = effective.get(key, getattr(obj, key, None))
                effective[key] = (_expense_currency(value)
                                  if key == "currency"
                                  else _expense_amount(value, key))
        else:
            effective = _synchronize_expense_money(
                int(user_id), obj, clean)
        snapshot_keys = set(effective)
        if {"amount", "amount_eur", "currency"}.intersection(effective):
            snapshot_keys.update(("amount", "amount_eur", "currency"))
        if "category" in effective:
            snapshot_keys.add("subcategory")
        old = {key: getattr(obj, key) for key in snapshot_keys}
        updated, sanitized, _feedback = _update_expense_in_session(
            session, int(user_id), str(expense_id), effective,
            expected_updated_at=obj.updated_at if expected_updated_at is not None else None)
        if updated is None:
            raise CommandError("Expense not found (or already deleted).")
        token_data = None
        if not inverse:
            token = make_undo_token(
                "update_expense",
                {"user_id": int(user_id), "expense_id": str(expense_id),
                 "updates": {key: (value.isoformat()
                                   if hasattr(value, "isoformat") else value)
                             for key, value in old.items()},
                 "expected_updated_at": _timestamp_for_undo(updated.updated_at),
                 "expected_is_deleted": False},
                "Undo expense edit", single_use=(via == "desktop"))
            token_data = token.to_dict()
        log_audit(session, int(user_id), "AGENT", "expenses", str(expense_id),
                  {"via": via, "command": "update_expense", "updates": sanitized})
        result = {"changed": True, "affected_ids": [str(expense_id)]}
        if token_data is not None:
            result["undo_token"] = token_data
        if not inverse and "amount_eur" in effective:
            result["note"] = latest_rate_note(updated.currency, updated.date)
        return result

    return _atomic_expense(int(user_id), _operation or "expense.update",
                           payload, idempotency_key, mutate)


def update_expense(user_id: int, expense_id: str, updates: dict,
                   via: str = AGENT_SOURCE,
                   dry_run: bool = False,
                   idempotency_key: str | None = None,
                   expected_updated_at=None,
                   expected_is_deleted=None,
                   _operation: str | None = None,
                   _idempotency_payload: dict | None = None,
                   if_match: str | None = None
                   ) -> CommandResultWithUndo:
    return _update_expense_command(
        user_id, expense_id, updates, via=via, dry_run=dry_run,
        idempotency_key=idempotency_key,
        expected_updated_at=expected_updated_at,
        expected_is_deleted=expected_is_deleted,
        _operation=_operation,
        _idempotency_payload=_idempotency_payload, if_match=if_match)


def _undo_update_expense(user_id: int, expense_id: str, updates: dict,
                         expected_updated_at=None,
                         expected_is_deleted=None,
                         idempotency_key: str | None = None,
                         _operation: str | None = None,
                         _idempotency_payload: dict | None = None
                         ) -> CommandResultWithUndo:
    """Apply only the validated snapshot stored by the undo token."""
    return _update_expense_command(
        user_id, expense_id, updates, idempotency_key=idempotency_key,
        expected_updated_at=expected_updated_at,
        expected_is_deleted=expected_is_deleted,
        _operation=_operation or "expense.undo",
        _idempotency_payload=_idempotency_payload,
        _trusted_snapshot=True)


def delete_expense(user_id: int, expense_id: str,
                   via: str = AGENT_SOURCE,
                   dry_run: bool = False,
                   idempotency_key: str | None = None,
                   expected_updated_at=None,
                   expected_is_deleted=None,
                   _operation: str | None = None,
                   _idempotency_payload: dict | None = None,
                   if_match: str | None = None
                   ) -> CommandResultWithUndo:
    """Soft-delete (idempotent); undo restores."""
    from db import Expense
    from services.undo import make_undo_token

    if dry_run:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    inverse = _operation == "expense.undo"
    payload = _idempotency_payload or {"expense_id": str(expense_id)}

    def mutate(session):
        from db import _soft_delete_expense_in_session, log_audit
        obj = session.query(Expense).filter(
            Expense.id == str(expense_id), Expense.user_id == int(user_id)).first()
        if obj is None:
            if expected_updated_at is not None or expected_is_deleted is not None:
                raise UndoConflict("Undo rejected because the expense no longer exists.")
            raise CommandError("Expense not found.")
        _check_expense_undo_state(obj, expected_updated_at, expected_is_deleted)
        _check_expense_revision(obj, if_match)
        if obj.is_deleted:
            return {"changed": False, "affected_ids": []}
        updated, changed = _soft_delete_expense_in_session(
            session, int(user_id), str(expense_id),
            expected_updated_at=obj.updated_at if expected_updated_at is not None else None)
        if updated is None or not changed:
            return {"changed": False, "affected_ids": []}
        token_data = None
        if not inverse:
            token = make_undo_token(
                "restore_expense",
                {"user_id": int(user_id), "expense_id": str(expense_id),
                 "expected_updated_at": _timestamp_for_undo(updated.updated_at),
                 "expected_is_deleted": True},
                "Restore deleted expense", single_use=(via == "desktop"))
            token_data = token.to_dict()
        log_audit(session, int(user_id), "AGENT", "expenses", str(expense_id),
                  {"via": via, "command": "delete_expense", "soft": True})
        result = {"changed": True, "affected_ids": [str(expense_id)]}
        if token_data is not None:
            result["undo_token"] = token_data
        return result

    return _atomic_expense(int(user_id), _operation or "expense.delete",
                           payload, idempotency_key, mutate)


def trash_expenses(user_id: int, items: list[dict], *,
                   idempotency_key: str | None = None) -> CommandResult:
    """Soft-delete several expenses, all or none. Each item holds the ``id``
    and the ``revision`` that the client saw."""
    from db import Expense, _soft_delete_expense_in_session, log_audit

    def mutate(session):
        trashed = []
        for item in items:
            obj = session.query(Expense).filter(
                Expense.id == item["id"], Expense.user_id == int(user_id)).first()
            if obj is None:
                raise CommandError("Expense not found.")
            _check_expense_revision(obj, item["revision"])
            if obj.is_deleted:
                continue
            _soft_delete_expense_in_session(session, int(user_id), obj.id)
            log_audit(session, int(user_id), "DELETE", "expenses", obj.id,
                      {"via": "desktop", "command": "trash_expenses",
                       "soft": True})
            trashed.append(obj.id)
        return {"changed": bool(trashed), "affected_ids": trashed}

    return _atomic_expense(int(user_id), "expense.trash", {"items": items},
                           idempotency_key, mutate)


def restore_expense(user_id: int, expense_id: str,
                    idempotency_key: str | None = None,
                    expected_updated_at=None,
                    expected_is_deleted=None,
                    _operation: str | None = None,
                    _idempotency_payload: dict | None = None,
                    if_match: str | None = None,
                    via: str = AGENT_SOURCE) -> CommandResult:
    """Inverse of delete_expense; idempotent (already active -> no-op)."""
    from db import Expense, _restore_expense_in_session, log_audit

    inverse = _operation == "expense.undo"
    payload = _idempotency_payload or {"expense_id": str(expense_id)}

    def mutate(session):
        obj = session.query(Expense).filter(
            Expense.id == str(expense_id), Expense.user_id == int(user_id)).first()
        if obj is None:
            if expected_updated_at is not None or expected_is_deleted is not None:
                raise UndoConflict("Undo rejected because the expense no longer exists.")
            return {"changed": False, "affected_ids": []}
        _check_expense_undo_state(obj, expected_updated_at, expected_is_deleted)
        _check_expense_revision(obj, if_match)
        if not obj.is_deleted:
            if expected_updated_at is not None or expected_is_deleted is not None:
                raise UndoConflict("Undo rejected because the expense state changed after this action.")
            return {"changed": False, "affected_ids": []}
        updated, changed = _restore_expense_in_session(
            session, int(user_id), str(expense_id),
            expected_updated_at=obj.updated_at if expected_updated_at is not None else None)
        if updated is None or not changed:
            return {"changed": False, "affected_ids": []}
        log_audit(session, int(user_id), "RESTORE", "expenses", str(expense_id),
                  {"via": "undo" if inverse else via,
                   "command": "restore_expense"})
        return {"changed": True, "affected_ids": [str(expense_id)]}

    return _atomic_expense(int(user_id), _operation or "expense.restore",
                           payload, idempotency_key, mutate)



def delete_income(user_id: int, income_id: str) -> CommandResult:
    """Inverse of add_income; idempotent."""
    import db as _db
    from db import get_session, Income
    with get_session() as s:
        obj = s.query(Income).filter(Income.id == str(income_id),
                                     Income.user_id == int(user_id)).first()
        if obj is None or bool(obj.is_deleted):
            return CommandResult(changed=False, revision=None,
                                 affected_ids=())
    _db.soft_delete_income(int(user_id), str(income_id))
    _audit_via(user_id, "DELETE", "income", str(income_id), {"soft": True})
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=(str(income_id),))


# ── recurring template CRUD with undo ────────────────────────────────────────

def _rec_snapshot(obj) -> dict:
    return {"description": obj.description, "amount_eur": obj.amount_eur,
            "due_day": obj.due_day, "notes": obj.notes}


def add_recurring_template(user_id: int, *, description: str,
                           amount_eur: float, category=None,
                           subcategory: str = "", due_day=None,
                           via: str = AGENT_SOURCE,
                           dry_run: bool = False) -> CommandResultWithUndo:
    from db import add_recurring as _db_add
    from services.undo import make_undo_token, register_token

    amt = _q2(_finite_amount(amount_eur, "amount"))
    if amt <= 0 or amt > MAX_AMOUNT_EUR:
        raise CommandError("amount must be within (0, 1000000] EUR.")
    desc = str(description or "").strip()
    if not desc:
        raise CommandError("description must not be empty.")
    cat, sub = _resolve_category(user_id, category, subcategory)
    dd = int(due_day) if due_day else None
    if dd is not None and not (1 <= dd <= 31):
        raise CommandError("due_day must be within 1..31.")
    if dry_run:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    rid = _db_add(int(user_id), {"category": cat, "subcategory": sub,
                                 "description": desc, "amount": amt,
                                 "currency": "EUR", "amount_eur": amt,
                                 "due_day": dd})
    _audit_via(user_id, "AGENT", "recurring", rid,
               {"via": via, "command": "add_recurring_template"})
    rev = _bump(user_id)
    token = register_token(make_undo_token(
        "delete_recurring_template",
        {"user_id": int(user_id), "template_id": rid},
        f"Undo template {desc[:40]}"))
    return CommandResultWithUndo(changed=True, revision=rev,
                                 affected_ids=(rid,), undo_token=token)


def delete_recurring_template(user_id: int, template_id: str,
                              via: str = AGENT_SOURCE
                              ) -> CommandResultWithUndo:
    """Soft-delete a template (idempotent); undo un-deletes it."""
    from datetime import datetime as _dt
    from db import get_session, Recurring, log_audit
    from services.undo import make_undo_token, register_token

    with get_session() as s:
        obj = s.query(Recurring).filter(Recurring.id == str(template_id),
                                        Recurring.user_id == int(user_id)).first()
        if obj is None:
            raise CommandError("Template not found.")
        already = bool(getattr(obj, "is_deleted", False))
    if already:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    with get_session() as s:
        obj = s.query(Recurring).filter(Recurring.id == str(template_id),
                                        Recurring.user_id == int(user_id)).first()
        obj.is_deleted = True
        obj.deleted_at = _dt.utcnow()
        obj.active = False
        log_audit(s, int(user_id), "DELETE", "recurring", str(template_id),
                  {"soft": True, "via": via})
        s.commit()
    rev = _bump(user_id)
    token = register_token(make_undo_token(
        "restore_recurring_template",
        {"user_id": int(user_id), "template_id": str(template_id)},
        "Restore deleted template"))
    return CommandResultWithUndo(changed=True, revision=rev,
                                 affected_ids=(str(template_id),),
                                 undo_token=token)


def restore_recurring_template(user_id: int, template_id: str) -> CommandResult:
    from db import get_session, Recurring, log_audit
    with get_session() as s:
        obj = s.query(Recurring).filter(Recurring.id == str(template_id),
                                        Recurring.user_id == int(user_id)).first()
        if obj is None or not bool(getattr(obj, "is_deleted", False)):
            return CommandResult(changed=False, revision=None,
                                 affected_ids=())
        obj.is_deleted = False
        obj.deleted_at = None
        obj.active = True
        log_audit(s, int(user_id), "RESTORE", "recurring",
                  str(template_id), {})
        s.commit()
    return CommandResult(changed=True, revision=_bump(user_id),
                         affected_ids=(str(template_id),))


def update_recurring_template(user_id: int, template_id: str, updates: dict,
                              via: str = AGENT_SOURCE
                              ) -> CommandResultWithUndo:
    from db import get_session, Recurring, update_recurring as _db_upd
    from services.undo import make_undo_token, register_token

    clean: dict = {}
    for k in ("description", "amount_eur", "due_day", "notes"):
        if k in updates:
            v = updates[k]
            if k == "amount_eur":
                v = _q2(_finite_amount(v, k))
                if v <= 0:
                    raise CommandError("amount_eur must be positive.")
            if k == "due_day":
                v = int(v) if v else None
                if v is not None and not (1 <= v <= 31):
                    raise CommandError("due_day must be within 1..31.")
            clean[k] = v
    if not clean:
        return CommandResultWithUndo(changed=False, revision=None,
                                     affected_ids=())
    with get_session() as s:
        obj = s.query(Recurring).filter(Recurring.id == str(template_id),
                                        Recurring.user_id == int(user_id),
                                        Recurring.is_deleted.isnot(True)).first()
        if obj is None:
            raise CommandError("Template not found (or already deleted).")
        old = _rec_snapshot(obj)
    if "amount_eur" in clean:
        clean["amount"] = clean["amount_eur"]
    _db_upd(int(user_id), str(template_id), clean)
    _audit_via(user_id, "AGENT", "recurring", str(template_id),
               {"via": via, "command": "update_recurring_template",
                "updates": clean})
    rev = _bump(user_id)
    token = register_token(make_undo_token(
        "update_recurring_template",
        {"user_id": int(user_id), "template_id": str(template_id),
         "updates": old}, "Undo template edit"))
    return CommandResultWithUndo(changed=True, revision=rev,
                                 affected_ids=(str(template_id),),
                                 undo_token=token)


# ── wishlist funding link/unlink (undo = previous link state) ────────────────

def link_purchase_to_goal(user_id: int, purchase_id: str, goal_ref: str,
                          via: str = AGENT_SOURCE
                          ) -> CommandResultWithUndo:
    """Attach a wishlist item to a savings goal; undo restores the old link."""
    from services.purchase_commands import (FUNDING_SAVINGS_GOAL,
                                            set_purchase_funding)
    from db import get_session, BigPurchase
    from services.undo import make_undo_token, register_token

    with get_session() as s:
        item = s.query(BigPurchase).filter(
            BigPurchase.id == str(purchase_id),
            BigPurchase.user_id == int(user_id)).first()
        if item is None:
            raise CommandError("Wishlist item not found.")
        old_src = item.funding_source
        old_ref = item.funding_goal_ref
    set_purchase_funding(int(user_id), str(purchase_id),
                         source=FUNDING_SAVINGS_GOAL, goal_ref=str(goal_ref))
    _audit_via(user_id, "AGENT", "big_purchases", str(purchase_id),
               {"via": via, "command": "link_purchase_to_goal",
                "goal_ref": str(goal_ref)})
    rev = _bump(user_id)
    if old_src == FUNDING_SAVINGS_GOAL and old_ref:
        inv_cmd, inv_args = "link_purchase_to_goal", {
            "user_id": int(user_id), "purchase_id": str(purchase_id),
            "goal_ref": str(old_ref)}
    else:
        inv_cmd, inv_args = "unlink_purchase_from_goal", {
            "user_id": int(user_id), "purchase_id": str(purchase_id)}
    token = register_token(make_undo_token(inv_cmd, inv_args,
                                           "Undo funding link"))
    return CommandResultWithUndo(changed=True, revision=rev,
                                 affected_ids=(str(purchase_id),),
                                 undo_token=token)


def unlink_purchase_from_goal(user_id: int, purchase_id: str,
                              via: str = AGENT_SOURCE
                              ) -> CommandResultWithUndo:
    from services.purchase_commands import set_purchase_funding
    from db import get_session, BigPurchase
    from services.undo import make_undo_token, register_token

    with get_session() as s:
        item = s.query(BigPurchase).filter(
            BigPurchase.id == str(purchase_id),
            BigPurchase.user_id == int(user_id)).first()
        if item is None:
            raise CommandError("Wishlist item not found.")
        old_src = item.funding_source
        old_ref = item.funding_goal_ref
    set_purchase_funding(int(user_id), str(purchase_id), source=None)
    _audit_via(user_id, "AGENT", "big_purchases", str(purchase_id),
               {"via": via, "command": "unlink_purchase_from_goal"})
    rev = _bump(user_id)
    token = None
    if old_src and old_ref:
        token = register_token(make_undo_token(
            "link_purchase_to_goal",
            {"user_id": int(user_id), "purchase_id": str(purchase_id),
             "goal_ref": str(old_ref)}, "Restore funding link"))
    return CommandResultWithUndo(changed=True, revision=rev,
                                 affected_ids=(str(purchase_id),),
                                 undo_token=token)


def _undo_delete_expense(user_id: int, expense_id: str,
                         expected_updated_at=None,
                         expected_is_deleted=None,
                         idempotency_key: str | None = None,
                         _operation: str | None = None,
                         _idempotency_payload: dict | None = None
                         ) -> CommandResultWithUndo:
    """Undo of add_expense: soft-delete without minting a new undo token."""
    return delete_expense(
        user_id, expense_id, idempotency_key=idempotency_key,
        expected_updated_at=expected_updated_at,
        expected_is_deleted=expected_is_deleted,
        _operation=_operation or "expense.undo",
        _idempotency_payload=_idempotency_payload)


def _undo_restore_expense(user_id: int, expense_id: str,
                          expected_updated_at=None,
                          expected_is_deleted=None,
                          idempotency_key: str | None = None,
                          _operation: str | None = None,
                          _idempotency_payload: dict | None = None
                          ) -> CommandResult:
    """Undo of delete_expense: restore without minting a new undo token."""
    return restore_expense(
        user_id, expense_id, idempotency_key=idempotency_key,
        expected_updated_at=expected_updated_at,
        expected_is_deleted=expected_is_deleted,
        _operation=_operation or "expense.undo",
        _idempotency_payload=_idempotency_payload)


# Inverse-command registry for services.undo.execute_undo. The undo of an
# add_* is the matching delete_*; deletes/updates restore previous state.
UNDO_COMMANDS = {
    "delete_expense": _undo_delete_expense,
    "restore_expense": _undo_restore_expense,
    "update_expense": _undo_update_expense,
    "delete_income": delete_income,
    "delete_recurring_template": delete_recurring_template,
    "restore_recurring_template": restore_recurring_template,
    "update_recurring_template": update_recurring_template,
    "link_purchase_to_goal": link_purchase_to_goal,
    "unlink_purchase_from_goal": unlink_purchase_from_goal,
}


# ── agent guard rails (#26 E4) ───────────────────────────────────────────────

def confirm_threshold_eur(user_id: int) -> float:
    from db import get_settings
    v = float((get_settings(int(user_id)) or {}).get(
        "agent_confirm_threshold_eur") or DEFAULT_CONFIRM_THRESHOLD_EUR)
    return v if v > 0 else DEFAULT_CONFIRM_THRESHOLD_EUR


def mutations_last_24h(user_id: int, session=None) -> int:
    """Count of agent mutations in the trailing 24h (pruned on read)."""
    from datetime import datetime as _dt, timedelta
    from db import get_settings, save_settings
    st = get_settings(int(user_id), session=session) or {}
    raw = list(st.get("agent_call_counts") or [])
    now = _dt.utcnow()
    fresh = []
    for ts in raw:
        try:
            t = _dt.fromisoformat(str(ts))
            if now - t < timedelta(hours=24):
                fresh.append(str(ts))
        except ValueError:
            continue
    if len(fresh) != len(raw):
        try:
            save_settings(int(user_id), {"agent_call_counts": fresh},
                          session=session)
        except Exception:
            pass
    return len(fresh)


def record_agent_mutation(user_id: int, session=None) -> int:
    from datetime import datetime as _dt
    from db import get_settings, save_settings
    mutations_last_24h(int(user_id), session=session)  # prune first
    st = get_settings(int(user_id), session=session) or {}
    calls = list(st.get("agent_call_counts") or [])
    calls.append(_dt.utcnow().isoformat())
    save_settings(int(user_id), {"agent_call_counts": calls},
                  session=session)
    return len(calls)


def mutation_requires_confirmation(user_id: int, amount_eur: float) -> bool:
    return float(amount_eur) > confirm_threshold_eur(int(user_id))


def mutation_rate_limited(user_id: int, session=None) -> bool:
    return mutations_last_24h(int(user_id), session=session) >= MAX_AGENT_MUTATIONS_PER_DAY

