from datetime import date

import pandas as pd
import pytest

from domain.periods import custom_period, month_period, quarter_period, year_period
from services.travel_queries import (
    travel_rows,
    travel_spending,
    trip_pace_series,
    trip_spending,
)


def _expenses(rows):
    frame = pd.DataFrame(rows, columns=["date", "category", "subcategory", "amount_eur"])
    frame["date"] = pd.to_datetime(frame["date"])
    return frame


def test_travel_spending_uses_canonical_month_quarter_year_and_custom_periods():
    frame = _expenses([
        ["2026-01-31", "Travel", "Flights", 10.0],
        ["2026-02-01", "Travel", "Hotels", 20.0],
        ["2026-04-01", "Travel", "Hotels", 40.0],
        ["2027-01-01", "Travel", "Hotels", 80.0],
    ])
    pairs = ["Travel › "]
    assert travel_spending(frame, pairs, month_period("2026-02")) == 20.0
    assert travel_spending(frame, pairs, quarter_period(2026, 1)) == 30.0
    assert travel_spending(frame, pairs, year_period(2026)) == 70.0
    assert travel_spending(
        frame, pairs, custom_period(date(2026, 2, 1), date(2026, 4, 2))) == 60.0


def test_pair_matching_handles_bare_names_all_and_overlap_once():
    frame = _expenses([
        ["2026-06-01", "Custom trip", "Flights", 100.0],
        ["2026-06-02", "Travel", "Flights", 50.0],
        ["2026-06-03", "Food", "Dining", 25.0],
    ])
    period = month_period("2026-06")
    rows = travel_rows(frame, ["Custom trip", "Travel › (all)",
                               "Travel › Flights", "Dining"], period)
    assert rows["amount_eur"].sum() == pytest.approx(175.0)
    assert len(rows) == 3


def test_trip_spending_excludes_future_rows_from_spent_to_date():
    frame = _expenses([
        ["2026-08-21", "Travel", "Hotels", 20.0],
        ["2026-08-25", "Travel", "Hotels", 80.0],
    ])
    assert trip_spending(frame, ["Travel"], date(2026, 8, 20), date(2026, 8, 23)) == 20.0
    assert trip_spending(frame, ["Travel"], date(2026, 8, 25), date(2026, 8, 23)) == 0.0


def test_trip_pace_has_zero_baseline_and_zero_spend_days_at_full_trip_rate():
    frame = _expenses([
        ["2026-08-21", "Travel", "Hotels", 30.0],
        ["2026-08-21", "Food", "Dining", 999.0],
    ])
    pace = trip_pace_series(
        frame, ["Travel"], date(2026, 8, 20), date(2026, 8, 22), 50.0,
        planned_end_inclusive=date(2026, 8, 24))
    assert len(pace) == 4  # baseline plus three elapsed calendar days
    assert pace.iloc[0].to_dict() == {"spent": 0.0, "ideal pace": 0.0}
    assert pace["spent"].tolist() == [0.0, 0.0, 30.0, 30.0]
    assert pace["ideal pace"].tolist() == [0.0, 10.0, 20.0, 30.0]
