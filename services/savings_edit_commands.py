"""services/savings_edit_commands.py — edits of savings goals, entries and term
deposits for the desktop Plan page, plus the read model for its entry list,
trash, charts and projections (app_pages/savings.py).

Money moves (deposit, withdraw, open, settle) stay in savings_commands.py. The
rules for one entry stay in commands.py, so both apps protect the same rows."""

from __future__ import annotations

import uuid
from datetime import date

from domain.money import MAX_AMOUNT, SUPPORTED_CURRENCIES, to_eur
from services import commands, savings_commands
from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_revision, converted_eur, rejected,
                                    row_revision, run_plan_command, user_rates)


def goal_revision(rows) -> str:
    """Digest of the amount, target and rate of every entry of a goal."""
    return canonical_request_hash(sorted(
        [row.id, float(row.deposited_eur or 0.0), float(row.target_eur or 0.0),
         float(row.interest_rate or 0.0)]
        for row in rows))


def _live_rows(session, user_id: int, goal_name: str) -> list:
    from db import Savings
    return (session.query(Savings)
            .filter(Savings.user_id == int(user_id),
                    Savings.goal_name == goal_name,
                    Savings.is_deleted.is_not(True)).all())


def edit_goal(user_id: int, *, goal_name: str, target_eur: float,
              interest_rate: float, if_match: str | None,
              idempotency_key: str | None = None) -> PlanOutcome:
    """Set the target (0 = none) and rate on EVERY entry of a goal, like the
    legacy page. So the new rate also applies to past interest."""
    from db import log_audit
    values = {"target_eur": target_eur, "interest_rate": interest_rate}

    def execute(session, _prepared):
        rows = _live_rows(session, user_id, goal_name)
        if not rows:
            raise PlanCommandError(404, "GOAL_NOT_FOUND",
                                   f"Goal {goal_name!r} not found.")
        check_revision(if_match, goal_revision(rows))
        for row in rows:
            row.target_eur = target_eur
            row.interest_rate = interest_rate
        log_audit(session, int(user_id), "UPDATE", "savings_goal", goal_name,
                  {**values, "rows": len(rows)})
        return True, tuple(row.id for row in rows), "Goal updated."

    return run_plan_command(
        user_id, "plan.savings_goal_edit", {"goal_name": goal_name, **values},
        idempotency_key, prepare=lambda: None, execute=execute)


def _checked_entry(session, user_id: int, entry_id: str, if_match: str | None):
    from db import Savings
    row = (session.query(Savings)
           .filter(Savings.id == entry_id, Savings.user_id == int(user_id),
                   Savings.is_deleted.is_not(True)).first())
    if row is None:
        raise PlanCommandError(404, "SAVINGS_ENTRY_NOT_FOUND",
                               "Savings entry not found.")
    check_revision(if_match, row_revision(row))
    return row


def edit_entry(user_id: int, entry_id: str, fields: dict, *,
               if_match: str | None, confirmed: bool = False,
               idempotency_key: str | None = None) -> PlanOutcome:
    """Edit one entry. A negative amount is a withdrawal. The EUR value is
    converted again only when the amount or the currency changes."""
    def execute(session, rates):
        row = _checked_entry(session, user_id, entry_id, if_match)
        values = dict(fields)
        amount, currency = values.pop("amount"), values.pop("currency")
        if (amount, currency) != (float(row.deposited or 0.0),
                                  row.currency or "EUR"):
            if currency not in SUPPORTED_CURRENCIES:
                raise PlanCommandError(422, "UNSUPPORTED_CURRENCY",
                                       f"Currency {currency!r} is not supported.")
            eur = to_eur(amount, currency, rates)
            if abs(eur) > MAX_AMOUNT:
                raise rejected(f"The amount must be at most {MAX_AMOUNT:,.0f} EUR.")
            values.update(deposited=amount, currency=currency, deposited_eur=eur)
        result = commands.update_savings_row_checked(
            int(user_id), entry_id, values, session=session,
            confirmed=confirmed)
        return result.changed, result.affected_ids, "Savings entry updated."

    return run_plan_command(
        user_id, "plan.savings_entry_edit", {"id": entry_id, "confirmed": confirmed, **fields},
        idempotency_key, prepare=lambda: user_rates(user_id), execute=execute)


def trash_entry(user_id: int, entry_id: str, *, if_match: str | None,
                confirmed: bool = False,
                idempotency_key: str | None = None) -> PlanOutcome:
    def execute(session, _prepared):
        _checked_entry(session, user_id, entry_id, if_match)
        result = commands.soft_delete_savings_row_checked(
            int(user_id), entry_id, session=session, confirmed=confirmed)
        return result.changed, result.affected_ids, "Savings entry moved to trash."

    return run_plan_command(
        user_id, "plan.savings_entry_trash",
        {"id": entry_id, "confirmed": confirmed}, idempotency_key,
        prepare=lambda: None, execute=execute)


