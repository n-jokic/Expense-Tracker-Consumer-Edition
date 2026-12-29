"""
travel_fixtures.py -- pin trip pacing + windowed-spend for TS parity.

Covers trip_days/badge/elapsed/per_day/pace (extracted from
app_pages/travel.py), travel_spent_in_range pair semantics ('Cat > Sub',
'(all)', bare category, bare subcategory, unknown, empty pairs), and the
cumulative-vs-ideal daily series. Uses REAL taxonomy membership.

"board" holds synced rows of a real database and what the Travel page of the PC
(GET /api/web/v1/travel) says about them on several days, before and after a
trip is deleted. The phone must say the same from the same rows.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from datetime import date, datetime  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = ROOT / 'data' / '_golden_tmp' / 'tv_probe'
_TMP.mkdir(parents=True, exist_ok=True)
os.environ['EXPENSE_TRACKER_DATA_DIR'] = str(_TMP)
os.environ['DB_PATH'] = str(_TMP / 'travel_fixture.db')
os.environ['BACKUP_DIR'] = str(_TMP / 'backups')
os.environ['EXPENSE_TRACKER_DB_KEY'] = (
    "4e6f5a7c9b1d3e5f7a9c1b3d5f7e9a1c3b5d7f9e1a3c5b7d9f1e3a5c7b9d1f3e"
)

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

# A category, a pair, a whole category, an own category and an old subcategory entry.
BOARD_PAIRS = ["Travel", "Transport › Fuel", "Dining Out › (all)", "Camping", "Tickets"]

# id, name, start, end, envelope_eur, envelope_amount, envelope_currency, archived
BOARD_TRIPS = [
    ("t-rome", "Rome", "2026-06-10", "2026-06-19", 1000.0, 1250.0, "USD", False),
    ("t-alps", "Alps", "2026-06-18", "2026-06-25", 200.0, None, None, False),   # overlaps Rome
    ("t-old", "Old trip", "2025-12-28", "2026-01-04", 500.0, None, None, True),
    ("t-free", "No envelope", "2026-08-01", "2026-08-03", 0.0, None, None, False),
    ("t-open", "No end", "2026-07-01", None, 300.0, None, None, False),
    ("t-idea", "No dates", None, None, 50.0, None, None, False),
    ("t-gone", "Deleted", "2026-06-01", "2026-06-30", 700.0, None, None, False),
]

# id, date, category, subcategory, amount_eur, trip_id, is_deleted
BOARD_EXPENSES = [
    ("x-hotel", "2026-06-11", "Travel", "Hotel", 400.0, None, False),
    ("x-food", "2026-06-12", "Groceries", "Supermarket", 60.0, None, False),   # not travel
    ("x-fuel", "2026-06-18", "Transport", "Fuel", 70.0, None, False),          # in Rome and Alps
    ("x-bus", "2026-06-18", "Transport", "Public Transport", 5.0, None, False),
    ("x-ski", "2026-06-19", "Travel", "", 90.0, "t-alps", False),              # linked: not in Rome
    ("x-flight", "2026-03-02", "Shopping", "", 250.0, "t-rome", False),        # linked, before the trip
    ("x-gift", "2026-06-12", "Shopping", "", 45.5, "t-gone", False),
    ("x-train", "2026-06-13", "Travel", "", 33.25, "t-gone", False),           # Rome gets it later
    ("x-tent", "2026-06-25", "Camping", "", 120.0, None, False),
    ("x-show", "2026-01-04", "Fun", "Tickets", 30.0, None, False),
    ("x-ny", "2025-12-31", "Dining Out", "Restaurant", 80.0, None, False),
    ("x-refund", "2026-06-19", "Travel", "", -20.0, None, False),
    ("x-trash", "2026-06-12", "Travel", "", 999.0, None, True),
    ("x-late", "2026-07-02", "Travel", "", 15.0, None, False),
]

BOARD_DAYS = ["2025-12-27", "2026-06-09", "2026-06-10", "2026-06-18", "2026-06-19",
              "2026-06-20", "2026-07-02", "2026-08-04"]


def build_board() -> dict:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import db
    from server.desktop.travel import register_travel_routes
    from services.travel_queries import travel_spending_year
    from sync_core import snapshot
    db.init_db()
    if db.username_exists("tv_fx_user"):
        db.delete_user_account(db.get_user_by_username("tv_fx_user")["id"])
    uid = db.create_user("tv_fx_user", "tvfx@example.com", "x", "FX")
    db.save_settings(uid, {"travel_categories": BOARD_PAIRS})
    with db.get_session() as s:
        for tid, name, start, end, eur, amount, currency, archived in BOARD_TRIPS:
            s.add(db.Trip(id=tid, user_id=uid, name=name, destination=name + " city",
                          start_date=start and date.fromisoformat(start),
                          end_date=end and date.fromisoformat(end),
                          envelope_eur=eur, envelope_amount=amount,
                          envelope_currency=currency, revision=1,
                          archived_at=datetime(2026, 2, 1) if archived else None,
                          participants_json=["Ana", "Ben"] if tid == "t-rome" else [],
                          checklist_json=[{"text": "Passport", "done": True},
                                          {"text": "Adapter", "done": False}]
                          if tid == "t-rome" else []))
        s.flush()
        for eid, day, category, subcategory, eur, trip_id, deleted in BOARD_EXPENSES:
            s.add(db.Expense(id=eid, user_id=uid, date=date.fromisoformat(day),
                             category=category, subcategory=subcategory, description=eid,
                             amount=eur, currency="EUR", amount_eur=eur,
                             trip_id=trip_id, is_deleted=deleted))
    app = FastAPI()
    register_travel_routes(app, lambda: {"user_id": uid})
    client = TestClient(app)
    keep = ("spent_eur", "remaining_eur", "status", "days", "elapsed_days",
            "per_day_eur", "planned_to_date_eur", "pace")

    def state() -> dict:
        rows, _truncated = snapshot(uid)
        for table in ("expenses", "trips"):
            for row in rows[table]:
                for key in ("user_id", "created_at", "updated_at"):
                    del row[key]
                if row["deleted_at"]:  # the time of this run
                    row["deleted_at"] = "2026-06-01T00:00:00"
        days = {}
        for day in BOARD_DAYS:
            page = client.get("/api/web/v1/travel", params={"as_of": day}).json()
            days[day] = {
                "trips": {trip["id"]: {key: trip[key] for key in keep} for trip in page["trips"]},
                "total_envelope_eur": page["total_envelope_eur"],
                "total_spent_eur": page["total_spent_eur"]}
        expenses = db.get_expenses(uid)
        return {"snapshot": {table: rows[table] for table in ("expenses", "trips")},
                "days": days,
                "years": {str(year): travel_spending_year(expenses, BOARD_PAIRS, year)
                          for year in (2025, 2026)}}

    before = state()
    db.delete_trip(uid, "t-gone")
    after = state()
    db.delete_user_account(uid)
    return {"pairs": BOARD_PAIRS, "before": before, "after": after}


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
        "board": build_board(),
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
