"""
insights.py — Auto-generated spending insights for Expense Tracker v3.
Receives DataFrames; returns human-readable insight strings rendered in Streamlit.
"""

from datetime import date

import pandas as pd
import streamlit as st

from finance import without_term_transfers
from utils import fmt, get_currency_symbol, to_display, help_expander
from forecasting import detect_anomalies, detect_subscriptions
from services.insight_cards import insight_cards
import queries as q


@st.cache_data(show_spinner=False)
def _ml_flagged(expenses_df: pd.DataFrame):
    """research.md M7: IsolationForest scan cached per dataset so Insights
    reruns never refit the model for identical data."""
    return detect_anomalies(expenses_df)


# ── Canonical analysis: delegated to services/finance_queries.py ─────────────
# The pure math now lives in the shared service so MCP + Streamlit + AI share
# one implementation. This module re-exports the canonical functions for
# backwards compatibility (tests, callers that still import from insights).
try:
    from services.finance_queries import (  # type: ignore
        month_over_month as _fq_month_over_month,
        top_category_this_month as _fq_top_category,
        unusual_expenses as _fq_unusual,
        days_until_budget_depleted as _fq_days,
        savings_projection as _fq_sav_proj,
        build_narrative_stats as _fq_narrative_stats,
    )
    _HAS_FQ = True
except Exception:  # pragma: no cover — import fails only in exotic test stubs
    _HAS_FQ = False

# ── Analysis functions ────────────────────────────────────────────────────────

def month_over_month(df: pd.DataFrame, col: str, current_year: int, current_month: int) -> dict:
    """Compare current month total vs previous month for the given column.

    Delegates to the canonical ``services.finance_queries`` implementation so
    Streamlit + MCP + AI share one arithmetic path.
    """
    if _HAS_FQ:
        return _fq_month_over_month(df, col, current_year, current_month)
    if df.empty or col not in df.columns:
        return {"current": 0.0, "previous": 0.0, "change_pct": 0.0, "trend": "same"}
    prev_month = current_month - 1 if current_month > 1 else 12
    prev_year = current_year if current_month > 1 else current_year - 1
    cur = df[(df["date"].dt.year == current_year) & (df["date"].dt.month == current_month)][col].sum()
    prev = df[(df["date"].dt.year == prev_year) & (df["date"].dt.month == prev_month)][col].sum()
    cur, prev = float(cur), float(prev)
    if prev == 0:
        change_pct = 100.0 if cur > 0 else 0.0
        trend = "up" if cur > 0 else "same"
    else:
        change_pct = ((cur - prev) / prev) * 100
        trend = "up" if cur > prev else ("down" if cur < prev else "same")
    return {"current": cur, "previous": prev, "change_pct": round(change_pct, 1), "trend": trend}


def top_category_this_month(expenses_df: pd.DataFrame, year: int, month: int):
    """Return (category, amount_eur) for the biggest spending category this month."""
    if _HAS_FQ:
        return _fq_top_category(expenses_df, year, month)
    if expenses_df.empty:
        return None
    m = expenses_df[(expenses_df["date"].dt.year == year) & (expenses_df["date"].dt.month == month)]
    if m.empty:
        return None
    grp = m.groupby("category")["amount_eur"].sum()
    cat = grp.idxmax()
    return cat, float(grp.max())


def unusual_expenses(expenses_df: pd.DataFrame, multiplier: float = 2.0) -> pd.DataFrame:
    """Return expenses where amount > multiplier × that category's average."""
    if _HAS_FQ:
        return _fq_unusual(expenses_df, multiplier)
    if expenses_df.empty:
        return expenses_df.iloc[0:0]
    avgs = expenses_df.groupby("category")["amount_eur"].mean()
    def is_unusual(row):
        avg = avgs.get(row["category"], 0)
        return avg > 0 and row["amount_eur"] > avg * multiplier
    return expenses_df[expenses_df.apply(is_unusual, axis=1)].copy()


