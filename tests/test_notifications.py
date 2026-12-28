"""
Regression tests for notifications.py: marker persistence must merge fresh
DB state (never a stale snapshot), and the email must use the user's currency
(not a hardcoded EUR/117.0 rate). Which emails go out: test_alert_emails.py.
"""

import ssl
from email.message import EmailMessage

import pytest

import notifications
from db import (
    init_db, create_user, delete_user_account, get_settings,
    username_exists, get_user_by_username,
)
from auth import hash_password

TEST_USERNAME = "notif_test_user"
TEST_EMAIL    = "notif_test@example.com"


def test_email_construction_uses_email_message():
    msg = notifications._build_email_message("u", "to@example.com", "Subject", "<b>hi</b>")
    assert isinstance(msg, EmailMessage)
    assert msg["From"] == "u"
    assert msg["To"] == "to@example.com"
    assert msg["Subject"] == "Subject"
    assert msg.get_content_type() == "text/html"
    assert "<b>hi</b>" in msg.get_content()


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"),
                      "Notif Tester")
    yield uid
    delete_user_account(uid)


def _markers(user_id: int) -> dict:
    return (get_settings(user_id) or {}).get("sent_markers") or {}


def test_persist_marker_reads_fresh_db_state(test_user):
    """A stale in-memory snapshot must not clobber markers persisted by an
    earlier checker in the same page load."""
    month = "2025_6"
    notifications._persist_marker(test_user, "bill", month, "row-1")
    # The caller's snapshot is stale — it predates row-1 — but the function
    # must read fresh state and merge rather than overwrite.
    notifications._persist_marker(test_user, "budget", month, "Food")
    m = _markers(test_user)
    assert set(m[f"bill_{month}"]) == {"row-1"}
    assert set(m[f"budget_{month}"]) == {"Food"}

    # Same kind twice keeps both items.
    notifications._persist_marker(test_user, "bill", month, "row-2")
    assert set(_markers(test_user)[f"bill_{month}"]) == {"row-1", "row-2"}


def test_weekly_email_uses_user_currency():
    import pandas as pd
    rows = pd.DataFrame({
        "category": ["Food & Dining"],
        "amount_eur": [100.0],
    })
    html = notifications.build_weekly_summary_email(
        "Tester", rows, {"RSD": 117.0, "EUR": 1.0}, "RSD")
    assert "11,700 din" in html
    assert "€100.00" not in html


def test_email_builders_escape_user_text():
    """Regression: user-controlled display names, categories and bill names
    must be HTML-escaped in email bodies (markup injection)."""
    import pandas as pd
    payload = "<img src=x onerror=alert(1)>"
    html = notifications.build_bill_reminder_email(payload, payload, "12.00", "due soon")
    assert "<img src=x" not in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    html2 = notifications.build_budget_alert_email(payload, payload, 50.0, 100.0, {"EUR": 1.0}, "EUR")
    assert "<img src=x" not in html2
    rows = pd.DataFrame({"category": [payload], "amount_eur": [100.0]})
    html3 = notifications.build_weekly_summary_email(payload, rows,
                                                     {"EUR": 1.0}, "EUR")
    assert "<img src=x" not in html3


def test_budget_alert_email_uses_display_currency():
    """The budget alert body must format amounts in the user's display
    currency via fmt() — never hardcoded euros."""
    rates = {"RSD": 117.0, "EUR": 1.0, "USD": 1.08}
    html = notifications.build_budget_alert_email(
        "Tester", "Food & Dining", 50.0, 100.0, rates, "USD")
    # USD amounts should appear (54.00 / 108.00 with $ symbol).
    assert "$54.00" in html
    assert "$108.00" in html
    # No hardcoded euro sign on the amount cells.
    assert "€" not in html


def test_email_subject_strips_newlines(monkeypatch):
    """Regression: subjects interpolate user text — CR/LF must be stripped so
    a hostile bill name cannot inject email headers."""
    from notifications import send_email
    captured = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, u, p):
            pass

        def sendmail(self, frm, to, msg_str):
            captured["msg"] = msg_str

    import smtplib
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    ok, _ = send_email("h", 587, "u", "p", "a@b.c",
                       "Subject\r\nBcc: evil@x.com", "<html></html>")
    assert ok
    assert "\r\nBcc:" not in captured["msg"]


def test_send_email_verifies_tls_certificates(monkeypatch):
    captured = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            captured["args"] = (host, port, timeout)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            captured["context"] = context

        def login(self, *a):
            pass

        def sendmail(self, *a):
            pass

    import smtplib
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    ok, err = notifications.send_email(
        "smtp.example.com", 587, "u", "p", "to@example.com", "S", "<b>hi</b>")
    assert ok is True and err == "OK"
    ctx = captured["context"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
