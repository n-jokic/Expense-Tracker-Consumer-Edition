/** Auto-allocation planner goldens replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/autoalloc.json"), "utf-8"));

import { planAutoAllocation } from "../src/autoAlloc.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.cases) {
  const p = planAutoAllocation(c.income, [
  { type: "goal", ref: "Emergency", pct: 30 },
  { type: "loan", ref: "loan-1", pct: 20 },
  { type: "goal", ref: "Tiny", pct: 0.001 },
  ], c.pool);
  check(c.label + ": enabled/scaled", p.enabled === c.enabled && p.scaled === c.scaled &&
    Math.abs(p.scale - c.scale) < 1e-9 && Math.abs(p.requested - c.requested) < 1e-9,
    JSON.stringify({ s: p.scale, r: p.requested }));
  check(c.label + ": entries", p.entries.length === c.entries.length &&
    p.entries.every((e, i) => e.ref === c.entries[i].ref &&
      Math.abs(e.amountEur - c.entries[i].amount_eur) < 1e-9));
  check(c.label + ": skipped", p.skipped.length === c.skipped.length);
}

check("empty targets disabled", planAutoAllocation(500, [], 100).enabled === fx.empty_targets_enabled);

if (failures.length) {
  console.error("AUTOALLOC PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("AUTOALLOC PARITY OK: " + pass + " checks");
