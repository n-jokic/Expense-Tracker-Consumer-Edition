/**
 * Golden-parity runner for the TS currency engine.
 *
 * Zero dependencies: run with
 *   node --experimental-strip-types mobile/core/test/money.golden.test.ts
 * Exits non-zero listing every divergent case. Consumes the fixtures the
 * Python side generates (tools/golden_gen.py -> protocol/golden/money.json).
 */
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { DEFAULT_RATES, MAX_AMOUNT, SUPPORTED_CURRENCIES, getRates, toEur } from "../src/money.ts";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "..", "..", "..");
const fixturePath = join(repoRoot, "protocol", "golden", "money.json");
const fx = JSON.parse(readFileSync(fixturePath, "utf8"));

const fails: string[] = [];
let pass = 0;

function check(name: string, ok: boolean, detail: string): void {
  if (ok) pass++;
  else fails.push(`${name}: ${detail}`);
}

// -- constants (order-insensitive) -------------------------------------------
const canon0 = (v: unknown): string =>
  JSON.stringify(v, (_k, val: unknown) =>
    val && typeof val === "object" && !Array.isArray(val)
      ? Object.fromEntries(Object.entries(val as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : 1)))
      : val);
check("constants.max_amount", MAX_AMOUNT === fx.constants.max_amount,
  `got ${MAX_AMOUNT}, want ${fx.constants.max_amount}`);
check("constants.default_rates",
  canon0(DEFAULT_RATES) === canon0(fx.constants.default_rates),
  "default rates differ");
check("constants.supported_currencies",
  canon0(SUPPORTED_CURRENCIES) === canon0(fx.constants.supported_currencies),
  "currency symbols differ");

// -- to_eur ------------------------------------------------------------------
for (const c of fx.cases.to_eur as Array<{
  amount: number; currency: string; rates: Record<string, unknown>;
  expect?: number; expect_error_prefix?: string;
}>) {
  const label = `to_eur(${c.amount}, ${c.currency})`;
  try {
    const got = toEur(c.amount, c.currency, c.rates ?? {});
    if (c.expect_error_prefix !== undefined) {
      check(label, false, `expected error ${c.expect_error_prefix}, got ${got}`);
    } else if (got !== c.expect) {
      check(label, false, `got ${got}, want ${c.expect}`);
    } else {
      pass++;
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (c.expect_error_prefix !== undefined && msg.startsWith(c.expect_error_prefix)) pass++;
    else check(label, false, `unexpected error: ${msg}`);
  }
}

// -- get_rates (order-insensitive deep compare) ------------------------------
const canon = (v: unknown): string =>
  JSON.stringify(v, (_k, val: unknown) =>
    val && typeof val === "object" && !Array.isArray(val)
      ? Object.fromEntries(Object.entries(val as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : 1)))
      : val);

for (const c of fx.cases.get_rates as Array<{ settings: Record<string, unknown>; expect: Record<string, number> }>) {
  const label = `get_rates(${JSON.stringify(c.settings)})`;
  try {
    const got = getRates(c.settings);
    check(label, canon(got) === canon(c.expect),
      `got ${canon(got)}, want ${canon(c.expect)}`);
  } catch (e) {
    check(label, false, `unexpected error: ${e instanceof Error ? e.message : String(e)}`);
  }
}

// -- annuity_payment ---------------------------------------------------------
import { annuityPayment } from "../src/finance.ts";

for (const c of fx.cases.annuity_payment as Array<{
  principal: number; annual_rate_pct: number; term_months: number; expect: number;
}>) {
  const label = `annuity_payment(${c.principal}, ${c.annual_rate_pct}, ${c.term_months})`;
  const got = annuityPayment(c.principal, c.annual_rate_pct, c.term_months);
  check(label, got === c.expect, `got ${got}, want ${c.expect}`);
}

// -- unallocated invariant (seeded-DB fixtures) ------------------------------
import { unallocatedBreakdown } from "../src/invariant.ts";

for (const c of fx.cases.unallocated as Array<{
  inputs: Parameters<typeof unallocatedBreakdown>[0];
  expect: Record<string, number>;
}>) {
  const label = "unallocated(" + c.inputs.income.length + " incomes)" + ":";
  try {
    const got = unallocatedBreakdown(c.inputs);
    let ok = true;
    let detail = "";
    for (const k of Object.keys(c.expect)) {
      if (got[k] !== c.expect[k]) {
        ok = false;
        detail += " " + k + ": got " + got[k] + ", want " + c.expect[k] + ";";
      }
    }
    check(label, ok, detail || "ok");
  } catch (e) {
    check(label, false, e instanceof Error ? e.message : String(e));
  }
}

// -- period helpers ----------------------------------------------------------
import { monthBounds, parseDate } from "../src/periods.ts";

