/** Loan schedule goldens: protocol/golden/loans.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/loans.json"), "utf-8"));

import { firstDue, loanSchedule, nextDue, type LoanPaymentRow } from "../src/loans.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

const CASE_INPUTS: Record<string, { pr: number; rt: number; tm: number; sd: string; pdy: number; pays: Array<[string, number, number]> }> = {
  on_track: { pr: 10000, rt: 5, tm: 24, sd: "2026-01-10", pdy: 10, pays: [["2026-02-10", 438.71, 0], ["2026-03-10", 438.71, 0], ["2026-04-10", 438.71, 0], ["2026-05-10", 438.71, 0]] },
  missed_month: { pr: 10000, rt: 5, tm: 24, sd: "2026-01-10", pdy: 10, pays: [["2026-02-10", 438.71, 0], ["2026-04-10", 438.71, 0]] },
  surcharge_split: { pr: 5000, rt: 7.9, tm: 12, sd: "2026-01-05", pdy: 5, pays: [["2026-02-05", 435.42, 25], ["2026-03-05", 435.42, 0]] },
  early_payoff: { pr: 3000, rt: 4.5, tm: 12, sd: "2026-02-01", pdy: 1, pays: [["2026-03-01", 255.31, 0], ["2026-04-01", 2000, 0]] },
  zero_rate_ceil: { pr: 300, rt: 0, tm: 3, sd: "2026-01-15", pdy: 15, pays: [["2026-02-15", 100, 0]] },
  never_amortizes: { pr: 10000, rt: 60, tm: 120, sd: "2026-01-10", pdy: 10, pays: [] },
  first_due_roll: { pr: 1200, rt: 0, tm: 12, sd: "2026-01-31", pdy: 1, pays: [["2026-03-01", 100, 0], ["2026-04-01", 100, 0], ["2026-05-01", 100, 0], ["2026-06-01", 100, 0]] },
  future_payment_excluded: { pr: 6000, rt: 5, tm: 18, sd: "2026-01-20", pdy: 20, pays: [["2026-02-20", 341.75, 0], ["2026-12-20", 341.75, 0]] },
  new_loan: { pr: 5000, rt: 5, tm: 12, sd: "2026-06-15", pdy: 15, pays: [] },
  whole_cents: { pr: 5000, rt: 5, tm: 6, sd: "2026-01-15", pdy: 15, pays: [["2026-02-15", 845.53, 0], ["2026-03-15", 845.53, 0], ["2026-04-15", 845.53, 0]] },
  whole_cents_last: { pr: 1000, rt: 0, tm: 3, sd: "2026-03-15", pdy: 15, pays: [["2026-04-15", 333.33, 0], ["2026-05-15", 333.33, 0]] },
  due_day_open: { pr: 5000, rt: 5, tm: 12, sd: "2026-01-10", pdy: 10, pays: [["2026-02-10", 428.04, 0], ["2026-03-10", 428.04, 0], ["2026-04-10", 428.04, 0], ["2026-05-10", 428.04, 0]] },
  due_day_missed: { pr: 5000, rt: 5, tm: 12, sd: "2026-01-10", pdy: 10, pays: [["2026-02-10", 428.04, 0], ["2026-03-10", 428.04, 0], ["2026-04-10", 428.04, 0], ["2026-05-10", 428.04, 0]] },
  last_before_due_day: { pr: 5000, rt: 5, tm: 3, sd: "2026-01-10", pdy: 10, pays: [["2026-02-10", 1680.57, 0], ["2026-03-10", 1680.57, 0]] },
  half_cents_last: { pr: 60.51, rt: 0, tm: 6, sd: "2026-01-10", pdy: 10, pays: [["2026-02-10", 10.08, 0], ["2026-03-10", 10.08, 0], ["2026-04-10", 10.08, 0], ["2026-05-10", 10.08, 0], ["2026-06-10", 10.08, 0]] },
  start_on_payment_day: { pr: 5000, rt: 5, tm: 24, sd: "2026-12-01", pdy: 1, pays: [] },
};
for (const c of fx.schedules) {
  const inp = CASE_INPUTS[c.label];
  const rows: LoanPaymentRow[] = inp.pays.map(([d, amt, sc]) => ({ date: d, amount_eur: amt, surcharge_eur: sc }));
  const r = loanSchedule(inp.pr, inp.rt, inp.tm, inp.sd, inp.pdy, rows, c.asof);
  const e = c.result;
  const ok = Math.abs(r.remainingBalance - e.remaining_balance) < 1e-9 &&
    r.remainingMonths === e.remaining_months && r.payoffDate === e.payoff_date &&
    Math.abs(r.totalInterestPaid - e.total_interest_paid) < 1e-9 &&
    Math.abs(r.monthlyPayment - e.monthly_payment) < 1e-9 &&
    Math.abs(r.scheduledInterestPaid - e.scheduled_interest_paid) < 1e-9 &&
    Math.abs(r.totalSurchargePaid - e.total_surcharge_paid) < 1e-9 &&
    Math.abs(r.payoffAmount - e.payoff_amount) < 1e-9 &&
    Math.abs(r.nextPayment - e.next_payment) < 1e-9 &&
    Math.abs(r.nextPaymentInterest - e.next_payment_interest) < 1e-9 &&
    Math.abs(r.nextPaymentPrincipal - e.next_payment_principal) < 1e-9 &&
    Math.abs(r.totalCost - e.total_cost) < 1e-9 &&
    r.monthsPaid === e.months_paid;
  check(c.label, ok, JSON.stringify({ bal: r.remainingBalance, rem: r.remainingMonths, po: r.payoffDate }));
}
for (const d of fx.due_dates) {
  // rebuild start/day from label map:
  const m: Record<string, [string, number]> = { clamp_feb: ["2026-01-31", 31], roll_month: ["2026-01-31", 1], k_three: ["2026-03-15", 20], leap_year: ["2027-01-31", 30], same_day: ["2026-12-01", 1], same_day_clamped: ["2026-02-28", 31] };
  const [sd, pdy] = m[d.label];
  const okF = firstDue(sd, pdy) === d.first;
  const okN = nextDue(sd, pdy, d.k) === d.next;
  check("due " + d.label, okF && okN, firstDue(sd, pdy) + "/" + nextDue(sd, pdy, d.k));
}

if (failures.length) {
  console.error("LOAN PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("LOAN PARITY OK: " + pass + " checks");