def edit_term(user_id: int, term_id: str, fields: dict, *,
              if_match: str | None,
              idempotency_key: str | None = None) -> PlanOutcome:
    """Edit an active term deposit.

    A changed amount also moves the difference out of, or back into, the goal
    of the term, in the same transaction. The legacy page changes only the
    amount, so there the totals stop matching. A term that moves to another
    goal takes its money along: the goals keep their balances, and the payout
    goes to the new goal."""
    from db import Savings, SavingsAccount, log_audit

    def prepare():
        # The entry for the difference must carry the target and the rate of
        # the goal, because the last entry decides them.
        return user_rates(user_id), savings_commands._goal_target_and_rate(
            user_id, fields["goal_name"])

    def execute(session, prepared):
        rates, (target, goal_rate) = prepared
        term = (session.query(SavingsAccount)
                .filter(SavingsAccount.id == term_id,
                        SavingsAccount.user_id == int(user_id),
                        SavingsAccount.is_deleted.is_not(True)).first())
        if term is None:
            raise PlanCommandError(404, "TERM_NOT_FOUND",
                                   "Term deposit not found.")
        check_revision(if_match, row_revision(term))
        if term.status != "active":
            raise rejected("This term deposit is already withdrawn.")
        values = {**fields, "name": fields["name"].strip()}
        if not values["name"]:
            raise rejected("The term account needs a name.")
        if values["maturity_date"] <= values["start_date"]:
            raise rejected("Maturity date must be after the start date.")
        goal = values["goal_name"]
        if goal != term.goal_name and not _live_rows(session, user_id, goal):
            raise PlanCommandError(404, "GOAL_NOT_FOUND",
                                   f"Goal {goal!r} not found.")
        old_eur = float(term.amount_eur or 0.0)
        difference = 0.0
        if (values["amount"], values["currency"]) != (
                float(term.amount or 0.0), term.currency or "EUR"):
            values["amount_eur"] = commands._q2(converted_eur(
                values["amount"], values["currency"], rates, MAX_AMOUNT))
            difference = commands._q2(values["amount_eur"] - old_eur)
        message = "Term deposit updated."
        if difference:
            principal = commands._goal_principal_eur(session, int(user_id), goal)
            if difference > principal + 0.005:
                raise commands.InsufficientFunds(
                    f"Goal '{goal}' holds {principal:.2f} € — cannot lock "
                    f"{difference:.2f} € more into this term deposit.")
            # In EUR, so that the amount and its EUR value always agree.
            entry = Savings(
                user_id=int(user_id), goal_name=goal, date=date.today(),
                target_eur=target, deposited=-difference, currency="EUR",
                deposited_eur=-difference, interest_rate=goal_rate,
                balance_eur=0.0,
                notes=f"Term amount changed: {values['name']}",
                settlement_ref=f"term-edit:{term_id}:{uuid.uuid4()}")
            session.add(entry)
            session.flush()
            log_audit(session, int(user_id), "CREATE", "savings", entry.id,
                      {"goal": goal, "deposited_eur": -difference,
                       "term": term_id})
            message += (f" {difference:.2f} € taken from {goal}." if difference > 0
                        else f" {-difference:.2f} € returned to {goal}.")
        for name, value in values.items():
            setattr(term, name, value)
        log_audit(session, int(user_id), "UPDATE", "savings_accounts", term_id,
                  values)
        return True, (term_id,), message

    return run_plan_command(
        user_id, "plan.savings_term_edit", {"id": term_id, **fields},
        idempotency_key, prepare=prepare, execute=execute)


def list_records(user_id: int) -> dict:
    """Every entry with its running balance, the trash, and per goal the
    interest, the average entry and the projection."""
    import db as db_module
    from finance import without_term_transfers
    from services.finance_queries import savings_projection
    frame = db_module.get_savings(int(user_id))
    balances = {row["id"]: float(row["balance_eur"])
                for _, row in frame.iterrows()}
    with db_module.get_session() as session:
        rows = (session.query(db_module.Savings)
                .filter(db_module.Savings.user_id == int(user_id))
                .order_by(db_module.Savings.date.desc(),
                          db_module.Savings.created_at.desc()).all())
        entries, trash = [], []
        for row in rows:
            item = {
                "id": row.id, "date": row.date, "goal_name": row.goal_name or "",
                "amount": float(row.deposited or 0.0),
                "currency": row.currency or "EUR",
                "amount_eur": round(float(row.deposited_eur or 0.0), 2),
                "target_eur": float(row.target_eur or 0.0),
                "interest_rate": float(row.interest_rate or 0.0),
                "notes": row.notes or "",
                "balance_eur": round(balances.get(row.id, 0.0), 2),
                # Another flow owns this entry, so its money is not editable.
                "owner": commands._system_leg_owner(session, int(user_id), row),
                "revision": row_revision(row)}
            (trash if row.is_deleted else entries).append(item)
        term_trash = [
            {"id": term.id, "name": term.name or "",
             "goal_name": term.goal_name or "",
             "amount_eur": round(float(term.amount_eur or 0.0), 2),
             "revision": row_revision(term)}
            for term in session.query(db_module.SavingsAccount).filter(
                db_module.SavingsAccount.user_id == int(user_id),
                db_module.SavingsAccount.is_deleted.is_(True)).all()]
    goals = []
    for name, group in frame.groupby("goal_name"):
        group = group.sort_values("date", kind="stable", na_position="first")
        posted = group.loc[group["accrual_key"].notna(), "deposited_eur"].sum()
        projection = savings_projection(frame, name)
        recent = without_term_transfers(group)["deposited_eur"].tail(3)
        goals.append({
            "goal_name": name,
            # Every row carries the pending interest of the whole goal.
            "interest_eur": round(float(
                posted + group["pending_interest_eur"].iloc[-1]), 2),
            "average_entry_eur": round(float(recent.mean()), 2) if len(recent) else 0.0,
            "target_eur": projection["target"],
            "months_to_goal": projection["months_to_goal"],
            "projected_date": projection["projected_date"]})
    deposits = without_term_transfers(frame)
    this_year = (deposits.loc[deposits["date"].dt.year == date.today().year,
                              "deposited_eur"].sum() if not frame.empty else 0.0)
    return {"entries": entries, "trash": trash, "term_trash": term_trash,
            "goals": goals, "saved_this_year_eur": round(float(this_year), 2),
            "interest_eur": round(sum(g["interest_eur"] for g in goals), 2)}
