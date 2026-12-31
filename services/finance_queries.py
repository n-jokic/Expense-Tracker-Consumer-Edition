"""
services/finance_queries.py — canonical read/query services for finance data.

Callers supply the data or let the service read directly from ``db.*``. The
desktop API, MCP and the AI tool registry all consume these same functions so
finance arithmetic has exactly one implementation.

Every function that touches the DB takes a ``user_id`` and reads fresh rows via
``db.get_*``; functions that only transform already-fetched DataFrames are pure
(and easily unit-tested). Amounts are in EUR (amount_eur/actual_eur) — display
conversion is the caller's responsibility.

This module also re-homes the pure analysis helpers previously in
``insights.py`` (month_over_month, top_category_this_month, unusual_expenses,
days_until_budget_depleted, savings_projection, build_narrative_stats, and the
recurring/fun-money/travel aggregations that were duplicated across the app).
``insights.py`` and ``mcp_server.py`` should delegate to these.
"""

from __future__ import annotations

import calendar
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import pandas as pd

import db
import finance as fin
from domain.merchant import normalize_merchant
from domain.money import (
    NEAR_LIMIT_THRESHOLD,
    SAVINGS_GOAL_PCT,
    SAVINGS_TARGET_PCT,
    SUPPORTED_CURRENCIES,
    find_rate,
    get_rates,
    to_eur,
)
from domain.periods import (
    Period,
    custom_period,
    month_bounds,
    month_period,
    month_weights,
    parse_date,
    quarter_period,
    year_period,
)

# The same rule as utils.effective_category_budgets.
def _effective_category_budgets(m_bud) -> dict:
    """Effective budget per category for a single month (budget-scope semantics)."""
    if m_bud is None or m_bud.empty:
        return {}
    df = m_bud.copy()
    df["_sub"] = df["subcategory"].fillna("").astype(str).str.strip()
    eff: dict = {}
    for cat, g in df.groupby("category"):
        subs = g[g["_sub"] != ""]
        if not subs.empty:
            eff[cat] = float(subs["budgeted_eur"].sum())
        else:
            eff[cat] = float(g["budgeted_eur"].sum())
    return eff


def effective_category_budgets_for_period(budgets: pd.DataFrame,
                                          period: Period) -> dict[str, float]:
    """Aggregate monthly budgets, prorating partial calendar months by day."""
    totals: dict[str, float] = {}
    if budgets is None or budgets.empty:
        return totals
    for year, month, weight in month_weights(period):
        rows = budgets[(budgets["year"] == year) & (budgets["month"] == month)]
        for category, value in _effective_category_budgets(rows).items():
            totals[category] = totals.get(category, 0.0) + float(value) * weight
    return totals


def _budgeted_months(budgets: pd.DataFrame, period: Period) -> set[tuple[int, int, str]]:
    """(year, month, category) of each budget in the calendar months of a period."""
    if budgets is None or budgets.empty:
        return set()
    return {(year, month, category) for year, month, _ in month_weights(period)
            for category, value in _effective_category_budgets(
                budgets[(budgets["year"] == year) & (budgets["month"] == month)]).items()
            if value > 0}


def expenses_in_budgeted_months(budgets: pd.DataFrame, expenses: pd.DataFrame,
                                period: Period) -> pd.DataFrame:
    """The expenses of a period in the months that have a budget for their category.

    A budget covers one month. Without this filter, a year with one budget
    compares the spending of all months with the budget of one (NJO-124).
    """
    frame = _period_frame(expenses, period)
    if frame is None or frame.empty:
        return frame
    budgeted = _budgeted_months(budgets, period)
    return frame[[key in budgeted for key in zip(
        frame["date"].dt.year, frame["date"].dt.month, frame["category"])]]


def budget_total_and_spent(category_budgets: dict[str, float], expenses: pd.DataFrame,
                           overall_budget: float) -> tuple[float, float]:
    """The budget of a period and the spending that counts against it.

    An overall budget covers all spending. Without one, only the spending in
    the budgeted categories counts, so that both numbers cover the same things.
    """
    if math.isfinite(overall_budget) and overall_budget > 0:
        return overall_budget, float(_sum_col(expenses, "amount_eur"))
    counted = expenses[expenses["category"].isin(list(category_budgets))]
    return float(sum(category_budgets.values())), float(_sum_col(counted, "amount_eur"))


# ── Canonical virtual unallocated-funds invariant (FIN-01) ───────────────────
#
# CLASSIFICATION OF CASH EFFECTS over the current schema. This is the
# authoritative money model: UI pages, MCP tools, and AI tools must consume
# these functions — never page-local arithmetic.
#
# | Row type                                   | Class             | Notes |
# |--------------------------------------------|-------------------|-------|
# | income.actual_eur                          | + external inflow | budgeted_eur is intent, not cash; opening-balance adjustments and refunds are ordinary income rows. |
# | expenses.amount_eur                        | - external outflow| Includes rows with loan_id set: loan payments ARE expense rows whose amount ALREADY CONTAINS loan_surcharge_eur (inclusive representation, pinned by tests/test_db.py). Count once, in full. |
# | savings.deposited_eur > 0                  | ± allocation      | Pool -> goal principal. |
# | savings.deposited_eur < 0                  | ± allocation      | Goal -> pool withdrawal. |
# | savings_accounts.amount_eur, status active | ± allocation      | Locked term principal. 'closed' accounts excluded (settled via FIN-04 commands). |
# | holdings.cost_eur                          | ± allocation      | Cost basis incl. fees; holdings create no expense row, so cost basis is their single cash representation. Market value is 0 valuation-only. |
# | loans.principal_eur                        | + financing inflow| Disbursement writes no other record today; the liability side lives in net worth, not here. |
# | accrued savings interest (display chain)   | 0 valuation       | Never enters this query; realized interest will arrive as income rows + credit rows (FIN-04 posting), which cancel inside the invariant. |
# | accrued term interest                      | 0 valuation       | Realized only at term settlement. |
# | budgets / recurring templates              | not in model      | Planning artifacts; become outflows only when logged as expenses. |
# | big_purchases row itself                   | not in model      | Wishlist intent; realized through its linked expense when bought (FIN-07). |
#
# Delete participation: income/expenses/savings/savings_accounts are soft-deleted
# and read here EXPLICITLY excluding is_deleted rows (via db.get_* defaults).
# loans/holdings are ALSO soft-deleted (db.delete_loan / db.delete_holding set
# deleted_at): db.get_loans / db.get_holdings exclude those rows, so a
# soft-deleted loan drops out of the financing inflow and a soft-deleted holding
# releases its cost basis. The in-transaction validator
# (commands._unallocated_eur_in_session) applies the same deleted_at filters,
# so validation and the canonical read see the same snapshot.
#
# Money rules: Decimal cents internally, quantized to €0.01 at this boundary;
# equality tolerance EUR_TOLERANCE (€0.01) — never 1e-6-style epsilons;
# negative results are returned verbatim (no max(balance, 0) anywhere).

EUR_TOLERANCE = 0.01  # user-facing money equality tolerance in EUR
_CENT = Decimal("0.01")


def _to_cents(v) -> Decimal:
    try:
        d = Decimal(str(float(v) if v is not None else 0.0))
    except (TypeError, ValueError):
        d = Decimal("0")
    return d.quantize(_CENT)


