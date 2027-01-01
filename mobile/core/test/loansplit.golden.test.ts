/** Payment-split goldens: protocol/golden/loansplit.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/loansplit.json"), "utf-8"));

import { calculateEarlyRepaymentSurcharge, deriveHourlyRate, loanPaymentSplit, type LoanPaymentRow } from "../src/loans.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.splits) {
  const hist: LoanPaymentRow[] = c.label === "with_surcharge" || c.label === "payoff_shot" || c.label.endsWith("before_due_day") ? [] : [
    { date: "2026-02-10", amount_eur: 438.71, surcharge_eur: 0 },
    { date: "2026-03-10", amount_eur: 438.71, surcharge_eur: 0 },
  ];
  let principal = 10000, rate = 5, term = 24, sd = "2026-01-10", pdy = 10, pdate = "2026-06-10", amt = 438.71, sc = 0;
  if (c.label === "with_surcharge") { principal = 5000; rate = 7.9; term = 12; sd = "2026-01-05"; pdy = 5; pdate = "2026-06-05"; amt = 300; sc = 50; }
  else if (c.label === "payoff_shot") { principal = 1000; rate = 5; term = 12; sd = "2026-01-10"; pdy = 10; pdate = "2026-06-10"; amt = 1100; sc = 0; }
  else if (c.label === "partial_tiny") { principal = 9000; rate = 5; term = 24; sd = "2026-01-10"; pdy = 10; pdate = "2026-06-10"; amt = 10; sc = 0; }
  else if (c.label.endsWith("before_due_day")) { principal = 1000; term = 12; pdate = "2026-02-05"; amt = c.label === "payoff_before_due_day" ? 1004.17 : 1000; }
  const s2 = loanPaymentSplit(principal, rate, term, sd, pdy, hist, pdate, amt, sc);
  const ok = Math.abs(s2.balanceBefore - c.balance_before) < 1e-9 &&
    Math.abs(s2.availableEur - c.available_eur) < 1e-9 &&
    Math.abs(s2.principalEur - c.principal_eur) < 1e-9 &&
    Math.abs(s2.interestEur - c.interest_eur) < 1e-9 &&
    Math.abs(s2.surchargeEur - c.surcharge_eur) < 1e-9 &&
    s2.paysOff === c.pays_off;
  check("split " + c.label, ok, JSON.stringify(s2));
}
for (const s2 of fx.surcharges) {
  const m: Record<string, [number, string, number]> = { percent: [200, "percent", 1.5], fixed: [200, "fixed", 7], negative_clamp_amount: [-50, "percent", 10], negative_clamp_value: [200, "fixed", -3] };
  const inp = m[s2.label];
  const got = calculateEarlyRepaymentSurcharge(inp[0], inp[1], inp[2]);
  check("surcharge " + s2.label, Math.abs(got - s2.surcharge) < 1e-9, String(got));
}
check("hourly income", Math.abs(deriveHourlyRate([
  { income_type: "Hourly", hours: 10, actual_eur: 250 },
  { income_type: "Hourly", hours: 5, actual_eur: 100 },
  { income_type: "Salary", hours: null, actual_eur: 3000 },
  { income_type: "Hourly", hours: 0, actual_eur: 99 },
], 1600).rate - fx.hourly.rate_income) < 1e-9 && deriveHourlyRate([{ income_type: "Hourly", hours: 10, actual_eur: 250 }, { income_type: "Hourly", hours: 5, actual_eur: 100 }, { income_type: "Salary" }, { income_type: "Hourly", hours: 0, actual_eur: 99 }], 1600).source === fx.hourly.source_income);
check("hourly salary fallback", Math.abs(deriveHourlyRate([], 1600).rate - fx.hourly.rate_salary) < 1e-9);
check("hourly none", deriveHourlyRate([], 0).source === fx.hourly.source_none);

if (failures.length) {
  console.error("SPLIT PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("SPLIT PARITY OK: " + pass + " checks");
