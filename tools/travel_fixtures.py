"""
travel_fixtures.py -- pin trip pacing + windowed-spend for TS parity.

Covers trip_days/badge/elapsed/per_day/pace (extracted from
app_pages/travel.py), travel_spent_in_range pair semantics ('Cat > Sub',
'(all)', bare category, bare subcategory, unknown, empty pairs), and the
cumulative-vs-ideal daily series. Uses REAL taxonomy membership.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from datetime import date  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'tv_probe'))
(ROOT / 'data' / '_golden_tmp' / 'tv_probe').mkdir(parents=True, exist_ok=True)

import pandas as pd  # noqa: E402

from domain.taxonomy import ALL_SUBCATS, CATEGORIES  # noqa: E402
from utils import (trip_badge, trip_days, trip_elapsed_days, trip_pace,
                   trip_per_day, travel_spent_in_range)

OUT = ROOT / 'protocol' / 'golden' / 'travel.json'

# label, start, end, today
TRIPS = [
    ("mid", date(2026, 3, 10), date(2026, 3, 19), date(2026, 3, 15)),
    ("first_day", date(2026, 3, 10), date(2026, 3, 19), date(2026, 3, 10)),
    ("after", date(2026, 3, 10), date(2026, 3, 19), date(2026, 4, 1)),
    ("before", date(2026, 3, 10), date(2026, 3, 19), date(2026, 3, 1)),
    ("wrap_year", date(2025, 12, 28), date(2026, 1, 4), date(2026, 1, 1)),
]
PACE_CASES = [
    # is_active, spent, envelope, days, elapsed
    (True, 500.0, 1000.0, 10, 5),   # exactly at mark -> on (strict >)
    (True, 501.0, 1000.0, 10, 5),   # over mark -> fast
    (True, 100.0, 0.0, 10, 5),      # zero envelope -> none
    (False, 9999.0, 1000.0, 10, 5), # past trip -> none
    (True, 0.0, 800.0, 8, 8),       # last day, nothing spent -> on
]

def _exp_df(rows):
    df = pd.DataFrame(rows, columns=["date", "category", "subcategory", "amount_eur"])
    df["date"] = pd.to_datetime(df["date"])
    df["subcategory"] = df["subcategory"].fillna("")
    return df

# includes a None subcategory row to pin fillna("") matching.
EXP_ROWS = [
    ("2026-03-11", "Groceries", "Supermarket", 60.0),
    ("2026-03-12", "Transport", None, 12.5),
    ("2026-03-13", "Dining Out", "Restaurant", 45.0),
    ("2026-03-14", "Travel", "Flights", 320.0),
    ("2026-04-02", "Groceries", "Supermarket", 30.0),  # outside window
]

PAIR_CASES = [
    ["Travel"],
    ["Travel › Flights"],
    ["Groceries"],
    ["Groceries › Supermarket", "Dining Out"],
    ["Transport › (all)"],
    ["Nonexistent"],
    [],
]

def build_document() -> dict:
    trips_out = []
    for label, s, e, td in TRIPS:
        d_ = trip_days(s, e)
        per = trip_per_day(900.0, d_)
        trips_out.append({"label": label, "days": d_,
                          "badge": trip_badge(s, e, td),
                          "elapsed": trip_elapsed_days(s, td, d_),
                          "per_day": round(per, 10)})
    pace_out = []
    for active, spent, env, days, el in PACE_CASES:
        per = trip_per_day(env, days)
        pace_out.append({"pace": trip_pace(active, spent, per, el, env),
                         "mark": round(per * el, 10)})
    df = _exp_df(EXP_ROWS)
    spend_cases = []
    for pairs in PAIR_CASES:
        v = travel_spent_in_range(df, pairs, date(2026, 3, 10),
                                  date(2026, 3, 19))
        spend_cases.append({"pairs": pairs, "spent": float(v)})
    win = df[(df['date'].dt.date >= date(2026, 3, 10))
             & (df['date'].dt.date <= min(date(2026, 3, 15), date(2026, 3, 19)))]
    daily = (win.groupby(win['date'].dt.date)['amount_eur'].sum()
             .sort_index().cumsum().reset_index())
    daily.columns = ["d", "spent"]
    ideal = [(trip_per_day(900.0, 10) * i) for i in range(len(daily))]
    series_out = []
    for (_, row), idl in zip(daily.iterrows(), ideal):
        series_out.append({"day": row["d"].strftime("%Y-%m-%d"),
                           "spent": float(row["spent"]), "ideal": idl})
    return {
        "meta": {"source": "utils.py trip primitives + travel page"},
        "categories": list(CATEGORIES),
        "all_subcats": sorted(ALL_SUBCATS),
        "trip_cases": trips_out,
        "pace_cases": pace_out,
        "spend_cases": spend_cases,
        "daily_series": series_out,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)))


if __name__ == "__main__":
    main()
