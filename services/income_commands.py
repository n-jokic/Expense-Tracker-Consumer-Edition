"""services/income_commands.py: income logging and auto-allocation (NJO-12).

Desktop counterpart of the legacy Log income page (app_pages/log_income.py)
and of the auto-allocation editor on the legacy dashboard. The HTTP layer
never touches sessions or rows. Every mutation runs through
services.idempotency.run_idempotent, takes the write lock first (the data
revision bump) and then checks the revision or the duplicate rule, so the
check and the write share one transaction.

Logging income has two steps, like the legacy page:

1. one transaction writes the income row (and the raise, when asked for);
2. commands.apply_auto_allocations splits the income by the stored rules. Each
   target is its own transaction, and a target that fails is reported and does
   not undo the income or the other targets.

If the process stops between the steps, the idempotency claim stays without a
result, so a retry with the same key is 409 IDEMPOTENCY_UNKNOWN_OUTCOME. A
retry with a new key is 409 INCOME_DUPLICATE (or INCOME_CARD_LOGGED). Neither
can post the income twice.

Revisions are digests of the stored fields that a form edits. An unrelated
write never conflicts, but a change from the legacy page or the phone does.

Intended differences from the legacy page:

* amounts must be above 0 (legacy also saved 0);
* an edit converts to EUR again only when the amount or currency changed, so
  editing a note keeps the historical exchange rate;
* income rows that another money flow owns (term interest, investment sales)
  are read-only here, like the matching savings rows;
* a raise in another currency is compared in EUR.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date as Date

from domain.money import get_rates, to_eur
from domain.validation import (validate_amount, validate_currency,
                               validate_income_type)
from services.idempotency import (ClaimMode, ErrorMap, IdempotencyEngine,
                                  ReleasePolicy, canonical_request_hash,
                                  run_idempotent)

LOG_OPERATION = "income.log"
UPDATE_OPERATION = "income.update"
DELETE_OPERATION = "income.delete"
RESTORE_OPERATION = "income.restore"
SALARY_OPERATION = "income.salary"
RAISE_OPERATION = "income.raise"
CARD_CREATE_OPERATION = "income.card_create"
CARD_UPDATE_OPERATION = "income.card_update"
CARD_DELETE_OPERATION = "income.card_delete"
ALLOCATION_OPERATION = "income.allocation"

# These types have a separate budgeted amount on the legacy form. For the
# others the budgeted amount equals the actual amount.
BUDGETED_TYPES = ("Freelance", "Investment", "Rental", "Other")
MAX_HOURS = 744.0
MAX_TARGETS = 20
DELETED_LIMIT = 50

_ROW_FIELDS = ("date", "source", "income_type", "hours", "rate", "budgeted",
               "actual", "currency", "budgeted_eur", "actual_eur", "notes",
               "is_deleted")
_CARD_FIELDS = ("description", "income_type", "amount", "currency",
                "amount_eur", "due_day", "active")
_SALARY_FIELDS = ("salary_amount", "salary_currency", "salary_day",
                  "salary_active")


class IncomeCommandError(Exception):
    """A rejected income command with its HTTP status and stable code."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.detail = {"code": code, "message": message}


def _rejected(message: str) -> IncomeCommandError:
    return IncomeCommandError(422, "MUTATION_REJECTED", message)


_ENGINE_ERRORS = ErrorMap(
    on_conflict=lambda exc: IncomeCommandError(
        409, "IDEMPOTENCY_KEY_REUSED",
        "Idempotency key reused with a different payload"),
    on_invalid=lambda exc: IncomeCommandError(
        400, "IDEMPOTENCY_KEY_INVALID", str(exc)),
    on_unknown=lambda exc: IncomeCommandError(
        409, "IDEMPOTENCY_UNKNOWN_OUTCOME",
        "The outcome of a previous attempt with this Idempotency-Key is "
        "unknown. Check your income list, then retry with a NEW key."),
)


@dataclass(frozen=True)
class IncomeOutcome:
    """``allocation`` is the summary of apply_auto_allocations, or None when
    the rules are off or the command does not log income."""

    revision: int | None
    affected_ids: tuple[str, ...]
    message: str
    allocation: dict | None = None
    changed: bool = True