def _sum_col(df: pd.DataFrame, col: str) -> Decimal:
    if df is None or df.empty or col not in df.columns:
        return Decimal("0.00")
    return _to_cents(pd.to_numeric(df[col], errors="coerce").fillna(0.0).sum())


def unallocated_breakdown(user_id: int) -> dict:
    """Component view of the canonical virtual cash invariant (all values EUR)."""
    income_df = db.get_income(user_id)
    expense_df = db.get_expenses(user_id)
    savings_df = db.get_savings(user_id)
    accounts_df = db.get_savings_accounts(user_id)
    loans_df = db.get_loans(user_id)
    holdings_df = db.get_holdings(user_id)

    inflows = _sum_col(income_df, "actual_eur")
    financing = _sum_col(loans_df, "principal_eur")
    outflows = _sum_col(expense_df, "amount_eur")
    savings_alloc = _sum_col(savings_df, "deposited_eur")
    if accounts_df is None or accounts_df.empty or "status" not in accounts_df.columns:
        term_alloc = Decimal("0.00")
    else:
        active_acc = accounts_df[accounts_df["status"].fillna("active") != "closed"]
        term_alloc = _sum_col(active_acc, "amount_eur")
    holdings_alloc = _sum_col(holdings_df, "cost_eur")

    unallocated = inflows + financing - outflows - (savings_alloc + term_alloc + holdings_alloc)
    return {
        "inflows_eur": float(inflows),
        "financing_inflows_eur": float(financing),
        "outflows_eur": float(outflows),
        "savings_allocations_eur": float(savings_alloc),
        "term_allocations_eur": float(term_alloc),
        "holdings_allocations_eur": float(holdings_alloc),
        "unallocated_eur": float(unallocated),
    }


def unallocated_funds_eur(user_id: int) -> float:
    """Canonical virtual unallocated cash for a user.

    Returns realized external inflows + financing inflows - external outflows
    - allocated principal (liquid savings + active terms + holding cost basis).
    May legitimately be negative (legacy/overdrawn history): never clamped.
    """
    return unallocated_breakdown(user_id)["unallocated_eur"]


def allocation_donut_slices(user_id: int) -> list[tuple[str, float]]:
    """#24: labelled slices for the dashboard 'Where it is allocated' donut.

    Savings goals first (per-goal balance), then locked term deposits and
    holdings at cost basis. Zero/near-zero slices are dropped so empty goals
    never render phantom wedges; the surviving values sum to
    unallocated_breakdown's savings+term+holdings allocation components."""
    b = unallocated_breakdown(user_id)
    slices = [(f"🎯 {g['goal_name']}", float(g.get("balance_eur") or 0.0))
              for g in get_savings_summary(user_id)["goals"]]
    slices.append(("🔒 Locked term deposits",
                   float(b["term_allocations_eur"] or 0.0)))
    slices.append(("📈 Holdings (cost basis)",
                   float(b["holdings_allocations_eur"] or 0.0)))
    return [(lbl, v) for lbl, v in slices if v > 0.005]


# ── Dataclasses ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SpendingComparison:
    period_a: Period
    period_b: Period
    total_a_eur: float
    total_b_eur: float
    difference_eur: float
    change_pct: float | None
    change_pct_display: float | None
    transactions_a: int
    transactions_b: int


# ── Pure helpers (no DB) ────────────────────────────────────────────────────