def days_until_budget_depleted(expenses_df: pd.DataFrame, total_budget_eur: float,
                                period_start: date) -> int | None:
    """Estimate how many days remain before budget runs out at current burn rate."""
    if _HAS_FQ:
        return _fq_days(expenses_df, total_budget_eur, period_start)
    if total_budget_eur <= 0 or expenses_df.empty:
        return None
    today = date.today()
    days_elapsed = max((today - period_start).days + 1, 1)
    period_exp = expenses_df[
        (expenses_df["date"].dt.date >= period_start)
        & (expenses_df["date"].dt.date <= today)
    ]
    if period_exp.empty:
        return None
    spent = float(period_exp["amount_eur"].sum())
    daily_avg = spent / days_elapsed
    if daily_avg <= 0:
        return None
    remaining_budget = total_budget_eur - spent
    if remaining_budget <= 0:
        return 0
    return int(remaining_budget / daily_avg)


def savings_projection(savings_df: pd.DataFrame, goal_name: str) -> dict:
    """Project when a savings goal will be reached."""
    if _HAS_FQ:
        return _fq_sav_proj(savings_df, goal_name)
    empty = {"current_balance": 0.0, "target": 0.0, "months_to_goal": None, "projected_date": None}
    if savings_df.empty:
        return empty
    rows = savings_df[savings_df["goal_name"] == goal_name].sort_values("date", kind="stable", na_position="first")
    if rows.empty:
        return empty
    latest = rows.iloc[-1]
    balance = float(latest["balance_eur"]) if pd.notna(latest["balance_eur"]) else 0.0
    target = float(rows["target_eur"].max()) if pd.notna(rows["target_eur"].max()) else 0.0
    interest_rate = float(latest["interest_rate"]) if pd.notna(latest["interest_rate"]) else 0.0
    if target <= 0 or balance >= target:
        return {"current_balance": balance, "target": target,
                "months_to_goal": 0, "projected_date": date.today()}
    deposits = without_term_transfers(rows)
    if len(deposits) >= 2:
        # Exclude the first deposit row (goal-creation seed deposit) from the
        # run-rate resample — it's not representative of ongoing deposits.
        # If excluding it leaves zero rows, fall back to all-rows computation.
        trailing = deposits.iloc[1:]
        monthly = (trailing.set_index("date")["deposited_eur"].resample("MS").sum().dropna())
        if monthly.empty:
            monthly_dep = float(deposits["deposited_eur"].mean())
        else:
            monthly_dep = float(monthly.tail(3).mean())
    else:
        monthly_dep = float(deposits["deposited_eur"].mean())
    if pd.isna(monthly_dep) or monthly_dep <= 0:
        return {"current_balance": balance, "target": target,
                "months_to_goal": None, "projected_date": None}
    monthly_rate = (interest_rate / 100) / 12
    cur_bal = balance
    months = 0
    while cur_bal < target and months < 600:
        cur_bal = cur_bal * (1 + monthly_rate) + monthly_dep
        months += 1
    if months >= 600:
        return {"current_balance": balance, "target": target,
                "months_to_goal": None, "projected_date": None}
    today = date.today()
    proj_year = today.year + (today.month - 1 + months) // 12
    proj_month = (today.month - 1 + months) % 12 + 1
    proj_date = date(proj_year, proj_month, 1)
    return {"current_balance": balance, "target": target,
            "months_to_goal": months, "projected_date": proj_date}


