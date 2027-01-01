"""services/loan_commands.py — loans for the desktop Plan page: the actions of
the legacy page (app_pages/loans.py). The payment, archive and reopen rules
stay in services/commands.py."""

from __future__ import annotations

from datetime import date

import finance as fin
from domain.money import MAX_SAVINGS_TARGET, find_rate
from services import commands
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, converted_eur, rejected,
                                    row_revision, run_plan_command, user_rates)


def _loan(session, user_id: int, loan_id: str):
    row = commands._loan_in_session(session, int(user_id), loan_id)
    if row is None:
        raise PlanCommandError(404, "LOAN_NOT_FOUND", "Loan not found.")
    return row


def _payments(session, user_id: int, loan_id: str) -> list[dict]:
    from db import Expense
    rows = (session.query(Expense)
            .filter(Expense.user_id == int(user_id), Expense.loan_id == loan_id,
                    Expense.is_deleted.isnot(True), Expense.date.isnot(None))
            .order_by(Expense.date.desc(), Expense.created_at.desc()).all())
    return [{"id": row.id, "date": row.date,
             "amount_eur": round(float(row.amount_eur or 0.0), 2),
             "surcharge_eur": round(float(row.loan_surcharge_eur or 0.0), 2),
             "type": row.loan_payment_type or "regular"} for row in rows]


def _revision(loan, payments: list[dict]) -> str:
    """The payments are included, so a client that has not seen the latest
    payment cannot add another one."""
    return row_revision(loan, payments)


def _checked_loan(session, user_id: int, loan_id: str, if_match: str | None):
    loan = _loan(session, user_id, loan_id)
    payments = _payments(session, user_id, loan_id)
    check_revision(if_match, _revision(loan, payments))
    return loan, payments


def _is_overdue(loan, start: date, payments: list[dict], today: date) -> bool:
    """The due day of this month has passed and nothing was paid this month."""
    payment_day = int(loan.payment_day or 1)
    first_due = fin._first_due(start, payment_day)
    if loan.status != "active" or first_due > today:
        return False
    if any((p["date"].year, p["date"].month) == (today.year, today.month)
           for p in payments):
        return False
    months = (today.year - first_due.year) * 12 + today.month - first_due.month
    return today > fin._next_due(start, payment_day, months)


def list_loans(user_id: int, today: date | None = None) -> list[dict]:
    """Active loans first, then the archived ones."""
    import db as db_module
    today = today or date.today()
    rates = user_rates(user_id)
    items = []
    with db_module.get_session() as session:
        loans = (session.query(db_module.Loan)
                 .filter(db_module.Loan.user_id == int(user_id),
                         db_module.Loan.deleted_at.is_(None))
                 .order_by(db_module.Loan.created_at.asc()).all())
        for loan in loans:
            payments = _payments(session, user_id, loan.id)
            sched = commands._loan_schedule_for(loan, payments, today)
            principal_eur = float(loan.principal_eur or 0.0)
            remaining = sched["remaining_balance"]
            currency = loan.currency or "EUR"
            rate = find_rate(currency, rates)
            repaid = 1 - remaining / principal_eur if principal_eur > 0 else 0.0
            items.append({
                "id": loan.id, "name": loan.name or "",
                "principal": float(loan.principal or 0.0), "currency": currency,
                "principal_eur": round(principal_eur, 2),
                "annual_rate": float(loan.annual_rate or 0.0),
                "start_date": loan.start_date,
                "term_months": int(loan.term_months or 1),
                "payment_day": int(loan.payment_day or 1),
                "status": loan.status or "active", "notes": loan.notes or "",
                "early_repayment_surcharge_type":
                    loan.early_repayment_surcharge_type or "fixed",
                "early_repayment_surcharge_value":
                    float(loan.early_repayment_surcharge_value or 0.0),
                "monthly_payment_eur": sched["monthly_payment"],
                "remaining_eur": remaining,
                # In the loan currency. The last two fill in the payment forms.
                # None without a rate.
                "remaining": round(remaining * rate, 2) if rate else None,
                "payoff_amount": round(sched["payoff_amount"] * rate, 2)
                if rate else None,
                "expected_payment": round(sched["next_payment"] * rate, 2)
                if rate else None,
                "remaining_months": sched["remaining_months"],
                "payoff_date": sched["payoff_date"],
                "interest_paid_eur": sched["total_interest_paid"],
                "next_interest_eur": sched["next_payment_interest"],
                "next_principal_eur": sched["next_payment_principal"],
                "total_cost_eur": sched["total_cost"],
                "repaid_ratio": round(min(max(repaid, 0.0), 1.0), 4),
                "overdue": _is_overdue(loan, loan.start_date or today,
                                       payments, today),
                "payments": payments, "revision": _revision(loan, payments)})
    items.sort(key=lambda item: item["status"] == "paid_off")
    return items


def _check_fee(fee_type: str, fee_value: float) -> None:
    if fee_value > (100 if fee_type == "percent" else MAX_SAVINGS_TARGET):
        raise rejected("The early repayment fee is too high.")


