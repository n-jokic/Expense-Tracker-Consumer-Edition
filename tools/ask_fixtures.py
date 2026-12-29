"""
ask_fixtures.py -- capture deterministic Ask fast-route behavior.

Pins ai/router.py's fast_route + repair_missing_dates (the T0 surface
the phone ports) into protocol/golden/ask.json: per case, the routed
tool, repaired arguments, and the ambiguity flag under a FIXED today.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from datetime import date  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR', str(ROOT / 'data' / '_golden_tmp' / 'ask_probe'))
(ROOT / 'data' / '_golden_tmp' / 'ask_probe').mkdir(parents=True, exist_ok=True)

from ai.router import fast_route, repair_missing_dates  # noqa: E402

OUT = ROOT / 'protocol' / 'golden' / 'ask.json'
TODAY = date(2025, 6, 15)      # mid-year reference
JANUARY = date(2025, 1, 10)    # pins last-month year wraparound

# (question, planner-style seed arguments) — seeds include dirty values
# the repair step must coerce or fill.
CASES = [
    ("how much did I spend on groceries in march 2025", {}),
    ("how much do I spend on coffee", {"year": "2025", "month": "3"}),
    ("top merchants where do I shop most", {}),
    ("can i afford a 50 euro purchase tomorrow", {"purchase_eur": "50,00"}),
    ("what is my budget left this month", {}),
    ("cash flow last month", {}),
    ("show me a chart of spending over time", {}),
    ("any unusual spending lately", {}),
    ("how are my savings goals progressing", {}),
    ("debt summary how much do I owe", {}),
    ("compare food vs dining spending", {}),
    ("what did I spend in january or february", {}),
    ("May I compare my spending in March?", {}),
    ("how much may I spend on groceries", {}),
    ("how much did I spend in December", {}),
    ("how much did I spend yesterday", {}),
    ("how much did I spend in 2024", {}),
    ("compare my spending June 2025 vs June 2024", {}),
    ("Compare my grocery spending this month vs same month last year", {}),
    ("is my Travel spending up compared to last quarter?", {}),
    ("compare last 30 days vs previous 30 days", {}),
    ("compare last 30 days vs previous 7 days", {}),
    ("compare May vs June last year", {}),
    ("compare this month vs last year", {}),
    ("compare Lidl this month vs last month", {}),
    ("Did I spend more on Healthcare this year than last year?", {}),
    ("How much more did I spend this month than last month?", {}),
    ("compare last summer vs last spring", {}),
    ("was this winter more expensive than last winter for Utilities?", {}),
    ("how much did I spend in the last 3 months", {}),
    ("how much did I spend since October", {}),
    ("can i afford a 50 euro purchase in March", {"purchase_eur": "50,00"}),
    # A request for a change is not a question for a report (NJO-14).
    ("Delete my Lidl purchase", {}),
    ("Could you please cancel my recurring gym bill", {}),
    ("Add up my spending this month", {}),
    ("Change in spending this month", {}),
]


def build_document() -> dict:
    cases = []
    for q, seed in CASES:
        tool = fast_route(q)
        if tool is None:
            cases.append({"q": q, "tool": None})
            continue
        args, ambiguous = repair_missing_dates(tool, dict(seed), q, today=TODAY)
            # january wraparound only matters for relative periods
        entry = {'q': q, 'tool': tool, 'args': args, 'ambiguous': ambiguous}
        if tool in ('cashflow_summary',):
            _, amb_jan = repair_missing_dates(tool, dict(seed), q, today=JANUARY)
            entry["january_args"], entry["january_ambiguous"] = \
                repair_missing_dates(tool, dict(seed), q, today=JANUARY)
            entry["january_ambiguous"] = amb_jan
        cases.append(entry)
    return {
        "meta": {"source": "ai/router.py fast_route + repair_missing_dates"},
        "cases": cases,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print(f'WROTE {OUT.relative_to(ROOT)} ({len(doc["cases"])} cases)')


if __name__ == "__main__":
    main()
