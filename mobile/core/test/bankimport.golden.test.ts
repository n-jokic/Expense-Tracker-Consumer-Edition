/** Bank-import goldens: protocol/golden/bankimport.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/bankimport.json"), "utf-8"));

import { categorizeExpense, detectBankFormat } from "../src/bankImport.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.categorize) {
  const [cat, sub] = categorizeExpense(c.description);
  check("[" + c.description + "]", cat === c.category && sub === c.subcategory, cat + "/" + sub);
}
for (const f of fx.formats) {
  const got = detectBankFormat(f.columns);
  check("format " + f.label, got === f.detected, got);
}

if (failures.length) {
  console.error("BANKIMPORT PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("BANKIMPORT PARITY OK: " + pass + " checks");