for (const c of fx.cases.periods as Array<{
  kind: "month_bounds" | "parse_date";
  arg: string | null;
  expect?: unknown;
  expect_error_prefix?: string;
}>) {
  const label = c.kind + "(" + JSON.stringify(c.arg) + ")";
  try {
    if (c.kind === "month_bounds") {
      const r = monthBounds(c.arg as string | null);
      const arr = [r.start, r.end];
      check(label, JSON.stringify(arr) === JSON.stringify(c.expect),
        `got ${JSON.stringify(arr)}, want ${JSON.stringify(c.expect)}`);
    } else {
      const got = parseDate(c.arg as string | null);
      check(label, got === c.expect, `got ${got}, want ${c.expect}`);
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (c.expect_error_prefix !== undefined && msg.startsWith(c.expect_error_prefix)) pass++;
    else check(label, false, `unexpected error: ${msg}`);
  }
}

// -- portfolio sells (FIFO + tax legs, seeded-command fixtures) --------------
import { fifoSell } from "../src/portfolio.ts";

for (const c of fx.cases.portfolio_sells as Array<{
  kind: string;
  input: {
    holding: { quantity: number; cost_total: number; cost_eur: number };
    lots: Array<{ quantity: number; cost_total: number; cost_eur: number }>;
    qty: number; price: number; fx: number; tax_rate: number;
  };
  expect?: {
    lots_after: Array<{ quantity: number; cost_total: number; cost_eur: number }>;
    holding_after: { quantity: number; cost_total: number; cost_eur: number } | null;
    sale_income_rows: Array<{ actual_eur: number; budgeted_eur: number }>;
  };
  expect_error_prefix?: string;
}>) {
  const label = "portfolio_sell[" + c.kind + "]";
  try {
    const r = fifoSell(c.input.holding, c.input.lots, c.input.qty,
      c.input.price, c.input.fx, c.input.tax_rate);
    if (c.expect_error_prefix !== undefined) {
      check(label, false, `expected error, got ${JSON.stringify(r.saleLeg)}`);
      continue;
    }
    const want = c.expect!;
    let ok = true;
    let detail = "";
    const cmpLots = canon(r.lotsAfter) === canon(want.lots_after);
    const cmpHolding = canon(r.holdingAfter) === canon(want.holding_after);
    const cmpLeg = want.sale_income_rows.length === 1 &&
      r.saleLeg.actual_eur === want.sale_income_rows[0].actual_eur &&
      r.saleLeg.budgeted_eur === want.sale_income_rows[0].budgeted_eur;
    if (!cmpLots) { ok = false; detail += ` lots ${JSON.stringify(r.lotsAfter)} vs ${JSON.stringify(want.lots_after)};`; }
    if (!cmpHolding) { ok = false; detail += ` holding ${JSON.stringify(r.holdingAfter)} vs ${JSON.stringify(want.holding_after)};`; }
    if (!cmpLeg) { ok = false; detail += ` leg ${r.saleLeg.actual_eur} vs ${want.sale_income_rows[0]?.actual_eur};`; }
    check(label, ok, detail || "ok");
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (c.expect_error_prefix !== undefined && msg.startsWith(c.expect_error_prefix)) pass++;
    else check(label, false, `unexpected error: ${msg}`);
  }
}

// -- monthly expense summary -------------------------------------------------
import { expenseSummary } from "../src/summary.ts";

for (const c of fx.cases.expense_summary as Array<{
  month: string;
  inputs: Parameters<typeof expenseSummary>[0];
  expect: Record<string, unknown>;
}>) {
  const label = "expense_summary[" + c.month + "]";
  const got = expenseSummary(c.inputs, c.month);
  const want = c.expect as Record<string, unknown>;
  let ok = true;
  let detail = "";
  for (const k of Object.keys(want)) {
    const g = (got as unknown as Record<string, unknown>)[k];
    const w = want[k];
    if (typeof w === "number" ? g !== w : canon(g) !== canon(w)) {
      ok = false;
      detail += " " + k + ": " + JSON.stringify(g) + " vs " + JSON.stringify(w) + ";";
    }
  }
  check(label, ok, detail || "ok");
}

// -- loan_scenario -----------------------------------------------------------
import { loanScenario } from "../src/finance.ts";

for (const c of fx.cases.loan_scenario as Array<{
  principal_eur: number; annual_rate_pct: number; term_months: number;
  extra_monthly_eur: number; expect: Record<string, unknown>;
}>) {
  const label = `loan_scenario(${c.principal_eur}, ${c.annual_rate_pct}, ${c.term_months}, +${c.extra_monthly_eur})`;
  const got = loanScenario(c.principal_eur, c.annual_rate_pct, c.term_months, c.extra_monthly_eur);
  const want = c.expect;
  const gotKeys = Object.keys(got).sort().join(",");
  const wantKeys = Object.keys(want).sort().join(",");
  if (gotKeys !== wantKeys) {
    check(label, false, `key mismatch: got [${gotKeys}] want [${wantKeys}]`);
    continue;
  }
  let ok = true;
  let detail = "";
  for (const k of Object.keys(want)) {
    const g = (got as Record<string, unknown>)[k];
    const w = want[k];
    const same = typeof w === "number" ? g === w : JSON.stringify(g) === JSON.stringify(w);
    if (!same) {
      ok = false;
      detail += ` ${k}: got ${g}, want ${w};`;
    }
  }
  check(label, ok, detail || "ok");
}

if (fails.length > 0) {
  console.error(`GOLDEN PARITY FAILED (${fails.length} of ${pass + fails.length} checks):`);
  for (const f of fails) console.error("  - " + f);
  process.exit(1);
}
console.log(`GOLDEN PARITY OK: ${pass} checks match domain/money.py`);
