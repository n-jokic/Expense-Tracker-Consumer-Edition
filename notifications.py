"""
notifications.py — Email alerts and bill reminders for Expense Tracker v3.

SMTP passwords are stored encrypted (Fernet). services/alert_emails.py decides
which emails are due and sends them from the background jobs.
"""

import ssl
import smtplib
from email.message import EmailMessage
from datetime import date

import pandas as pd

from domain.periods import unlogged_templates as _unlogged_templates
from utils import fmt


# ── SMTP password encryption (Fernet) ─────────────────────────────────────────
# Delegates to crypto.py so the SMTP password, the GitHub backup token, and
# the whole SQLite database are all protected by the same master secret.

from crypto import decrypt_str as _decrypt


# ── Core email sender ─────────────────────────────────────────────────────────

def _build_email_message(smtp_user: str, to_email: str, subject: str,
                         html_body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = str(subject).replace("\r", " ").replace("\n", " ")
    msg["From"] = smtp_user
    msg["To"] = to_email
    msg.set_content(html_body, subtype="html")
    return msg

def send_email(smtp_host: str, smtp_port: int, smtp_user: str, smtp_password: str,
               to_email: str, subject: str, html_body: str) -> tuple[bool, str]:
    try:
        msg = _build_email_message(smtp_user, to_email, subject, html_body)
        with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
            server.ehlo()
            # Verify the server certificate and hostname (CERT_REQUIRED).
            server.starttls(context=ssl.create_default_context())
            server.login(smtp_user, smtp_password)
            server.sendmail(smtp_user, to_email, msg.as_string())
        return True, "OK"
    except Exception as e:
        return False, str(e)


# ── Email template helpers ────────────────────────────────────────────────────

def _esc(s: str) -> str:
    """HTML-escape user-controlled text before it lands in an email body —
    descriptions, categories and display names are free-text and must never
    be interpreted as markup by the email client."""
    from html import escape
    return escape(str(s or ""))


def _html_wrap(title: str, body: str) -> str:
    return f"""
    <html><body style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;color:#333;">
      <div style="background:#0F3460;border-radius:12px;padding:20px;text-align:center;margin-bottom:24px;">
        <h1 style="color:#fff;margin:0;font-size:22px;">💰 Expense Tracker</h1>
      </div>
      <h2 style="color:#0F3460;">{title}</h2>
      {body}
      <hr style="margin-top:32px;border:none;border-top:1px solid #eee;">
      <p style="color:#aaa;font-size:11px;">You received this because email alerts are enabled in your settings.</p>
    </body></html>
    """


def build_budget_alert_email(display_name: str, category: str,
                              spent_eur: float, budget_eur: float, rates: dict, DC: str) -> str:
    pct  = int(spent_eur / budget_eur * 100) if budget_eur > 0 else 0
    over = spent_eur > budget_eur
    color = "#E94560" if over else "#F4A261"
    status = "exceeded" if over else f"at {pct}%"
    body = f"""
    <p>Hi {_esc(display_name)},</p>
    <p>Your <strong>{_esc(category)}</strong> budget is <span style="color:{color};font-weight:bold;">{status}</span>.</p>
    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
      <tr style="background:#f5f5f5;">
        <td style="padding:10px;border-radius:6px 0 0 6px;"><strong>Spent</strong></td>
        <td style="padding:10px;color:#E94560;font-weight:bold;">{fmt(spent_eur, DC, rates)}</td>
      </tr>
      <tr>
        <td style="padding:10px;"><strong>Budget</strong></td>
        <td style="padding:10px;color:#0F3460;font-weight:bold;">{fmt(budget_eur, DC, rates)}</td>
      </tr>
    </table>
    <p>{'Consider cutting back on ' + _esc(category) + ' spending for the rest of the month.' if over else 'You are close to your limit — keep an eye on ' + _esc(category) + ' spending.'}</p>
    """
    return _html_wrap(f"⚠️ Budget Alert: {_esc(category)}", body)


def build_bill_reminder_email(display_name: str, bill_name: str,
                               amount_str: str, due_note: str) -> str:
    body = f"""
    <p>Hi {_esc(display_name)},</p>
    <p>A reminder that your recurring bill <strong>{_esc(bill_name)}</strong> hasn't been logged yet this month.</p>
    <div style="background:#f5f7fa;border-left:4px solid #0F3460;padding:14px;border-radius:6px;margin:16px 0;">
      <strong>{_esc(bill_name)}</strong> — {amount_str}<br>
      <span style="color:#888;font-size:13px;">{_esc(due_note)}</span>
    </div>
    <p>Log it in the app when you're ready.</p>
    """
    return _html_wrap("🔔 Bill Reminder", body)


def build_weekly_summary_email(display_name: str, week_expenses_df: pd.DataFrame,
                                rates: dict, DC: str,
                                ai_paragraph: str | None = None) -> str:
    total_eur = (float(week_expenses_df["amount_eur"].sum())
                 if not week_expenses_df.empty else 0.0)
    top3 = ""
    if not week_expenses_df.empty:
        cats = week_expenses_df.groupby("category")["amount_eur"].sum().nlargest(3)
        rows_html = "".join(
            f"<tr><td style='padding:8px;'>{_esc(cat)}</td>"
            f"<td style='padding:8px;text-align:right;'>{fmt(amt, DC, rates)}</td></tr>"
            for cat, amt in cats.items()
        )
        top3 = f"""
        <table style="width:100%;border-collapse:collapse;margin:12px 0;">
          <tr style="background:#f5f5f5;"><th style="padding:8px;text-align:left;">Category</th>
          <th style="padding:8px;text-align:right;">Amount</th></tr>
          {rows_html}
        </table>"""
    motivation = ("Great job keeping spending low this week! 🌟"
                  if total_eur < 100 else
                  "Every euro tracked is a step toward your financial goals. 💪")
    # The AI paragraph is model output: treated as untrusted text and
    # HTML-escaped before embedding.
    ai_block = ""
    if ai_paragraph:
        ai_block = f"""
    <div style="background:#f0f4f8;border-left:4px solid #0F3460;border-radius:8px;padding:12px 16px;margin:16px 0;">
      <p style="color:#333;margin:0;">{_esc(ai_paragraph)}</p>
    </div>"""
    body = f"""
    <p>Hi {_esc(display_name)},</p>
    <p>Here's your weekly spending summary:</p>
    <div style="background:#0F3460;color:#fff;border-radius:10px;padding:16px;text-align:center;margin:16px 0;">
      <div style="font-size:13px;opacity:0.8;">Total spent this week</div>
      <div style="font-size:28px;font-weight:bold;">{fmt(total_eur, DC, rates)}</div>
    </div>
    {'<h3>Top categories:</h3>' + top3 if top3 else ''}
    <p style="color:#555;">{motivation}</p>
    {ai_block}
    """
    return _html_wrap("📊 Your Weekly Summary", body)


# ── Sent markers and due days ─────────────────────────────────────────────────────

def _persist_marker(user_id: int, kind: str, month_key: str,
                    item_key: str) -> dict:
    """Record that an alert was sent (survives session loss / restarts).

    Uses an atomic JSON merge so concurrent delivery callbacks cannot clobber
    each other's markers.
    """
    from db import atomic_update_setting_json

    def _upd(cur: dict) -> dict:
        items = set(cur.get(kind + "_" + month_key, []))
        items.add(str(item_key))
        cur[kind + "_" + month_key] = sorted(items)
        return cur

    return atomic_update_setting_json(user_id, "sent_markers", _upd)


def due_reminder_day(due_day: int, days_before: int, month_length: int) -> int:
    """Day of the month to send a bill reminder, clamped to the month length.

    due_day 29-31 in a short month remind on the last day; reminders never
    wrap before day 1.
    """
    day = int(due_day) - int(days_before)
    if day < 1:
        day = 1
    return min(day, int(month_length))


def _unlogged_income_templates(tpls_df: pd.DataFrame,
                               income_df: pd.DataFrame, today: date) -> list:
    """#25 income-side twin of _unlogged_templates: active income cards with
    nothing logged this month. Matching: income.template_id == card id, with a
    description+amount fallback for rows logged before cards existed."""
    active = tpls_df[tpls_df["active"] == True]  # noqa: E712
    if active.empty:
        return []
    template_ids = set()
    desc_amounts = set()
    if income_df is not None and not income_df.empty:
        m_inc = income_df[(income_df["date"].dt.year == today.year) &
                          (income_df["date"].dt.month == today.month)]
        if "template_id" in m_inc.columns:
            template_ids = set(m_inc["template_id"].dropna().astype(str))
        label_col = "description" if "description" in m_inc.columns else "source"
        if label_col in m_inc.columns and "actual_eur" in m_inc.columns:
            labels = (m_inc[label_col].fillna("").astype(str)
                      .str.strip().str.lower())
            desc_amounts = set(zip(labels, m_inc["actual_eur"].fillna(0).round(2)))
    unlogged = []
    for _, row in active.iterrows():
        tid = str(row.get("id"))
        key = (str(row["description"]).strip().lower(),
               round(float(row["amount_eur"])
                     if pd.notna(row["amount_eur"]) else 0.0, 2))
        if tid in template_ids or key in desc_amounts:
            continue
        unlogged.append(row)
    return unlogged
