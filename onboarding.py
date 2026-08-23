"""Two-step onboarding: preferences, then a confirmed opening snapshot."""

from datetime import date

import pandas as pd
import streamlit as st

import queries as q
from db import get_settings
from services.commands import CommandError, create_opening_snapshot, preview_opening_snapshot
from services.finance_queries import unallocated_funds_eur
from utils import (
    SUPPORTED_CURRENCIES,
    get_rates, get_currency_symbol,
)


def render_onboarding():
    user_id      = st.session_state.user_id
    display_name = st.session_state.display_name
    step = st.session_state.get("onboarding_step", 0)

    if step == 0:
        with st.container(horizontal_alignment="center"):
            st.markdown(f"# Welcome, {display_name}!")
            st.caption("Let's get you set up. It only takes 2 minutes.")

        c1, c2, c3 = st.columns(3)
        for col, icon, title, desc in [
            (c1, ":material/receipt_long:", "Track expenses", "Log every purchase — it takes seconds."),
            (c2, ":material/savings:",      "Set budgets",    "Define spending limits per category."),
            (c3, ":material/insights:",     "Get insights",   "See where your money is going automatically."),
        ]:
            with col:
                with st.container(border=True):
                    st.markdown(icon)
                    st.markdown(f"**{title}**")
                    st.caption(desc)

        with st.container(horizontal_alignment="center"):
            if st.button("Let's get started →", type="primary"):
                st.session_state.onboarding_step = 1
                st.rerun()

    elif step == 1:
        st.title("Step 1 of 2 — Your currency & budget")
        st.caption("You can change these any time in Settings.")

        settings = get_settings(user_id)
        rates = get_rates(settings)
        dc_default = settings.get("default_currency", "EUR")
        dc_idx = list(SUPPORTED_CURRENCIES.keys()).index(dc_default) \
            if dc_default in SUPPORTED_CURRENCIES else 0

        # Currency outside the form so rate field appears immediately when non-EUR selected.
        dc = st.selectbox("Display currency", list(SUPPORTED_CURRENCIES.keys()),
                          index=dc_idx, help="The currency you'll see amounts in.",
                          key="onboard_dc")
        rate_val = None
        if dc != "EUR":
            rate_val = st.number_input(
                f"Exchange rate (1 EUR = ? {get_currency_symbol(dc)})",
                value=max(float(rates.get(dc, 117.0)), 0.0001),
                step=1.0, format="%.2f", min_value=0.0001,
                key="onboard_rate",
                help="Used to convert your amounts for display.")
        with st.form(f"onboard_step1_{dc}"):
            budget   = st.number_input("Monthly budget (EUR)",
                                       min_value=0.0, step=100.0, format="%.2f",
                                       help="Your total spending limit per month. You can set category limits later.")
            if st.form_submit_button("Save & Continue →", type="primary", width="stretch"):
                if dc != "EUR" and not (rate_val is not None and rate_val > 0 and rate_val == rate_val):
                    st.error("❌ The exchange rate must be a positive number "
                             "greater than zero.")
                else:
                    updates = {
                        "default_currency": dc,
                        "monthly_budget": budget,
                    }
                    if dc != "EUR":
                        from db import get_settings as _db_get_settings
                        fresh_rates = dict((_db_get_settings(user_id) or {}).get("currency_rates") or {})
                        fresh_rates[dc] = float(rate_val)
                        updates["currency_rates"] = fresh_rates
                    q.save_settings(user_id, updates)
                    st.session_state.onboarding_step = 2
                    st.rerun()

    elif step == 2:
        st.title("Step 2 of 2 — Your opening position")
        st.caption("Add what you have today. All amounts here are in EUR; you can add history later.")

        def _records(frame):
            records = []
            for row in frame.to_dict("records"):
                clean = {}
                for key, value in row.items():
                    if pd.isna(value):
                        value = None
                    elif isinstance(value, pd.Timestamp):
                        value = value.date()
                    clean[key] = value
                if any(value not in (None, "") for value in clean.values()):
                    records.append(clean)
            return records

        with st.form("onboard_opening_snapshot"):
            as_of = st.date_input("As of", value=date.today(), key="onboard_opening_asof")
            opening_cash = st.number_input(
                "Unallocated cash (€)", value=0.0, step=100.0, format="%.2f",
                help="Cash not assigned to savings, term deposits, holdings, or another purpose. It may be negative.")

            with st.expander("Savings goals", expanded=True):
                savings = st.data_editor(
                    pd.DataFrame(columns=["name", "liquid_balance_eur", "target_eur", "interest_rate_pct"]),
                    num_rows="dynamic", hide_index=True, width="stretch",
                    column_config={
                        "name": st.column_config.TextColumn("Goal"),
                        "liquid_balance_eur": st.column_config.NumberColumn("Liquid balance (€)", min_value=0.0, format="%.2f"),
                        "target_eur": st.column_config.NumberColumn("Target (€)", min_value=0.0, format="%.2f"),
                        "interest_rate_pct": st.column_config.NumberColumn("Rate %", min_value=0.0, max_value=100.0, format="%.2f"),
                    }, key="onboard_opening_savings")
                st.caption("Liquid balance excludes money already locked in a term deposit.")

            with st.expander("Term deposits"):
                terms = st.data_editor(
                    pd.DataFrame(columns=["goal_name", "name", "amount_eur", "annual_rate_pct",
                                          "start_date", "maturity_date"]),
                    num_rows="dynamic", hide_index=True, width="stretch",
                    column_config={
                        "goal_name": st.column_config.TextColumn("Savings goal"),
                        "name": st.column_config.TextColumn("Term name"),
                        "amount_eur": st.column_config.NumberColumn("Principal (€)", min_value=0.0, format="%.2f"),
                        "annual_rate_pct": st.column_config.NumberColumn("Rate %", min_value=0.0, max_value=100.0, format="%.2f"),
                        "start_date": st.column_config.DateColumn("Started"),
                        "maturity_date": st.column_config.DateColumn("Matures"),
                    }, key="onboard_opening_terms")

            with st.expander("Loans"):
                loans = st.data_editor(
                    pd.DataFrame(columns=["name", "outstanding_eur", "annual_rate_pct",
                                          "remaining_months", "payment_day"]),
                    num_rows="dynamic", hide_index=True, width="stretch",
                    column_config={
                        "name": st.column_config.TextColumn("Loan"),
                        "outstanding_eur": st.column_config.NumberColumn("Outstanding now (€)", min_value=0.0, format="%.2f"),
                        "annual_rate_pct": st.column_config.NumberColumn("Rate %", min_value=0.0, max_value=100.0, format="%.2f"),
                        "remaining_months": st.column_config.NumberColumn("Months left", min_value=1, max_value=600, step=1),
                        "payment_day": st.column_config.NumberColumn("Payment day", min_value=1, max_value=31, step=1),
                    }, key="onboard_opening_loans")
                st.caption("Enter today's outstanding balance and remaining term, not the original loan amount.")

            with st.expander("Stock and ETF holdings"):
                holdings = st.data_editor(
                    pd.DataFrame(columns=["symbol", "name", "quantity", "cost_eur", "current_value_eur"]),
                    num_rows="dynamic", hide_index=True, width="stretch",
                    column_config={
                        "symbol": st.column_config.TextColumn("Symbol"),
                        "name": st.column_config.TextColumn("Name"),
                        "quantity": st.column_config.NumberColumn("Quantity", min_value=0.0, format="%.8f"),
                        "cost_eur": st.column_config.NumberColumn("Total cost basis (€)", min_value=0.0, format="%.2f"),
                        "current_value_eur": st.column_config.NumberColumn("Current value (€)", min_value=0.0, format="%.2f"),
                    }, key="onboard_opening_holdings")

            preview_clicked = st.form_submit_button(
                "Preview opening position", type="primary", width="stretch",
                icon=":material/preview:")

        if preview_clicked:
            payload = {
                "idempotency_key": "onboarding-opening-v1", "as_of": as_of,
                "unallocated_cash_eur": opening_cash,
                "savings_goals": _records(savings), "term_deposits": _records(terms),
                "loans": _records(loans), "holdings": _records(holdings),
            }
            try:
                st.session_state["opening_preview"] = preview_opening_snapshot(payload)
                st.session_state["opening_payload"] = payload
            except CommandError as exc:
                st.session_state.pop("opening_preview", None)
                st.session_state.pop("opening_payload", None)
                st.error(str(exc))

        preview = st.session_state.get("opening_preview")
        if preview:
            existing_cash = unallocated_funds_eur(user_id)
            st.subheader("Confirm the reconciliation")
            p1, p2, p3 = st.columns(3)
            p1.metric("Existing unallocated", f"€{existing_cash:,.2f}")
            p2.metric("Opening cash to add", f"€{preview['unallocated_cash_eur']:,.2f}")
            p3.metric("Resulting unallocated", f"€{existing_cash + preview['unallocated_cash_eur']:,.2f}")
            totals = preview["totals"]
            st.caption(
                f"Opening adjustment €{preview['opening_adjustment_eur']:,.2f} + "
                f"loans €{totals['loan_principal_eur']:,.2f} − liquid savings "
                f"€{totals['liquid_savings_eur']:,.2f} − terms €{totals['term_deposits_eur']:,.2f} "
                f"− holding cost €{totals['holding_cost_eur']:,.2f} = opening cash "
                f"€{preview['unallocated_cash_eur']:,.2f}.")
            st.warning("Confirming adds these opening records in one transaction. You can edit individual records later.")
            if st.button("Confirm & finish", type="primary", width="stretch",
                         icon=":material/check:", key="onboard_opening_confirm"):
                try:
                    create_opening_snapshot(user_id, st.session_state["opening_payload"])
                except CommandError as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error(f"Couldn't save the opening position: {exc}")
                else:
                    st.session_state.onboarding_complete = True
                    st.session_state.pop("opening_preview", None)
                    st.session_state.pop("opening_payload", None)
                    st.rerun()

        if st.button("Start with no opening balances", width="stretch",
                     key="onboard_opening_skip"):
            empty = {
                "idempotency_key": "onboarding-opening-v1", "as_of": date.today(),
                "unallocated_cash_eur": 0.0, "savings_goals": [],
                "term_deposits": [], "loans": [], "holdings": [],
            }
            try:
                create_opening_snapshot(user_id, empty)
            except Exception as exc:
                st.error(f"Couldn't finish setup: {exc}")
            else:
                st.session_state.onboarding_complete = True
                st.rerun()