def _in_month(df: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    if df.empty or "date" not in df.columns:
        return df
    return df[(df["date"] >= pd.Timestamp(start)) & (df["date"] < pd.Timestamp(end))]


# ── Re-homed pure analysis (from insights.py) ───────────────────────────────

def daily_spending(user_id: int, through: date) -> dict:
    """Calendar-day totals for the previous month and this month to date.

    Use the full expense ledger, including refunds, independent of the activity
    page limit. Only return aggregates. Missing days inside the window are zero.
    """
    start = through.replace(day=1)
    previous = (start - timedelta(days=1)).replace(day=1)
    frame = db.get_expenses(user_id)
    days = pd.date_range(previous, through, freq="D")
    totals = pd.Series(0.0, index=days)
    if not frame.empty:
        dates = frame["date"].dt.normalize()
        window = dates.between(days[0], days[-1])
        totals = (frame.loc[window, "amount_eur"].groupby(dates[window])
                  .sum().reindex(days, fill_value=0.0))
    split = (start - previous).days
    values = totals.round(2).tolist()
    return {"through": through, "previous_start": previous,
            "previous_eur": values[:split], "current_eur": values[split:]}


def display_change_pct(current: float, previous: float) -> float:
    """The percentage change that Insights and Ask show, for a ``previous``
    that is not zero. Pass unrounded totals: this is the only rounding. An
    exact half goes to the even digit, as on the phone; + 0.0 removes "-0.0"."""
    return round((current - previous) / previous * 100, 1) + 0.0


def month_over_month(df: pd.DataFrame, col: str, current_year: int, current_month: int) -> dict:
    """Compare current month total vs previous month for the given column."""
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
        change_pct = display_change_pct(cur, prev)
        trend = "up" if cur > prev else ("down" if cur < prev else "same")
    return {"current": cur, "previous": prev, "change_pct": change_pct, "trend": trend}


def top_category_this_month(expenses_df: pd.DataFrame, year: int, month: int):
    if expenses_df.empty:
        return None
    m = expenses_df[(expenses_df["date"].dt.year == year) & (expenses_df["date"].dt.month == month)]
    if m.empty:
        return None
    grp = m.groupby("category")["amount_eur"].sum()
    if grp.empty:  # no expense of the month has a category
        return None
    cat = grp.idxmax()
    return cat, float(grp.max())


def unusual_expenses(expenses_df: pd.DataFrame, multiplier: float = 2.0) -> pd.DataFrame:
    if expenses_df.empty:
        return expenses_df.iloc[0:0]
    avgs = expenses_df.groupby("category")["amount_eur"].mean()
    def is_unusual(row):
        avg = avgs.get(row["category"], 0)
        return avg > 0 and row["amount_eur"] > avg * multiplier
    return expenses_df[expenses_df.apply(is_unusual, axis=1)].copy()


def days_until_budget_depleted(expenses_df: pd.DataFrame, total_budget_eur: float,
                               period_start: date) -> int | None:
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
    deposits = fin.without_term_transfers(rows)
    if len(deposits) >= 2:
        # The first deposit row CREATES the goal (seed/opening deposit) and is
        # not representative of the ongoing monthly run-rate. Exclude it before
        # resampling so a large opening deposit doesn't inflate the projection.
        # If excluding it leaves zero rows, fall back to all-rows behaviour.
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
    from datetime import date as _date
    proj_date = _date(proj_year, proj_month, 1)
    return {"current_balance": balance, "target": target,
            "months_to_goal": months, "projected_date": proj_date}


def build_narrative_stats(expenses_df: pd.DataFrame, settings: dict,
                          year: int, month: int) -> dict:
    mom = month_over_month(expenses_df, "amount_eur", year, month)
    stats = {"spent_eur": round(mom["current"], 2),
             "prev_spent_eur": round(mom["previous"], 2)}
    if mom["previous"] > 0:  # else there is no percentage, as on Insights
        stats["change_pct"] = round(mom["change_pct"], 1)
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


# ── Canonical read services (DB) ────────────────────────────────────────────

def list_expenses(user_id: int, month: str = "current",
                  category: str | None = None, limit: int = 50) -> dict:
    df = db.get_expenses(user_id)
    start, end = month_bounds(month)
    df = _in_month(df, start, end)
    if category:
        df = df[df["category"].str.lower() == category.strip().lower()]
    total = float(df["amount_eur"].fillna(0).sum()) if not df.empty else 0.0
    df = df.sort_values("date", ascending=False).head(max(1, min(int(limit), 500)))
    return {"count": len(df), "total_eur": round(total, 2), "expenses": df,
            "month_start": start, "month_end": end}


def expense_history(user_id: int, *, search: str = "",
                    categories: list[str] | None = None,
                    currencies: list[str] | None = None,
                    deleted: bool = False, limit: int = 50,
                    offset: int = 0, expense_id: str | None = None) -> dict:
    """One page of all active (or all trashed) expenses, newest first. An
    offset past the end gives the last page. ``search`` looks only in the
    description, as on the legacy page."""
    from db import Expense
    from services.plan_commands import row_revision

    needle = search.strip().lower()
    with db.get_session() as session:
        order = ((Expense.deleted_at.desc(),) if deleted
                 else (Expense.date.desc(), Expense.created_at.desc()))
        rows = [row for row in session.query(Expense)
                .filter(Expense.user_id == int(user_id),
                        Expense.is_deleted.is_(True) if deleted
                        else Expense.is_deleted.isnot(True),
                        *([Expense.id == expense_id] if expense_id else []))
                .order_by(*order, Expense.id)
                if needle in (row.description or "").lower()
                and (not categories or row.category in categories)
                and (not currencies or (row.currency or "EUR") in currencies)]
        offset = min(offset, max(len(rows) - 1, 0) // limit * limit)
        items = [{
            "id": row.id, "date": row.date, "category": row.category or "",
            "subcategory": row.subcategory or "",
            "description": row.description or "",
            "amount": float(row.amount or 0.0),
            "currency": row.currency or "EUR",
            "amount_eur": round(float(row.amount_eur or 0.0), 2),
            "notes": row.notes or "", "revision": row_revision(row),
        } for row in rows[offset:offset + limit]]
    return {"total": len(rows), "offset": offset, "items": items}


def search_expenses(user_id: int, query: str, limit: int = 20) -> dict:
    q = (query or "").strip().lower()
    if not q:
        raise ValueError("query must not be empty")
    df = db.get_expenses(user_id)
    if df.empty:
        return {"count": 0, "expenses": df}
    mask = pd.Series(False, index=df.index)
    for col in ("description", "category", "subcategory", "notes"):
        if col in df.columns:
            mask |= df[col].fillna("").astype(str).str.lower().str.contains(q, regex=False)
    out = df[mask].sort_values("date", ascending=False).head(max(1, min(int(limit), 100)))
    return {"count": len(out), "expenses": out}


def list_income(user_id: int, month: str = "current") -> dict:
    start, end = month_bounds(month)
    df = _in_month(db.get_income(user_id), start, end)
    total = float(df["actual_eur"].fillna(0).sum()) if not df.empty else 0.0
    df = df.sort_values("date", ascending=False)
    return {"count": len(df), "total_eur": round(total, 2), "income": df,
            "month_start": start, "month_end": end}


def get_expense_summary(user_id: int, month: str = "current") -> dict:
    start, end = month_bounds(month)
    expenses = _in_month(db.get_expenses(user_id), start, end)
    income = _in_month(db.get_income(user_id), start, end)
    budgets = db.get_budgets(user_id)
    if not budgets.empty:
        budgets = budgets[(budgets["year"] == start.year) & (budgets["month"] == start.month)]
    spent = float(expenses["amount_eur"].fillna(0).sum()) if not expenses.empty else 0.0
    earned = float(income["actual_eur"].fillna(0).sum()) if not income.empty else 0.0
    settings = db.get_settings(user_id)
    budget_total, budget_spent = budget_total_and_spent(
        _effective_category_budgets(budgets), expenses,
        float(settings.get("monthly_budget") or 0.0))
    top = top_category_this_month(expenses, start.year, start.month)
    return {
        "month": f"{start.year}-{start.month:02d}",
        "month_start": start, "month_end": end,
        "spent_eur": round(spent, 2), "income_eur": round(earned, 2),
        "net_eur": round(earned - spent, 2),
        "budget_total_eur": round(budget_total, 2),
        "budget_spent_eur": round(budget_spent, 2),
        "budget_remaining_eur": round(budget_total - budget_spent, 2),
        "top_category": {"category": top[0], "amount_eur": round(top[1], 2)} if top else None,
        "fun_money_eur": settings.get("fun_money") or 0.0,
        "monthly_budget_eur": settings.get("monthly_budget") or 0.0,
    }


def get_category_breakdown(user_id: int, year: int, month: int) -> dict:
    df = db.get_expenses(user_id)
    m = df[(df["date"].dt.year == year) & (df["date"].dt.month == month)] if not df.empty else df
    if m.empty:
        return {}
    # groupby drops a missing category, and the total would be too low.
    category = m["category"].fillna(db.TAXONOMY_RESERVED_CATEGORY)
    return m.groupby(category)["amount_eur"].sum().to_dict()


def get_merchant_breakdown(user_id: int, year: int, month: int, n: int = 5) -> list:
    df = db.get_expenses(user_id)
    m = df[(df["date"].dt.year == year) & (df["date"].dt.month == month)] if not df.empty else df
    if m.empty:
        return []
    s = m.groupby("description")["amount_eur"].sum().nlargest(n)
    return [{"merchant": k, "amount_eur": float(v)} for k, v in s.items()]


def get_budget_vs_actual(user_id: int, year: int, month: int) -> dict:
    budgets = db.get_budgets(user_id)
    b = budgets[(budgets["year"] == year) & (budgets["month"] == month)] if not budgets.empty else budgets
    eff = _effective_category_budgets(b)
    expenses = db.get_expenses(user_id)
    m = expenses[(expenses["date"].dt.year == year) & (expenses["date"].dt.month == month)] if not expenses.empty else expenses
    out = {}
    for cat, budgeted in eff.items():
        actual = float(m[m["category"] == cat]["amount_eur"].sum()) if not m.empty else 0.0
        out[cat] = {"budgeted_eur": float(budgeted), "actual_eur": actual,
                    "remaining_eur": float(budgeted) - actual}
    return out


def get_savings_summary(user_id: int) -> dict:
    sv = db.get_savings(user_id)
    if sv.empty:
        return {"goals": [], "total_balance_eur": 0.0, "interest_total_eur": 0.0}
    sv = sv.sort_values("date", kind="stable", na_position="first")
    goals = []
    total_bal = 0.0
    interest_total = 0.0
    for name in sv["goal_name"].dropna().unique():
        rows = sv[sv["goal_name"] == name]
        last = rows.iloc[-1]
        bal = float(last.get("balance_eur") or 0.0)
        # Interest, term and purchase entries can carry a target or rate of 0,
        # so the last entry alone does not tell what the goal is set to.
        targets = rows.loc[rows["target_eur"] > 0, "target_eur"]
        earning = rows.loc[rows["deposited_eur"] > 0, "interest_rate"].fillna(0.0)
        tgt = float(targets.iloc[-1]) if len(targets) else 0.0
        total_bal += bal
        # FIN-04: balances are POSTED principal, so interest is no longer
        # balance-minus-deposits. Interest shown = posted credits (rows with
        # an accrual_key) + still-unposted pending accrual for the goal.
        posted_interest = 0.0
        if "accrual_key" in rows.columns:
            mask = rows["accrual_key"].notna()
            posted_interest = float(
                pd.to_numeric(rows.loc[mask, "deposited_eur"],
                              errors="coerce").fillna(0.0).sum())
        # Every row carries the pending interest of the whole goal.
        pending = float(last["pending_interest_eur"])
        interest_total += posted_interest + pending
        goals.append({"goal_name": name, "balance_eur": bal, "target_eur": tgt,
                      "interest_rate_pct": float(earning.iloc[-1]) if len(earning) else 0.0})
    return {"goals": goals, "total_balance_eur": total_bal, "interest_total_eur": interest_total}


def get_locked_savings(user_id: int, asof: date | None = None) -> float:
    asof = asof or date.today()
    accs = db.get_savings_accounts(user_id)
    locked = 0.0
    for _, a in accs.iterrows():
        if a["status"] == "closed":
            continue
        if pd.isna(a["start_date"]) or pd.isna(a["maturity_date"]):
            locked += float(a["amount_eur"] or 0.0)
            continue
        end = (a["maturity_date"].date() if a["maturity_date"].date() < asof else asof)
        locked += fin.accrued_value(float(a["amount_eur"]), float(a["annual_rate"]),
                                    a["start_date"].date(), end)
    return locked


def get_debt_summary(user_id: int, asof: date | None = None) -> dict:
    asof = asof or date.today()
    loans = db.get_loans(user_id)
    total_debt = 0.0
    monthly_payments = 0.0
    debt_free_dates = []
    for _, row in loans.iterrows():
        start_date = (row["start_date"].date() if pd.notna(row["start_date"]) else date.today())
        _principal = float(row["principal_eur"]) if pd.notna(row["principal_eur"]) else 0.0
        _rate = float(row["annual_rate"]) if pd.notna(row["annual_rate"]) else 0.0
        # loan_payments are expenses linked to the loan
        pay_df = db.get_loan_payments(user_id, str(row["id"]))
        payments = []
        for _, p in pay_df.iterrows():
            if pd.isna(p.get("date")):
                continue
            payments.append({"date": p["date"].date(),
                             "amount_eur": float(p.get("amount_eur") or 0.0),
                             "surcharge_eur": float(p.get("loan_surcharge_eur") or 0.0)})
        sched = fin.loan_schedule(_principal, _rate, int(row["term_months"]),
                                  start_date, int(row["payment_day"]), payments, asof)
        if row.get("status") == "active":
            total_debt += sched["remaining_balance"]
            if sched["payoff_date"]:
                debt_free_dates.append(sched["payoff_date"])
            monthly_payments += sched["monthly_payment"]
    return {
        "total_debt_eur": round(total_debt, 2),
        "monthly_payments_eur": round(monthly_payments, 2),
        "debt_free_date": max(debt_free_dates) if debt_free_dates else None,
        "active_loan_count": int((loans["status"] == "active").sum()) if not loans.empty else 0,
    }


def get_recurring_monthly_total(user_id: int) -> float:
    df = db.get_recurring(user_id)
    if df.empty:
        return 0.0
    return float(df[df["active"] == True]["amount_eur"].sum())


def budget_runway(user_id: int, period_start: date, total_budget_eur: float | None = None) -> dict:
    """How long a budget lasts at the average spending since ``period_start``.

    The budget is ``total_budget_eur``, else the overall monthly budget, else
    the category budgets. Those count only the spending in their categories."""
    budgets = db.get_budgets(user_id)
    if not budgets.empty:
        budgets = budgets[(budgets["year"] == period_start.year)
                          & (budgets["month"] == period_start.month)]
    by_category = _effective_category_budgets(budgets)
    overall = float(total_budget_eur if total_budget_eur is not None
                    else db.get_settings(user_id).get("monthly_budget") or 0.0)
    expenses = _in_month(db.get_expenses(user_id), period_start,
                         date.today() + timedelta(days=1))
    total, spent = budget_total_and_spent(by_category, expenses, overall)
    if not expenses.empty and not overall > 0:
        expenses = expenses[expenses["category"].isin(list(by_category))]
    return {"total_budget_eur": round(total, 2), "spent_eur": round(spent, 2),
            "remaining_eur": round(total - spent, 2),
            "period_start": period_start.isoformat(),
            "days_remaining": days_until_budget_depleted(expenses, total, period_start),
            "depleted": False}


def project_savings_goals(user_id: int, goal_name: str = "") -> list[dict]:
    """The projection of one goal, or of every goal without a name."""
    savings = db.get_savings(user_id)
    if savings.empty:
        return []
    wanted = goal_name.strip().casefold()
    return [{"goal_name": name, **savings_projection(savings, name)}
            for name in savings["goal_name"].dropna().unique()
            if not wanted or name.strip().casefold() == wanted]


def recurring_costs(user_id: int, limit: int = 100) -> dict:
    df = db.get_recurring(user_id)
    active = df[df["active"] == True] if not df.empty and "active" in df else df  # noqa: E712
    bills = [{"id": str(row.get("id", "")),
              "description": str(row.get("description", "")),
              "amount_eur": float(row.get("amount_eur", 0) or 0),
              "amount": float(row.get("amount", 0) or 0),
              "currency": str(row.get("currency") or "EUR"),
              "category": str(row.get("category", ""))}
             for _, row in active.head(limit).iterrows()]
    return {"monthly_total_eur": get_recurring_monthly_total(user_id), "bills": bills}


def subscription_changes(user_id: int, limit: int = 100) -> list[dict]:
    import forecasting as fc
    df = fc.detect_subscriptions(db.get_expenses(user_id))
    if df is None or df.empty:
        return []
    rows = []
    # A missing value (NaN) becomes null, because the rows go out as JSON.
    for _, row in df.astype(object).where(df.notna(), None).head(limit).iterrows():
        item = row.to_dict()
        for key, value in item.items():
            if hasattr(value, "isoformat"):
                item[key] = value.isoformat()
        rows.append(item)
    return rows


def anomalies(user_id: int, multiplier: float = 2.0, limit: int = 100) -> list[dict]:
    """ML-backed anomaly scan shared with the Insights page (research.md M2).

    Returns raw expense rows enriched with IsolationForest score / severity /
    reasons so AI-tool and MCP answers match what the UI shows. The legacy
    multiplier argument is kept for signature compatibility but no longer
    filters rows - the model decides; callers cap results via limit."""
    import forecasting as fc

    flagged = fc.detect_anomalies(db.get_expenses(user_id))
    flagged = flagged.astype(object).where(flagged.notna(), None)
    rows = []
    for _, row in flagged.head(limit).iterrows():
        item = {k: row[k] for k in
                ("date", "description", "category", "amount", "currency", "amount_eur")
                if k in row.index}
        item["anomaly_score"] = float(row["anomaly_score"])
        item["severity"] = str(row.get("severity", "medium"))
        try:
            item["reasons"] = [str(r) for r in (row.get("reasons") or [])]
        except (TypeError, ValueError):
            item["reasons"] = []
        if hasattr(item.get("date"), "isoformat"):
            item["date"] = item["date"].isoformat()
        rows.append(item)
    return rows


def forecast(user_id: int) -> dict:
    import forecasting as fc
    # The recurring templates add the "hybrid" candidate, as on the legacy page.
    return dict(fc.forecast_next_month(db.get_expenses(user_id),
                                       db.get_recurring(user_id)))


def forecast_depth(user_id: int, salary_day: int = 10,
                   today: date | None = None,
                   method: str = "average") -> dict | None:
    """Salary-cycle projection — desktop port of the legacy forecast page
    (app_pages/forecast.py). ``method`` is "average" (whole cycle so far, the
    default), "recent" (last 7 days) or "model" (the next-month model). The
    model needs history: without it, the result is the average, and the
    returned ``method`` says so.

    Data assembly mirrors the page verbatim, delegating every computation to
    the shared forecasting engine (no math duplication):

    - cycle anchor: latest Salary income entry, else the "Primary Salary"
      source, else the ``salary_day``-of-month fallback
      (forecast.py:41-58 -> domain.periods.compute_salary_cycle);
    - pacing: forecasting.period_days + period_average_projection
      (forecast.py:62-63, 132-133);
    - band: forecasting.projection_band, the naive ±15% band
      (forecast.py:136-139), or the model's own range;
    - fixed vs discretionary: forecasting.projection_breakdown over the
      active recurring total (forecast.py:142-147);
    - budget verdict: settings monthly_budget, else the cycle-start month's
      effective category budgets, via forecasting.budget_status
      (forecast.py:149-160).

    Returns None when the user has no expenses at all — the page's
    "Log expenses to see a forecast" empty state (forecast.py:71-73).
    Read-only; amounts are EUR rounded to 2dp at this boundary.
    """
    import forecasting as fc
    from domain.periods import compute_salary_cycle

    expenses = db.get_expenses(user_id)
    if expenses is None or expenses.empty:
        return None
    today = today or date.today()

    # Anchor on the latest salary entry (forecast.py:41-58).
    latest_salary = None
    settings = db.get_settings(user_id) or {}
    # Without a rate for the salary, the latest salary entry is used below.
    rates = get_rates(settings)
    salary_currency = settings.get("salary_currency") or "EUR"
    salary_eur = (to_eur(float(settings.get("salary_amount") or 0.0),
                         salary_currency, rates)
                  if find_rate(salary_currency, rates) else 0.0)
    income = db.get_income(user_id)
    if income is not None and not income.empty:
        salary_rows = income
        if "income_type" in income.columns:
            salary_rows = income[income["income_type"].fillna("Other") == "Salary"]
        if salary_rows.empty and "source" in income.columns:
            salary_rows = income[income["source"] == "Primary Salary"]
        if not salary_rows.empty:
            salary_rows = salary_rows[salary_rows["date"].notna()]
            if not salary_rows.empty:
                latest = salary_rows.sort_values("date").iloc[-1]
                latest_salary = _as_date(latest["date"])
                if salary_eur <= 0:
                    salary_eur = float(latest["actual_eur"] or 0.0)

    period_start, period_end = compute_salary_cycle(today, salary_day,
                                                    latest_salary)
    days_in_period, days_elapsed, days_remaining = fc.period_days(
        period_start, period_end, today)

    in_cycle = expenses[(expenses["date"] >= pd.Timestamp(period_start))
                        & (expenses["date"] <= pd.Timestamp(period_end))]
    total_spent = (float(in_cycle["amount_eur"].fillna(0).sum())
                   if not in_cycle.empty else 0.0)
    daily_avg, projected = fc.period_average_projection(
        total_spent, days_elapsed, days_in_period)
    lower, upper = fc.projection_band(projected)
    band_basis = "naive_15pct"
    if method == "recent":
        recent = in_cycle[in_cycle["date"]
                          >= pd.Timestamp(today) - pd.Timedelta(days=6)]
        daily_avg, projected = fc.seven_day_projection(
            float(recent["amount_eur"].fillna(0).sum()), len(recent),
            total_spent, days_elapsed, days_in_period)
        lower, upper = fc.projection_band(projected)
    elif method == "model":
        model = forecast(user_id)
        if model["fallback"] or not math.isfinite(float(model["total"])):
            method = "average"
        else:
            projected = float(model["total"])
            daily_avg = projected / days_in_period
            lower, upper = model["lower"], model["upper"]
            band_basis = "model"

    breakdown = fc.projection_breakdown(projected,
                                        get_recurring_monthly_total(user_id))

    raw_budget = float(settings.get("monthly_budget") or 0.0)
    total_budget = raw_budget if math.isfinite(raw_budget) and raw_budget > 0 else 0.0
    if total_budget <= 0:
        # forecast.py:154-158: fall back to the cycle-start month's budgets.
        budgets = db.get_budgets(user_id)
        if budgets is not None and not budgets.empty:
            rows = budgets[(budgets["year"] == period_start.year)
                           & (budgets["month"] == period_start.month)]
            total_budget = float(sum(_effective_category_budgets(rows).values()))

    status = fc.budget_status(projected, total_spent, total_budget,
                              days_remaining)
    return {
        "cycle_start": period_start,
        "cycle_end": period_end,
        "cycle_anchored": latest_salary is not None,
        "days_in_period": max(int(days_in_period), 0),
        "days_elapsed": max(int(days_elapsed), 0),
        "days_remaining": max(int(days_remaining), 0),
        "spent_so_far_eur": round(total_spent, 2),
        "daily_avg_eur": round(float(daily_avg), 2),
        "projected_total_eur": round(float(projected), 2),
        "lower_eur": round(float(lower), 2),
        "upper_eur": round(float(upper), 2),
        "band_basis": band_basis,
        "method": method,
        "salary_eur": (round(salary_eur, 2)
                       if math.isfinite(salary_eur) and salary_eur > 0 else 0.0),
        "fixed_eur": round(float(breakdown["fixed"]), 2),
        "discretionary_eur": round(float(breakdown["discretionary"]), 2),
        "under_fixed": bool(breakdown["under_fixed"]),
        "budget_total_eur": round(total_budget, 2),
        "on_track": bool(status["on_track"]),
        "over_under_eur": round(float(status["over_under"]), 2),
        "target_per_day_eur": round(float(status["target_per_day"]), 2),
    }


def subscriptions(user_id: int, limit: int = 6) -> list[dict]:
    """Subscription-watch rows — read-only desktop port of the legacy Insights
    subscription watch (insights.py:523-536).

    Serializes forecasting.detect_subscriptions (cadence-aware M6 detection):
    the fields the legacy watch renders (description, months_seen,
    avg_gap_days, amount, price-change narrative) plus category, cadence, the
    amount-change stat, the price now in the currency of the payments (in
    euros when the app has no rate for it), its average per month, because a
    recurring bill counts every month (NJO-172), and the active recurring bills
    of the same merchant (NJO-169). The legacy "Add"-to-recurring
    ACTION (insights.py:539-558) is a recurring-template mutation and is
    deliberately NOT part of this read-only surface. Rows arrive sorted by most recent
    charge (the detector's order) and are capped by ``limit``.
    """
    import forecasting as fc
    frame = fc.detect_subscriptions(db.get_expenses(user_id))
    if frame is None or frame.empty:
        return []
    # The active recurring bills of each merchant, by the key of the detector.
    bills: dict[str, list[dict]] = {}
    templates = db.get_recurring(user_id)
    for bill in templates.astype(object).where(templates.notna(), None).to_dict("records"):
        if bill["active"]:
            name = str(bill["description"] or "")
            bills.setdefault(normalize_merchant(name) or name.strip().lower(), []).append(bill)
    rows = []
    for _, row in frame.head(max(1, min(int(limit), 100))).iterrows():
        narrative = row.get("price_change_narrative")
        # pd.isna: a mixed None/str column infers the str dtype and turns
        # None into NaN (truthy, unlike None) — without this guard the wire
        # serves the literal string "nan" for no-price-change rows.
        has_narrative = narrative is not None and not pd.isna(narrative)
        price, currency = row["new_median"], str(row["price_currency"]).strip()
        if currency not in SUPPORTED_CURRENCIES:
            # A recurring bill needs a rate, and an old row can have none.
            price, currency = row["amount_eur"], "EUR"
        price = round(float(price or 0.0), 2)
        amount_eur = round(float(row.get("amount_eur") or 0.0), 2)
        monthly_price = round(price * fc.PAYMENTS_A_YEAR[row["cadence"]] / 12, 2)
        # At the same rate, as the bill gets its euros from the rounded price
        monthly_eur = round(amount_eur * monthly_price / price, 2) if price else 0.0
        rows.append({
            "description": str(row.get("description") or "")[:240],
            "category": str(row.get("category") or "")[:80],
            "amount_eur": amount_eur,
            "bills": [{
                "id": str(bill["id"]), "description": bill["description"] or "",
                "category": bill["category"] or "", "due_day": bill["due_day"],
                "start_month": bill["start_month"],
                "amount": bill["amount"], "currency": bill["currency"] or "EUR",
                "amount_eur": bill["amount_eur"],
                # In two currencies, the value in euros is all there is to compare.
                "same_price": bill["amount"] == monthly_price
                if (bill["currency"] or "EUR") == currency
                else round(float(bill["amount_eur"] or 0.0), 2) == monthly_eur,
            } for bill in bills.get(row["merchant_key"], [])],
            "price": price,
            "price_currency": currency,
            "monthly_price": monthly_price,
            "monthly_eur": monthly_eur,
            "months_seen": max(int(row.get("months_seen") or 0), 0),
            "avg_gap_days": round(float(row.get("avg_gap_days") or 0.0), 1),
            "cadence": str(row.get("cadence") or ""),
            "amount_change_pct": round(float(row.get("amount_change_pct") or 0.0), 1),
            "price_change_narrative": (str(narrative)[:240]
                                       if has_narrative else None),
            "last_date": _as_date(row.get("last_date")),
        })
    return rows


def loan_scenario(principal_eur: float, annual_rate_pct: float, term_months: int,
                  extra_monthly_eur: float = 0.0) -> dict:
    """Deterministic repayment comparison; no database mutation or model arithmetic."""
    principal, rate, term, extra = float(principal_eur), float(annual_rate_pct), int(term_months), float(extra_monthly_eur or 0)
    monthly = fin.annuity_payment(principal, rate, term)
    out = {"principal_eur": principal, "annual_rate_pct": rate, "term_months": term,
           "monthly_payment": round(monthly, 2)}
    if extra <= 0:
        return out
    monthly_rate = rate / 1200
    payment = monthly + extra
    if monthly_rate == 0:
        months = math.ceil(principal / payment)
    elif payment <= principal * monthly_rate:
        months = term
    else:
        months = max(1, math.ceil(-math.log(1 - principal * monthly_rate / payment) / math.log(1 + monthly_rate)))
    normal_interest = monthly * term - principal
    extra_interest = payment * months - principal
    out.update({"extra_monthly_eur": round(extra, 2), "monthly_with_extra": round(payment, 2),
                "months_needed_with_extra": months, "months_saved": max(0, term - months),
                "interest_saved_eur": round(max(0, normal_interest - extra_interest), 2)})
    return out


def purchase_scenario(user_id: int, purchase_eur: float, year: int, month: int) -> dict:
    """Read-only affordability snapshot for a proposed purchase."""
    purchase = float(purchase_eur)
    if purchase <= 0:
        raise ValueError("Name a price above 0, for example: Can I afford €500?")
    cashflow = get_expense_summary(user_id, f"{int(year)}-{int(month):02d}")
    savings = get_savings_summary(user_id)
    free_cash = float(cashflow["net_eur"])
    savings_balance = float(savings["total_balance_eur"])
    return {
        "purchase_eur": round(purchase, 2),
        "projected_free_cash_before_purchase": round(free_cash, 2),
        "projected_after_purchase": round(free_cash - purchase, 2),
        "savings_balance_eur": round(savings_balance, 2),
        "savings_after_purchase_eur": round(savings_balance - purchase, 2),
        "affordable_from_monthly_cashflow": free_cash >= purchase,
    }


def get_portfolio_metrics(user_id: int) -> dict:
    """Portfolio metrics via finance.portfolio_metrics after EUR conversion."""
    df = db.get_holdings(user_id)
    if df.empty:
        return fin.portfolio_metrics([])
    # Need rates to convert last_price -> last_price_eur
    rates = get_rates(db.get_settings(user_id))
    holdings = []
    for _, h in df.iterrows():
        rate = find_rate(h.get("currency"), rates)
        # Without a rate the holding counts at cost, as without a price.
        price_eur = float(h.get("last_price") or 0.0) / rate if rate else 0.0
        holdings.append({"quantity": float(h.get("quantity") or 0.0),
                         "last_price_eur": price_eur,
                         "cost_eur": float(h.get("cost_eur") or 0.0)})
    return fin.portfolio_metrics(holdings)


def get_net_worth(user_id: int) -> dict:
    """Unallocated cash + savings + portfolio - debt, all of today.

    There is no date argument, because the cash, the savings balances and the
    prices are only known for today. The cash can be negative (expenses without
    a recorded income) and then lowers the net worth.
    """
    cash = unallocated_funds_eur(user_id)
    sv_summary = get_savings_summary(user_id)
    locked = get_locked_savings(user_id)
    portfolio = get_portfolio_metrics(user_id)
    debt = get_debt_summary(user_id)
    savings_val = sv_summary["total_balance_eur"] + locked
    net = cash + savings_val + portfolio["value"] - debt["total_debt_eur"]
    return {"unallocated_eur": cash,
            "savings_eur": round(savings_val, 2),
            "locked_eur": round(locked, 2),
            "portfolio_eur": round(portfolio["value"], 2),
            "debt_eur": debt["total_debt_eur"],
            "net_worth_eur": round(net, 2)}


def compare_spending_periods(
    user_id: int,
    period_a: Period,
    period_b: Period,
    category: str | None = None,
    merchant: str | None = None,
) -> SpendingComparison:
    def _sum_period(df: pd.DataFrame, p: Period) -> tuple[float, int]:
        m = df[(df["date"].dt.date >= p.start) & (df["date"].dt.date < p.end_exclusive)]
        if category:
            m = m[m["category"] == category]
        if merchant:
            # description contains merchant (case-insensitive)
            m = m[m["description"].fillna("").str.contains(merchant, case=False, na=False)]
        return float(m["amount_eur"].sum()) if not m.empty else 0.0, int(len(m))

    df = db.get_expenses(user_id)
    total_a, n_a = _sum_period(df, period_a)
    total_b, n_b = _sum_period(df, period_b)
    diff = total_a - total_b
    if total_b > 0:
        pct = (diff / total_b) * 100
        shown_pct = display_change_pct(total_a, total_b)
    else:
        pct = shown_pct = None
    return SpendingComparison(period_a=period_a, period_b=period_b,
                              total_a_eur=round(total_a, 2),
                              total_b_eur=round(total_b, 2),
                              difference_eur=round(diff, 2),
                              change_pct=round(pct, 2) if pct is not None else None,
                              change_pct_display=shown_pct,
                              transactions_a=n_a, transactions_b=n_b)


# ── Home charts (Wave 5B-1 — GET /api/web/v1/home/charts) ────────────────────
#
# Ports of the legacy dashboard chart aggregations (app_pages/dashboard.py),
# generalized from "the selected month" to an arbitrary half-open Period
# ([start, end_exclusive), domain/periods.py:18-30). All functions are
# Streamlit-free; rows come from db.get_* whose include_deleted=False default
# excludes soft-deleted rows (same filter get_expense_summary relies on).
# Scope is personal (user_id) only — household pooling is out of scope for
# the charts endpoint. EUR floats are rounded to 2dp at this boundary; the
# route in server/desktop/home_activity.py validates the orchestrator's dict
# against HomeChartsResponse.

_CHART_PERIOD_MESSAGE = ("period must be 'current', 'last', 'YYYY-MM', "
                         "'YYYY-Q1'..'YYYY-Q4', 'YYYY', or "
                         "'YYYY-MM-DD..YYYY-MM-DD'")
_QUARTER_PATTERN = re.compile(r"^(\d{4})-q([1-4])$")  # spec is lowercased first
_YEAR_PATTERN = re.compile(r"^(\d{4})$")


def parse_chart_period(spec: str | None) -> Period:
    """Home-chart period grammar: 'current' | 'last' | 'YYYY-MM' | 'YYYY-Q[1-4]' | 'YYYY'
    | 'YYYY-MM-DD..YYYY-MM-DD' (both days included).

    Month forms delegate to month_period (domain/periods.py:49-62); quarters
    and years use quarter_period / year_period (domain/periods.py:37-46).
    Raises ValueError on anything else, before 1900 or over 50 years: the
    charts have a row for each day (the route maps that to 422
    PERIOD_INVALID, mirroring _period() in server/desktop/home_activity.py).
    """
    period = _read_chart_period(spec)
    if period.start.year < 1900 or (period.end_exclusive - period.start).days > 50 * 366:
        raise ValueError("The period must start in 1900 or later and last at most 50 years")
    return period


def _read_chart_period(spec: str | None) -> Period:
    text = (spec or "current").strip().lower()
    if ".." in text:  # first and last day, both included
        try:
            first, last = (date.fromisoformat(part) for part in text.split(".."))
            return custom_period(first, last + timedelta(days=1))
        except (ValueError, OverflowError) as exc:
            raise ValueError(_CHART_PERIOD_MESSAGE) from exc
    quarter = _QUARTER_PATTERN.match(text)
    if quarter:
        return quarter_period(int(quarter.group(1)), int(quarter.group(2)))
    year = _YEAR_PATTERN.match(text)
    if year:
        try:
            return year_period(int(year.group(1)))
        except ValueError as exc:
            raise ValueError(_CHART_PERIOD_MESSAGE) from exc
    try:
        return month_period(text)
    except (ValueError, OverflowError) as exc:
        # OverflowError: month_period's end-of-month arithmetic
        # (domain/periods.py:62) overflows date.max for e.g. "9999-12";
        # convert to the stable ValueError the route maps to 422
        # PERIOD_INVALID instead of leaking a 500 INTERNAL_ERROR.
        raise ValueError(_CHART_PERIOD_MESSAGE) from exc


def _as_date(value):
    """Normalize pandas Timestamps/datetimes to a plain date."""
    return value.date() if hasattr(value, "date") else value


def _period_frame(df: pd.DataFrame, period: Period) -> pd.DataFrame:
    """Half-open [start, end_exclusive) row filter.

    Port of the legacy dashboard flt() (dashboard.py:646-650). NaT dates
    never match, so they drop out like they do in list_expenses' _in_month.
    """
    if df is None or df.empty or "date" not in df.columns:
        return df
    return df[(df["date"] >= pd.Timestamp(period.start))
              & (df["date"] < pd.Timestamp(period.end_exclusive))]


def category_totals_for_period(expenses: pd.DataFrame, period: Period) -> list[dict]:
    """Expenses in the period grouped by category, largest first.

    Port of the C4 aggregation input (dashboard.py:1000-1001
    ``exp.groupby("category")["amount_eur"].sum()``) over the flt() period
    filter (dashboard.py:646-650). Ties break alphabetically for stability.
    """
    frame = _period_frame(expenses, period)
    if frame is None or frame.empty or "category" not in frame.columns:
        return []
    category = frame["category"].fillna(db.TAXONOMY_RESERVED_CATEGORY)
    totals = frame.groupby(category)["amount_eur"].sum()
    ordered = sorted(totals.items(), key=lambda kv: (-float(kv[1]), str(kv[0])))
    return [{"category": str(cat), "amount_eur": round(float(value), 2)}
            for cat, value in ordered]


def _calendar_months(period: Period) -> list[date]:
    """First day of each calendar month intersecting the period, in order."""
    months = []
    cursor = period.start.replace(day=1)
    while cursor < period.end_exclusive:
        months.append(cursor)
        cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return months


def _month_sum(frame: pd.DataFrame, col: str, month_start: date) -> float:
    """Whole-calendar-month sum — port of mv() (dashboard.py:1041-1044)."""
    if frame is None or frame.empty or col not in frame.columns:
        return 0.0
    month_end = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    rows = frame[(frame["date"] >= pd.Timestamp(month_start))
                 & (frame["date"] < pd.Timestamp(month_end))]
    if rows.empty:
        return 0.0
    return round(float(pd.to_numeric(rows[col], errors="coerce").fillna(0.0).sum()), 2)


def monthly_trend_for_period(income: pd.DataFrame, expenses: pd.DataFrame,
                             savings: pd.DataFrame, period: Period) -> list[dict]:
    """Income/expenses/savings per calendar month intersecting the period.

    Port of the dashboard trend (dashboard.py:1036-1051): one bucket per
    month in period_range(start, end_exclusive - 1 day, freq="M") with mv()'s
    whole-calendar-month membership — partial edge months are included in
    full. Frames are expected already period-filtered (legacy feeds it
    flt()-masked frames), so edge-month rows outside the period never count.
    Income sums actual_eur, expenses amount_eur, savings deposited_eur
    without the moves between a goal and its term deposits.
    """
    deposits = fin.without_term_transfers(savings)
    return [{"month": month.strftime("%Y-%m"),
             "income_eur": _month_sum(income, "actual_eur", month),
             "expenses_eur": _month_sum(expenses, "amount_eur", month),
             "savings_eur": _month_sum(deposits, "deposited_eur", month)}
            for month in _calendar_months(period)]


def savings_balance_series(savings: pd.DataFrame, period: Period) -> list[dict]:
    """Period savings ledger rows grouped per goal for the balance chart.

    Port of C9 (dashboard.py:1102-1114): flt()-filtered savings sorted by
    date, one series per goal_name; each point carries that row's posted
    balance_eur (db.get_savings recomputes the FIN-04 posted chain, so a
    period point can include earlier out-of-period deposits).
    """
    frame = _period_frame(savings, period)
    if frame is None or frame.empty or "goal_name" not in frame.columns:
        return []
    frame = frame.sort_values("date", kind="stable")
    series = []
    for goal in frame["goal_name"].dropna().unique():
        rows = frame[frame["goal_name"] == goal]
        series.append({"goal": str(goal), "series": [
            {"date": _as_date(row["date"]),
             "balance_eur": round(float(row["balance_eur"]) if pd.notna(row["balance_eur"]) else 0.0, 2)}
            for _, row in rows.iterrows()]})
    return series


def weekly_sparklines(income: pd.DataFrame, expenses: pd.DataFrame,
                      period: Period, today: date | None = None) -> dict[str, list[float]]:
    """Daily EUR totals for the last <=7 days of the period on a weekly grid.

    Faithful port of the KPI sparkline grid (dashboard.py:677-693): the grid
    ends at min(today, period end - 1 day) but never before period.start,
    spans the 7 days up to that end clipped to period.start, and each series
    reindexes the daily sums of rows on/after the grid start with 0.0 fill.
    Legacy returned None for an empty window (dashboard.py:685-690); the API
    contract renders that state as an empty array.
    """
    today = today or date.today()
    spark_end = max(period.start, min(today, period.end_exclusive - timedelta(days=1)))
    week_days = [spark_end - timedelta(days=i) for i in range(6, -1, -1)
                 if spark_end - timedelta(days=i) >= period.start]

    def series(frame: pd.DataFrame, col: str) -> list[float]:
        if frame is None or frame.empty or not week_days or col not in frame.columns:
            return []
        window = frame[frame["date"] >= pd.Timestamp(week_days[0])]
        if window.empty:
            return []
        daily = window.groupby(window["date"].dt.date)[col].sum()
        if daily.empty:
            return []
        return [round(float(value), 2)
                for value in daily.reindex(week_days, fill_value=0.0)]

    return {"income": series(income, "actual_eur"),
            "expenses": series(expenses, "amount_eur")}


def budget_vs_actual_for_period(budgets: pd.DataFrame, expenses: pd.DataFrame,
                                period: Period) -> list[dict]:
    """Day-prorated budgets vs period actuals with legacy status semantics.

    Budgets come from effective_category_budgets_for_period (day-prorated
    across partial calendar months, dashboard.py:663). The actual of a
    budgeted category covers only its months with a budget (budget_months);
    a category without a budget shows all its spending. Status ports dashboard.py:1009-1012: 'over'
    when actual exceeds a positive budget, 'near' at or above
    NEAR_LIMIT_THRESHOLD (legacy dashboard.py:1011 uses >=), else
    'on_track' (zero-budget categories keep the
    legacy 'On track' outcome because the legacy lambda requires
    budgeted_eur > 0 before comparing). Rows are emitted for every budgeted
    category plus every category with spend — mirroring the outer merge at
    dashboard.py:1002-1008 — so budget-less categories surface only when
    they actually have spend. Sorted by category for stable rendering.
    """
    prorated = effective_category_budgets_for_period(budgets, period)
    budget_months = Counter(category for _, _, category in _budgeted_months(budgets, period))
    actuals = {row["category"]: row["amount_eur"]
               for row in category_totals_for_period(expenses, period)}
    counted = {row["category"]: row["amount_eur"] for row in category_totals_for_period(
        expenses_in_budgeted_months(budgets, expenses, period), period)}
    rows = []
    for category in sorted(set(prorated) | {cat for cat, amount in actuals.items() if amount > 0}):
        budget_eur = round(float(prorated.get(category, 0.0)), 2)
        actual_eur = round(float((counted if budget_eur > 0 else actuals).get(category, 0.0)), 2)
        if budget_eur <= 0 and actual_eur <= 0:
            continue
        ratio = (actual_eur / budget_eur) if budget_eur > 0 else 0.0
        if budget_eur > 0 and ratio > 1:
            status = "over"
        elif budget_eur > 0 and ratio >= NEAR_LIMIT_THRESHOLD:
            status = "near"
        else:
            status = "on_track"
        rows.append({"category": category, "budget_eur": budget_eur,
                     "actual_eur": actual_eur, "status": status,
                     "budget_months": budget_months[category]})
    return rows


def top_expenses_for_period(expenses: pd.DataFrame, period: Period,
                            limit: int = 10) -> list[dict]:
    """Largest period expenses — port of C10 (dashboard.py:1119-1121
    ``exp.nlargest(10, "amount_eur")`` over the flt() filter), keeping the
    legacy date/category/description/amount/currency/amount_eur columns."""
    frame = _period_frame(expenses, period)
    if frame is None or frame.empty:
        return []
    top = frame.nlargest(max(1, min(int(limit), 100)), "amount_eur")
    rows = []
    for _, row in top.iterrows():
        if pd.isna(row.get("date")):
            continue
        rows.append({"date": _as_date(row["date"]),
                     "description": str(row.get("description") or ""),
                     "category": str(row.get("category") or ""),
                     "amount": float(row.get("amount") or 0.0),
                     "currency": str(row.get("currency") or "EUR"),
                     "amount_eur": round(float(row.get("amount_eur") or 0.0), 2)})
    return rows


def home_chart_data(user_id: int, period: Period | str = "current") -> dict:
    """Orchestrator for GET /api/web/v1/home/charts.

    Reads fresh rows via db.get_expenses / db.get_income / db.get_savings /
    db.get_budgets (soft-deleted rows excluded by the readers' defaults —
    no raw ORM here), masks each frame once to the half-open period, and
    assembles the plain dict the route validates against HomeChartsResponse.
    ``allocation`` reuses allocation_donut_slices' all-time semantics as-is.
    """
    selected = period if isinstance(period, Period) else parse_chart_period(period)
    expenses = _period_frame(db.get_expenses(user_id), selected)
    income = _period_frame(db.get_income(user_id), selected)
    savings = _period_frame(db.get_savings(user_id), selected)
    budgets = db.get_budgets(user_id)
    return {
        "period": {"start": selected.start, "end_exclusive": selected.end_exclusive},
        "savings_target_pct": float(SAVINGS_TARGET_PCT),
        "savings_goal_pct": float(SAVINGS_GOAL_PCT),
        "sparklines": weekly_sparklines(income, expenses, selected),
        "category_totals": category_totals_for_period(expenses, selected),
        "budget_vs_actual": budget_vs_actual_for_period(budgets, expenses, selected),
        "monthly_trend": monthly_trend_for_period(income, expenses, savings, selected),
        "savings_balance": savings_balance_series(savings, selected),
        "allocation": [{"label": label, "amount_eur": round(float(amount), 2)}
                       for label, amount in allocation_donut_slices(user_id)],
        "top_expenses": top_expenses_for_period(expenses, selected, limit=10),
    }
