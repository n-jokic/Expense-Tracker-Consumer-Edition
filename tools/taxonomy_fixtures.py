"""
taxonomy_fixtures.py -- pin remap_* migration helpers for TS.

Legacy->current taxonomy mapping (incl. blank-subcategory rows),
fun-pool remap with de-dup, travel remap with Entertainment fold
and pair detection.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'tx_probe'))
(ROOT / 'data' / '_golden_tmp' / 'tx_probe').mkdir(parents=True, exist_ok=True)

from domain.taxonomy import (CATEGORY_RENAMES, TAXONOMY_MIGRATION,
                             remap_category_subcategory,
                             remap_fun_categories, remap_travel_categories)

OUT = ROOT / 'protocol' / 'golden' / 'taxonomymigration.json'

REMAP_CASES = [("Housing", "Rent / Mortgage"), ("Housing", ""),
    ("Food & Dining", ""), ("Food & Dining", "Groceries"),
    ("Other", ""), ("Entertainment", "Vacation / Travel"),
    ("Transport", "Flights & Trains"), ("Unknown Cat", "Weird Sub"),
    ("Personal", "Gifts"), ("Other", "Taxes & Fees")]

FUN_CASES = [["Food & Dining", "Groceries", "Dining Out"],
             ["Dining Out", "", "Food & Dining"], [], ["Entertainment"]]

TRAVEL_CASES = [["Entertainment"],
                ["Entertainment › Flights & Trains"],
                ["Travel › Hotels & Lodging"],
                ["Dining Out", "", "Entertainment"], []]


def build_document() -> dict:
    remaps = []
    for cat, sub in REMAP_CASES:
        nc, ns = remap_category_subcategory(cat, sub)
        remaps.append({"category": cat, "subcategory": sub,
                       "new_category": nc, "new_subcategory": ns})
    fun_out = [remap_fun_categories(e) for e in FUN_CASES]
    tr_out = [remap_travel_categories(e) for e in TRAVEL_CASES]
    return {
        "meta": {"source": "domain/taxonomy.py remap helpers"},
        "migration_rows": len(TAXONOMY_MIGRATION),
        "renames": CATEGORY_RENAMES,
        "remaps": remaps,
        "fun_inputs": FUN_CASES,
        "fun": fun_out,
        "travel_inputs": TRAVEL_CASES,
        "travel": tr_out,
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
