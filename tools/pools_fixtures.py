"""
pools_fixtures.py -- pin fun_spent + travel_spent pool sums for TS.

Both walk category/subcategory pools over a period; the travel
variant handles 'Cat \u203a Sub' pair strings, bare categories and
bare subcategories.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
import pandas as pd  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'pl_probe'))
(ROOT / 'data' / '_golden_tmp' / 'pl_probe').mkdir(parents=True, exist_ok=True)

import utils
from utils import fun_spent, travel_spent

OUT = ROOT / 'protocol' / 'golden' / 'pools.json'

# date, category, subcategory, amount_eur (2026 + 2025 stray)
EXPENSES = [
    ("2026-03-01", "Dining Out", "Restaurants & Takeaway", 30.0),
    ("2026-03-05", "Entertainment", "Cinema & Theater", 12.5),
    ("2026-04-02", "Dining Out", "Food Delivery", 45.0),
    ("2026-04-10", "Shopping", "Clothing & Accessories", 80.0),
    ("2026-05-20", "Housing & Utilities", "Rent / Mortgage", 500.0),
    ("2025-06-01", "Dining Out", "Restaurants & Takeaway", 99.0),
]

# label, categories list (fun pools), year, month
FUN_CASES = [
    ("dining_only", ["Dining Out"], 2026, 3),
    ("fun_pool", ["Dining Out", "Entertainment", "Shopping"], 2026, 3),
    ("subcat_member", ["Restaurants & Takeaway"], 2026, 3),
    ("mixed_cat_sub", ["Dining Out", "Cinema & Theater"], 2026, 3),
    ("empty_pool", [], 2026, 3),
    ("other_month", ["Dining Out"], 2026, 4),
]

# label, pairs, year
TRAVEL_CASES = [
    ("pair_exact", ["Dining Out \u203a Restaurants & Takeaway"], 2026),
    ("pair_blank_sub", ["Dining Out \u203a "], 2026),
    ("bare_category", ["Entertainment"], 2026),
    ("bare_subcat", ["Clothing & Accessories"], 2026),
    ("multi_pairs", ["Entertainment \u203a Cinema & Theater", "Shopping"], 2026),
    ("unknown_pair", ["Nonexistent"], 2026),
    ("wrong_year", ["Dining Out \u203a Restaurants & Takeaway"], 2025),
]


def build_document() -> dict:
    edf = pd.DataFrame(EXPENSES, columns=['date', 'category', 'subcategory', 'amount_eur'])
    edf['date'] = pd.to_datetime(edf['date'])
    fun_out = []
    for label, cats, y, m in FUN_CASES:
        fun_out.append({"label": label, "spent": fun_spent(edf, cats, y, m)})
    tr_out = []
    for label, pairs, y in TRAVEL_CASES:
        tr_out.append({"label": label, "spent": travel_spent(edf, pairs, y)})
    return {
        "meta": {"source": "utils.fun_spent + utils.travel_spent"},
        "fun": fun_out,
        "travel": tr_out,
        "taxonomy_shape": {"cat_count": len(utils.CATEGORIES),
                           "subcat_count": len(utils.ALL_SUBCATS),
                           "cat_list": list(utils.CATEGORIES.keys())},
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
