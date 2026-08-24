"""Presentation-only chrome shared by every routed desktop page."""

from __future__ import annotations

from typing import Any

import streamlit as st


PAGE_DESCRIPTIONS = {
    "Dashboard": "See your selected period, headline balances, and next actions at a glance.",
    "Log expense": "Capture spending quickly and keep the history accurate.",
    "Log income": "Record salary, bonuses, and other money coming in.",
    "Savings goals": "Track goals and term deposits without losing sight of progress.",
    "Bank import": "Review and safely add transactions from a bank export.",
    "Budgets": "Set practical spending limits and compare them with actuals.",
    "Recurring": "Keep fixed bills predictable and easy to log.",
    "Loans": "Track repayment progress and the path to becoming debt-free.",
    "Big purchases": "Compare important purchases by cost, use, and timing.",
    "Travel budget": "Plan trip envelopes and see travel spending in context.",
    "Portfolio": "Keep holdings, transactions, and market values in one view.",
    "Forecast": "Explore an explainable projection of upcoming spending.",
    "Insights": "Find patterns and practical follow-up actions in your data.",
    "Ask your data": "Ask questions about your own records with traceable answers.",
    "Rewards & badges": "Turn consistent money habits into visible progress.",
    "Household": "Share a focused view of household spending with trusted people.",
    "Audit log": "Review changes made to your financial records.",
    "Settings": "Manage currencies, notifications, account data, and integrations.",
}


def render_page_header(page: Any) -> None:
    """Render the single page identity used by the routed desktop shell."""
    title = str(getattr(page, "title", "Expense Tracker") or "Expense Tracker")
    icon = str(getattr(page, "icon", ":material/account_balance_wallet:") or
               ":material/account_balance_wallet:")
    description = PAGE_DESCRIPTIONS.get(title, "Manage your personal finances locally and privately.")
    st.title(f"{icon} {title}")
    st.caption(description)
