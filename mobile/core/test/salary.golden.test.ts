/** Salary-cycle goldens: protocol/golden/salary.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/salary.json"), "utf-8"));

import { computeSalaryCycle } from "../src/periods.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.cases) {
  const r = computeSalaryCycle(c.today, c.salary_day, c.latest);
  check("cycle " + c.label, r.start === c.start && r.end === c.end,
    JSON.stringify(r));
}

if (failures.length) {
  console.error("SALARY CYCLE PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("SALARY CYCLE PARITY OK: " + pass + " checks");
