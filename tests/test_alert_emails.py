"""NJO-14 — alert emails from the desktop's hourly check."""

from datetime import date, timedelta

import pytest

import db
import notifications
from services import alert_emails

MONDAY = date(2026, 6, 15)


@pytest.fixture()
def user(desktop, monkeypatch):
    """A user with email alerts, on a pinned Monday."""
    class PinnedDate(date):
        @classmethod
        def today(cls):
            return MONDAY

    monkeypatch.setattr(alert_emails, "date", PinnedDate)
    db.save_settings(desktop.user_id, {
        "email_alerts": True, "alert_email": "me@example.test",
        "smtp_host": "smtp.example.test", "smtp_user": "me",
        "bill_reminder_days": 2})
    return desktop


@pytest.fixture()
def outbox(monkeypatch):
    """Subjects of delivered emails. ``outbox.down`` makes the server fail."""
    class Outbox(list):
        down = False

    box = Outbox()

    def send(_host, _port, _user, _password, _to, subject, _html):
        if box.down:
            return False, "Connection refused"
        box.append(subject)
        return True, "OK"

    monkeypatch.setattr(notifications, "send_email", send)
    return box


def bill(user, name, due_day):
    return db.add_recurring(user.user_id, {
        "description": name, "category": "Groceries", "subcategory": "",
        "amount": 10.0, "currency": "EUR", "amount_eur": 10.0,
        "due_day": due_day, "active": True})


def test_a_budget_sends_one_email_near_the_limit_and_one_over_it(user, outbox):
    db.add_budget(user.user_id, {"year": 2026, "month": 6,
                                 "category": "Groceries", "budgeted_eur": 100})
    user.expense(date=date(2026, 6, 2), amount=90.0, amount_eur=90.0)
    user.expense(date=date(2026, 5, 2), amount=500.0, amount_eur=500.0)
    for _ in range(2):
        alert_emails.send_due_emails(user.user_id)
    assert outbox == ["Budget Alert: Groceries at 90%"]
    user.expense(date=date(2026, 6, 3), amount=20.0, amount_eur=20.0)
    for _ in range(2):
        alert_emails.send_due_emails(user.user_id)
    assert outbox[1:] == ["Budget Alert: Groceries at 110%"]


def test_a_bill_is_reminded_from_its_day_until_it_is_logged(user, outbox):
    bill(user, "Missed on the 10th", 10)
    bill(user, "Due in two days", 17)
    bill(user, "Later", 18)
    logged = bill(user, "Logged", 10)
    user.expense(date=date(2026, 6, 9), rec_template_id=logged)
    for _ in range(2):
        alert_emails.send_due_emails(user.user_id)
    assert sorted(outbox) == ["Bill Reminder: Due in two days",
                              "Bill Reminder: Missed on the 10th"]


def test_zero_days_before_means_the_due_day(user, outbox):
    db.save_settings(user.user_id, {"bill_reminder_days": 0})
    bill(user, "Tomorrow", 16)
    bill(user, "Today", 15)
    alert_emails.send_due_emails(user.user_id)
    assert outbox == ["Bill Reminder: Today"]


def test_a_loan_payment_is_reminded_once(user, outbox):
    loan = {"principal": 1000.0, "currency": "EUR", "principal_eur": 1000.0,
            "annual_rate": 0.0, "term_months": 10, "status": "active",
            "start_date": date(2026, 1, 1), "payment_day": 16}
    db.add_loan(user.user_id, {**loan, "name": "Car"})
    paid = db.add_loan(user.user_id, {**loan, "name": "Paid"})
    db.add_loan(user.user_id, {**loan, "name": "Closed", "status": "paid_off"})
    user.expense(date=date(2026, 6, 1), loan_id=paid)
    for _ in range(2):
        alert_emails.send_due_emails(user.user_id)
    assert outbox == ["Loan Payment Reminder: Car"]


def test_no_loan_reminder_in_the_month_before_the_first_payment(user, outbox):
    db.save_settings(user.user_id, {"bill_reminder_days": 0})
    loan = {"principal": 1000.0, "currency": "EUR", "principal_eur": 1000.0,
            "annual_rate": 0.0, "term_months": 10, "status": "active"}
    db.add_loan(user.user_id, {**loan, "name": "Starts today", "payment_day": 15,
                               "start_date": MONDAY})
    db.add_loan(user.user_id, {**loan, "name": "Due today", "payment_day": 15,
                               "start_date": MONDAY - timedelta(days=1)})
    alert_emails.send_due_emails(user.user_id)
    assert outbox == ["Loan Payment Reminder: Due today"]


def test_the_weekly_summary_goes_out_once_with_the_right_weeks(user, outbox, monkeypatch):
    import llm
    db.save_settings(user.user_id, {
        "weekly_summary": True, "weekly_summary_last_sent": date(2026, 6, 8)})
    for day, amount in ((8, 1.0), (9, 2.0), (15, 4.0), (16, 8.0)):
        user.expense(date=date(2026, 6, day), amount=amount, amount_eur=amount)
    stats = []
    monkeypatch.setattr(llm, "generate_summary",
                        lambda values, _settings: stats.append(values))
    for _ in range(2):
        alert_emails.send_due_emails(user.user_id)
    assert outbox == ["Your Weekly Spending Summary"]
    assert (stats[0]["total_eur"], stats[0]["prev_week_eur"]) == (6.0, 1.0)


def test_the_weekly_summary_uses_the_display_currency(user, monkeypatch):
    import llm
    monkeypatch.setattr(llm, "generate_summary", lambda *_: None)
    db.save_settings(user.user_id, {"weekly_summary": True, "default_currency": "RSD",
                                    "currency_rates": {"RSD": 117.0}})
    user.expense(date=MONDAY, amount=100.0, amount_eur=100.0)
    (email,) = alert_emails.due_emails(user.user_id, db.get_settings(user.user_id), MONDAY)
    assert "11,700 din" in email.html and "€" not in email.html


def test_a_failed_email_is_tried_again(user, outbox):
    bill(user, "Rent", 10)
    outbox.down = True
    alert_emails.send_due_emails(user.user_id)
    assert not db.get_settings(user.user_id)["sent_markers"]
    outbox.down = False
    alert_emails.send_due_emails(user.user_id)
    assert outbox == ["Bill Reminder: Rent"]


def test_nothing_is_sent_while_alerts_are_off(user, outbox):
    bill(user, "Rent", 10)
    db.save_settings(user.user_id, {"email_alerts": False})
    alert_emails.send_due_emails(user.user_id)
    assert outbox == []
