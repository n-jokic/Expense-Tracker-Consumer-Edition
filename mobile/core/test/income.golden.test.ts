/**
 * Income template dedup goldens (protocol/golden/income.json).
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/income.json"), "utf-8"));

import { incomeSettlementRef, unloggedIncomeTemplates } from "../src/income.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

check("ref format", incomeSettlementRef("t1", 2026, 6) === fx.ref_example);

const got = unloggedIncomeTemplates(
  fx.templates, fx.income_rows,
  Number(fx.today.slice(0, 4)), Number(fx.today.slice(5, 7)));
check("unlogged ids match", JSON.stringify(got) === JSON.stringify(fx.unlogged_ids),
  JSON.stringify(got));

// explicit semantic pins:
check("id-match counts logged", !got.includes("t1"));
check("inactive excluded", !got.includes("t3"));
check("amount-mismatch fallback does NOT log", got.includes("t2"));

if (failures.length) {
  console.error(`INCOME PARITY FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`INCOME PARITY OK: ${pass} checks against protocol/golden/income.json`);