def save_loan(user_id: int, fields: dict, *, loan_id: str | None = None,
              if_match: str | None = None,
              idempotency_key: str | None = None) -> PlanOutcome:
    """Create a loan, or replace the terms of ``loan_id``. Logged payments stay
    unchanged; the schedule is computed again from them. The status is not
    editable here: only a payment, archive or reopen changes it."""
    import db as db_module

    def execute(session, rates):
        values = {**fields, "name": fields["name"].strip()}
        if not values["name"]:
            raise rejected("Please give the loan a name.")
        _check_fee(values["early_repayment_surcharge_type"],
                   values["early_repayment_surcharge_value"])
        loan = None
        if loan_id is not None:
            loan, _ = _checked_loan(session, user_id, loan_id, if_match)
        if loan is None or (loan.principal, loan.currency) != (
                values["principal"], values["currency"]):
            values["principal_eur"] = converted_eur(
                values["principal"], values["currency"], rates,
                MAX_SAVINGS_TARGET)
        if loan is None:
            same = session.query(db_module.Loan).filter(
                db_module.Loan.user_id == int(user_id),
                db_module.Loan.deleted_at.is_(None),
                db_module.Loan.name == values["name"]).all()
            for other in same:
                if (round(other.principal_eur or 0.0, 2)
                        == round(values["principal_eur"], 2)):
                    return False, (other.id,), "This loan already exists."
            loan = db_module.Loan(user_id=int(user_id), **values)
            session.add(loan)
            session.flush()
            action, message = "CREATE", "Loan saved."
        else:
            for name, value in values.items():
                setattr(loan, name, value)
            action, message = "UPDATE", "Loan updated. Its payments are unchanged."
        db_module.log_audit(session, int(user_id), action, "loans", loan.id,
                            values)
        return True, (loan.id,), message

    return run_plan_command(
        user_id, "plan.loan_save", {"id": loan_id, **fields}, idempotency_key,
        prepare=lambda: user_rates(user_id), execute=execute)


def delete_loan(user_id: int, loan_id: str, *, if_match: str | None,
                idempotency_key: str | None = None) -> PlanOutcome:
    """Soft-delete a loan. Its payments stay in the ledger as expenses."""
    import db as db_module

    def execute(session, _prepared):
        loan, _ = _checked_loan(session, user_id, loan_id, if_match)
        loan.deleted_at = db_module._utcnow()
        db_module.log_audit(session, int(user_id), "DELETE", "loans", loan.id, {})
        return True, (loan.id,), "Loan deleted. Its payments remain as expenses."

    return run_plan_command(user_id, "plan.loan_delete", {"id": loan_id},
                            idempotency_key, prepare=lambda: None,
                            execute=execute)


def pay_loan(user_id: int, loan_id: str, *, amount: float, entry_date: date,
             if_match: str | None, idempotency_key: str | None = None,
             fee_type: str | None = None, fee_value: float = 0.0,
             save_fee: bool = False) -> PlanOutcome:
    """Log one payment, with amounts in the loan currency.

    With ``fee_type`` it is an early repayment: ``amount`` is then only the
    principal, and the fee comes on top of it. ``save_fee`` also makes the fee
    the default of the loan."""
    import db as db_module
    early = fee_type is not None

    def execute(session, rates):
        loan, payments = _checked_loan(session, user_id, loan_id, if_match)
        currency = loan.currency or "EUR"
        fee = 0.0
        if early:
            if entry_date > date.today():
                raise rejected("Early repayments must be dated today or earlier.")
            _check_fee(fee_type, fee_value)
            fee = fin.calculate_early_repayment_surcharge(
                amount, fee_type, fee_value)
        fee_eur = (converted_eur(fee, currency, rates, MAX_SAVINGS_TARGET)
                   if fee > 0 else 0.0)
        total_eur = fee_eur + converted_eur(amount, currency, rates,
                                            MAX_SAVINGS_TARGET)
        if any(p["date"] == entry_date and p["amount_eur"] == round(total_eur, 2)
               for p in payments):
            return False, (loan.id,), (
                "A payment with this date and amount is already logged.")
        if save_fee:
            defaults = {"early_repayment_surcharge_type": fee_type,
                        "early_repayment_surcharge_value": fee_value}
            for name, value in defaults.items():
                setattr(loan, name, value)
            db_module.log_audit(session, int(user_id), "UPDATE", "loans",
                                loan.id, defaults)
        result = commands.record_loan_payment(
            int(user_id), loan.id, total_eur, entry_date, surcharge_eur=fee_eur,
            payment_type="early" if early else "regular", currency=currency,
            amount=round(amount + fee, 2),
            notes="Early repayment" if early else "Loan payment",
            session=session)
        message = "Early repayment logged." if early else "Payment logged."
        if loan.status == "paid_off":
            message += f" {loan.name} is paid off."
        return True, result.affected_ids, message

    return run_plan_command(
        user_id, "plan.loan_payment",
        {"id": loan_id, "amount": amount, "date": entry_date,
         "fee_type": fee_type, "fee_value": fee_value, "save_fee": save_fee},
        idempotency_key, prepare=lambda: user_rates(user_id), execute=execute)


def set_archived(user_id: int, loan_id: str, *, archived: bool,
                 if_match: str | None,
                 idempotency_key: str | None = None) -> PlanOutcome:
    """Mark a loan paid off (only at a zero balance), or reopen it."""
    def execute(session, _prepared):
        _checked_loan(session, user_id, loan_id, if_match)
        command = commands.archive_loan if archived else commands.reopen_loan
        result = command(int(user_id), loan_id, session=session)
        return result.changed, result.affected_ids, (
            "Loan marked as paid off." if archived else "Loan reopened.")

    return run_plan_command(
        user_id, "plan.loan_archive" if archived else "plan.loan_reopen",
        {"id": loan_id}, idempotency_key, prepare=lambda: None, execute=execute)
