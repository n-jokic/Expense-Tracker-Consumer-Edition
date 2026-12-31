"""services/recurring_commands.py — recurring templates for the desktop Plan
page: the actions of the legacy page (app_pages/recurring.py)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from domain.money import MAX_AMOUNT
from domain.periods import AVERAGE_NOTE, due_date_for, unlogged_templates
from services.day_rates import latest_rate_note, rates_of_day
from services.idempotency import canonical_request_hash
from services.plan_commands import (PlanCommandError, PlanOutcome,
                                    check_category, check_revision,
                                    converted_eur, rejected, row_revision,
                                    run_plan_command, user_rates)
from services.plan_layout import category_rank, read_layout


def _templates(session, user_id: int) -> list:
    from db import Recurring
    return (session.query(Recurring)
            .filter(Recurring.user_id == int(user_id),
                    Recurring.is_deleted.isnot(True)).all())


def _template(session, user_id: int, template_id: str):
    for row in _templates(session, user_id):
        if row.id == template_id:
            return row
    raise PlanCommandError(404, "RECURRING_NOT_FOUND",
                           "Recurring template not found.")


def _unlogged_ids(session, user_id: int, templates: list, month: date) -> set:
    """Ids of the templates that have no expense in the month of ``month``.
    The start month is left out on purpose: it hides a template from the
    checklist, but does not stop the user from logging an earlier bill."""
    from db import Expense
    if not templates:
        return set()
    first = month.replace(day=1)
    expenses = (session.query(Expense.date, Expense.description,
                              Expense.amount_eur, Expense.recurring,
                              Expense.rec_template_id)
                .filter(Expense.user_id == int(user_id),
                        Expense.is_deleted.isnot(True),
                        Expense.date >= first,
                        Expense.date <= due_date_for(31, month.year, month.month))
                .all())
    frame = pd.DataFrame(expenses, columns=[
        "date", "description", "amount_eur", "recurring", "rec_template_id"])
    frame["date"] = pd.to_datetime(frame["date"])
    rows = pd.DataFrame([{
        "id": row.id, "description": row.description or "",
        "amount_eur": row.amount_eur, "active": True} for row in templates])
    return {str(row["id"]) for row in unlogged_templates(rows, frame, month)}


def _order_revision(templates: list) -> str:
    return canonical_request_hash({"order": sorted(
        (row.id, row.category or "", row.sort_order or 0)
        for row in templates if row.active)})


def list_recurring(user_id: int, today: date | None = None) -> dict:
    """The monthly checklist, in the order of the legacy page, and the saved
    arrangement of its category groups."""
    import db as db_module
    today = today or date.today()
    this_month = f"{today:%Y-%m}"
    categories = db_module.effective_taxonomy(int(user_id))[0]
    layout = read_layout(db_module.get_settings(int(user_id)), "recurring")
    rank = category_rank(layout, categories)
    with db_module.get_session() as session:
        templates = _templates(session, user_id)
        unlogged = _unlogged_ids(session, user_id, templates, today)
        items = []
        for row in templates:
            due = (due_date_for(row.due_day, today.year, today.month)
                   if row.due_day else None)
            if not row.active:
                state = "inactive"
            elif (row.start_month or "") > this_month:
                state = "upcoming"
            elif row.id not in unlogged:
                state = "logged"
            elif AVERAGE_NOTE.search(row.notes or ""):      # NJO-178
                state = "average"
            else:
                state = "overdue" if due and due < today else "due"
            items.append({
                "id": row.id, "description": row.description or "",
                "category": row.category or "",
                "subcategory": row.subcategory or "",
                "amount": float(row.amount or 0.0),
                "currency": row.currency or "EUR",
                "amount_eur": round(float(row.amount_eur or 0.0), 2),
                "due_day": row.due_day, "due_date": due,
                "start_month": row.start_month, "notes": row.notes or "",
                "active": bool(row.active), "state": state,
                "sort_order": row.sort_order or 0,
                "revision": row_revision(row)})
        order_revision = _order_revision(templates)
    items.sort(key=lambda item: (
        rank(item["category"]), item["sort_order"], item["due_day"] or 32,
        item["description"]))
    return {"items": items, "order_revision": order_revision,
            "collapsed_groups": layout["collapsed_groups"],
            "layout_revision": layout["layout_revision"]}


def save_template(user_id: int, fields: dict, *, template_id: str | None = None,
                  if_match: str | None = None,
                  idempotency_key: str | None = None) -> PlanOutcome:
    """Create a template, or replace the fields of ``template_id``. Expenses
    that were already logged keep their own values."""
    import db as db_module

    def prepare():
        return db_module.effective_taxonomy(int(user_id))[1], user_rates(user_id)

    def execute(session, prepared):
        taxonomy, rates = prepared
        values = {**fields, "description": fields["description"].strip()}
        if not values["description"]:
            raise rejected("Please add a description.")
        row = None
        if template_id is not None:
            row = _template(session, user_id, template_id)
            check_revision(if_match, row_revision(row))
        check_category(taxonomy, values["category"], values["subcategory"],
                       row and (row.category, row.subcategory or ""))
        if row is None or (row.amount, row.currency) != (
                values["amount"], values["currency"]):
            values["amount_eur"] = converted_eur(
                values["amount"], values["currency"], rates, MAX_AMOUNT)
        if row is None:
            for other in _templates(session, user_id):
                if (other.description == values["description"]
                        and other.category == values["category"]
                        and ((other.amount, other.currency)
                             == (values["amount"], values["currency"])
                             or round(other.amount_eur or 0.0, 2)
                             == round(values["amount_eur"], 2)) and other.active):
                    return False, (other.id,), "This template already exists."
            row = db_module.Recurring(user_id=int(user_id), **values)
            session.add(row)
            session.flush()
            action, message = "CREATE", "Template saved."
        else:
            for name, value in values.items():
                setattr(row, name, value)
            action, message = "UPDATE", "Template updated. Past logs are unchanged."
        db_module.log_audit(session, int(user_id), action, "recurring",
                            row.id, values)
        return True, (row.id,), message

    return run_plan_command(
        user_id, "plan.recurring_save", {"id": template_id, **fields},
        idempotency_key, prepare=prepare, execute=execute)


def remove_template(user_id: int, template_id: str, *, if_match: str | None,
                    idempotency_key: str | None = None) -> PlanOutcome:
    """Legacy "Remove": the template becomes inactive, so an edit can bring it
    back, and the expenses it logged keep their link."""
    import db as db_module

    def execute(session, _prepared):
        row = _template(session, user_id, template_id)
        check_revision(if_match, row_revision(row))
        if not row.active:
            return False, (row.id,), "Template was already removed."
        row.active = False
        db_module.log_audit(session, int(user_id), "UPDATE", "recurring",
                            row.id, {"active": False})
        return True, (row.id,), "Template removed. Its past logs are unchanged."

    return run_plan_command(
        user_id, "plan.recurring_remove", {"id": template_id}, idempotency_key,
        prepare=lambda: None, execute=execute)


def log_template(user_id: int, template_id: str, *, amount: float,
                 entry_date: date, if_match: str | None,
                 idempotency_key: str | None = None) -> PlanOutcome:
    """Log this month's bill as an expense, at most once per calendar month."""
    import db as db_module

    def execute(session, rates):
        row = _template(session, user_id, template_id)
        check_revision(if_match, row_revision(row))
        if not row.active:
            raise rejected("This template is not active.")
        if row.id not in _unlogged_ids(session, user_id, [row], entry_date):
            return False, (row.id,), (
                f"{row.description} is already logged for {entry_date:%Y-%m}.")
        expense = {
            "date": entry_date, "category": row.category,
            "subcategory": row.subcategory or "",
            "description": row.description, "amount": amount,
            "currency": row.currency,
            "amount_eur": converted_eur(
                amount, row.currency, {**rates, **rates_of_day(entry_date)},
                MAX_AMOUNT),
            "recurring": True, "rec_template_id": row.id,
            "notes": row.notes or ""}
        saved = db_module._add_expense_in_session(session, int(user_id), expense)
        db_module.log_audit(session, int(user_id), "CREATE", "expenses",
                            saved.id, expense)
        note = latest_rate_note(row.currency, entry_date)
        return True, (saved.id,), " ".join(
            filter(None, (f"{row.description} logged.", note)))

    return run_plan_command(
        user_id, "plan.recurring_log",
        {"id": template_id, "amount": amount, "date": entry_date},
        idempotency_key, prepare=lambda: user_rates(user_id), execute=execute)


