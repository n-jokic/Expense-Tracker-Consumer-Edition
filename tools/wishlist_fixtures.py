"""
wishlist_fixtures.py -- pin funding_summary + FIN-06/07 helpers.

Byte-exact card labels incl. the euro sign and em dash; goal rows
feed the canonical goal_balance_timeline math.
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
                      str(ROOT / 'data' / '_golden_tmp' / 'wl_probe'))
(ROOT / 'data' / '_golden_tmp' / 'wl_probe').mkdir(parents=True, exist_ok=True)

from services.purchase_commands import (
    FUNDING_SAVINGS_GOAL, FUNDING_UNALLOCATED, buy_debit_ref,
    funding_summary, is_selectable_status,
)

OUT = ROOT / 'protocol' / 'golden' / 'wishlist.json'

GOALS = [
    {"id": "g1", "goal_name": "Laptop", "target_eur": 2000.0,
     "date": date(2026, 1, 15), "deposited_eur": 1200.0, "interest_rate": 0.0},
    {"id": "g2", "goal_name": "Laptop", "target_eur": 2500.0,
     "date": date(2026, 3, 1), "deposited_eur": 300.0, "interest_rate": 0.0},
    {"id": "g3", "goal_name": "Open", "target_eur": None,
     "date": date(2026, 2, 1), "deposited_eur": 75.5, "interest_rate": 0.0},
]

# label, purchase(funding_source, funding_goal_ref)
CASES = [
    ("goal_with_target", {"funding_source": FUNDING_SAVINGS_GOAL,
                          "funding_goal_ref": "g1"}),
    ("goal_no_target", {"funding_source": FUNDING_SAVINGS_GOAL,
                        "funding_goal_ref": "g3"}),
    ("unallocated", {"funding_source": FUNDING_UNALLOCATED,
                     "funding_goal_ref": None}),
    ("vanished", {"funding_source": FUNDING_SAVINGS_GOAL,
                  "funding_goal_ref": "gone"}),
    ("unknown_source", {"funding_source": "cash", "funding_goal_ref": None}),
]


def build_document() -> dict:
    out = []
    for label, purchase in CASES:
        out.append({"label": label, "summary": funding_summary(purchase, GOALS)})
    return {
        "meta": {"source": "services/purchase_commands.funding_summary"},
        "cases": out,
        "selectable": {"wishlist": is_selectable_status("wishlist"),
                       "saving": is_selectable_status("saving"),
                       "bought": is_selectable_status("bought")},
        "debit_refs": [buy_debit_ref("p1"), buy_debit_ref("p42")],
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2, ensure_ascii=False)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2,
                              ensure_ascii=False) + '\n', encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)))


if __name__ == "__main__":
    main()
