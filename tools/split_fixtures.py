"""
split_fixtures.py -- pin loan_payment_split + small income helpers.

Split: schedule-derived balance_before, interest capped at available,
cent-exact principal+interest+surcharge == amount, pays_off invariant.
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
                      str(ROOT / 'data' / '_golden_tmp' / 'sp_probe'))
(ROOT / 'data' / '_golden_tmp' / 'sp_probe').mkdir(parents=True, exist_ok=True)

from finance import (calculate_early_repayment_surcharge, derive_hourly_rate,
                     loan_payment_split)

OUT = ROOT / 'protocol' / 'golden' / 'loansplit.json'

ASOF = date(2026, 6, 15)
HIST = [
    {"date": "2026-02-10", "amount_eur": 438.71, "surcharge_eur": 0.0},
    {"date": "2026-03-10", "amount_eur": 438.71, "surcharge_eur": 0.0},
]

# label, kwargs
SPLIT_CASES = [
    ("regular", {"principal": 10000.0, "annual_rate_pct": 5.0,
                 "term_months": 24, "start_date": "2026-01-10",
                 "payment_day": 10, "payments": HIST,
                 "payment_date": "2026-06-10", "amount_eur": 438.71,
                 "surcharge_eur": 0.0}),
    ("with_surcharge", {"principal": 5000.0, "annual_rate_pct": 7.9,
                 "term_months": 12, "start_date": "2026-01-05",
                 "payment_day": 5, "payments": [],
                 "payment_date": "2026-06-05", "amount_eur": 300.0,
                 "surcharge_eur": 50.0}),
    ("payoff_shot", {"principal": 1000.0, "annual_rate_pct": 5.0,
                 "term_months": 12, "start_date": "2026-01-10",
                 "payment_day": 10, "payments": [],
                 "payment_date": "2026-06-10", "amount_eur": 1100.0,
                 "surcharge_eur": 0.0}),
    ("partial_tiny", {"principal": 9000.0, "annual_rate_pct": 5.0,
                 "term_months": 24, "start_date": "2026-01-10",
                 "payment_day": 10, "payments": HIST,
                 "payment_date": "2026-06-10", "amount_eur": 10.0,
                 "surcharge_eur": 0.0}),
    # Before the due day the payment books the interest of the month itself.
    ("payoff_before_due_day", {"principal": 1000.0, "annual_rate_pct": 5.0,
                 "term_months": 12, "start_date": "2026-01-10",
                 "payment_day": 10, "payments": [],
                 "payment_date": "2026-02-05", "amount_eur": 1004.17,
                 "surcharge_eur": 0.0}),
    ("interest_open_before_due_day", {"principal": 1000.0, "annual_rate_pct": 5.0,
                 "term_months": 12, "start_date": "2026-01-10",
                 "payment_day": 10, "payments": [],
                 "payment_date": "2026-02-05", "amount_eur": 1000.0,
                 "surcharge_eur": 0.0}),
]

# amount, mode, value -> surcharge
SUR_CASES = [
    ("percent", 200.0, "percent", 1.5),
    ("fixed", 200.0, "fixed", 7.0),
    ("negative_clamp_amount", -50.0, "percent", 10.0),
    ("negative_clamp_value", 200.0, "fixed", -3.0),
]


def build_document() -> dict:
    splits = []
    for label, kw in SPLIT_CASES:
        kw = dict(kw)
        kw["payments"] = [dict(p, date=date.fromisoformat(p["date"])) for p in kw["payments"]]
        kw["start_date"] = date.fromisoformat(kw["start_date"])
        kw["payment_date"] = date.fromisoformat(kw["payment_date"])
        res = loan_payment_split(**kw)
        res = {k: (v.isoformat() if hasattr(v, "isoformat") else v)
               for k, v in res.items()}
        splits.append({"label": label, **{k: res[k] for k in
            ("balance_before", "available_eur", "principal_eur", "interest_eur",
             "surcharge_eur", "pays_off")}})
    sur_out = []
    for label, amt, mode, val in SUR_CASES:
        sur_out.append({"label": label,
                        "surcharge": calculate_early_repayment_surcharge(amt, mode, val)})
    hr_rows = [
        {"income_type": "Hourly", "hours": 10.0, "actual_eur": 250.0},
        {"income_type": "Hourly", "hours": 5.0, "actual_eur": 100.0},
        {"income_type": "Salary", "hours": None, "actual_eur": 3000.0},
        {"income_type": "Hourly", "hours": 0.0, "actual_eur": 99.0},
    ]
    rate_income, src1 = derive_hourly_rate(hr_rows, salary_eur=1600.0)
    rate_salary, src2 = derive_hourly_rate([], salary_eur=1600.0)
    rate_none, src3 = derive_hourly_rate([], salary_eur=0.0)
    return {
        "meta": {"source": "finance loan_payment_split + helpers"},
        "splits": splits,
        "surcharges": sur_out,
        "hourly": {"rate_income": rate_income, "source_income": src1,
                   "rate_salary": rate_salary, "source_salary": src2,
                   "rate_none": rate_none, "source_none": src3}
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
