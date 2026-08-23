/** Gamification goldens: protocol/golden/gamification.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/gamification.json"), "utf-8"));

import { budgetAdherenceStreak, detectRaise, effectiveCategoryBudgets, getLoggingStreak, type BudgetRow, type IncomeRowGam, type SpendRow } from "../src/gamification.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

const STREAK_INPUTS: Record<string, string[]> = {
  today_anchor: ["2026-06-15", "2026-06-14", "2026-06-13"],
  yesterday_anchor: ["2026-06-14", "2026-06-13", "2026-06-12"],
  gap_breaks: ["2026-06-14", "2026-06-12", "2026-06-11"],
  single_old: ["2026-01-01"],
  empty: [],
};
for (const c of fx.streak_cases) {
  const days = STREAK_INPUTS[c.label] ?? [];
  const got = getLoggingStreak(days.map((d) => ({ date: d })), fx.today);
  check("streak " + c.label, got === c.streak, String(got));
}

const budgets: BudgetRow[] = [
  { year: 2026, month: 1, category: "Groceries", subcategory: "", budgeted_eur: 300 },
  { year: 2026, month: 2, category: "Groceries", subcategory: "", budgeted_eur: 300 },
  { year: 2026, month: 3, category: "Groceries", subcategory: "", budgeted_eur: 300 },
  { year: 2026, month: 4, category: "Groceries", subcategory: "", budgeted_eur: 300 },
  { year: 2026, month: 5, category: "Groceries", subcategory: "", budgeted_eur: 300 },
  { year: 2026, month: 3, category: "Transport", subcategory: "", budgeted_eur: 100 },
];
const spend: SpendRow[] = [
  { date: "2026-01-10", amount_eur: 200 }, { date: "2026-02-10", amount_eur: 250 },
  { date: "2026-03-10", amount_eur: 500 }, { date: "2026-04-10", amount_eur: 290 },
  { date: "2026-05-10", amount_eur: 299 }, { date: "2025-12-30", amount_eur: 50 },
];
const adh = budgetAdherenceStreak(spend, budgets, 2026, 6);
check("adherence walk stops at Mar over-budget", adh === fx.adherence_streak_from_2026_06, String(adh));

check("effective budgets: flat cat", effectiveCategoryBudgets([{ year: 2026, month: 1, category: "A", subcategory: "", budgeted_eur: 10 }, { year: 2026, month: 1, category: "A", subcategory: "", budgeted_eur: 15 }]).A === 25);

const RAISE_INPUTS: Record<string, Array<[string, string, number]>> = {
  raise: [["2026-01-05", "Salary", 3000], ["2026-03-05", "Salary", 3200]],
  no_raise: [["2026-01-05", "Salary", 3000], ["2026-03-05", "Salary", 2800]],
  dip_then_raise: [["2026-01-05", "Salary", 3000], ["2026-02-05", "Salary", 2500], ["2026-04-05", "Salary", 3100]],
  one_row: [["2026-01-05", "Salary", 3000]],
  other_type_ignored: [["2026-01-05", "Bonus", 9000]],
};
for (const c of fx.raise_cases) {
  const rows = (RAISE_INPUTS[c.label] ?? []).map(([d, ty, amt]) => ({ date: d, income_type: ty, actual_eur: amt }));
  check("raise " + c.label, detectRaise(rows) === c.detected, String(detectRaise(rows)));
}

if (failures.length) {
  console.error("GAMIFICATION PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("GAMIFICATION PARITY OK: " + pass + " checks");
