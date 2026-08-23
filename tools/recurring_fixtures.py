"""
recurring_fixtures.py -- pin recurring board dedup + due status for TS.

Covers _unlogged_templates (rec_template_id hit, recurring-flagged
legacy fallback, manual-row exclusion, start_month gating) and the
due-status labels incl. month-length clamping (due_day=31 in June).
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
                      str(ROOT / 'data' / '_golden_tmp' / 'rec_probe'))
(ROOT / 'data' / '_golden_tmp' / 'rec_probe').mkdir(parents=True, exist_ok=True)

import pandas as pd  # noqa: E402

from domain.periods import due_date_for, filter_started_templates
from notifications import _unlogged_templates

OUT = ROOT / 'protocol' / 'golden' / 'recurring.json'

TODAY = date(2026, 6, 15)

# id, category, description, amount_eur, active, start_month, due_day, sort_order
RECUR = [
    ("r1", "Housing", "Rent", 900.0, True, "", 1, 1),
    ("r2", "Subscriptions", "Netflix", 12.0, True, "", 20, 2),
    ("r3", "Utilities", "Power", 80.0, True, "", None, 3),
    ("r4", "Subscriptions", "Gym", 30.0, True, "2026-09-01", 5, 4),   # future
    ("r5", "Insurance", "Car", 60.0, False, "", 10, 5),               # inactive
    ("r6", "Phone", "Mobile", 25.0, True, "", 31, 0),                 # clamp to 30
]

# date, rec_template_id, description, amount_eur, recurring
EXPENSES = [
    ("2026-06-01", "r1", "Rent", 900.0, True),            # id match
    ("2026-06-03", None, "netflix", 12.0, True),          # legacy fallback hit
    ("2026-06-04", None, "Power", 80.0, False),           # NOT flagged -> ignored
    ("2025-06-05", "r6", "Mobile", 25.0, True),           # wrong month
]


def build_document() -> dict:
    rdf = pd.DataFrame(RECUR, columns=['id', 'category', 'description',
                                       'amount_eur', 'active', 'start_month',
                                       'due_day', 'sort_order'])
    edf = pd.DataFrame(EXPENSES, columns=['date', 'rec_template_id',
                                          'description', 'amount_eur', 'recurring'])
    edf['date'] = pd.to_datetime(edf['date'])
    unlogged = _unlogged_templates(rdf, edf, TODAY)
    unlogged_ids = sorted(str(r["id"]) for r in unlogged)
    started = filter_started_templates(rdf[rdf['active'] == True], TODAY.year, TODAY.month)  # noqa: E712
    started_ids = sorted(str(r["id"]) for _, r in started.iterrows())
    due_cases = []
    for dd in (1, 15, 31, 0, None):
        if dd is not None and int(dd) > 0:
            ddate = due_date_for(int(dd), TODAY.year, TODAY.month)
            days_left = (ddate - TODAY).days
            status = "overdue" if days_left < 0 else (
                "due today" if not days_left else "due in %dd" % days_left)
        else:
            status = "no due day" if dd is None else "paid this month"
        due_cases.append({"due_day": dd, "status": status,
                          "clamped_iso": ddate.isoformat() if dd and int(dd) > 0 else None})
    return {
        "meta": {"source": "notifications._unlogged_templates + periods"},
        "today": TODAY.isoformat(),
        "unlogged_ids": unlogged_ids,
        "started_ids": started_ids,
        "due_cases": due_cases,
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
