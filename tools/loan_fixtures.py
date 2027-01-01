"""
loan_fixtures.py -- pin loan_schedule (loans board core) for TS.

Scenarios: on-track payments, missed month, surcharge split,
early payoff, zero-rate ceil, unamortizable payment (unbounded),
first-due month roll, future payment exclusion.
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
                      str(ROOT / 'data' / '_golden_tmp' / 'ln_probe'))
(ROOT / 'data' / '_golden_tmp' / 'ln_probe').mkdir(parents=True, exist_ok=True)

from finance import _first_due, _next_due, loan_schedule

OUT = ROOT / 'protocol' / 'golden' / 'loans.json'

ASOF = date(2026, 6, 15)

# label, principal, rate_pct, term, start, pay_day, payments(date,total,surcharge), asof
CASES = [
    ("on_track", 10000.0, 5.0, 24, "2026-01-10", 10, [
    ("2026-02-10", 438.71, 0.0), ("2026-03-10", 438.71, 0.0),
    ("2026-04-10", 438.71, 0.0), ("2026-05-10", 438.71, 0.0)], None),
    ("missed_month", 10000.0, 5.0, 24, "2026-01-10", 10, [
    ("2026-02-10", 438.71, 0.0), ("2026-04-10", 438.71, 0.0)], None),
    ("surcharge_split", 5000.0, 7.9, 12, "2026-01-05", 5, [
    ("2026-02-05", 435.42, 25.0), ("2026-03-05", 435.42, 0.0)], None),
    ("early_payoff", 3000.0, 4.5, 12, "2026-02-01", 1, [
    ("2026-03-01", 255.31, 0.0), ("2026-04-01", 2000.0, 0.0)], None),
    ("zero_rate_ceil", 300.0, 0.0, 3, "2026-01-15", 15, [
    ("2026-02-15", 100.0, 0.0)], None),
    ("never_amortizes", 10000.0, 60.0, 120, "2026-01-10", 10, [], None),
    ("first_due_roll", 1200.0, 0.0, 12, "2026-01-31", 1, [
    ("2026-03-01", 100.0, 0.0), ("2026-04-01", 100.0, 0.0),
    ("2026-05-01", 100.0, 0.0), ("2026-06-01", 100.0, 0.0)], None),
    ("future_payment_excluded", 6000.0, 5.0, 18, "2026-01-20", 20, [
    ("2026-02-20", 341.75, 0.0), ("2026-12-20", 341.75, 0.0)], None),
    ("new_loan", 5000.0, 5.0, 12, "2026-06-15", 15, [], None),
    ("whole_cents", 5000.0, 5.0, 6, "2026-01-15", 15, [
    ("2026-02-15", 845.53, 0.0), ("2026-03-15", 845.53, 0.0),
    ("2026-04-15", 845.53, 0.0)], date(2026, 4, 15)),
    ("whole_cents_last", 1000.0, 0.0, 3, "2026-03-15", 15, [
    ("2026-04-15", 333.33, 0.0), ("2026-05-15", 333.33, 0.0)], None),
    ("due_day_open", 5000.0, 5.0, 12, "2026-01-10", 10, [
    ("2026-02-10", 428.04, 0.0), ("2026-03-10", 428.04, 0.0),
    ("2026-04-10", 428.04, 0.0), ("2026-05-10", 428.04, 0.0)],
     date(2026, 6, 10)),
    ("due_day_missed", 5000.0, 5.0, 12, "2026-01-10", 10, [
    ("2026-02-10", 428.04, 0.0), ("2026-03-10", 428.04, 0.0),
    ("2026-04-10", 428.04, 0.0), ("2026-05-10", 428.04, 0.0)],
     date(2026, 6, 11)),
    ("last_before_due_day", 5000.0, 5.0, 3, "2026-01-10", 10, [
    ("2026-02-10", 1680.57, 0.0), ("2026-03-10", 1680.57, 0.0)],
     date(2026, 4, 9)),
    ("half_cents_last", 60.51, 0.0, 6, "2026-01-10", 10, [
    (f"2026-{month:02}-10", 10.08, 0.0) for month in range(2, 7)],
     date(2026, 7, 10)),
    ("start_on_payment_day", 5000.0, 5.0, 24, "2026-12-01", 1, [], date(2026, 12, 1)),
]

DUE_CASES = [
    ("clamp_feb", "2026-01-31", 31, 0),
    ("roll_month", "2026-01-31", 1, 0),
    ("k_three", "2026-03-15", 20, 3),
    ("leap_year", "2027-01-31", 30, 1),
    ("same_day", "2026-12-01", 1, 0),
    ("same_day_clamped", "2026-02-28", 31, 0),
]


def build_document() -> dict:
    sched_out = []
    for label, pr, rt, tm, sd, pdy, pays, asof in CASES:
        start = date.fromisoformat(sd)
        eff_asof = ASOF if asof is None else asof
        plist = [{"date": date.fromisoformat(d), "amount_eur": amt,
                  "surcharge_eur": sc} for d, amt, sc in pays]
        res = loan_schedule(pr, rt, tm, start, pdy, plist, eff_asof)
        res["payoff_date"] = res["payoff_date"].isoformat() \
            if res.get("payoff_date") else None
        out = {"label": label, "asof": eff_asof.isoformat(), "result": res}
        sched_out.append(out)
    due_out = []
    for label, sd, pdy, k in DUE_CASES:
        start = date.fromisoformat(sd)
        first = _first_due(start, pdy)
        nd = _next_due(start, pdy, k)
        due_out.append({"label": label, "first": first.isoformat(),
                        "next": nd.isoformat(), "k": k})
    return {
        "meta": {"source": "finance.loan_schedule"},
        "schedules": sched_out,
        "due_dates": due_out,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)) + " cases=" +
          str(len(doc["schedules"])))


if __name__ == "__main__":
    main()
