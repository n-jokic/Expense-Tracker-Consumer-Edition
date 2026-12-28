"""
milestones_fixtures.py -- pin MILESTONES catalog + earned evaluation.

Scenarios stay under the 12-expense detect_subscriptions guard so
both engines skip it identically (its port is a separate slice).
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
                      str(ROOT / 'data' / '_golden_tmp' / 'ms_probe'))
(ROOT / 'data' / '_golden_tmp' / 'ms_probe').mkdir(parents=True, exist_ok=True)

import pandas as pd
import gamification
from gamification import MILESTONES, get_earned_milestones

OUT = ROOT / 'protocol' / 'golden' / 'milestones.json'

TODAY = date(2026, 6, 15)


class _FrozenDate(date):
    """Pin get_earned_milestones' internal date.today() for determinism."""

    @staticmethod
    def today():
        return TODAY


gamification.date = _FrozenDate

def frame(rows, cols):
    df = pd.DataFrame(rows, columns=cols)
    if not df.empty and 'date' in cols:
        df['date'] = pd.to_datetime(df['date'])
    return df

E = ["date", "category", "subcategory", "amount_eur", "currency", "created_at"]
def exp(rows): return frame(rows, E)
I = ["date", "income_type", "source", "actual_eur"]
def inc(rows): return frame(rows, I)
S = ["date", "goal_name", "deposited_eur", "target_eur", "balance_eur", "notes"]
def sav(rows): return frame([(*r, "")[:6] for r in rows], S)
B = ["year", "month", "category", "subcategory", "budgeted_eur"]
def bud(rows): return frame(rows, B)

SCENARIOS = [
    ("empty", exp([]), inc([]), sav([]), bud([]), {}, None),
    ("firsts_and_counts", exp([
        ("2026-06-14", "Groceries", "Groceries", 10.0, "EUR", None),
        ("2026-06-15", "Other", "Miscellaneous", 600.0, "EUR", None),
        ]), inc([("2026-06-01", "Salary", "Primary Salary", 2000.0)]), sav([]), bud([]), {}, None),
    ("bonus_and_hourly", exp([("2026-05-20", "Dining Out", "Coffee & Snacks", 4.0, "EUR", None)]),
        inc([("2026-04-01", "Hourly", "Freelance", 120.0), ("2026-05-01", "Bonus", "Primary Salary", 300.0)]),
        sav([]), bud([]), {}, None),
    ("fun_keeper_ok", exp([
        ("2026-05-02", "Entertainment", "Cinema & Theater", 8.0, "EUR", None),
        ("2026-05-25", "Dining Out", "Food Delivery", 12.0, "EUR", None),
        ("2026-06-10", "Entertainment", "Streaming Services", 15.0, "EUR", None),
        ]), inc([]), sav([]), bud([]), {"fun_money": 50.0}, None),
    ("debt_free_all_paid", exp([]), inc([]), sav([]), bud([]), {},
        [("L1", "paid_off"), ("L2", "paid_off")]),
    ("savings_tiers_goal_reached", exp([]), inc([]), sav([
        ("2026-01-10", "Emergency Fund", 400.0, 500.0, 400.0),
        ("2026-03-10", "Emergency Fund", 150.0, 500.0, 550.0),
        ("2025-11-02", "Vacation / Travel", 700.0, 700.0, 700.0),
        ]), bud([]), {}, None),
    # Locking money in a term deposit is not a withdrawal.
    ("term_deposit_keeps_saved", exp([]), inc([]), sav([
        ("2026-03-10", "Car", 60.0, 0.0, 60.0),
        ("2026-04-10", "Car", 60.0, 0.0, 120.0),
        ("2026-05-10", "Car", 60.0, 0.0, 180.0),
        ("2026-05-11", "Car", -150.0, 0.0, 30.0, "Term opened: Lock (0a1b2c3d)"),
        ]), bud([]), {}, None),
    ("no_luxury_prev_month", exp([

        ("2026-05-01", "Groceries", "Groceries", 40.0, "EUR", None),
        ("2026-06-08", "Transport", "Fuel", 55.0, "EUR", None),
        ]), inc([]), sav([]), bud([]), {}, None),
    ("micro_weekend_charity", exp([
        ("2026-06-06", "Other", "Charity & Donations", 3.0, "EUR", None),
        ("2026-06-07", "Other", "Charity & Donations", 2.0, "EUR", None),
        ("2026-06-13", "Shopping", "Gifts", 1.5, "EUR", None),
        ("2026-06-14", "Dining Out", "Coffee & Snacks", 1.0, "EUR", None),
        ]), inc([]), sav([]), bud([]), {}, None),
]

def loans_frame(rows):
    return pd.DataFrame(rows, columns=["id", "status"])

def build_document() -> dict:
    catalog = [{k: m[k] for k in ("id", "icon", "title", "desc", "reward") if k in m}
               for m in MILESTONES]
    scen_out = []
    for label, e, i, s, b, settings, loans in SCENARIOS:
        ldf = loans_frame(loans) if loans else None
        earned = get_earned_milestones(e, i, s, b, settings=settings, loans_df=ldf)
        scen_out.append({"label": label, "earned_ids": [m["id"] for m in earned]})
    return {
        "meta": {"source": "gamification.MILESTONES + get_earned_milestones"},
        "today": TODAY.isoformat(),
        "catalog": catalog,
        "scenarios": scen_out,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2,
                         ensure_ascii=False)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2,
                              ensure_ascii=False) + '\n', encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)))


if __name__ == "__main__":
    main()
