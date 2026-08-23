"""
budgets_fixtures.py -- pin budget-board math for TS.

progress_ratio clamp edges, effective_category_budgets sub-replace,
and the composed per-category rows (spent / budget / remaining / pct)
mirroring app_pages/budgets.py.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'bud_probe'))
(ROOT / 'data' / '_golden_tmp' / 'bud_probe').mkdir(parents=True, exist_ok=True)

import pandas as pd  # noqa: E402

from utils import effective_category_budgets, progress_ratio

OUT = ROOT / 'protocol' / 'golden' / 'budgets.json'

RATIO_CASES = [
    ("normal", 250.0, 1000.0),
    ("overdrawn_clamps_to_one", 1500.0, 1000.0),
    ("negative_value_clamps_to_zero", -50.0, 1000.0),
    ("zero_target", 250.0, 0.0),
    ("negative_target", 250.0, -5.0),
    ("garbage_value", "abc", 100.0),
    ("exact_target", 1000.0, 1000.0),
]

# category, subcategory, budgeted_eur
BUDGETS = [
    ("Groceries", "", 400.0),
    ("Dining", "Restaurants", 120.0),
    ("Dining", "Takeaway", 80.0),
    ("Transport", "", 90.0),
]

# date, category, subcategory, amount_eur (June 2026 + a July stray)
EXPENSES = [
    ("2026-06-03", "Groceries", "", 210.50),
    ("2026-06-07", "Dining", "Restaurants", 45.20),
    ("2026-06-09", "Dining", "Takeaway", 30.00),
    ("2026-06-11", "Transport", "", 95.00),
    ("2026-06-12", "Dining", "Restaurants", 60.00),
    ("2026-07-01", "Groceries", "", 999.00),
]

YEAR, MONTH = 2026, 6


def build_document() -> dict:
    ratios = []
    for label, v, t in RATIO_CASES:
        ratios.append({"label": label, "ratio": progress_ratio(v, t)})
    bdf = pd.DataFrame(BUDGETS, columns=['category', 'subcategory', 'budgeted_eur'])
    eff = effective_category_budgets(bdf)
    eff_out = [{"category": k, "effective": v} for k, v in sorted(eff.items())]
    edf = pd.DataFrame(EXPENSES, columns=['date', 'category', 'subcategory', 'amount_eur'])
    edf['date'] = pd.to_datetime(edf['date'])
    m = edf[(edf['date'].dt.year == YEAR) & (edf['date'].dt.month == MONTH)]
    rows = []
    for cat in sorted(eff.keys()):
        spent = float(m[m['category'] == cat]['amount_eur'].sum()) \
            if not m.empty else 0.0
        bud = eff[cat]
        pct = progress_ratio(spent, bud)
        remaining = max(bud - spent, 0.0)
        rows.append({"category": cat, "spent_eur": spent,
                     "budget_eur": bud, "remaining_eur": remaining,
                     "pct": pct, "pct_display": round(pct * 100)})
    total_spent = float(m['amount_eur'].sum()) if not m.empty else 0.0
    overall_pct = progress_ratio(total_spent, 800.0)
    return {
        "meta": {"source": "utils.progress_ratio + effective_category_budgets"},
        "ratios": ratios,
        "effective_budgets": eff_out,
        "board_rows": rows,
        "overall": {"spent_eur": total_spent, "monthly_budget": 800.0,
                    "pct": overall_pct, "remaining": max(800.0 - total_spent, 0.0)}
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