def _session():
    from db import get_session
    return get_session()


def _run(operation: str, user_id: int, payload: dict, key: str | None,
         execute, validate=None) -> IncomeOutcome:
    engine = IdempotencyEngine(
        operation=operation, errors=_ENGINE_ERRORS, mode=ClaimMode.SEPARATE_TXN,
        release_policy=ReleasePolicy.RELEASE_ON_FAILURE, hash_allow_nan=False,
        session_factory=_session)

    def _decode(raw) -> IncomeOutcome:
        base = engine.decode_stored(raw)
        return IncomeOutcome(revision=base.revision,
                             affected_ids=base.affected_ids,
                             message=str(raw.get("message") or ""),
                             allocation=raw.get("allocation"),
                             changed=base.changed)

    return run_idempotent(
        engine, int(user_id), payload, key, validate=validate, execute=execute,
        outcome=lambda result: (result, {
            "changed": result.changed, "revision": result.revision,
            "affected_ids": list(result.affected_ids),
            "message": result.message, "allocation": result.allocation}),
        decode=_decode)


# ── Validation and revisions ──────────────────────────────────────────────────

def _amount(value, field: str, *, allow_zero: bool = False) -> float:
    try:
        validate_amount(value, field=field, allow_zero=allow_zero)
        return validate_amount(round(float(value), 2), field=field,
                               allow_zero=allow_zero)
    except ValueError as exc:
        raise _rejected(str(exc)) from exc


def _currency(value) -> str:
    try:
        return validate_currency(value)
    except ValueError as exc:
        raise _rejected(str(exc)) from exc


def _income_type(value) -> str:
    try:
        return validate_income_type(value)
    except ValueError as exc:
        raise _rejected(str(exc)) from exc


def _digest(source, fields) -> str:
    get = source.get if isinstance(source, dict) else (
        lambda name: getattr(source, name))
    return canonical_request_hash({name: get(name) for name in fields})


def _check_revision(if_match: str | None, current: str) -> None:
    if if_match is None:
        raise IncomeCommandError(428, "INCOME_REVISION_REQUIRED",
                                 "If-Match revision is required")
    if if_match.strip().strip('"') != current:
        raise IncomeCommandError(
            409, "INCOME_REVISION_CONFLICT",
            "This was changed elsewhere, so your edit was not saved. "
            "Check the current values and try again.")


def _payday(today: Date, day: int | None) -> Date:
    """Day ``day`` of the current month, or the last day of a short month."""
    last = calendar.monthrange(today.year, today.month)[1]
    return today.replace(day=min(int(day or today.day), last))


def _owned_by_other_flow(row) -> bool:
    """Only card entries ("tpl:...") carry a settlement_ref that the income
    page itself wrote."""
    return bool(row.settlement_ref) and not row.settlement_ref.startswith("tpl:")


# ── Reads ─────────────────────────────────────────────────────────────────────

def _row_view(row) -> dict:
    from db import _LEGACY_INCOME_TYPES
    return {
        "id": str(row.id), "date": row.date, "source": row.source or "",
        "income_type": (row.income_type
                        or _LEGACY_INCOME_TYPES.get(row.source, "Other")),
        "hours": row.hours, "rate": row.rate,
        "budgeted": float(row.budgeted or 0.0),
        "actual": float(row.actual or 0.0),
        "currency": row.currency or "EUR",
        "budgeted_eur": float(row.budgeted_eur or 0.0),
        "actual_eur": float(row.actual_eur or 0.0),
        "notes": row.notes or "",
        "read_only": _owned_by_other_flow(row),
        "revision": _digest(row, _ROW_FIELDS),
    }


