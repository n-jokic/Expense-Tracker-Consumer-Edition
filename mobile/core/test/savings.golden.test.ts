/** Savings-goal FIN-04 goldens: protocol/golden/savings.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/savings.json"), "utf-8"));

import { goalBalanceTimeline, type GoalEventRow } from "../src/savingsGoal.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.cases) {
  const raw = c.rows as Array<[string | null, number, number]>;
  const rows: GoalEventRow[] = raw.map(([d, dep, rt]) => ({ date: d, deposited_eur: dep, interest_rate: rt }));
  const r = goalBalanceTimeline(rows, c.asof);
  const okP = Math.abs(r.postedBalanceEur - c.posted) < 1e-9;
  const okA = Math.abs(r.accruedInterestEur - c.accrued) < 1e-9;
  const okT = Math.abs(r.totalValueEur - c.total) < 1e-9;
  check(c.label, okP && okA && okT,
    JSON.stringify({ p: r.postedBalanceEur, a: r.accruedInterestEur, t: r.totalValueEur }));
}

if (failures.length) {
  console.error("SAVINGS TIMELINE PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("SAVINGS TIMELINE PARITY OK: " + pass + " checks");
