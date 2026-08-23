"""
savings_fixtures.py -- pin goal_balance_timeline (FIN-04) for TS.

Scenarios: multi-deposit walk, withdrawal preserving in-flight rate,
rate change via new deposit, unusable-date row sorting, posting rows,
asof variants (None / mid / pre-inception), zero-balance gap.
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
                      str(ROOT / 'data' / '_golden_tmp' / 'sav_probe'))
(ROOT / 'data' / '_golden_tmp' / 'sav_probe').mkdir(parents=True, exist_ok=True)

from finance import goal_balance_timeline

OUT = ROOT / 'protocol' / 'golden' / 'savings.json'

ASOF = date(2026, 6, 30)

# label, rows(date, deposited_eur, interest_rate), asof(None=ASOF)
CASES = [
    ("simple_two_deposits", [
        ("2026-01-01", 1000.0, 3.65), ("2026-03-01", 500.0, 3.65)], None),
    ("withdrawal_keeps_rate", [
        ("2026-01-01", 1000.0, 3.65), ("2026-04-01", -400.0, 0.0)], None),
    ("rate_change_on_deposit", [
        ("2026-01-01", 1000.0, 3.65), ("2026-05-01", 200.0, 5.0)], None),
    ("unusable_date_first", [
        (None, 300.0, 2.0), ("2026-02-01", 700.0, 3.65)], None),
    ("asof_none_vs_mid", [
        ("2026-01-01", 1000.0, 3.65), ("2026-06-15", -200.0, 3.65)], "mid"),
    ("pre_inception_asof", [
        ("2026-01-01", 1000.0, 3.65)], date(2025, 12, 31)),
    ("zero_balance_gap", [
        ("2026-01-01", 500.0, 3.65), ("2026-03-01", -500.0, 0.0),
        ("2026-05-01", 800.0, 4.1)], None),
]


def build_document() -> dict:
    out = []
    for label, rows_, asof in CASES:
        eff_asof = ASOF if asof == "mid" else asof
        res = goal_balance_timeline(
            [{"date": date.fromisoformat(d) if d else None,
              "deposited_eur": dep, "interest_rate": rt}
             for d, dep, rt in rows_], asof=eff_asof)
        out.append({
            "label": label,
            "rows": [[d, float(dep), float(rt)] for d, dep, rt in rows_],
            "asof": (eff_asof.isoformat() if eff_asof else null_asof(asof)),
            "posted": res["posted_balance_eur"],
            "accrued": res["accrued_interest_eur"],
            "total": res["total_value_eur"],
        })
    return {
        "meta": {"source": "finance.goal_balance_timeline FIN-04"},
        "cases": out,
    }


def null_asof(v):
    return None  # "mid" already resolved; plain None stays None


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
