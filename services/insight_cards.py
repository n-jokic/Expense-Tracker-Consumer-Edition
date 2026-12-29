"""The rule-based insight cards. The legacy Insights page and the desktop both
show these, so their numbers and texts are the same."""

import calendar
import math
from datetime import date
from typing import Callable

import pandas as pd

from domain.money import (
    DEFAULT_FUN_CATEGORIES,
    DEFAULT_TRAVEL_CATEGORIES,
    NEAR_LIMIT_THRESHOLD,
)
from finance import annuity_payment
from gamification import detect_raise
from services.finance_queries import (
    days_until_budget_depleted,
    month_over_month,
    savings_projection,
    top_category_this_month,
)
from services.travel_queries import travel_spending_year


def insight_cards(expenses_df: pd.DataFrame, income_df: pd.DataFrame,
                  savings_df: pd.DataFrame, settings: dict,
                  recurring_df: pd.DataFrame | None,
                  loans_df: pd.DataFrame | None, flagged: pd.DataFrame,
                  money: Callable[[float], str]) -> list[tuple[str, str]]:
    """(severity, text) of each card for the current month. ``flagged`` is the
    result of forecasting.detect_anomalies, ``money`` formats an EUR amount,
    and ``**`` marks bold text."""
    from utils import fun_spent

    today = date.today()
    year, month = today.year, today.month
    cards = []

    # ── Insight 1: Month-over-month spending ──────────────────────────────────
    if not expenses_df.empty:
        mom = month_over_month(expenses_df, "amount_eur", year, month)
        cur_str  = money(mom["current"])
        prev_str = money(mom["previous"])
        pct      = abs(mom["change_pct"])
        if mom["trend"] != "same" and mom["previous"] <= 0:
            cards.append(("info", f"You've spent **{cur_str}** this month. Last month's "
                          f"total was {prev_str}, so there is no percentage to compare."))
        elif mom["trend"] == "up":
            cards.append(("warning", f"You've spent **{cur_str}** this month — "
                          f"**{pct:.1f}% more** than last month ({prev_str}). "
                          f"Consider reviewing your recent expenses."))
        elif mom["trend"] == "down":
            cards.append(("success", f"Great news! You've spent **{cur_str}** this month — "
                          f"**{pct:.1f}% less** than last month ({prev_str}). Keep it up!"))
        else:
            cards.append(("info", f"Your spending this month (**{cur_str}**) "
                          f"is about the same as last month ({prev_str})."))

    # ── Insight 2: Top category ───────────────────────────────────────────────
    top = top_category_this_month(expenses_df, year, month)
    if top:
        cat, amt = top
        cat_mom = month_over_month(
            expenses_df[expenses_df["category"] == cat], "amount_eur", year, month
        )
        if cat_mom["trend"] == "same":
            change = "steady vs last month"
        elif cat_mom["previous"] <= 0:
            change = f"last month it was {money(cat_mom['previous'])}"
        else:
            change = f"{cat_mom['trend']} {abs(cat_mom['change_pct']):.1f}% vs last month"
        cards.append(("info", f"Your biggest spend this month is **{cat}** "
                     f"at **{money(amt)}** — {change}."))

    # ── Insight 3: Unusual expenses ───────────────────────────────────────────
    # research.md M2: one ML anomaly definition everywhere; the caller passes it.
    unusual = flagged
    this_month_unusual = unusual[
        (unusual["date"].dt.year == year) & (unusual["date"].dt.month == month)
    ] if not unusual.empty else pd.DataFrame()
    if not this_month_unusual.empty:
        row = this_month_unusual.nlargest(1, "amount_eur").iloc[0]
        cat_avg = float(expenses_df[expenses_df["category"] == row["category"]]["amount_eur"].mean())
        mult    = round(row["amount_eur"] / cat_avg, 1) if cat_avg > 0 else 0
        cards.append(("warning", f"Unusual expense spotted: **{row['description']}** "
                     f"({row['category']}) for **{money(row['amount_eur'])}** — "
                     f"{mult}× your typical {row['category']} spend."))

    # ── Insight 4: Savings projections ────────────────────────────────────────
    if not savings_df.empty:
        for goal in savings_df["goal_name"].unique():
            proj = savings_projection(savings_df, goal)
            if proj["months_to_goal"] is not None and proj["months_to_goal"] > 0:
                proj_str = proj["projected_date"].strftime("%b %Y") if proj["projected_date"] else "?"
                bal_str  = money(proj["current_balance"])
                tgt_str  = money(proj["target"])
                cards.append(("success",
                    f"**{goal}**: Balance is **{bal_str}** of {tgt_str} target. "
                    f"At your current deposit rate you'll reach it in ~**{proj['months_to_goal']} months** "
                    f"({proj_str})."))
            elif proj["months_to_goal"] == 0 and proj["target"] > 0:
                cards.append(("success", f"**{goal}** goal reached! "
                             f"Balance: {money(proj['current_balance'])} — "
                             f"congratulations!"))

    # ── Insight 5: Budget burn rate ───────────────────────────────────────────
    _bud_raw = float(settings.get("monthly_budget") or 0.0)
    total_budget = _bud_raw if math.isfinite(_bud_raw) else 0.0
    if total_budget > 0 and not expenses_df.empty:
        period_start = date(today.year, today.month, 1)
        days_left = days_until_budget_depleted(expenses_df, total_budget, period_start)
        if days_left is not None:
            if days_left == 0:
                cards.append(("error",
                    f"You've already exceeded your monthly budget of "
                    f"**{money(total_budget)}**! Time to slow down spending."))
            elif days_left < 7:
                cards.append(("warning",
                    f"At your current pace your budget of **{money(total_budget)}** "
                    f"will run out in ~**{days_left} days**. Consider cutting back."))
            else:
                days_in_month = calendar.monthrange(today.year, today.month)[1]
                days_remaining_month = days_in_month - today.day
                if days_left >= days_remaining_month:
                    cards.append(("success",
                        f"You're on track — your budget should last the rest of the month "
                        f"({money(total_budget)} total)."))

    # ── Insight 6: Income vs expense ratio ────────────────────────────────────
    if not income_df.empty and not expenses_df.empty:
        inc_mom = month_over_month(income_df, "actual_eur", year, month)
        exp_mom = month_over_month(expenses_df, "amount_eur", year, month)
        if inc_mom["current"] > 0 and exp_mom["current"] > 0:
            ratio = exp_mom["current"] / inc_mom["current"] * 100
            saved_pct = 100 - ratio
            if saved_pct >= 20:
                cards.append(("success",
                    f"You're saving **{saved_pct:.0f}%** of your income this month — excellent!"))
            elif saved_pct >= 10:
                cards.append(("info",
                    f"You're saving **{saved_pct:.0f}%** of your income this month. "
                    f"Aim for 20% for a healthy savings rate."))
            elif saved_pct < 0:
                cards.append(("error",
                    f"Your expenses (**{money(exp_mom['current'])}**) exceed your income "
                    f"(**{money(inc_mom['current'])}**) this month. Review your spending."))

    # ── Insight 7: Top merchants this month ───────────────────────────────────
    if not expenses_df.empty:
        m_exp = expenses_df[(expenses_df["date"].dt.year == year) &
                            (expenses_df["date"].dt.month == month)]
        if not m_exp.empty:
            merch = m_exp.groupby("description")["amount_eur"].sum().nlargest(3)
            top_list = ", ".join(
                f"**{d}** ({money(a)})" for d, a in merch.items())
            cards.append(("info", f"Top spending this month: {top_list}."))

    # ── Insight 8: No-spend days ──────────────────────────────────────────────
    if not expenses_df.empty:
        m_exp = expenses_df[(expenses_df["date"].dt.year == year) &
                            (expenses_df["date"].dt.month == month)]
        if not m_exp.empty:
            m_exp = m_exp[m_exp["date"].dt.date <= today]  # ignore future-dated rows
            spent_days = set(m_exp["date"].dt.day.dropna())
            no_spend = today.day - len(spent_days)
            if no_spend >= 3:
                cards.append(("success",
                    f"You've had **{no_spend} no-spend days** so far this month. Nice discipline!"))

    # ── Insight 9: Fixed costs (recurring) ────────────────────────────────────
    if recurring_df is not None and not recurring_df.empty:
        rec_active = recurring_df[recurring_df["active"] == True]
        if not rec_active.empty:
            monthly = float(rec_active["amount_eur"].sum())
            cards.append(("info",
                f"Your fixed costs are **{money(monthly)}/month** "
                f"({money(monthly * 12)}/year) across {len(rec_active)} recurring bills."))

    # ── Insight 10: Income highlights (raise / bonus / types) ─────────────────
    if not income_df.empty:
        if detect_raise(income_df):
            sal = income_df[income_df["income_type"].fillna("Other") == "Salary"].sort_values("date")
            if len(sal) >= 2:
                latest, prev = float(sal.iloc[-1]["actual_eur"]), float(sal.iloc[-2]["actual_eur"])
                if latest > prev:
                    cards.append(("success",
                        f"Raise detected! Your latest salary is "
                        f"**{money(latest)}** "
                        f"(up from {money(prev)})."))

        bonus = income_df[income_df["income_type"].fillna("Other").isin(["Bonus / Raise", "Bonus"])]
        bonus = bonus[bonus["date"].dt.year == year]
        if not bonus.empty:
            cards.append(("success",
                f"Bonuses this year: **{money(float(bonus['actual_eur'].sum()))}**. "
                f"Nice extra!"))

        m_inc = income_df[(income_df["date"].dt.year == year) &
                          (income_df["date"].dt.month == month)]
        if not m_inc.empty:
            by_type = m_inc.groupby("income_type")["actual_eur"].sum()
            top_type, top_val = by_type.idxmax(), float(by_type.max())
            cards.append(("info",
                f"Income this month is led by **{top_type}** "
                f"({money(top_val)})."))

    # ── Insight 11: Last 30 days vs previous 30 days ──────────────────────────
    if not expenses_df.empty:
        recent = expenses_df[(expenses_df["date"] >= pd.Timestamp(today) - pd.Timedelta(days=30))
                             & (expenses_df["date"] <= pd.Timestamp(today))]
        prev   = expenses_df[(expenses_df["date"] < pd.Timestamp(today) - pd.Timedelta(days=30)) &
                             (expenses_df["date"] >= pd.Timestamp(today) - pd.Timedelta(days=60))]
        r_sum, p_sum = float(recent["amount_eur"].sum()), float(prev["amount_eur"].sum())
        if p_sum > 0:
            pct = (r_sum - p_sum) / p_sum * 100
            if abs(pct) >= 10:
                kind = "error" if pct > 0 else "success"
                direction = "more" if pct > 0 else "less"
                cards.append((kind,
                    f"You spent **{abs(pct):.0f}% {direction}** in the last 30 days "
                    f"({money(r_sum)}) than the 30 days before ({money(p_sum)})."))

    # ── Insight 12: Loans ─────────────────────────────────────────────────────
    if loans_df is not None and not loans_df.empty:
        active = loans_df[loans_df["status"] == "active"]
        if not active.empty:
            monthly_total = sum(
                annuity_payment(
                    float(r["principal_eur"]) if pd.notna(r["principal_eur"]) else 0.0,
                    float(r["annual_rate"]) if pd.notna(r["annual_rate"]) else 0.0,
                    int(r["term_months"]) if pd.notna(r["term_months"]) else 12)
                for _, r in active.iterrows())
            cards.append(("info",
                f"You have **{len(active)} active loan(s)** — "
                f"**{money(monthly_total)}/month** in scheduled payments."))

    # ── Insight 13: Fun money ─────────────────────────────────────────────────
    fun_money = float(settings.get("fun_money") or 0.0)
    if fun_money > 0 and not expenses_df.empty:
        cats = settings.get("fun_categories") or DEFAULT_FUN_CATEGORIES
        spent = fun_spent(expenses_df, cats, year, month)
        if spent > fun_money:
            cards.append(("warning",
                f"Fun money exhausted: **{money(spent)}** of "
                f"{money(fun_money)} — {money(spent - fun_money)} over."))
        elif spent > fun_money * NEAR_LIMIT_THRESHOLD:
            cards.append(("warning",
                f"Fun money almost gone: {money(fun_money - spent)} left this month."))
        else:
            cards.append(("success",
                f"Fun money on track: **{money(fun_money - spent)}** left this month."))

    # ── Insight 14: Travel budget ─────────────────────────────────────────────
    travel_budget = float(settings.get("travel_budget") or 0.0)
    if travel_budget > 0 and not expenses_df.empty:
        pairs = settings.get("travel_categories") or DEFAULT_TRAVEL_CATEGORIES
        spent_t = travel_spending_year(expenses_df, pairs, year)
        days_in_year = 366 if calendar.isleap(year) else 365
        year_pct = today.timetuple().tm_yday / days_in_year * 100
        budget_pct = spent_t / travel_budget * 100
        lvl = "error" if spent_t > travel_budget else ("warning" if budget_pct > year_pct else "info")
        cards.append((lvl,
            f"Travel budget: **{money(spent_t)}** of "
            f"{money(travel_budget)} this year ({budget_pct:.0f}% used, "
            f"{year_pct:.0f}% of the year gone)."))

    return cards
