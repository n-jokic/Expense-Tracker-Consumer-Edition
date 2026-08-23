"""
income_fixtures.py -- pin IncomeTemplate Log-now dedup (#25) for TS.

Covers settlement_ref format ('tpl:{id}:{year}:{month}') and
_unlogged_income_templates matching: template_id hit, description+amount
fallback (strip/lower), inactive exclusion, other-month exclusion.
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
                      str(ROOT / 'data' / '_golden_tmp' / 'inc_probe'))
(ROOT / 'data' / '_golden_tmp' / 'inc_probe').mkdir(parents=True, exist_ok=True)

import pandas as pd  # noqa: E402

from notifications import _unlogged_income_templates

OUT = ROOT / 'protocol' / 'golden' / 'income.json'

TEMPLATES = [
    ("t1", "Salary ACME", 3000.0, True, 1),
    ("t2", "Freelance Gig", 450.0, True, 2),
    ("t3", "Old Rent", 800.0, False, 3),
    ("t4", "Round Case", 100.0, True, 4),
]

INCOME = [
    ("2026-06-01", "t1", "Salary ACME", 3000.0),
    ("2026-06-03", None, "  freelance gig ", 451.0),
    ("2026-06-05", "t4", "Round Case", 99.0),
    ("2025-06-07", None, "Freelance Gig", 450.0),
]

TODAY = date(2026, 6, 15)


def build_document() -> dict:
    tdf = pd.DataFrame(TEMPLATES, columns=["id", "description", "amount_eur", "active", "sort_order"])
    idf = pd.DataFrame(
        [(d, t, s, a) for d, t, s, a in INCOME],
        columns=["date", "template_id", "description", "actual_eur"])
    idf["date"] = pd.to_datetime(idf["date"])
    unlogged = _unlogged_income_templates(tdf, idf, TODAY)
    # returns a LIST of Series (row objects), not a DataFrame:
    ids = [str(r["id"]) for r in unlogged]
    return {
        "meta": {"source": "notifications._unlogged_income_templates"},
        "today": TODAY.isoformat(),
        "templates": [
            {"id": i, "description": d, "amount_eur": float(a), "active": bool(ac)}
            for i, d, a, ac, _so in TEMPLATES
        ],
        "income_rows": [
            {"date": d, "template_id": t, "description": s, "actual_eur": float(a)}
            for d, t, s, a in INCOME
        ],
        "unlogged_ids": ids,
        "ref_example": "tpl:t1:2026:6",
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)) + " unlogged=" + str(len(doc["unlogged_ids"])))


if __name__ == "__main__":
    main()