def list_entries(user_id: int, period: str = "current") -> dict:
    """Income of one month, newest first, plus the last deleted entries."""
    from db import Income, Savings
    from services import finance_queries as fq
    from services.commands import income_allocations
    start, end = fq.month_bounds(period)
    with _session() as s:
        mine = s.query(Income).filter(Income.user_id == int(user_id))
        entries = [_row_view(row) for row in mine.filter(
            Income.is_deleted.is_not(True), Income.date >= start,
            Income.date < end).order_by(Income.date.desc(),
                                        Income.created_at.desc())]
        made = income_allocations(s, int(user_id), [e["id"] for e in entries])
        for entry in entries:
            entry["allocations"] = [
                {"type": "goal", "name": row.goal_name or "",
                 "amount_eur": float(row.deposited_eur or 0.0)}
                if isinstance(row, Savings) else
                {"type": "loan", "name": row.description or "",
                 "amount_eur": float(row.amount_eur or 0.0)}
                for row in made.get(entry["id"], [])]
        deleted = [_row_view(row) for row in mine.filter(
            Income.is_deleted.is_(True)).order_by(
                Income.deleted_at.desc()).limit(DELETED_LIMIT)]
    return {"start": start, "end_exclusive": end, "entries": entries,
            "total_eur": round(sum(e["actual_eur"] for e in entries), 2),
            "deleted": deleted,
            "unallocated_eur": fq.unallocated_funds_eur(int(user_id))}


def setup_view(user_id: int) -> dict:
    """Fixed salary, raises, income cards and auto-allocation rules."""
    import db
    from services import finance_queries as fq
    user_id = int(user_id)
    today = Date.today()
    with _session() as s:
        settings = db.get_settings(user_id, session=s)
        month_rows = [row for row in s.query(db.Income).filter(
            db.Income.user_id == user_id, db.Income.is_deleted.is_not(True),
            db.Income.date >= today.replace(day=1))
            if (row.date.year, row.date.month) == (today.year, today.month)]
        # Same rule as notifications._unlogged_income_templates: the entry
        # came from the card, or has the same name and EUR amount.
        logged_ids = {str(row.template_id) for row in month_rows}
        logged_labels = {(str(row.source or "").strip().lower(),
                          round(float(row.actual_eur or 0.0), 2))
                         for row in month_rows}
        cards = []
        for card in s.query(db.IncomeTemplate).filter(
                db.IncomeTemplate.user_id == user_id,
                db.IncomeTemplate.active.isnot(False)).order_by(
                db.IncomeTemplate.sort_order, db.IncomeTemplate.description):
            label = (str(card.description or "").strip().lower(),
                     round(float(card.amount_eur or 0.0), 2))
            cards.append({
                "id": str(card.id), "description": card.description or "",
                "income_type": card.income_type or "Other",
                "amount": float(card.amount or 0.0),
                "currency": card.currency or "EUR", "due_day": card.due_day,
                "logged_this_month": (str(card.id) in logged_ids
                                      or label in logged_labels),
                "from_salary": card.description == db.SALARY_TEMPLATE_NAME,
                "revision": _digest(card, _CARD_FIELDS)})
    rules = settings.get("auto_alloc_rules")
    rules = rules if isinstance(rules, dict) else {}
    loans = db.get_loans(user_id)
    return {
        "salary": {"amount": float(settings["salary_amount"] or 0.0),
                   "currency": settings["salary_currency"] or "EUR",
                   "day": int(settings["salary_day"] or 1),
                   "active": bool(settings["salary_active"]),
                   "revision": _digest(settings, _SALARY_FIELDS)},
        "raises": db.get_salary_raises(user_id),
        "cards": cards,
        "allocation": {
            "enabled": bool(rules.get("enabled")),
            "targets": [{"type": str(t.get("type")), "ref": str(t.get("ref")),
                         "pct": float(t.get("pct") or 0.0)}
                        for t in rules.get("targets") or []],
            "revision": _digest(settings, ("auto_alloc_rules",))},
        "goals": [str(g["goal_name"])
                  for g in fq.get_savings_summary(user_id)["goals"]],
        "loans": [{"id": str(loan["id"]), "name": str(loan["name"])}
                  for loan in loans.to_dict("records")
                  if loan["status"] == "active"],
    }


# ── Income entries ────────────────────────────────────────────────────────────