def build_narrative_stats(expenses_df: pd.DataFrame, settings: dict,
                          year: int, month: int) -> dict:
    """Build the sanitized-stat input shared by the page and MCP tool."""
    if _HAS_FQ:
        return _fq_narrative_stats(expenses_df, settings, year, month)
    mom = month_over_month(expenses_df, "amount_eur", year, month)
    stats = {"spent_eur": round(mom["current"], 2),
             "prev_spent_eur": round(mom["previous"], 2),
             "change_pct": round(mom["change_pct"], 1)}
    top = top_category_this_month(expenses_df, year, month)
    if top:
        stats["top_category"] = f"{top[0]} ({top[1]:.2f} EUR)"
    unusual = unusual_expenses(expenses_df, multiplier=2.5)
    unusual = (unusual[(unusual["date"].dt.year == year)
                       & (unusual["date"].dt.month == month)]
               if not unusual.empty else pd.DataFrame())
    if not unusual.empty:
        stats["unusual"] = [
            f"{r['description']} ({r['amount_eur']:.2f} EUR)"
            for _, r in unusual.head(3).iterrows()]
    budget = float(settings.get("monthly_budget") or 0.0)
    if budget > 0:
        stats["budget_remaining"] = round(budget - stats["spent_eur"], 2)
    return stats


# ── Main render function ───────────────────────────────────────────────────────

# #18: severity → material icon for the expander label
_SEVERITY_ICON: dict[str, str] = {
    "success": ":material/check_circle:",
    "warning": ":material/warning:",
    "error": ":material/error:",
    "info": ":material/info:",
}


def _summary_for(card_type: str, text: str) -> str:
    """#18 — pure helper: derive a one-line expander label for an insight card.

    Uses the text before the first em-dash ("—") when present and <= 80 chars;
    otherwise falls back to the first 70 chars + ellipsis.
    """
    dash = "—"
    if dash in text:
        head = text.split(dash, 1)[0].strip()
        if len(head) <= 80:
            return head
    if len(text) <= 70:
        return text
    return text[:70] + "…"


