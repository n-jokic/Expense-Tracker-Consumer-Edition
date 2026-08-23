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