def log_income(user_id: int, *, income_type: str = "Other",
               amount: float | None = None, currency: str = "EUR",
               date: Date | None = None, hours: float | None = None,
               rate: float | None = None, budgeted: float | None = None,
               notes: str = "", use_fixed_salary: bool = False,
               record_raise: bool = False, card_id: str | None = None,
               idempotency_key: str | None = None) -> IncomeOutcome:
    """Log one income entry and split it by the auto-allocation rules.

    ``card_id`` takes the type, currency and default amount and date from the
    card, and allows one entry per card and month. ``use_fixed_salary`` takes
    amount and currency from the stored salary, dated on this month's payday.
    ``record_raise`` also moves the fixed salary when the amount is higher.
    """
    import db
    user_id = int(user_id)
    payload = {"income_type": income_type, "amount": amount,
               "currency": currency, "date": date, "hours": hours,
               "rate": rate, "budgeted": budgeted, "notes": notes,
               "use_fixed_salary": use_fixed_salary,
               "record_raise": record_raise, "card_id": card_id}

    def _validate():
        today = Date.today()
        settings = db.get_settings(user_id)
        rates = get_rates(settings)
        salary = float(settings["salary_amount"] or 0.0)
        salary_active = bool(settings["salary_active"]) and salary > 0
        entry = {"date": date or today, "hours": None, "rate": None,
                 "notes": notes}
        if card_id is not None:
            with _session() as s:
                card = s.query(db.IncomeTemplate).filter(
                    db.IncomeTemplate.id == str(card_id),
                    db.IncomeTemplate.user_id == user_id,
                    db.IncomeTemplate.active.isnot(False)).first()
                if card is None:
                    raise IncomeCommandError(404, "INCOME_CARD_NOT_FOUND",
                                             "Income card not found.")
                kind, code = card.income_type or "Other", _currency(card.currency)
                actual = amount if amount is not None else card.amount
                day = date or _payday(today, card.due_day)
                entry |= {
                    "date": day, "source": card.description,
                    "notes": f"From card: {card.description}",
                    "template_id": str(card.id),
                    "settlement_ref": f"tpl:{card.id}:{day.year}:{day.month}"}
        else:
            kind, code, actual = _income_type(income_type), _currency(currency), amount
            entry["source"] = kind
            if use_fixed_salary:
                if kind != "Salary" or not salary_active:
                    raise _rejected("There is no active fixed salary to log.")
                actual, code = salary, _currency(settings["salary_currency"])
                entry["date"] = _payday(today, settings["salary_day"] or 1)
            elif kind == "Hourly":
                entry["hours"] = _amount(hours, "hours")
                entry["rate"] = _amount(rate, "rate")
                if entry["hours"] > MAX_HOURS:
                    raise _rejected(f"hours must be at most {MAX_HOURS:g}")
                actual = entry["hours"] * entry["rate"]
        actual = _amount(actual, "amount")
        planned = actual
        if card_id is None and kind in BUDGETED_TYPES:
            planned = _amount(budgeted or 0.0, "budgeted", allow_zero=True)
        entry |= {"income_type": kind, "currency": code, "actual": actual,
                  "budgeted": planned, "actual_eur": to_eur(actual, code, rates),
                  "budgeted_eur": to_eur(planned, code, rates)}
        is_raise = (record_raise and card_id is None and not use_fixed_salary
                    and kind == "Salary" and salary_active)
        if is_raise:
            salary_code = _currency(settings["salary_currency"])
            is_raise = (actual > salary + 0.005 if code == salary_code else
                        entry["actual_eur"] > to_eur(salary, salary_code, rates) + 0.005)
        return entry, is_raise

    def _execute(validated) -> IncomeOutcome:
        import sqlalchemy as sa
        from services.commands import apply_auto_allocations
        entry, is_raise = validated
        with _session() as s:
            db.bump_data_revision(user_id, session=s)
            if card_id is not None:
                earlier = s.query(db.Income).filter(
                    db.Income.settlement_ref == entry["settlement_ref"]).first()
                if earlier is not None:
                    raise IncomeCommandError(
                        409, "INCOME_CARD_LOGGED",
                        "This card was already logged for that month, and the "
                        "entry is in the deleted list. Restore it instead."
                        if earlier.is_deleted else
                        "This card was already logged for that month.")
            elif s.query(db.Income).filter(
                    db.Income.user_id == user_id,
                    db.Income.is_deleted.is_not(True),
                    db.Income.date == entry["date"],
                    db.Income.income_type == entry["income_type"],
                    sa.func.round(db.Income.actual_eur, 2)
                    == round(entry["actual_eur"], 2)).first() is not None:
                raise IncomeCommandError(
                    409, "INCOME_DUPLICATE",
                    "An entry with this date, type and amount already exists, "
                    "so nothing was saved.")
            income_id = db.add_income(user_id, entry, session=s)
            if is_raise:
                db.record_salary_raise(
                    user_id, amount=entry["actual"], currency=entry["currency"],
                    amount_eur=entry["actual_eur"],
                    effective_date=entry["date"],
                    note="Recorded from a logged salary entry", session=s)
                db.sync_salary_income_template(user_id, session=s)
        allocation = apply_auto_allocations(
            user_id, income_amount_eur=entry["actual_eur"],
            income_date=entry["date"], income_id=income_id)
        return IncomeOutcome(
            revision=db.get_data_revision(user_id), affected_ids=(income_id,),
            message=("Income saved and raise recorded." if is_raise
                     else "Income saved."),
            allocation=allocation if allocation["enabled"] else None)

    return _run(LOG_OPERATION, user_id, payload, idempotency_key, _execute,
                _validate)


