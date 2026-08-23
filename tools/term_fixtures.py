"""
term_fixtures.py -- pin FIN-05 term-deposit payout chain for TS.

months_between day-awareness, compound_months banker's rounding,
maturity_value, accrued_value, and calculate_term_payout's locked
early-withdrawal policy (no agreed rate => PRINCIPAL ONLY).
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
                      str(ROOT / 'data' / '_golden_tmp' / 'term_probe'))
(ROOT / 'data' / '_golden_tmp' / 'term_probe').mkdir(parents=True, exist_ok=True)

from finance import (calculate_term_payout, compound_months,
                     maturity_value, months_between, accrued_value)

OUT = ROOT / 'protocol' / 'golden' / 'terms.json'

# label, start, end
MB_CASES = [
    ("partial_month", "2026-01-10", "2026-02-09"),
    ("exact_month", "2026-01-10", "2026-02-10"),
    ("month_end_shrink", "2026-01-31", "2026-02-01"),
    ("year_wrap", "2025-11-15", "2026-05-15"),
    ("same_day", "2026-03-20", "2026-03-20"),
    ("backwards", "2026-06-01", "2026-01-01"),
]

# amount, annual_rate_pct, months
CM_CASES = [
    ("twelve_mo", 1000.0, 3.65, 12),
    ("zero_rate", 1000.0, 0.0, 12),
    ("zero_months", 1000.0, 3.65, 0),
    ("rounding_edge", 100.005, 1.0, 6),   # banker's rounding pin
    ("big_amount", 12345.67, 2.75, 24),
]

# label, kwargs for calculate_term_payout
PAYOUT_CASES = [
    ("kind_matured_on_day", {"amount_eur": 1000.0, "annual_rate_pct": 3.65,
                 "start_date": date(2026, 1, 10), "end_date": date(2027, 1, 10),
                 "maturity_date": date(2027, 1, 10), "withdrawal_kind": "matured"}),
    ("kind_matured_after_mat", {"amount_eur": 1500.0, "annual_rate_pct": 2.5,
                 "start_date": date(2026, 1, 10), "end_date": date(2027, 3, 15),
                 "maturity_date": date(2027, 1, 10), "withdrawal_kind": "matured"}),
    ("matured", {"amount_eur": 1000.0, "annual_rate_pct": 3.65,
                 "start_date": date(2026, 1, 10), "end_date": date(2027, 1, 10),
                 "maturity_date": date(2027, 1, 10)}),
    ("matured_early_close", {"amount_eur": 1000.0, "annual_rate_pct": 3.65,
                 "start_date": date(2026, 1, 10), "end_date": date(2026, 9, 1),
                 "maturity_date": date(2027, 1, 10)}),
    ("early_agreed_rate", {"amount_eur": 2000.0, "annual_rate_pct": 3.65,
                 "start_date": date(2026, 1, 10), "end_date": date(2026, 7, 10),
                 "maturity_date": date(2027, 1, 10), "early_annual_rate_pct": 1.0}),
    ("early_no_agreed_rate", {"amount_eur": 2000.0, "annual_rate_pct": 3.65,
                 "start_date": date(2026, 1, 10), "end_date": date(2026, 7, 10),
                 "maturity_date": date(2027, 1, 10)}),
    ("no_dates", {"amount_eur": 500.0, "annual_rate_pct": 3.65,
                  "start_date": None, "end_date": None}),
    ("end_before_start", {"amount_eur": 800.0, "annual_rate_pct": 3.65,
                 "start_date": date(2026, 6, 10), "end_date": date(2026, 3, 1),
                 "maturity_date": date(2027, 6, 10), "early_annual_rate_pct": 1.25}),
]


def build_document() -> dict:
    mb_out = []
    for label, s_, e_ in MB_CASES:
        sd, ed = date.fromisoformat(s_), date.fromisoformat(e_)
        mb_out.append({"label": label, "start": s_, "end": e_,
                       "months": months_between(sd, ed)})
    cm_out = []
    for label, amt, rt, mo in CM_CASES:
        cm_out.append({"label": label, "value": compound_months(amt, rt, mo)})
    pay_out = []
    for label, kw in PAYOUT_CASES:
        res = calculate_term_payout(**kw)
        pay_out.append({"label": label, **{k: res[k] for k in
            ("payout_eur", "principal_eur", "interest_eur", "rate_applied", "kind")}})
    av_out = {"before_start": accrued_value(1000.0, 3.65, date(2026, 1, 10), date(2025, 12, 1)),
              "mid_term": accrued_value(1000.0, 3.65, date(2026, 1, 10), date(2026, 7, 9))}
    return {
        "meta": {"source": "finance.py FIN-05 term chain"},
        "months_between": mb_out,
        "compound_months": cm_out,
        "payouts": pay_out,
        "accrued_value": av_out,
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