def reorder_templates(user_id: int, *, category: str, ids: list[str],
                      if_match: str | None,
                      idempotency_key: str | None = None) -> PlanOutcome:
    """Save the order of the active templates of one category. A template of
    another category in ``ids`` moves to this one; it loses a subcategory that
    does not exist there."""
    import db as db_module

    def execute(session, taxonomy):
        templates = _templates(session, user_id)
        check_revision(if_match, _order_revision(templates))
        rows = {row.id: row for row in templates if row.active}
        own = {row.id for row in rows.values() if row.category == category}
        if len(set(ids)) != len(ids) or not own <= set(ids) <= set(rows):
            raise rejected("The order must list every active template of the "
                           "category once.")
        if not set(ids) <= own:
            check_category(taxonomy, category)
        for position, template_id in enumerate(ids):
            row = rows[template_id]
            changes = {}
            if row.sort_order != position:
                changes["sort_order"] = position
            if row.category != category:
                changes["category"] = category
                if (row.subcategory or "") not in ("", *taxonomy[category]):
                    changes["subcategory"] = ""
            for name, value in changes.items():
                setattr(row, name, value)
            if changes:
                db_module.log_audit(session, int(user_id), "UPDATE", "recurring",
                                    template_id, changes)
        return True, tuple(ids), "Order saved."

    return run_plan_command(
        user_id, "plan.recurring_reorder", {"category": category, "ids": ids},
        idempotency_key, prepare=lambda: db_module.effective_taxonomy(int(user_id))[1], execute=execute)
