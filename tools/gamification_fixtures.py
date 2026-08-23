"""
gamification_fixtures.py -- pin streak/milestone evaluators for TS.

Covers get_logging_streak (today/yesterday anchor, gap break),
get_budget_adherence_streak (prev-month walk, missing budget stops,
over-budget stops, current month never counts), and detect_raise
(salary sequence scan). Uses utils.effective_category_budgets.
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
                      str(ROOT / 'data' / '_golden_tmp' / 'gam_probe'))
(ROOT / 'data' / '_golden_tmp' / 'gam_probe').mkdir(parents=True, exist_ok=True)

import pandas as pd  # noqa: E402

from gamification import (detect_raise, get_budget_adherence_streak,
                          get_logging_streak)

OUT = ROOT / 'protocol' / 'golden' / 'gamification.json'

TODAY = date(2026, 6, 15)

def exp_df(rows):
    df = pd.DataFrame(rows, columns=["date", "amount_eur"])
    df["date"] = pd.to_datetime(df["date"])
    return df

# streak scenarios (TODAY=2026-06-15):
STREAK_CASES = {
    "today_anchor": ["2026-06-15", "2026-06-14", "2026-06-13"],
    "yesterday_anchor": ["2026-06-14", "2026-06-13", "2026-06-12"],
    "gap_breaks": ["2026-06-14", "2026-06-12", "2026-06-11"],
    "single_old": ["2026-01-01"],
    "empty": [],
}

# adherence: budgets Jan-May 2026; Mar has a Transport top-up;
BUDGETS = [
    (2026, 1, "Groceries", "", 300.0),
    (2026, 2, "Groceries", "", 300.0),
    (2026, 3, "Groceries", "", 300.0),
    (2026, 4, "Groceries", "", 300.0),
    (2026, 5, "Groceries", "", 300.0),
    (2026, 3, "Transport", "", 100.0),
]

# expenses: Jan under (200), Feb under (250), Mar over (500 vs 400),
# Apr under (290), May under (299). Dec 2025 has NO budget row -> stop.
ADH_EXP = [
    ("2026-01-10", 200.0), ("2026-02-10", 250.0), ("2026-03-10", 500.0),
    ("2026-04-10", 290.0), ("2026-05-10", 299.0), ("2025-12-30", 50.0),
]

RAISE_CASES = [
    {"label": "raise", "rows": [("2026-01-05", "Salary", 3000.0), ("2026-03-05", "Salary", 3200.0)]},
    {"label": "no_raise", "rows": [("2026-01-05", "Salary", 3000.0), ("2026-03-05", "Salary", 2800.0)]},
    {"label": "dip_then_raise", "rows": [("2026-01-05", "Salary", 3000.0), ("2026-02-05", "Salary", 2500.0), ("2026-04-05", "Salary", 3100.0)]},
    {"label": "one_row", "rows": [("2026-01-05", "Salary", 3000.0)]},
    {"label": "other_type_ignored", "rows": [("2026-01-05", "Bonus", 9000.0)]},
]


def build_document() -> dict:
    streak_out = []
    for label, rows_ in STREAK_CASES.items():
        df = exp_df([(d, 10.0) for d in rows_])
        streak_out.append({"label": label,
                           "streak": int(get_logging_streak(df, today=TODAY)),
                           "today": TODAY.isoformat()})
    bdf = pd.DataFrame(BUDGETS, columns=['year', 'month', 'category', 'subcategory', 'budgeted_eur'])
    adf = exp_df(ADH_EXP)
    adh = int(get_budget_adherence_streak(adf, bdf, 2026, 6))
    raise_out = []
    for c in RAISE_CASES:
        rdf = pd.DataFrame(c["rows"], columns=["date", "income_type", "actual_eur"])
        rdf["date"] = pd.to_datetime(rdf["date"])
        raise_out.append({"label": c["label"], "detected": bool(detect_raise(rdf))})
    return {
        "meta": {"source": "gamification.py streaks + milestones"},
        "today": TODAY.isoformat(),
        "streak_cases": streak_out,
        "adherence_streak_from_2026_06": adh,
        "raise_cases": raise_out,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)) + " adh=" + str(doc["adherence_streak_from_2026_06"]))


if __name__ == "__main__":
    main()