def render_insights(expenses_df: pd.DataFrame, income_df: pd.DataFrame,
                    savings_df: pd.DataFrame, settings: dict, DC: str, rates: dict,
                    recurring_df: pd.DataFrame | None = None,
                    loans_df: pd.DataFrame | None = None,
                    user_id: int | None = None,
                    on_add_subscription=None):
    """Render the full insights page."""
    st.caption("Auto-generated observations about your finances — updated every time you open this page.")
    help_expander("How insights work",
                  "Insights are generated from your logged expenses, income, "
                  "savings, budgets, and recurring commitments. They are descriptive, "
                  "not financial advice.")

    SYM     = get_currency_symbol(DC)
    AMT_FMT = f"%.0f {SYM}" if DC in ("RSD", "HUF", "HRK") else f"{SYM}%.2f"

    today   = date.today()
    year    = today.year
    month   = today.month

    # ── Optional AI narrative (silent without a configured provider) ──────────
    try:
        from llm import generate_narrative
        narrative = generate_narrative(
            build_narrative_stats(expenses_df, settings, year, month), settings)
        if narrative:
            with st.container(border=True):
                st.markdown("**:material/smart_toy: In short**")
                st.markdown(narrative)
    except Exception:
        pass  # the narrative is decorative — it must never break the page

    cards = insight_cards(expenses_df, income_df, savings_df, settings,
                          recurring_df, loans_df, _ml_flagged(expenses_df),
                          lambda eur: fmt(eur, DC, rates))

    # ── Render cards ──────────────────────────────────────────────────────────
    if not cards:
        st.info("Log some expenses and income to start seeing personalised insights here.",
                icon=":material/lightbulb:")
        return

    # #18: render each insight as a collapsible expander. Errors stay expanded
    # so the user always sees them; everything else starts collapsed.
    for card_type, text in cards:
        icon = _SEVERITY_ICON.get(card_type, ":material/info:")
        label = f"{icon} {_summary_for(card_type, text)}"
        with st.expander(label, expanded=(card_type == "error")):
            st.markdown(text)

    # ── ML anomaly scan (IsolationForest; runs on the server) ─────────────────
    anomalies = detect_anomalies(expenses_df)
    if not anomalies.empty:
        # #18: collapsible — details hidden by default
        with st.expander(":material/sensors_off: ML anomaly scan", expanded=False):
            st.caption("A lightweight isolation-forest model flags transactions that "
                       "don't fit your usual spending pattern.")
            show = anomalies.sort_values("date", ascending=False).head(10).copy()
            show["date"]   = show["date"].dt.strftime("%d %b %Y").fillna("")
            show["Amount"] = show["amount_eur"].apply(lambda x: to_display(x, DC, rates))
            show["Vs median"] = show["multiplier"].apply(lambda x: f"{x}×" if x is not None and x > 1 else "—")
            show["Severity"] = (show["severity"] if "severity" in show else pd.Series("medium", index=show.index)).astype(str).str.title()
            reasons = show["reasons"] if "reasons" in show else pd.Series([[] for _ in range(len(show))], index=show.index)
            show["Why"] = reasons.apply(
                lambda reasons: " • ".join(reasons) if isinstance(reasons, list) else str(reasons)
            )
            st.dataframe(
                show[["date","description","category","Amount","Vs median","Severity","Why"]],
                hide_index=True,
                column_config={
                    "Amount": st.column_config.NumberColumn("Amount", format=AMT_FMT),
                },
            )

    # ── Subscription / recurring detection ────────────────────────────────────
    subs = detect_subscriptions(expenses_df)
    if not subs.empty:
        # #18: collapsible subscription watch
        with st.expander(":material/receipt_long: Subscription watch", expanded=False):
            st.caption("Regular monthly charges detected — add them as recurring "
                       "templates to get due-day reminders.")
            for idx, row in enumerate(subs.head(6).itertuples()):
                # itertuples gives named access to the subscription rows
                with st.container(horizontal=True):
                    st.markdown(f"**{row.description}** · {row.months_seen} months "
                                f"· every ~{row.avg_gap_days:.0f} days")
                    st.write(fmt(float(row.amount_eur), DC, rates))
                    if getattr(row, "price_change_narrative", None):
                        st.caption(row.price_change_narrative)
                    if user_id is None:
                        continue
                    if st.button("Add", icon=":material/add:",
                                 key=f"sub_{idx}_{row.last_date}", width="stretch"):
                        if on_add_subscription is not None:
                            on_add_subscription(user_id, row)
                        else:
                            # Fallback for direct callers (e.g. tests) — keeps insights pure by delegating
                            # through the view in normal usage; this path preserves backwards compat.
                            from db import add_recurring
                            add_recurring(user_id, {
                                "category": row.category, "subcategory": "",
                                "description": str(row.description),
                                "amount": float(row.amount_eur),
                                "currency": "EUR", "amount_eur": float(row.amount_eur),
                                "due_day": None, "notes": "Detected from your spending",
                                "active": True,
                            })
                            q.bump_db_version()
                            st.toast(f"Added '{row.description}' to Recurring",
                                     icon=":material/repeat:")
                            st.rerun()

    # ── Month-over-month table ────────────────────────────────────────────────
    st.subheader(":material/calendar_month: Month-over-month by category")
    if not expenses_df.empty:
        rows = []
        for cat in expenses_df["category"].unique():
            cat_df = expenses_df[expenses_df["category"] == cat]
            m = month_over_month(cat_df, "amount_eur", year, month)
            rows.append({
                "Category": cat,
                "This month": to_display(m["current"], DC, rates),
                "Last month": to_display(m["previous"], DC, rates),
                "Change": f"{'▲' if m['trend']=='up' else '▼' if m['trend']=='down' else '—'} "
                          f"{abs(m['change_pct']):.0f}%",
            })
        if rows:
            st.dataframe(
                pd.DataFrame(rows),
                hide_index=True,
                column_config={
                    "This month": st.column_config.NumberColumn("This month", format=AMT_FMT),
                    "Last month": st.column_config.NumberColumn("Last month", format=AMT_FMT),
                },
            )
    else:
        st.info("No expense data yet.", icon=":material/table_chart:")
