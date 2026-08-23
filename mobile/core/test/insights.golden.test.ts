/**
 * Insight scan goldens: replays finance_queries rule scans from
 * protocol/golden/insights.json (tools/insights_fixtures.py).
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/insights.json"), "utf-8"));

import { monthOverMonth, topCategoryThisMonth, unusualExpenses } from "../src/insights.ts";
import type { ScanRow } from "../src/insights.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

const MONTH_ROWS: ScanRow[] = [
  { date: "2025-12-05", category: "Groceries", amount_eur: 100.0 },
  { date: "2025-12-18", category: "Transport", amount_eur: 40.0 },
  { date: "2026-01-03", category: "Groceries", amount_eur: 130.0 },
  { date: "2026-01-20", category: "Dining Out", amount_eur: 55.0 },
  { date: "2026-01-21", category: "Transport", amount_eur: 25.0 },
];
function momEq(a: ReturnType<typeof monthOverMonth>, e: typeof fx.mom_wrap): boolean {
  return a.current === e.current && a.previous === e.previous &&
    a.changePct === e.change_pct && a.trend === e.trend;
}

check("mom wrap Dec->Jan", momEq(monthOverMonth(MONTH_ROWS, "amount_eur", 2026, 1), fx.mom_wrap),
  JSON.stringify(monthOverMonth(MONTH_ROWS, "amount_eur", 2026, 1)));
const zeroRows: ScanRow[] = [{ date: "2026-02-01", category: "Other", amount_eur: 80.0 }];
check("mom zero previous", momEq(monthOverMonth(zeroRows, "amount_eur", 2026, 2), fx.mom_zero_prev));
check("mom empty df", momEq(monthOverMonth([], "amount_eur", 2026, 1), fx.mom_empty));
check("mom missing column", momEq(monthOverMonth([{ date: "2026-01-01" }] as unknown as ScanRow[], "amount_eur", 2026, 1), fx.mom_no_col));

const tm = topCategoryThisMonth(MONTH_ROWS, 2026, 1);
check("top category main", tm !== null && tm.category === fx.top_main.category &&
  tm.amountEur === fx.top_main.amount_eur, JSON.stringify(tm));
const TIE_ROWS: ScanRow[] = [
  { date: "2026-01-02", category: "Zeta", amount_eur: 50.0 },
  { date: "2026-01-05", category: "Alpha", amount_eur: 50.0 },
  { date: "2026-01-07", category: "Beta", amount_eur: 10.0 },
];
const tt = topCategoryThisMonth(TIE_ROWS, 2026, 1);
check("top category tie -> sorted-first", tt !== null && tt.category === fx.top_tie.category, JSON.stringify(tt));
check("top category none", topCategoryThisMonth(MONTH_ROWS, 2030, 7) === null);

const flagged = unusualExpenses([
  ...[{ date: "2026-01-02", category: "Groceries", amount_eur: 50.0 },
  { date: "2026-01-04", category: "Groceries", amount_eur: 50.0 },
  { date: "2026-01-06", category: "Groceries", amount_eur: 201.0 },
  { date: "2026-01-08", category: "Transport", amount_eur: 200.0 },
  { date: "2026-01-09", category: "Transport", amount_eur: 100.0 },
  { date: "2026-01-11", category: "Transport", amount_eur: 100.0 }],
] as ScanRow[], 2.0);
check("unusual count matches", flagged.length === fx.unusual_flagged.length, String(flagged.length));
for (let i = 0; i < Math.min(flagged.length, fx.unusual_flagged.length); i++) {
  const f = flagged[i]; const e = fx.unusual_flagged[i];
  check(`unusual row ${i}`, f.date === e.date && f.category === e.category &&
    Number(f.amount_eur) === e.amount_eur);
}
check("unusual empty", unusualExpenses([], 2.0).length === fx.unusual_empty_len);

if (failures.length) {
  console.error(`INSIGHTS PARITY FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`INSIGHTS PARITY OK: ${pass} checks against protocol/golden/insights.json`);
