/**
 * Ask T0 goldens: replays ai/router.py behavior captured in
 * protocol/golden/ask.json (tools/ask_fixtures.py).
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fixturePath = join(here, "..", "..", "..", "protocol", "golden", "ask.json");
const fx = JSON.parse(readFileSync(fixturePath, "utf-8"));

import { fastRoute, repairMissingDates } from "../src/ask.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

const TODAY = new Date(2025, 5, 15);   // June 15 2025 (month is 0-based)
const JANUARY = new Date(2025, 0, 10);

for (const c of fx.cases) {
  const tool = fastRoute(c.q);
  check(`route: ${c.q}`, tool === c.tool, `got ${tool} want ${c.tool}`);
  if (c.tool === null || tool === null) continue;
  const seed = (() => {
    if (c.q.includes("how much do I spend on coffee")) return { year: "2025", month: "3" };
    if (c.q.includes("can i afford")) return { purchase_eur: "50,00" };
    return {};
  })();
  const { args, ambiguous } = repairMissingDates(c.tool, seed, c.q, TODAY);
  for (const [k, v] of Object.entries(c.args)) {
    check(`args ${k} for: ${c.q}`, Number(args[k]) === Number(v), `got ${String(args[k])} want ${String(v)}`);
  }
  check(`ambiguous for: ${c.q}`, ambiguous === c.ambiguous, String(ambiguous));
  if (c.january_args) {
    const jan = repairMissingDates(c.tool, seed, c.q, JANUARY);
    check(`january wrap for: ${c.q}`,
      Number(jan.args.year) === Number(c.january_args.year) &&
      Number(jan.args.month) === Number(c.january_args.month),
      JSON.stringify(jan.args));
  }
}

if (failures.length) {
  console.error(`ASK PARITY FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`ASK PARITY OK: ${pass} checks against protocol/golden/ask.json`);
