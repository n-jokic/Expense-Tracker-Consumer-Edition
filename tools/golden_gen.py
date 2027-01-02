"""golden_gen.py -- language-parity fixtures (Phase 0).

Generates protocol/golden/money.json from the REAL Python currency engine
(domain/money.py). The TypeScript mirror in mobile/core/src/money.ts must
reproduce every case cent-exact; CI fails on drift.

Deterministic output: fixed case list, sorted keys, no timestamps -- so
--check is a pure byte comparison.

Usage:
    python tools/golden_gen.py            # (re)write protocol/golden/money.json
    python tools/golden_gen.py --check    # exit 0 iff committed file matches
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# finance_queries imports db at module level; point the persistence layer at a
# throwaway location BEFORE the import so generation never touches real data.
# Workspace-backed temp: the sandbox blocks SQLite opens in system %TEMP%
# (same constraint tests/conftest.py documents), and a fixed DB key keeps the
# seeded database hermetic instead of touching the live data/.secret_key.
_TMP = ROOT / "data" / "_golden_tmp" / f"gen_{uuid.uuid4().hex[:8]}"
_TMP.mkdir(parents=True, exist_ok=True)
os.environ["EXPENSE_TRACKER_DATA_DIR"] = str(_TMP)
os.environ["DB_PATH"] = str(_TMP / "golden.db")
os.environ["BACKUP_DIR"] = str(_TMP / "backups")
os.environ["EXPENSE_TRACKER_DB_KEY"] = (
    "4e6f5a7c9b1d3e5f7a9c1b3d5f7e9a1c3b5d7f9e1a3c5b7d9f1e3a5c7b9d1f3e"
)

from domain.money import (  # noqa: E402  (path set above)
    DEFAULT_RATES,
    MAX_AMOUNT,
    SUPPORTED_CURRENCIES,
    get_rates,
    to_eur,
)
from finance import annuity_payment  # noqa: E402
from services.finance_queries import loan_scenario  # noqa: E402

OUT_PATH = ROOT / "protocol" / "golden" / "money.json"


def build_document() -> dict:
    to_eur_cases: list[dict] = []

    def add_to_eur(amount: float, currency: str, rates: dict) -> None:
        entry: dict = {
            "amount": amount,
            "currency": currency,
            "rates": rates,
        }
        try:
            entry["expect"] = to_eur(amount, currency, rates)
        except ValueError as exc:
            entry["expect_error_prefix"] = str(exc).split(":")[0]
        to_eur_cases.append(entry)

    base = dict(DEFAULT_RATES)

    # EUR passthrough exercises round(x, 4) directly (half-even).
    for amt in (0.0, 0.1, 123.456789, -42.5, MAX_AMOUNT, 1.00005, 2.675):
        add_to_eur(amt, "EUR", base)

    # Every supported currency at default rates, positive and negative.
    for cur in SUPPORTED_CURRENCIES:
        add_to_eur(100.0, cur, base)
        add_to_eur(-99.99, cur, base)

    # Custom stored rates (as users override them in Settings).
    custom = dict(DEFAULT_RATES)
    custom.update({"USD": 1.0755, "RSD": 117.3})
    add_to_eur(217.5, "USD", custom)
    add_to_eur(11730.0, "RSD", custom)

    # A missing rate raises; it is never 1.0. No currency means EUR.
    add_to_eur(55.55, "XYZ", {"EUR": 1.0})
    add_to_eur(10000.0, "JPY", base)
    add_to_eur(55.55, "", base)

    # Invalid rates raise ValueError (zero / negative / null).
    add_to_eur(10.0, "USD", {"USD": 0})
    add_to_eur(10.0, "USD", {"USD": -1.2})
    add_to_eur(10.0, "USD", {"USD": None})
    # NOTE: NaN rates are guarded identically on both sides but are not
    # JSON-serialisable, so they are intentionally absent from fixtures;
    # sync_core.validate_fields rejects non-finite floats upstream.

    get_rates_cases: list[dict] = []

    def add_get_rates(settings: dict) -> None:
        get_rates_cases.append(
            {"settings": settings, "expect": get_rates(settings)}
        )

    add_get_rates({})
    add_get_rates({"currency_rates": {}})  # empty dict -> legacy branch
    add_get_rates({"currency_rates": {"USD": 1.05, "CHF": 0.9}})
    add_get_rates({"currency_rates": {"USD": "bad", "GBP": 0, "RON": -2}})  # filtered
    add_get_rates({"currency_rates": {"EUR": 2.0}})  # EUR forced back to 1.0
    add_get_rates({"exchange_rate": 118.5})  # legacy single-rate override
    add_get_rates(
        {"currency_rates": {"RSD": 117.7}, "exchange_rate": 999}
    )  # new-style wins

    # ── Phase-1 slice: canonical loan math (pure functions, no DB) ──────────
    annuity_cases: list[dict] = []
    for principal, rate, term in [
        (10000.0, 0.0, 12),
        (0.0, 5.0, 12),
        (-500.0, 5.9, 24),
        (15000.0, 5.9, 36),
        (250000.0, 3.99, 120),
        (8000.0, 24.0, 6),
        (100.0, 0.1, 3),
        (12345.67, 7.25, 60),
    ]:
        annuity_cases.append({
            "principal": principal,
            "annual_rate_pct": rate,
            "term_months": term,
            "expect": annuity_payment(principal, rate, term),
        })

    scenario_cases: list[dict] = []
    for p, rt, t, extra in [
        (10000.0, 5.9, 36, 0.0),
        (10000.0, 5.9, 36, 100.0),
        (1200.0, 0.0, 12, 50.0),      # zero-rate branch
        (10000.0, 1200.0, 36, 10.0),  # payment <= interest-only guard
        (100.0, 0.0, 1, 200.0),       # overpayment clamp (interest_saved=0)
        (25000.0, 2.49, 84, 250.0),
    ]:
        scenario_cases.append({
            "principal_eur": p,
            "annual_rate_pct": rt,
            "term_months": t,
            "extra_monthly_eur": extra,
            "expect": loan_scenario(p, rt, t, extra),
        })

    # ── Canonical virtual unallocated-funds invariant (FIN-01) ──────────────
    # Seeded REAL database (throwaway location set before import); expected
    # values come from services.finance_queries.unallocated_breakdown itself.
    from datetime import date  # noqa: E402

    import db  # noqa: E402
    import services.commands as cmds  # noqa: E402
    import services.finance_queries as fq  # noqa: E402

    db.init_db()

    def _seed_invariant_user(username: str) -> tuple[int, dict]:
        uid = db.create_user(username, f"{username}@example.com", "x", username)
        db.add_income(uid, {"date": date(2026, 1, 1), "source": "Salary",
                            "income_type": "Salary", "actual": 1000.005,
                            "actual_eur": 1000.005})
        db.add_income(uid, {"date": date(2026, 1, 2), "source": "Side",
                            "income_type": "Freelance", "actual": 1000.005,
                            "actual_eur": 1000.005})
        db.add_income(uid, {"date": date(2026, 1, 3), "source": "Gift",
                            "income_type": "Other", "actual": 500.01,
                            "actual_eur": 500.01})  # sum -> cents quantize case
        for amt in (12.5, 33.33, 107.8949):
            db.add_expense(uid, {"date": date(2026, 1, 10), "amount": amt,
                                 "currency": "EUR", "amount_eur": amt,
                                 "category": "Groceries", "description": "x"})
        db.add_loan(uid, {"name": "Car", "principal": 5000.0,
                          "principal_eur": 5000.0, "annual_rate": 4.9,
                          "term_months": 36})
        cmds.deposit_to_goal(uid, "Emergency", 400.0)
        inputs = {
            "income": [
                {"actual_eur": row["actual_eur"]}
                for row in db.get_income(uid).to_dict("records")],
            "expenses": [{"amount_eur": row["amount_eur"]}
                         for row in db.get_expenses(uid).to_dict("records")],
            "savings": [{"deposited_eur": row["deposited_eur"]}
                        for row in db.get_savings(uid).to_dict("records")],
            "accounts": [],
            "loans": [{"principal_eur": row["principal_eur"]}
                      for row in db.get_loans(uid).to_dict("records")],
            "holdings": [],
        }
        return uid, {"inputs": inputs,
                     "expect": fq.unallocated_breakdown(uid)}

    invariant_cases = []
    _, populated = _seed_invariant_user("golden_populated")
    invariant_cases.append(populated)
    empty_uid = db.create_user("golden_empty", "golden2@example.com", "x", "E")
    invariant_cases.append({
        "inputs": {"income": [], "expenses": [], "savings": [],
                   "accounts": [], "loans": [], "holdings": []},
        "expect": fq.unallocated_breakdown(empty_uid),
    })

    # ── Period helpers (pure; today-relative branches excluded on purpose) ──
    period_cases: list[dict] = []

    def add_month(arg):
        entry = {"kind": "month_bounds", "arg": arg}
        try:
            first, nxt = fq.month_bounds(arg)
            entry["expect"] = [first.isoformat(), nxt.isoformat()]
        except ValueError as exc:
            entry["expect_error_prefix"] = str(exc).split(":")[0]
        period_cases.append(entry)

    def add_parse(arg):
        entry = {"kind": "parse_date", "arg": arg}
        try:
            entry["expect"] = fq.parse_date(arg).isoformat()
        except ValueError as exc:
            entry["expect_error_prefix"] = str(exc).split(":")[0]
        period_cases.append(entry)

    for m in ("2026-08", "2026-12", "2024-02", "2023-02", "2026-1", "  2026-07 ",
              "1999-11", "2100-06"):
        add_month(m)
    add_month("2026-13")   # invalid month -> error
    add_month("Aug-2026")  # wrong format -> error
    for d in ("2026-08-22", "2024-02-29", " 2026-01-05 ", "2026-1-9"):
        add_parse(d)
    add_parse("2026-02-30")   # impossible date -> error
    add_parse("22/08/2026")   # wrong format -> error

    # ── Portfolio sells: FIFO consumption + realized-gain legs (#15) ─────────
    from services.portfolio_commands import sell_holding_units  # noqa: E402

    def _snapshot_portfolio(uid: int, hid: str, ref: str | None = None) -> dict:
        lots = [{
            "quantity": float(l.quantity),
            "cost_total": float(l.cost_total),
            "cost_eur": float(l.cost_eur),
        } for l in db.get_holding_lots(uid, hid).itertuples(index=False)]
        holdings = db.get_holdings(uid)
        hrow = None
        if not holdings.empty:
            hr = holdings[holdings["id"] == hid]
            if not hr.empty:
                r0 = hr.iloc[0].to_dict()
                hrow = {"quantity": float(r0["quantity"]),
                        "cost_total": float(r0["cost_total"]),
                        "cost_eur": float(r0["cost_eur"])}
        incomes = [{"actual_eur": float(row["actual_eur"]),
                    "budgeted_eur": float(row["budgeted_eur"])}
                   for row in db.get_income(uid).to_dict("records")
                   if str(row.get("source")) == "Investment sale"
                   and (ref is None
                        or str(row.get("settlement_ref")) == ref)]
        return {"lots_after": lots, "holding_after": hrow,
                "sale_income_rows": incomes}

    pf_uid = db.create_user("golden_pf", "goldenpf@example.com", "x", "PF")
    fx = 1.04  # of the sale day; the buys had 1.1111
    db.save_settings(pf_uid, {"tax_model": {"country": "DE"}, "currency_rates": {"USD": fx}})
    hid = db.add_holding(pf_uid, {
        "symbol": "msft", "name": "Microsoft", "quantity": 10.0,
        "currency": "USD", "cost_total": 2000.0, "cost_eur": 1800.0,
        "last_price": 0.0})
    for ld, q_, ct, ce in [
        (date(2025, 1, 15), 3.0, 600.0, 540.0),
        (date(2025, 6, 1), 4.0, 800.0, 720.0),
        (date(2025, 9, 30), 3.0, 600.0, 540.0),
    ]:
        db.add_holding_lot(pf_uid, hid, {"lot_date": ld, "quantity": q_,
                                         "cost_total": ct, "cost_eur": ce})

    portfolio_cases = []

    # Sale 1: partial cross-lot FIFO (consumes lot1 fully + part of lot2).
    ref1 = "sell:" + str(hid) + ":2026-01-15:4.5:250.0"
    sell_holding_units(pf_uid, hid, 4.5, 250.0, sell_date=date(2026, 1, 15))
    snap1 = _snapshot_portfolio(pf_uid, hid, ref1)
    portfolio_cases.append({
        "kind": "partial",
        "input": {
            "holding": {"quantity": 10.0, "cost_total": 2000.0,
                        "cost_eur": 1800.0},
            "lots": [
                {"quantity": 3.0, "cost_total": 600.0, "cost_eur": 540.0},
                {"quantity": 4.0, "cost_total": 800.0, "cost_eur": 720.0},
                {"quantity": 3.0, "cost_total": 600.0, "cost_eur": 540.0},
            ],
            "qty": 4.5, "price": 250.0, "fx": fx,
            # NOTE: pinned ACTUAL behaviour — saving {"country":"DE"} alone
            # does not materialise the DE preset rate (get_tax_model merges
            # only stored keys over the 'none' preset), so the effective
            # default rate here is 0.0.
            "tax_rate": 0.0,
        },
        "expect": snap1,
    })

    # Sale 2: explicit tax rate -> real tax leg (exercises _q2 ROUND_HALF_UP:
    # (520 / 1.04 - 360) * 0.26375 = 36.925 -> 36.93).
    ref2 = "sell:" + str(hid) + ":2026-01-20:2.0:260.0"
    sell_holding_units(pf_uid, hid, 2.0, 260.0, sell_date=date(2026, 1, 20),
                       tax_rate=0.26375)
    snap2 = _snapshot_portfolio(pf_uid, hid, ref2)
    portfolio_cases.append({
        "kind": "explicit_rate",
        "input": {
            "holding": {"quantity": 5.5, "cost_total": 1100.0,
                        "cost_eur": 990.0},
            "lots": [
                {"quantity": 2.5, "cost_total": 500.0, "cost_eur": 450.0},
                {"quantity": 3.0, "cost_total": 600.0, "cost_eur": 540.0},
            ],
            "qty": 2.0, "price": 260.0, "fx": fx, "tax_rate": 0.26375,
        },
        "expect": snap2,
    })

    # Sale 2: oversell must raise.
    oversell_prefix = ""
    try:
        sell_holding_units(pf_uid, hid, 999.0, 250.0,
                           sell_date=date(2026, 1, 16))
    except Exception as exc:
        oversell_prefix = str(exc).split("-")[0].strip()
    portfolio_cases.append({
        "kind": "oversell_error",
        "input": {"holding": {"quantity": 5.5, "cost_total": 1100.0,
                              "cost_eur": 990.0},
                  "lots": [], "qty": 999.0, "price": 250.0, "fx": fx,
                  "tax_rate": 0.26375},
        "expect_error_prefix": oversell_prefix,
    })

    # ── Monthly aggregation: get_expense_summary (ledger header math) ────────
    def _iso_expect(obj):
        if isinstance(obj, date):
            return obj.isoformat()
        if isinstance(obj, tuple):
            return [_iso_expect(v) for v in obj]
        if isinstance(obj, list):
            return [_iso_expect(v) for v in obj]
        if isinstance(obj, dict):
            return {k: _iso_expect(v) for k, v in obj.items()}
        return obj

    sum_uid = db.create_user("golden_sum", "goldensum@example.com", "x", "S")
    db.save_settings(sum_uid, {"fun_money": 25.5, "monthly_budget": 1200})
    # Category-level row is OVERRIDDEN by the Fresh sub-row (effective-budget
    # semantics); Fun stands alone; nothing exists for 2026-02.
    for yy, mm, cat, sub, val in [
        (2026, 1, "Groceries", "", 200.0),
        (2026, 1, "Groceries", "Fresh", 80.0),
        (2026, 1, "Fun", "", 60.0),
    ]:
        db.add_budget(sum_uid, {"year": yy, "month": mm, "category": cat,
                                "subcategory": sub, "budgeted_eur": val})
    for dd, amt, cat in [
        ((2026, 1, 10), 12.5, "Groceries"),
        ((2026, 1, 12), 33.33, "Groceries"),
        ((2026, 1, 15), 40.0, "Dining"),
        ((2026, 1, 21), 20.0, "Fun"),
        ((2026, 2, 5), 99.99, "Groceries"),
    ]:
        db.add_expense(sum_uid, {"date": date(*dd), "amount": amt,
                                 "currency": "EUR", "amount_eur": amt,
                                 "category": cat, "description": "x"})
    for dd, amt in [((2026, 1, 1), 1000.0), ((2026, 1, 20), 500.25),
                    ((2026, 2, 1), 250.0)]:
        db.add_income(sum_uid, {"date": date(*dd), "source": "Job",
                                "income_type": "Salary", "actual": amt,
                                "actual_eur": amt})

    def _summary_inputs(uid: int) -> dict:
        exps = [{"date": r["date"].isoformat(),
                 "amount_eur": float(r["amount_eur"]),
                 "category": str(r["category"] or "")}
                for r in db.get_expenses(uid).to_dict("records")]
        incs = [{"date": r["date"].isoformat(),
                 "actual_eur": float(r["actual_eur"])}
                for r in db.get_income(uid).to_dict("records")]
        buds = [{"year": int(r["year"]), "month": int(r["month"]),
                 "category": str(r["category"] or ""),
                 "subcategory": str(r["subcategory"] or ""),
                 "budgeted_eur": float(r["budgeted_eur"] or 0)}
                for r in db.get_budgets(uid).to_dict("records")]
        st = db.get_settings(uid) or {}
        return {
            "expenses": exps, "income": incs, "budgets": buds,
            "settings": {"fun_money": float(st.get("fun_money") or 0),
                         "monthly_budget": float(st.get("monthly_budget") or 0)},
        }

    summary_cases = []
    for uid_s, label_m in [(sum_uid, None), (sum_uid, "2026-02"),
                           (empty_uid, "2026-01")]:
        m_arg = label_m or "2026-01"
        summary_cases.append({
            "month": m_arg,
            "inputs": _summary_inputs(uid_s),
            "expect": _iso_expect(fq.get_expense_summary(uid_s, m_arg)),
        })
    # Without an overall budget only the budgeted categories count.
    db.save_settings(sum_uid, {"monthly_budget": 0})
    summary_cases.append({
        "month": "2026-01",
        "inputs": _summary_inputs(sum_uid),
        "expect": _iso_expect(fq.get_expense_summary(sum_uid, "2026-01")),
    })

    return {
        "meta": {
            "generator": "tools/golden_gen.py",
            "sources": [
                "domain/money.py",
                "finance.py::annuity_payment",
                "services/finance_queries.py::loan_scenario",
                "services/finance_queries.py::unallocated_breakdown (seeded DB)",
                "services/finance_queries.py::month_bounds/parse_date",
                "services/finance_queries.py::get_expense_summary",
            ],
            "rounding": "CPython round(x, n) -- correctly rounded, ties-to-even",
            "note": "TS mirror: mobile/core must match cent-exact",
        },
        "constants": {
            "supported_currencies": SUPPORTED_CURRENCIES,
            "default_rates": DEFAULT_RATES,
            "max_amount": MAX_AMOUNT,
        },
        "cases": {
            "to_eur": to_eur_cases,
            "get_rates": get_rates_cases,
            "annuity_payment": annuity_cases,
            "loan_scenario": scenario_cases,
            "unallocated": invariant_cases,
            "periods": period_cases,
            "portfolio_sells": portfolio_cases,
            "expense_summary": summary_cases,
        },
    }


def render() -> str:
    return (
        json.dumps(build_document(), indent=2, sort_keys=True, ensure_ascii=True)
        + "\n"
    )


def main() -> int:
    rendered = render()
    if "--check" in sys.argv[1:]:
        if not OUT_PATH.exists():
            print(f"MISSING: {OUT_PATH.relative_to(ROOT)} (run golden_gen.py)")
            return 1
        current = OUT_PATH.read_text(encoding="utf-8")
        if current == rendered:
            print(f"OK: {OUT_PATH.relative_to(ROOT)} matches current engine")
            return 0
        print(f"DRIFT: {OUT_PATH.relative_to(ROOT)} differs from current engine")
        return 1
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(rendered, encoding="utf-8", newline="\n")
    doc = json.loads(rendered)
    n = len(doc["cases"]["to_eur"]) + len(doc["cases"]["get_rates"])
    print(f"WROTE {OUT_PATH.relative_to(ROOT)} ({n} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
