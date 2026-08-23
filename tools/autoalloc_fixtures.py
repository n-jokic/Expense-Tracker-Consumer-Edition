"""
autoalloc_fixtures.py -- pin the pure auto-allocation planner for TS.

plan_auto_allocation is the phone-preview twin of the desktop
%-split: pro-rata scaling against the unallocated pool, half-cent
skips. Execution (goal deposits / loan early payments) stays PC-side;
the phone replays the SPLIT preview offline.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'aa_probe'))
(ROOT / 'data' / '_golden_tmp' / 'aa_probe').mkdir(parents=True, exist_ok=True)

from services.commands import plan_auto_allocation

OUT = ROOT / 'protocol' / 'golden' / 'autoalloc.json'

TARGETS = [
    {"type": "goal", "ref": "Emergency", "pct": 30.0},
    {"type": "loan", "ref": "loan-1", "pct": 20.0},
    {"type": "goal", "ref": "Tiny", "pct": 0.001},   # sub-half-cent at 100
]

# label, income, pool
CASES = [
    ("fits", 1000.0, 500.0),
    ("scaled", 1000.0, 200.0),      # request 500 > 200+0.005 -> scale .4
    ("boundary_ok", 1000.0, 499.995),  # within epsilon -> scale 1
    ("zero_pool", 1000.0, 0.0),
    ("tiny_skip", 100.0, 50.0),     # Tiny target: 100*0.001% = 0.001 -> skip
]


def build_document() -> dict:
    out = []
    for label, income, pool in CASES:
        p = plan_auto_allocation(income, TARGETS, pool)
        out.append({"label": label, "income": income, "pool": pool,
                    "enabled": p["enabled"], "requested": p["requested"],
                    "scale": p["scale"], "scaled": p["scaled"],
                    "entries": p["entries"], "skipped": p["skipped"]})
    empty_out = plan_auto_allocation(500.0, [], 100.0)
    return {
        "meta": {"source": "services/commands.plan_auto_allocation"},
        "cases": out,
        "empty_targets_enabled": empty_out["enabled"],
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