def _editable_row(session, user_id: int, income_id: str, if_match: str | None,
                  *, deleted: bool):
    from db import Income
    row = session.query(Income).filter(
        Income.id == str(income_id), Income.user_id == user_id).first()
    if row is None or bool(row.is_deleted) != deleted:
        raise IncomeCommandError(404, "INCOME_NOT_FOUND",
                                 "Income entry not found.")
    if _owned_by_other_flow(row):
        raise _rejected("This entry was written by another money flow, such "
                        "as term interest or an investment sale, so it cannot "
                        "be changed here.")
    _check_revision(if_match, _digest(row, _ROW_FIELDS))
    return row


def update_income(user_id: int, income_id: str, updates: dict, *,
                  if_match: str | None = None,
                  idempotency_key: str | None = None) -> IncomeOutcome:
    """Edit one entry. Like the legacy page, this does not run or undo the
    auto-allocation of that income."""
    import db
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            row = _editable_row(s, user_id, income_id, if_match, deleted=False)
            clean = dict(updates)
            if "income_type" in clean:
                clean["income_type"] = _income_type(clean["income_type"])
                if row.source == row.income_type:
                    clean["source"] = clean["income_type"]
            if "actual" in clean:
                clean["actual"] = _amount(clean["actual"], "amount")
            if "budgeted" in clean:
                clean["budgeted"] = _amount(clean["budgeted"], "budgeted",
                                            allow_zero=True)
            if "currency" in clean:
                clean["currency"] = _currency(clean["currency"])
            clean = {k: v for k, v in clean.items() if v != getattr(row, k)}
            rates = get_rates(db.get_settings(user_id, session=s))
            for field in ("actual", "budgeted"):
                if field in clean or "currency" in clean:
                    clean[f"{field}_eur"] = to_eur(
                        clean.get(field, getattr(row, field) or 0.0),
                        _currency(clean.get("currency", row.currency)), rates)
            if clean:
                db.update_income(user_id, str(income_id), clean, session=s)
        return IncomeOutcome(revision=revision, affected_ids=(str(income_id),),
                             message="Income entry updated.",
                             changed=bool(clean))

    return _run(UPDATE_OPERATION, user_id,
                {"income_id": str(income_id), "updates": updates},
                idempotency_key, _execute)


def delete_income(user_id: int, income_id: str, *,
                  undo_allocations: bool = False, if_match: str | None = None,
                  idempotency_key: str | None = None) -> IncomeOutcome:
    """Move one entry to the deleted list. Deposits and loan payments that its
    auto-allocation made stay in place, unless ``undo_allocations`` is set.
    Restoring the entry does not bring undone ones back."""
    import db
    from services.commands import CommandError, undo_auto_allocations
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            _editable_row(s, user_id, income_id, if_match, deleted=False)
            undone = 0
            if undo_allocations:
                try:
                    undone = undo_auto_allocations(s, user_id, str(income_id))
                except CommandError as exc:
                    raise _rejected(str(exc)) from exc
            db.soft_delete_income(user_id, str(income_id), session=s)
        return IncomeOutcome(
            revision=revision, affected_ids=(str(income_id),),
            message=("Income entry deleted. Automatic deposits and loan "
                     f"payments undone: {undone}." if undone
                     else "Income entry deleted."))

    return _run(DELETE_OPERATION, user_id,
                {"income_id": str(income_id),
                 "undo_allocations": undo_allocations},
                idempotency_key, _execute)


