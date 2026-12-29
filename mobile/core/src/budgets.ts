/**
 * Budgets board math - parity twin of utils.progress_ratio,
 * utils.effective_category_budgets and the app_pages/budgets.py rows.
 * Pinned by protocol/golden/budgets.json.
 */
import { pyRound } from "./money.ts";
import { effectiveCategoryBudgets } from "./gamification.ts";
import { expenseSummary } from "./summary.ts";
import type { BootstrapJson } from "./sync.ts";

export type BudgetRow = { category?: string | null; subcategory?: string | null; budgeted_eur?: number | null };
export type ExpenseRowBud = { date: string; category?: string | null; amount_eur?: number | null };

/** value/target clamped to [0,1]; 0 when target missing or not positive. */
export function progressRatio(value: unknown, target: unknown): number {
  const v = Number(value);
  const t = Number(target);
  if (!Number.isFinite(v) || !Number.isFinite(t)) return 0;
  if (t <= 0) return 0;
  return Math.min(Math.max(v / t, 0), 1);
}

export type BudgetBoardRow = { category: string; spentEur: number;
  budgetEur: number; remainingEur: number; pct: number; pctDisplay: number };

/** Composed per-category rows for one month (category-ascending). */
export function budgetBoardRows(expenses: ExpenseRowBud[], budgets: BudgetRow[], year: number, month: number): BudgetBoardRow[] {
  const norm = (budgets ?? []).map((b) => ({
    year,
    month,
    category: String(b.category ?? ""),
    subcategory: b.subcategory == null ? "" : String(b.subcategory),
    budgeted_eur: Number(b.budgeted_eur ?? 0) || 0,
  }));
  const eff = effectiveCategoryBudgets(norm);
  const mm = String(year).padStart(4, "0") + "-" + String(month).padStart(2, "0");
  const spentBy: Record<string, number> = {};
  for (const e of expenses ?? []) {
    const d = String(e.date ?? "");
    if (!d.startsWith(mm)) continue;
    const cat = String(e.category ?? "");
    const amt = Number(e.amount_eur ?? 0) || 0;
    spentBy[cat] = (spentBy[cat] ?? 0) + amt;
  }
  const out: BudgetBoardRow[] = [];
  for (const cat of Object.keys(eff).sort()) {
    const spent = spentBy[cat] ?? 0;
    const bud = eff[cat];
    const pct = progressRatio(spent, bud);
    out.push({ category: cat, spentEur: spent, budgetEur: bud,
      remainingEur: Math.max(bud - spent, 0), pct,
      pctDisplay: pyRound(pct * 100, 0) });
  }
  return out;
}

/** Why the phone has no budgets, or "known" if it has the list of the PC. That list can be empty. */
export type BudgetSource = "unpaired" | "not_loaded" | "old_pc" | "known";

export function budgetSource(paired: boolean, bootstrap: Pick<BootstrapJson, "budgets"> | null): BudgetSource {
  if (!paired) return "unpaired";
  if (!bootstrap) return "not_loaded";
  return bootstrap.budgets ? "known" : "old_pc";
}

/** A subcategory of the budget list. `spentEur` is null if the phone does not know the
 *  subcategory of every expense in this category and month. */
export type BudgetPart = { subcategory: string; budgetEur: number; spentEur: number | null };
export type BudgetMonth = {
  /** The first and last month to browse (YYYY-MM): all months with a budget, and the current one. */
  first: string;
  last: string;
  /** "overall" covers all spending. The PC stores only one overall budget and no history,
   *  so another month than the current one never has it. null = no budget. */
  total: { kind: "overall" | "categories"; budgetEur: number; spentEur: number; leftEur: number } | null;
  /** `unusedEur` is a budget for the whole category that the subcategory budgets replace. */
  rows: Array<BudgetBoardRow & { parts: BudgetPart[]; unusedEur: number | null }>;
};

/** The budgets of one month (YYYY-MM), with the same numbers as the PC. */
export function budgetMonth(
  bootstrap: Pick<BootstrapJson, "budgets" | "settings"> | null,
  expenses: Array<{ date: string; category: string; subcategory?: string | null; amount_eur: number }>,
  month: string, current: string,
): BudgetMonth {
  const all = bootstrap?.budgets ?? [];
  const months = [current, ...all.map((b) => `${b.year}-${String(b.month).padStart(2, "0")}`)].sort();
  const [year = 0, monthNumber = 0] = month.split("-").map(Number);
  const budgets = all.filter((b) => b.year === year && b.month === monthNumber);
  const overall = month === current ? Number(bootstrap?.settings.monthly_budget) || 0 : 0;
  const summary = expenseSummary({ expenses, income: [], budgets, settings: { fun_money: 0, monthly_budget: overall } }, month);
  return {
    first: months[0]!, last: months[months.length - 1]!,
    total: overall > 0 || budgets.length > 0 ? {
      kind: overall > 0 ? "overall" : "categories",
      budgetEur: summary.budget_total_eur, spentEur: summary.budget_spent_eur, leftEur: summary.budget_remaining_eur,
    } : null,
    rows: budgetBoardRows(expenses, budgets, year, monthNumber).map((row) => {
      const own = budgets.filter((b) => b.category === row.category);
      const parts = own.filter((b) => b.subcategory.trim() !== "");
      const spent = expenses.filter((e) => e.category === row.category && e.date.startsWith(month));
      const known = spent.every((e) => e.subcategory != null);
      return {
        ...row,
        parts: parts.map((b) => ({
          subcategory: b.subcategory, budgetEur: pyRound(b.budgeted_eur, 2),
          spentEur: known ? pyRound(spent.filter((e) => e.subcategory === b.subcategory).reduce((sum, e) => sum + e.amount_eur, 0), 2) : null,
        })).sort((a, b) => a.subcategory < b.subcategory ? -1 : 1),
        unusedEur: parts.length > 0 ? own.find((b) => b.subcategory.trim() === "")?.budgeted_eur ?? null : null,
      };
    }),
  };
}
