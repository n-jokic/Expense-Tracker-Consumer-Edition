/** Budgets board goldens: protocol/golden/budgets.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/budgets.json"), "utf-8"));

import { budgetBoardRows, progressRatio, type BudgetRow, type ExpenseRowBud } from "../src/budgets.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.ratios) {
  const m: Record<string, [unknown, unknown]> = { normal: [250, 1000], overdrawn_clamps_to_one: [1500, 1000], negative_value_clamps_to_zero: [-50, 1000], zero_target: [250, 0], negative_target: [250, -5], garbage_value: ["abc", 100], exact_target: [1000, 1000] };
  const inp = m[c.label];
  check("ratio " + c.label, Math.abs(progressRatio(inp[0], inp[1]) - c.ratio) < 1e-12);
}

const budgets: BudgetRow[] = [
  { category: "Groceries", subcategory: "", budgeted_eur: 400 },
  { category: "Dining", subcategory: "Restaurants", budgeted_eur: 120 },
  { category: "Dining", subcategory: "Takeaway", budgeted_eur: 80 },
  { category: "Transport", subcategory: "", budgeted_eur: 90 },
];
const expenses: ExpenseRowBud[] = [
  { date: "2026-06-03", category: "Groceries", amount_eur: 210.5 },
  { date: "2026-06-07", category: "Dining", amount_eur: 45.2 },
  { date: "2026-06-09", category: "Dining", amount_eur: 30 },
  { date: "2026-06-11", category: "Transport", amount_eur: 95 },
  { date: "2026-06-12", category: "Dining", amount_eur: 60 },
  { date: "2026-07-01", category: "Groceries", amount_eur: 999 },
];
const rows = budgetBoardRows(expenses, budgets, 2026, 6);
check("row count", rows.length === fx.board_rows.length, String(rows.length));
for (let i = 0; i < Math.min(rows.length, fx.board_rows.length); i++) {
  const g = rows[i];
  const e = fx.board_rows[i];
  check("row " + e.category, g.category === e.category &&
    Math.abs(g.spentEur - e.spent_eur) < 1e-9 &&
    Math.abs(g.budgetEur - e.budget_eur) < 1e-9 &&
    Math.abs(g.remainingEur - e.remaining_eur) < 1e-9 &&
    Math.abs(g.pct - e.pct) < 1e-9 && g.pctDisplay === e.pct_display,
    JSON.stringify(g));
}

check("effective dining replace", rows.find((r) => r.category === "Dining")?.budgetEur === 200);
check("overall pct", Math.abs(progressRatio(fx.overall.spent_eur, fx.overall.monthly_budget) - fx.overall.pct) < 1e-12);

if (failures.length) {
  console.error("BUDGETS PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("BUDGETS PARITY OK: " + pass + " checks");
