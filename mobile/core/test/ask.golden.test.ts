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
import type { Args } from "../src/ask.ts";
import { breakdownChart, merchantsChart, validateChartSpec } from "../src/charts.ts";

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
  const seed: Args = {};
  if (c.q.includes("how much do I spend on coffee")) {
    seed.year = "2025";
    seed.month = "3";
  } else if (c.q.includes("can i afford")) {
    seed.purchase_eur = "50,00";
  }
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

// -- chart validator: mirrors tests/test_ai_charts.py case matrix -------------
{
  const ROWS = [{ month: "2025-01", amount_eur: 10 }, { month: "2025-02", amount_eur: 20 }];
  const GOOD = { type: "line", title: "Spend", x: "month", y: "amount_eur" };
  const spec = validateChartSpec(GOOD, ROWS);
  check("chart: good spec normalized", spec !== null && spec.type === "line" &&
    spec.data.length === 2 && (spec.data[0] as Record<string, unknown>).amount_eur === 10);
  for (const kind of ["bar", "pie"]) {
    check(`chart: ${kind} allowed`, validateChartSpec({ ...GOOD, type: kind }, ROWS) !== null);
  }
  check("chart: scatter3d rejected", validateChartSpec({ ...GOOD, type: "scatter3d" }, ROWS) === null);
  check("chart: script tag type rejected", validateChartSpec({ ...GOOD, type: "<script>" }, ROWS) === null);
  check("chart: non-dict spec rejected", validateChartSpec("line", ROWS) === null);
  check("chart: null spec rejected", validateChartSpec(null, ROWS) === null);
  check("chart: unknown y field rejected", validateChartSpec({ ...GOOD, y: "nope" }, ROWS) === null);
  check("chart: expression x rejected", validateChartSpec({ ...GOOD, x: "a; DROP TABLE x" }, ROWS) === null);
  check("chart: dunder y rejected", validateChartSpec({ ...GOOD, y: "__import__" }, ROWS) === null);
  const brokenMissing = [{ month: "2025-01", nope: 1 }];
  check("chart: rows missing fields rejected", validateChartSpec(GOOD, brokenMissing) === null);
  const brokenStrY = [{ month: "m", amount_eur: "5" }];
  check("chart: string y rejected", validateChartSpec(GOOD, brokenStrY) === null);
  const brokenBoolY = [{ month: "m", amount_eur: true }];
  check("chart: bool y rejected", validateChartSpec(GOOD, brokenBoolY) === null);
  check("chart: empty rows rejected", validateChartSpec(GOOD, []) === null);
  const big = Array.from({ length: 61 }, (_, i) => ({ month: String(i), amount_eur: i }));
  check("chart: >60 rows rejected", validateChartSpec(GOOD, big) === null);
  const ok60 = big.slice(0, 60);
  check("chart: exactly 60 rows ok", validateChartSpec(GOOD, ok60) !== null);
  const longTitle = validateChartSpec(
    { ...GOOD, title: "x".repeat(500) + " <b>evil</b> {} \u0000" }, ROWS);
  check("chart: long dirty title cleaned+truncated",
    longTitle !== null && longTitle.title.length === 120 &&
    !longTitle.title.includes("<") && !longTitle.title.includes("{"));
  check("chart: non-string title falls back",
    (validateChartSpec({ ...GOOD, title: 42 }, ROWS) as { title: string }).title === "line chart");
  // builders
  const pie = breakdownChart({ Groceries: 12.5, Other: 3 });
  check("chart: breakdown builds pie", pie !== null && pie.type === "pie" && pie.data.length === 2);
  check("chart: breakdown non-numeric rejected", breakdownChart({ A: "x" }) === null);
  check("chart: breakdown empty rejected", breakdownChart({}) === null);
  const bar = merchantsChart([{ merchant: "Lidl", amount_eur: 5 }]);
  check("chart: merchants builds bar", bar !== null && bar.type === "bar");
  check("chart: merchants bad row rejected",
    merchantsChart([{ merchant: "Lidl", amount_eur: "5" }]) === null);
}

if (failures.length) {
  console.error(`ASK PARITY FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`ASK PARITY OK: ${pass} checks against protocol/golden/ask.json`);
