"""Pure travel-spending filters shared by yearly and trip views."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from domain.periods import Period, year_period


def travel_rows(expenses_df, pairs, period: Period):
    """Travel-tagged rows in a canonical half-open period, counted once."""
    if expenses_df is None or expenses_df.empty or not pairs:
        return expenses_df.iloc[0:0] if expenses_df is not None else pd.DataFrame()
    dates = pd.to_datetime(expenses_df["date"])
    window = expenses_df[(dates >= pd.Timestamp(period.start))
                         & (dates < pd.Timestamp(period.end_exclusive))]
    if window.empty:
        return window
    category = window["category"].fillna("").astype(str)
    subcategory = window["subcategory"].fillna("").astype(str)
    mask = pd.Series(False, index=window.index)
    for raw in pairs:
        value = str(raw or "").strip()
        if not value:
            continue
        if "›" in value:
            cat, sub = (part.strip() for part in value.split("›", 1))
            if sub and sub != "(all)":
                mask |= (category == cat) & (subcategory == sub)
            else:
                mask |= category == cat
        else:
            mask |= (category == value) | (subcategory == value)
    return window[mask].copy()


def travel_spending(expenses_df, pairs, period: Period) -> float:
    rows = travel_rows(expenses_df, pairs, period)
    return float(rows["amount_eur"].sum()) if not rows.empty else 0.0


def travel_spending_year(expenses_df, pairs, year: int) -> float:
    return travel_spending(expenses_df, pairs, year_period(year))


def trip_spending(expenses_df, pairs, start: date, end_inclusive: date) -> float:
    if end_inclusive < start:
        return 0.0
    return travel_spending(expenses_df, pairs,
                           Period(start, end_inclusive + timedelta(days=1)))


def trip_pace_series(expenses_df, pairs, start: date, end_inclusive: date,
                     envelope_eur: float,
                     planned_end_inclusive: date | None = None) -> pd.DataFrame:
    """Cumulative spend vs ideal, including a zero baseline and zero-spend days."""
    if end_inclusive < start:
        return pd.DataFrame(columns=["spent", "ideal pace"])
    days = pd.date_range(start, end_inclusive, freq="D")
    rows = travel_rows(expenses_df, pairs,
                       Period(start, end_inclusive + timedelta(days=1)))
    actual = (rows.groupby(pd.to_datetime(rows["date"]).dt.date)["amount_eur"].sum()
              if not rows.empty else pd.Series(dtype=float))
    daily = pd.Series([float(actual.get(day.date(), 0.0)) for day in days], index=days)
    planned_end = planned_end_inclusive or end_inclusive
    total_days = max((planned_end - start).days + 1, 1)
    per_day = float(envelope_eur) / total_days if envelope_eur > 0 else 0.0
    baseline = pd.Timestamp(start) - pd.Timedelta(days=1)
    index = pd.DatetimeIndex([baseline, *days])
    return pd.DataFrame({
        "spent": [0.0, *daily.cumsum().tolist()],
        "ideal pace": [per_day * i for i in range(len(index))],
    }, index=index)


def trip_expenses(expenses_df, pairs, trip_id: str, start: date | None,
                  through: date | None) -> pd.DataFrame:
    """What a trip cost: travel-category rows inside its dates (the legacy
    rule), plus rows linked to it by trip_id. A row that is linked to another
    trip belongs only to that one."""
    if expenses_df is None or expenses_df.empty:
        return pd.DataFrame(columns=["id", "date", "amount_eur"])
    links = expenses_df["trip_id"].fillna("").astype(str)
    mask = links == str(trip_id)
    if start is not None and through is not None and through >= start:
        window = travel_rows(expenses_df, pairs,
                             Period(start, through + timedelta(days=1)))
        mask |= expenses_df.index.isin(window.index) & (links == "")
    rows = expenses_df[mask].copy()
    rows["amount_eur"] = pd.to_numeric(rows["amount_eur"],
                                       errors="coerce").fillna(0.0)
    return rows


def prorated_travel_budget(yearly_eur: float, period: Period) -> float:
    """The calendar-day share of a yearly budget, across year boundaries."""
    total = 0.0
    for year in range(period.start.year, period.end_exclusive.year + 1):
        year_start, year_end = date(year, 1, 1), date(year + 1, 1, 1)
        covered = (min(period.end_exclusive, year_end)
                   - max(period.start, year_start)).days
        if covered > 0:
            total += yearly_eur * covered / (year_end - year_start).days
    return total


def vacation_balance(savings_df) -> float | None:
    """Latest balance of the vacation savings goal; None without the goal."""
    if savings_df is None or savings_df.empty:
        return None
    rows = savings_df[savings_df["goal_name"].isin(
        ["Vacation / Travel", "Vacation"])]
    if rows.empty:
        return None
    balance = rows.sort_values("date", kind="stable").iloc[-1]["balance_eur"]
    return float(balance) if pd.notna(balance) else 0.0
