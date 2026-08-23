"""
forecast_fixtures.py -- pin burn-rate projection primitives for TS.

Covers period_days, period_average_projection, seven_day_projection
(incl. empty-window fallback), budget_status, and projection_band
across deterministic scenarios incl. month-boundary and zero-budget
edges. The forecast page calls these same functions desktop-side.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from datetime import date  # noqa: E402

import pandas as pd  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'fc_probe'))
(ROOT / 'data' / '_golden_tmp' / 'fc_probe').mkdir(parents=True, exist_ok=True)

from forecasting import (_elapsed_months, _ets_forecast, _monthly_totals,
                         budget_status, period_average_projection,
                         period_days, projection_band,
                         projection_breakdown, savings_scenario,
                         seven_day_projection)

OUT = ROOT / 'protocol' / 'golden' / 'forecast.json'

# (period_start, period_end, today) triples: mid-month, day-1, last-day,
# and a December->January wraparound cycle.
PERIODS = [
    (date(2025, 6, 1), date(2025, 6, 30), date(2025, 6, 15)),
    (date(2025, 6, 1), date(2025, 6, 30), date(2025, 6, 1)),
    (date(2025, 6, 1), date(2025, 6, 30), date(2025, 6, 30)),
    (date(2024, 12, 25), date(2025, 1, 24), date(2025, 1, 2)),
]

SPEND_CASES = [
    # (total_spent, recent_sum, recent_count) -- recent_count=0 pins the
    # empty-window fallback to the period average.
    (600.0, 210.0, 3),
    (0.0, 0.0, 0),
    (1500.0, 700.0, 7),
]

BUDGET_CASES = [
    # (budget, projected, spent, days_remaining)
    (1200.0, 1000.0, 500.0, 15),
    (1200.0, 1300.0, 900.0, 2),   # overspend risk, tight target
    (0.0, 800.0, 300.0, 10),      # no budget set
    (800.0, 800.0, 800.0, 0),     # exact edge; zero days left
]


def build_document() -> dict:
    days_cases = []
    for ps, pe, td in PERIODS:
        din, de, dr = period_days(ps, pe, td)
        days_cases.append({"label": f"{ps.isoformat()}|{td.isoformat()}",
                           "days_in_period": din, "days_elapsed": de,
                           "days_remaining": dr})
    proj_cases = []
    for din, de, _dr in [period_days(*t) for t in PERIODS]:
        for total_spent, recent_sum, recent_count in SPEND_CASES:
            da_p, pr_p = period_average_projection(total_spent, de, din)
            da_s, pr_s = seven_day_projection(recent_sum, recent_count,
                                              total_spent, de, din)
            proj_cases.append({
                "days_elapsed": de, "days_in_period": din,
                "total_spent": total_spent, "recent_sum": recent_sum,
                "recent_count": recent_count,
                "period_daily_avg": round(da_p, 10),
                "period_projected": round(pr_p, 10),
                "seven_daily_avg": round(da_s, 10),
                "seven_projected": round(pr_s, 10),
            })
    band_cases = []
    for x in (0.0, 400.0, 1234.56):
        lo, hi = projection_band(x)
        band_cases.append({"x": x, "lower": round(lo, 10), "upper": round(hi, 10)})
    budget_out = []
    for budget, projected, spent, dr in BUDGET_CASES:
        st_ = budget_status(projected, spent, budget, dr)
        budget_out.append({"budget": budget, "projected": projected,
                           "spent": spent, "days_remaining": dr,
                           **{k: round(v, 10) if isinstance(v, float) else v
                              for k, v in st_.items()}})
    # #17 fixed-vs-discretionary split + what-if savings scenarios
    breakdown_cases = []
    for proj, rec in ((1000.0, 300.0), (250.0, 400.0), (0.0, 0.0),
                      (500.0, None), (None, 200.0)):
        b_ = projection_breakdown(proj, rec)
        breakdown_cases.append({
            "projected": proj, "recurring": rec,
            "fixed": b_["fixed"], "discretionary": b_["discretionary"],
            "under_fixed": b_["under_fixed"],
        })
    scenario_cases = []
    for salary, fixed, disc, delta in (
        (3000.0, 900.0, 600.0, -10.0),
        (3000.0, 900.0, 600.0, 25.0),
        (3000.0, 1200.0, 0.0, -150.0),   # clamp-after-multiplier edge
        (0.0, 500.0, 200.0, 0.0),        # rate=None hint path
        (None, 500.0, 200.0, 10.0),
    ):
        s_ = savings_scenario(salary, fixed, disc, delta)
        scenario_cases.append({
            "salary": salary, "fixed": fixed, "disc": disc, "delta_pct": delta,
            "projected_spend": s_["projected_spend"],
            "fixed_out": s_["fixed"], "disc_out": s_["discretionary"],
            "monthly_savings": s_["monthly_savings"],
            "savings_rate": s_["savings_rate"],
        })
    # ── monthly aggregation semantics (phone-side history reasoning) ──
    # Each case: expense rows -> month totals, inclusive month span, and
    # whether the ETS model would produce a point at all (the phone uses
    # this to decide between synced ML numbers and the offline band).
    def _rows_to_df(rows):
        d2 = pd.DataFrame(rows, columns=["date", "amount_eur"])
        d2["date"] = pd.to_datetime(d2["date"])
        return d2

    MONTH_SCENARIOS = {
        # label: rows (unordered on purpose; duplicates same-day)
        "six_contiguous": [
            ("2025-01-03", 100.0), ("2025-01-20", 50.0),
            ("2025-02-11", 80.0), ("2025-03-02", 90.0),
            ("2025-04-15", 70.0), ("2025-05-05", 110.0),
            ("2025-06-21", 95.0),
        ],
        "gap_month": [
            ("2025-01-03", 100.0), ("2025-02-11", 80.0),
            ("2025-04-15", 70.0),
        ],
        "three_years_six_rows": [
            ("2023-01-01", 10.0), ("2023-12-25", 20.0),
            ("2024-06-01", 30.0), ("2024-07-04", 40.0),
            ("2025-03-03", 50.0), ("2025-11-30", 60.0),
        ],
        "zero_sum": [
            ("2025-01-01", 0.0), ("2025-02-01", 0.0),
            ("2025-03-01", 0.0), ("2025-04-01", 0.0),
            ("2025-05-01", 0.0), ("2025-06-01", 0.0),
        ],
        "single_row": [("2025-05-09", 42.0)],
        "empty": [],
    }
    monthly_out = []
    for label, rows_ in MONTH_SCENARIOS.items():
        dfm = _rows_to_df(rows_)
        t = _monthly_totals(dfm) if rows_ else _monthly_totals(pd.DataFrame())
        months = []
        if not t.empty:
            for _, row in t.iterrows():
                months.append({"ym": str(row["ym"]),
                               "total_eur": round(float(row["amount_eur"]), 6)})
        point, _, _ = _ets_forecast(dfm) if rows_ else (None, None, None)
        monthly_out.append({
            "label": label,
            "rows": [[d, float(a)] for d, a in rows_],
            "months": months,
            "elapsed_months": int(_elapsed_months(
                _monthly_totals(dfm))) if rows_ else 0,
            "ets_has_point": point is not None,
        })
    return {
        "meta": {"source": "forecasting.py burn-rate primitives"},
        "monthly_cases": monthly_out,
        "breakdown_cases": breakdown_cases,
        "scenario_cases": scenario_cases,
        "days_cases": days_cases,
        "projection_cases": proj_cases,
        "band_cases": band_cases,
        "budget_cases": budget_out,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)) + " cases=" + str(len(doc["projection_cases"])))


if __name__ == "__main__":
    main()
