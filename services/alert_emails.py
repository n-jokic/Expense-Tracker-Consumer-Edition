"""services/alert_emails.py — budget, bill, loan and weekly emails without a
click (notifications.py builds the texts and sends them).

``due_emails`` decides, ``send_due_emails`` sends. A marker is saved only after
delivery, so a failed email is tried again on the next check.

A bill reminder also goes out after its reminder day, because the app may have
been closed that day. "0 days before" means the due day."""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import date, timedelta

log = logging.getLogger("alert_emails")


@dataclass(frozen=True)
class AlertEmail:
    kind: str  # budget | bill | loan | weekly
    key: str
    subject: str
    html: str


def is_configured(settings: dict) -> bool:
    return bool(settings["email_alerts"] and settings["alert_email"]
                and settings["smtp_host"] and settings["smtp_user"])


def due_emails(user_id: int, settings: dict, today: date) -> list[AlertEmail]:
    import pandas as pd

    import db
    import notifications as mail
    from domain.money import get_rates
    from domain.periods import unlogged_templates, without_averages
    from finance import _first_due, annuity_payment
    from utils import NEAR_LIMIT_THRESHOLD, effective_category_budgets

    rates = get_rates(settings)
    currency = settings["default_currency"] or "EUR"
    month_key = f"{today.year}_{today.month}"
    markers = settings["sent_markers"] or {}
    with db.get_session() as session:
        name = session.get(db.User, int(user_id)).display_name or ""
    expenses = db.get_expenses(user_id)
    this_month = expenses
    if not expenses.empty:
        this_month = expenses[(expenses["date"].dt.year == today.year)
                              & (expenses["date"].dt.month == today.month)]
    emails = []

    # Budgets: one email near the limit, and one when it is exceeded.
    budgets = db.get_budgets(user_id)
    if not budgets.empty and not this_month.empty:
        limits = effective_category_budgets(budgets[
            (budgets["year"] == today.year) & (budgets["month"] == today.month)])
        sent = markers.get(f"budget_{month_key}", [])
        for category, spent in this_month.groupby("category")["amount_eur"].sum().items():
            limit = limits.get(category, 0)
            if limit <= 0 or spent < limit * NEAR_LIMIT_THRESHOLD:
                continue
            key = f"{category}:{'exceeded' if spent > limit else 'near'}"
            # An older version stored the plain name for "near".
            if key in sent or (key.endswith(":near") and category in sent):
                continue
            emails.append(AlertEmail(
                "budget", key,
                f"Budget Alert: {category} at {int(spent / limit * 100)}%",
                mail.build_budget_alert_email(name, category, spent, limit,
                                              rates, currency)))

    # Bills and loans: one reminder each month, until the payment is logged.
    days_before = settings["bill_reminder_days"]
    days_before = 2 if days_before is None else int(days_before)
    month_length = calendar.monthrange(today.year, today.month)[1]
    month_name = calendar.month_name[today.month]

    recurring = db.get_recurring(user_id)
    recurring = without_averages(recurring)
    bills = [] if recurring.empty else unlogged_templates(recurring, expenses, today)
    for bill in bills:
        if pd.notna(bill["due_day"]):
            first_day = mail.due_reminder_day(bill["due_day"], days_before, month_length)
            note = f"Due {month_name} {int(bill['due_day'])}"
        else:
            first_day, note = 25, "Due this month"
        if (today.day < first_day
                or str(bill["id"]) in markers.get(f"bill_{month_key}", [])):
            continue
        amount = bill["amount_eur"] if pd.notna(bill["amount_eur"]) else 0
        emails.append(AlertEmail(
            "bill", str(bill["id"]), f"Bill Reminder: {bill['description']}",
            mail.build_bill_reminder_email(name, bill["description"],
                                           f"€{amount:,.2f}", note)))

    paid = (set(this_month["loan_id"].dropna().astype(str))
            if "loan_id" in this_month.columns else set())
    loans = db.get_loans(user_id)
    for _, loan in loans.iterrows():
        payment_day = int(loan["payment_day"]) if pd.notna(loan["payment_day"]) else 1
        if (loan["status"] != "active" or str(loan["id"]) in paid
                or str(loan["id"]) in markers.get(f"loan_{month_key}", [])
                or today.day < mail.due_reminder_day(payment_day, days_before,
                                                     month_length)
                or (pd.notna(loan["start_date"])
                    and _first_due(loan["start_date"].date(), payment_day)
                    > today.replace(day=month_length))):
            continue
        monthly = annuity_payment(
            loan["principal_eur"] if pd.notna(loan["principal_eur"]) else 0.0,
            loan["annual_rate"] if pd.notna(loan["annual_rate"]) else 0.0,
            int(loan["term_months"]) if pd.notna(loan["term_months"]) else 12)
        emails.append(AlertEmail(
            "loan", str(loan["id"]), f"Loan Payment Reminder: {loan['name']}",
            mail.build_bill_reminder_email(name, f"{loan['name']} (loan)",
                                           f"€{monthly:,.2f}",
                                           f"Due {month_name} {payment_day}")))

    # Weekly summary: Mondays, once.
    last = settings["weekly_summary_last_sent"]
    if (settings["weekly_summary"] and today.weekday() == 0
            and (last is None or last < today - timedelta(days=6))):
        week, previous = expenses, expenses
        if not expenses.empty:
            days = expenses["date"].dt.date
            week = expenses[(days > today - timedelta(days=7)) & (days <= today)]
            previous = expenses[(days > today - timedelta(days=14))
                                & (days <= today - timedelta(days=7))]
        paragraph = None
        try:
            from llm import generate_summary
            top = ({} if week.empty else
                   week.groupby("category")["amount_eur"].sum().nlargest(3))
            paragraph = generate_summary({
                "total_eur": 0.0 if week.empty else round(float(week["amount_eur"].sum()), 2),
                "prev_week_eur": 0.0 if previous.empty else round(
                    float(previous["amount_eur"].sum()), 2),
                "top_categories": [f"{c} ({v:.2f} EUR)" for c, v in top.items()]},
                settings)
        except Exception as exc:  # the email must go out without the AI text
            log.warning("weekly summary AI paragraph unavailable: %s", exc)
        emails.append(AlertEmail(
            "weekly", today.isoformat(), "Your Weekly Spending Summary",
            mail.build_weekly_summary_email(name, week, rates, currency,
                                            ai_paragraph=paragraph)))
    return emails


def send_due_emails(user_id: int) -> None:
    import db
    import notifications as mail
    from crypto import decrypt_str
    settings = db.get_settings(int(user_id))
    if not is_configured(settings):
        return
    today = date.today()
    for email in due_emails(user_id, settings, today):
        ok, error = mail.send_email(
            settings["smtp_host"], int(settings["smtp_port"] or 587),
            settings["smtp_user"], decrypt_str(settings["smtp_password_enc"] or ""),
            settings["alert_email"], email.subject, email.html)
        if not ok:  # the next one would fail too: try again at the next check
            log.warning("email not delivered (%s): %s", email.kind, error)
            return
        if email.kind == "weekly":
            db.save_settings(int(user_id), {"weekly_summary_last_sent": today})
        else:
            mail._persist_marker(int(user_id), email.kind,
                                 f"{today.year}_{today.month}", email.key)
