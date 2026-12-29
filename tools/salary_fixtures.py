"""
salary_fixtures.py -- pin compute_salary_cycle for TS parity.

Covers latest-salary anchor, on/after salary day, January wrap,
and month-length clamping (salary_day=31).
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
                      str(ROOT / 'data' / '_golden_tmp' / 'sal_probe'))
(ROOT / 'data' / '_golden_tmp' / 'sal_probe').mkdir(parents=True, exist_ok=True)

from domain.periods import compute_salary_cycle

OUT = ROOT / 'protocol' / 'golden' / 'salary.json'

# label, today, salary_day, latest_salary(or None)
CASES = [
    ("on_day", date(2026, 6, 10), 10, None),
    ("after_day", date(2026, 6, 25), 10, None),
    ("before_day", date(2026, 6, 5), 10, None),
    ("january_wrap", date(2026, 1, 5), 10, None),
    ("day31_feb", date(2026, 2, 28), 31, None),
    ("latest_anchor", date(2026, 6, 20), 10, date(2026, 6, 12)),
    ("latest_ended", date(2027, 1, 2), 10, date(2026, 12, 1)),
    ("latest_ended_clamped", date(2026, 3, 5), 10, date(2026, 1, 31)),
    ("latest_months_ago", date(2026, 6, 20), 10, date(2026, 2, 25)),
    ("latest_day31_march", date(2026, 3, 28), 10, date(2026, 1, 31)),
    ("latest_day31_leap", date(2028, 3, 1), 10, date(2028, 1, 31)),
    ("day31_march", date(2026, 3, 29), 31, None),
    ("latest_future", date(2026, 6, 20), 10, date(2026, 6, 25)),
    ("day30_apr", date(2026, 4, 15), 30, None),
]


def build_document() -> dict:
    out = []
    for label, td, day, latest in CASES:
        ps, pe = compute_salary_cycle(td, day, latest)
        out.append({"label": label, "today": td.isoformat(),
                    "salary_day": day,
                    "latest": latest.isoformat() if latest else None,
                    "start": ps.isoformat(), "end": pe.isoformat()})
    return {
        "meta": {"source": "domain/periods.compute_salary_cycle"},
        "cases": out,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)) + " cases=" + str(len(doc["cases"])))


if __name__ == "__main__":
    main()