def restore_income(user_id: int, income_id: str, *, if_match: str | None = None,
                   idempotency_key: str | None = None) -> IncomeOutcome:
    import db
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            _editable_row(s, user_id, income_id, if_match, deleted=True)
            db.restore_income(user_id, str(income_id), session=s)
        return IncomeOutcome(revision=revision, affected_ids=(str(income_id),),
                             message="Income entry restored.")

    return _run(RESTORE_OPERATION, user_id, {"income_id": str(income_id)},
                idempotency_key, _execute)


# ── Fixed salary ──────────────────────────────────────────────────────────────

def save_salary(user_id: int, *, amount: float, currency: str, day: int,
                active: bool, if_match: str | None = None,
                idempotency_key: str | None = None) -> IncomeOutcome:
    import db
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        clean = {"salary_amount": _amount(amount, "amount", allow_zero=True),
                 "salary_currency": _currency(currency),
                 "salary_day": int(day), "salary_active": bool(active)}
        if not 1 <= clean["salary_day"] <= 31:
            raise _rejected("Payday must be between 1 and 31.")
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            _check_revision(if_match, _digest(
                db.get_settings(user_id, session=s), _SALARY_FIELDS))
            db.save_settings(user_id, clean, session=s)
            db.sync_salary_income_template(user_id, session=s)
        return IncomeOutcome(revision=revision, affected_ids=(str(user_id),),
                             message="Fixed salary saved.")

    return _run(SALARY_OPERATION, user_id,
                {"amount": amount, "currency": currency, "day": day,
                 "active": active}, idempotency_key, _execute)


def record_raise(user_id: int, *, amount: float, currency: str,
                 effective_date: Date, note: str = "",
                 if_match: str | None = None,
                 idempotency_key: str | None = None) -> IncomeOutcome:
    """Add a raise to the history and move the fixed salary to it."""
    import db
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        value, code = _amount(amount, "amount"), _currency(currency)
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            settings = db.get_settings(user_id, session=s)
            _check_revision(if_match, _digest(settings, _SALARY_FIELDS))
            current = float(settings["salary_amount"] or 0.0)
            if (current > 0 and code == (settings["salary_currency"] or "EUR")
                    and value <= current + 0.005):
                raise _rejected("That is not a raise. The new amount must be "
                                "higher than the current fixed salary.")
            db.record_salary_raise(
                user_id, amount=value, currency=code,
                amount_eur=to_eur(value, code, get_rates(settings)),
                effective_date=effective_date, note=note.strip(), session=s)
            db.sync_salary_income_template(user_id, session=s)
        return IncomeOutcome(revision=revision, affected_ids=(str(user_id),),
                             message="Raise recorded.")

    return _run(RAISE_OPERATION, user_id,
                {"amount": amount, "currency": currency,
                 "effective_date": effective_date, "note": note},
                idempotency_key, _execute)


# ── Income cards ──────────────────────────────────────────────────────────────

