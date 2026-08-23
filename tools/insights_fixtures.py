"""
insights_fixtures.py -- pin rule-based insight scans for TS parity.

Covers finance_queries.month_over_month (incl. zero-previous and
year wraparound), top_category_this_month (idxmax ties -> first in
sorted order), and unusual_expenses (strict > avg*multiplier).
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'ins_probe'))
(ROOT / 'data' / '_golden_tmp' / 'ins_probe').mkdir(parents=True, exist_ok=True)

import pandas as pd  # noqa: E402

from services.finance_queries import (month_over_month, top_category_this_month,
                                      unusual_expenses)

OUT = ROOT / 'protocol' / 'golden' / 'insights.json'

# date, category, amount_eur -- spans Dec->Jan wrap, a missing previous
def _df(rows):
    df = pd.DataFrame(rows, columns=["date", "category", "amount_eur"])
    df["date"] = pd.to_datetime(df["date"])
    return df
MONTH_ROWS = [
    ("2025-12-05", "Groceries", 100.0),
    ("2025-12-18", "Transport", 40.0),
    ("2026-01-03", "Groceries", 130.0),
    ("2026-01-20", "Dining Out", 55.0),
    ("2026-01-21", "Transport", 25.0),
]

TIE_ROWS = [
    ("2026-01-02", "Zeta", 50.0),
    ("2026-01-05", "Alpha", 50.0),   # equal sums; sorted-first wins
    ("2026-01-07", "Beta", 10.0),
]

UNUSUAL_ROWS = [
    ("2026-01-02", "Groceries", 50.0),
    ("2026-01-04", "Groceries", 50.0),
    ("2026-01-06", "Groceries", 201.0),   # > 2x mean 50 -> flagged
    ("2026-01-08", "Transport", 200.0),   # exactly 2x mean 100? no rows...
    ("2026-01-09", "Transport", 100.0),
    ("2026-01-11", "Transport", 100.0),   # mean 133.33; none flagged here
]

EMPTY = _df([])

def build_document() -> dict:
    dfm = _df(MONTH_ROWS)
    mom_wrap = month_over_month(dfm, "amount_eur", 2026, 1)
    mom_zero_prev = month_over_month(_df([("2026-02-01", "Other", 80.0)]), "amount_eur", 2026, 2)
    mom_empty = month_over_month(EMPTY, "amount_eur", 2026, 1)
    mom_no_col = month_over_month(pd.DataFrame({"a": [1]}), "amount_eur", 2026, 1)
    top_main = top_category_this_month(dfm, 2026, 1)
    tie_df = _df(TIE_ROWS)
    top_tie = top_category_this_month(tie_df, 2026, 1)
    top_none = top_category_this_month(dfm, 2030, 7)
    un = unusual_expenses(_df(UNUSUAL_ROWS), multiplier=2.0)
    un_rows = [{"date": d.strftime("%Y-%m-%d"), "category": c, "amount_eur": float(a)}
               for d, c, a in zip(un["date"], un["category"], un["amount_eur"])]
    un_empty = unusual_expenses(EMPTY)
    return {
        "meta": {"source": "services/finance_queries.py rule scans"},
        "mom_wrap": mom_wrap,
        "mom_zero_prev": mom_zero_prev,
        "mom_empty": mom_empty,
        "mom_no_col": mom_no_col,
        "top_main": {"category": top_main[0], "amount_eur": top_main[1]},
        "top_tie": {"category": top_tie[0], "amount_eur": top_tie[1]},
        "top_none": top_none,
        "unusual_flagged": un_rows,
        "unusual_empty_len": len(un_empty),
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
