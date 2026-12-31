"""services/home_queries.py — the parts of the legacy dashboard
(app_pages/dashboard.py) that the desktop Home page shows for a period."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd

import db
import llm
from domain.periods import (Period, due_date_for, filter_started_templates,
                            quarter_period, unlogged_templates,
                            without_averages, year_period)
from finance import without_term_transfers
from forecasting import (MIN_HISTORY_MONTHS, MIN_LABELLED_FOR_TRAINING,
                         MIN_ROWS_FOR_ANOMALIES)
from services import finance_queries as finance
from services.dashboard_panels import load_dashboard_panels
from services.ml_commands import categorizer_state

DEFAULT_PRESETS = [
    {"id": "coffee", "label": "Coffee", "amount": 2.50, "currency": "EUR",
     "category": "Dining Out", "subcategory": "Coffee & Snacks", "description": "Coffee"},
    {"id": "lunch", "label": "Lunch", "amount": 10.00, "currency": "EUR",
     "category": "Dining Out", "subcategory": "Work Lunch", "description": "Lunch"},
    {"id": "transit", "label": "Transit", "amount": 2.00, "currency": "EUR",
     "category": "Transport", "subcategory": "Public Transit", "description": "Transit"},
]


def previous_period(period: Period) -> Period:
    """The calendar month, quarter or year before, or for any other range the
    same number of days before it."""
    before = period.start - timedelta(days=1)
    if period == year_period(period.start.year):
        return year_period(before.year)
    if period == quarter_period(period.start.year, (period.start.month - 1) // 3 + 1):
        return quarter_period(before.year, (before.month - 1) // 3 + 1)
    next_month = (period.start.replace(day=28) + timedelta(days=4)).replace(day=1)
    if period.start.day == 1 and period.end_exclusive == next_month:
        return Period(before.replace(day=1), period.start)
    return Period(period.start - (period.end_exclusive - period.start), period.start)


def _total(frame: pd.DataFrame, column: str) -> float:
    return 0.0 if frame.empty else round(float(frame[column].fillna(0).sum()), 2)


def upcoming_bills(recurring: pd.DataFrame, expenses: pd.DataFrame,
                   today: date) -> list[dict]:
    """Unpaid bills with a due day in the next 7 days."""
    if recurring.empty:
        return []
    next_month = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    unpaid = {str(row["id"]) for row in unlogged_templates(recurring, expenses, today)}
    bills = []
    for month in (today, next_month):
        started = filter_started_templates(recurring[recurring["active"] == True],
                                           month.year, month.month)
        for _, row in started.iterrows():
            # A bill of next month is still open, whatever was paid this month.
            if pd.isna(row["due_day"]) or (month is today and str(row["id"]) not in unpaid):
                continue
            due = due_date_for(int(row["due_day"]), month.year, month.month)
            if 0 <= (due - today).days <= 7:
                name = next((str(row[c]) for c in ("description", "category")
                             if pd.notna(row[c]) and row[c]), "Bill")
                bills.append({"id": str(row["id"]), "due": due, "name": name,
                              "amount_eur": round(float(row["amount_eur"] or 0), 2)})
    return sorted(bills, key=lambda bill: bill["due"])


def fixed_costs_this_year(recurring: pd.DataFrame, today: date) -> tuple[float, int]:
    """Active bills from their start month to December, and how many."""
    if recurring.empty:
        return 0.0, 0
    active = recurring[recurring["active"] == True]
    total = 0.0
    for _, row in active.iterrows():
        months = sum(not filter_started_templates(row.to_frame().T, today.year, m).empty
                     for m in range(1, 13))
        total += float(row["amount_eur"] or 0) * months
    return round(total, 2), len(active)


def panel_rows(panel: dict, expenses: pd.DataFrame) -> list[dict]:
    """Data of one saved chart, from the expenses of the shown period."""
    if expenses.empty:
        return []
    if panel["recipe"] == "spending_trend":
        totals = (expenses.groupby(expenses["date"].dt.strftime("%Y-%m"))["amount_eur"]
                  .sum().tail(panel["limit"]))
    else:
        names = (expenses["category"].fillna(db.TAXONOMY_RESERVED_CATEGORY)
                 if panel["recipe"] == "category_spending"
                 else expenses["description"].fillna("Unlabelled"))
        totals = expenses.groupby(names)["amount_eur"].sum().nlargest(panel["limit"])
    return [{"label": str(label), "amount_eur": round(float(value), 2)}
            for label, value in totals.items()]


def load_presets(user_id: int, session=None) -> list[dict]:
    """The one-tap buttons. As on the legacy page, a removed category falls
    back to the first one, an unreadable button is skipped, and an empty
    list falls back to the defaults. The legacy page has no length limits, so
    long texts are cut to what the desktop can save."""
    names, categories = db.effective_taxonomy(int(user_id))
    stored = (db.get_settings(int(user_id), session=session) or {}).get("quick_presets")
    presets = []
    for i, raw in enumerate(stored if isinstance(stored, list) else []):
        if not isinstance(raw, dict):
            continue
        try:
            amount = float(raw.get("amount") or 0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(amount):
            continue
        category = raw.get("category") if raw.get("category") in names else names[0]
        subcategory = str(raw.get("subcategory") or "")
        presets.append({
            "id": str(raw.get("id") or f"p{i}"),
            "label": str(raw.get("label") or f"Preset {i + 1}")[:60],
            "amount": amount,
            # An unknown code stays, so that logging it is refused.
            "currency": str(raw.get("currency") or "EUR")[:12],
            "category": category,
            "subcategory": subcategory if subcategory in categories.get(category, []) else "",
            "description": str(raw.get("description") or f"Quick {i + 1}")[:240],
        })
    return presets or [dict(preset) for preset in DEFAULT_PRESETS]


def intelligence_status(user_id: int, settings: dict, expenses: pd.DataFrame) -> str:
    """One line on the AI provider and the local models. It never loads or
    trains a model."""
    try:
        provider = llm.resolve_provider(settings)
        wants_local = str(settings.get("ai_provider") or "none").strip().lower() == "local"
        if provider == "api":
            ai = f"Cloud API model ready ({settings.get('ai_api_model') or 'configured model'})"
        elif provider == "local" or wants_local:
            ready, reason = llm.local_runtime_status(settings)
            ai = "Local Gemma ready" if ready else (
                f"Local Gemma unavailable — {reason}" if provider == "local"
                else f"Local Gemma configured but unavailable — {reason}")
        else:
            ai = "Deterministic services ready · optional AI provider not configured"
    except Exception:
        ai = "Deterministic services ready · AI provider status unavailable"

    try:
        model = categorizer_state(user_id, expenses)       # the rule of Settings (NJO-173)
    except Exception:
        model = {"active": None, "newer": None}
    labelled = 0 if expenses.empty else int(expenses["category"].notna().sum())
    if model["active"] and (model["lost"] or model["doubt"]):
        categorizer = f"categorizer keyword rules, because v{model['active']} cannot choose (see Settings)"
    elif model["active"]:
        categorizer = f"categorizer active (v{model['active']})"
    elif model["newer"]:
        categorizer = "categorizer candidate awaiting review"
    elif labelled >= MIN_LABELLED_FOR_TRAINING:
        categorizer = "categorizer keyword rules"
    else:
        categorizer = ("categorizer keyword rules · "
                       f"{MIN_LABELLED_FOR_TRAINING - labelled} more labelled expense(s) to train")

    # The forecast needs a history without a missing month.
    months = (pd.PeriodIndex([], freq="M") if expenses.empty else
              pd.PeriodIndex(pd.to_datetime(expenses["date"], errors="coerce")
                             .dropna().dt.to_period("M").unique()))
    complete = len(months) > 0 and (months.max() - months.min()).n + 1 == len(months)
    forecast = ("forecast ready" if complete and len(months) >= MIN_HISTORY_MONTHS else
                f"forecast fallback · requires {MIN_HISTORY_MONTHS}+ consecutive months with no gaps")
    anomaly = ("anomaly scan ready" if len(expenses) >= MIN_ROWS_FOR_ANOMALIES else
               f"anomaly scan needs {MIN_ROWS_FOR_ANOMALIES} expenses")
    return f"{ai} · {categorizer} · {forecast} · {anomaly}"


def overview(user_id: int, period: Period, today: date | None = None) -> dict:
    from services.rewards_commands import fun_money_month
    user_id, today = int(user_id), today or date.today()
    all_expenses, all_income = db.get_expenses(user_id), db.get_income(user_id)
    before = previous_period(period)
    expenses = finance._period_frame(all_expenses, period)
    income = _total(finance._period_frame(all_income, period), "actual_eur")
    spent = _total(expenses, "amount_eur")
    saved = _total(without_term_transfers(
        finance._period_frame(db.get_savings(user_id), period)), "deposited_eur")
    recurring = db.get_recurring(user_id)
    fixed, bill_count = fixed_costs_this_year(recurring, today)
    debt = finance.get_debt_summary(user_id)
    money = finance.unallocated_breakdown(user_id)
    month = finance.get_expense_summary(user_id)
    # A bill with an average has nothing to pay or to log (NJO-178).
    to_pay = without_averages(recurring)
    unpaid = unlogged_templates(to_pay, all_expenses, today) if not to_pay.empty else []
    return {
        "period": {"start": period.start, "end_exclusive": period.end_exclusive},
        "previous_income_eur": _total(finance._period_frame(all_income, before), "actual_eur"),
        "previous_expenses_eur": _total(finance._period_frame(all_expenses, before), "amount_eur"),
        "income_eur": income, "expenses_eur": spent, "saved_eur": saved,
        "after_funding_eur": round(income - spent - saved, 2),
        "savings_rate_pct": round(saved / income * 100, 1) if income > 0 else 0.0,
        "fixed_costs_eur": fixed, "bill_count": bill_count,
        "debt_eur": debt["total_debt_eur"], "debt_free_date": debt["debt_free_date"],
        "net_worth_eur": finance.get_net_worth(user_id)["net_worth_eur"],
        "upcoming_bills": upcoming_bills(to_pay, all_expenses, today),
        "allocation": {
            "unallocated_eur": money["unallocated_eur"],
            "received_eur": round(money["inflows_eur"] + money["financing_inflows_eur"], 2),
            "spent_eur": money["outflows_eur"],
            "allocated_eur": round(money["savings_allocations_eur"]
                                   + money["term_allocations_eur"]
                                   + money["holdings_allocations_eur"], 2)},
        "month_plan": {
            "budgets_eur": month["budget_total_eur"],
            "spent_eur": month["budget_spent_eur"],
            "reserve_eur": round(sum(float(r["amount_eur"] or 0) for r in unpaid), 2),
            "unpaid_bills": len(unpaid)},
        "fun_money": fun_money_month(db.get_settings(user_id), all_expenses, today),
        "panels": [{"id": panel["id"], "title": panel["title"],
                    "visualization": panel["visualization"],
                    "rows": panel_rows(panel, expenses)}
                   for panel in load_dashboard_panels(user_id)],
        "in_household": db.get_household_by_member(user_id) is not None,
        "intelligence": intelligence_status(
            user_id, db.get_settings(user_id) or {}, all_expenses),
    }


def household_overview(user_id: int, period: Period) -> dict | None:
    info = db.get_household_by_member(int(user_id))
    if not info:
        return None
    expenses = finance._period_frame(db.get_household_expenses(info["id"]), period)
    totals = finance.category_totals_for_period(expenses, period)
    return {
        "period": {"start": period.start, "end_exclusive": period.end_exclusive},
        "spending_eur": _total(expenses, "amount_eur"),
        "member_count": len(db.get_household_members(info["id"])),
        "category_totals": totals,
        "top_expenses": finance.top_expenses_for_period(expenses, period),
    }