def save_card(user_id: int, card_id: str | None = None, *, description: str,
              income_type: str, amount: float, currency: str,
              due_day: int | None = None, if_match: str | None = None,
              idempotency_key: str | None = None) -> IncomeOutcome:
    """Add an income card, or replace the fields of card ``card_id``."""
    import db
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        name = description.strip()
        if not name:
            raise _rejected("Please give the card a description.")
        if name == db.SALARY_TEMPLATE_NAME:
            raise _rejected(f'The name "{name}" is reserved for the card that '
                            "follows your fixed salary.")
        value, code = _amount(amount, "amount", allow_zero=True), _currency(currency)
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            row = {"description": name, "income_type": _income_type(income_type),
                   "amount": value, "currency": code, "due_day": due_day,
                   "amount_eur": to_eur(value, code, get_rates(
                       db.get_settings(user_id, session=s)))}
            if card_id is None:
                saved_id = db.add_income_template(user_id, row, session=s)
            else:
                saved_id = str(card_id)
                _editable_card(s, user_id, saved_id, if_match)
                db.update_income_template(user_id, saved_id, row, session=s)
        return IncomeOutcome(revision=revision, affected_ids=(saved_id,),
                             message="Income card saved.")

    return _run(CARD_CREATE_OPERATION if card_id is None else CARD_UPDATE_OPERATION,
                user_id,
                {"card_id": card_id, "description": description,
                 "income_type": income_type, "amount": amount,
                 "currency": currency, "due_day": due_day},
                idempotency_key, _execute)


def _editable_card(session, user_id: int, card_id: str,
                   if_match: str | None) -> None:
    from db import SALARY_TEMPLATE_NAME, IncomeTemplate
    card = session.query(IncomeTemplate).filter(
        IncomeTemplate.id == card_id, IncomeTemplate.user_id == user_id).first()
    if card is None:
        raise IncomeCommandError(404, "INCOME_CARD_NOT_FOUND",
                                 "Income card not found.")
    if card.description == SALARY_TEMPLATE_NAME:
        raise _rejected("This card follows your fixed salary. Change the "
                        "fixed salary instead.")
    _check_revision(if_match, _digest(card, _CARD_FIELDS))


def delete_card(user_id: int, card_id: str, *, if_match: str | None = None,
                idempotency_key: str | None = None) -> IncomeOutcome:
    """Delete one card. Income that was logged from it stays."""
    import db
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            _editable_card(s, user_id, str(card_id), if_match)
            db.delete_income_template(user_id, str(card_id), session=s)
        return IncomeOutcome(revision=revision, affected_ids=(str(card_id),),
                             message="Income card deleted.")

    return _run(CARD_DELETE_OPERATION, user_id, {"card_id": str(card_id)},
                idempotency_key, _execute)


# ── Auto-allocation rules ─────────────────────────────────────────────────────

def save_allocation(user_id: int, *, enabled: bool, targets: list[dict],
                    if_match: str | None = None,
                    idempotency_key: str | None = None) -> IncomeOutcome:
    """Replace the rules that split each logged income.

    A total above 100 % is allowed, as on the legacy page: the rest comes from
    other unallocated money, and the split never overdraws it. Goals and loans
    must exist while the rules are on. Rules that are off may keep a target
    that is gone, so that they can always be switched off.
    """
    import db
    user_id = int(user_id)

    def _execute(_validated) -> IncomeOutcome:
        if len(targets) > MAX_TARGETS:
            raise _rejected(f"At most {MAX_TARGETS} targets are allowed.")
        setup = setup_view(user_id) if enabled else None
        clean = []
        for target in targets:
            kind, ref = str(target["type"]), str(target["ref"])
            pct = _amount(target["pct"], "percent")
            if kind not in ("goal", "loan") or not ref:
                raise _rejected("Each target must be a savings goal or a loan.")
            if pct > 100:
                raise _rejected("Each percentage must be at most 100.")
            if setup is not None:
                known = (setup["goals"] if kind == "goal"
                         else [loan["id"] for loan in setup["loans"]])
                if ref not in known:
                    raise _rejected(
                        f'Savings goal "{ref}" does not exist.' if kind == "goal"
                        else "A selected loan does not exist or is paid off.")
            clean.append({"type": kind, "ref": ref, "pct": pct})
        with _session() as s:
            revision = db.bump_data_revision(user_id, session=s)
            _check_revision(if_match, _digest(
                db.get_settings(user_id, session=s), ("auto_alloc_rules",)))
            db.save_settings(user_id, {"auto_alloc_rules": {
                "enabled": bool(enabled), "targets": clean}}, session=s)
        return IncomeOutcome(revision=revision, affected_ids=(str(user_id),),
                             message="Allocation rules saved.")

    return _run(ALLOCATION_OPERATION, user_id,
                {"enabled": enabled, "targets": targets}, idempotency_key,
                _execute)
