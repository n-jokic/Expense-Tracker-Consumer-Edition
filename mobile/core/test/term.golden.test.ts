/** Term-deposit FIN-05 goldens: protocol/golden/terms.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/terms.json"), "utf-8"));

import { accruedValue, calculateTermPayout, compoundMonths, monthsBetween, maturityValue } from "../src/term.ts";
import type { TermPayoutInput } from "../src/term.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.months_between) {
  const got = monthsBetween(c.start, c.end);
  check("months_between " + c.label, got === c.months, String(got));
}
for (const c of fx.compound_months) {
  // generator stored only the value; recompute from its label map:
  const inputs: Record<string, [number, number, number]> = {
    twelve_mo: [1000, 3.65, 12], zero_rate: [1000, 0, 12],
    zero_months: [1000, 3.65, 0], rounding_edge: [100.005, 1, 6],
    big_amount: [12345.67, 2.75, 24] };
  const [amt, rt, mo] = inputs[c.label];
  check("compound_months " + c.label, Math.abs(compoundMonths(amt, rt, mo) - c.value) < 1e-9,
    String(compoundMonths(amt, rt, mo)));
}
for (const p of fx.payouts) {
  // rebuild kwargs from label (same table as tools/term_fixtures.py):
  let inp: TermPayoutInput;
  if (p.label === "kind_matured_on_day") inp = { amountEur: 1000, annualRatePct: 3.65, startDate: "2026-01-10", endDate: "2027-01-10", maturityDate: "2027-01-10", withdrawalKind: "matured" };
  else if (p.label === "kind_matured_after_mat") inp = { amountEur: 1500, annualRatePct: 2.5, startDate: "2026-01-10", endDate: "2027-03-15", maturityDate: "2027-01-10", withdrawalKind: "matured" };
  else if (p.label === "matured") inp = { amountEur: 1000, annualRatePct: 3.65, startDate: "2026-01-10", endDate: "2027-01-10", maturityDate: "2027-01-10" };
  else if (p.label === "matured_early_close") inp = { amountEur: 1000, annualRatePct: 3.65, startDate: "2026-01-10", endDate: "2026-09-01", maturityDate: "2027-01-10" };
  else if (p.label === "early_agreed_rate") inp = { amountEur: 2000, annualRatePct: 3.65, startDate: "2026-01-10", endDate: "2026-07-10", maturityDate: "2027-01-10", earlyAnnualRatePct: 1.0 };
  else if (p.label === "early_no_agreed_rate") inp = { amountEur: 2000, annualRatePct: 3.65, startDate: "2026-01-10", endDate: "2026-07-10", maturityDate: "2027-01-10" };
  else if (p.label === "no_dates") inp = { amountEur: 500, annualRatePct: 3.65, startDate: null, endDate: null };
  else inp = { amountEur: 800, annualRatePct: 3.65, startDate: "2026-06-10", endDate: "2026-03-01", maturityDate: "2027-06-10", earlyAnnualRatePct: 1.25 };
  const r = calculateTermPayout(inp);
  const ok = Math.abs(r.payoutEur - p.payout_eur) < 1e-9 &&
    Math.abs(r.interestEur - p.interest_eur) < 1e-9 &&
    Math.abs(r.rateApplied - p.rate_applied) < 1e-9 && r.kind === p.kind;
  check("payout " + p.label, ok, JSON.stringify(r));
}
check("accrued before start", Math.abs(accruedValue(1000, 3.65, "2026-01-10", "2025-12-01") - fx.accrued_value.before_start) < 1e-9);
check("accrued mid term", Math.abs(accruedValue(1000, 3.65, "2026-01-10", "2026-07-09") - fx.accrued_value.mid_term) < 1e-9);
check("maturity value direct", maturityValue(1000, 3.65, "2026-01-10", "2027-01-10") > 1030);

if (failures.length) {
  console.error("TERM PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("TERM PARITY OK: " + pass + " checks");
