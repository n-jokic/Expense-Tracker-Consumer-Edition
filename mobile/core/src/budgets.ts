/**
 * Budgets board math - parity twin of utils.progress_ratio,
 * utils.effective_category_budgets and the app_pages/budgets.py rows.
 * Pinned by protocol/golden/budgets.json.
 */
import { pyRound } from "./money.ts";
import { effectiveCategoryBudgets } from "./gamification.ts";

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
