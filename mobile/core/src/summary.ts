/**
 * Monthly ledger summary mirroring services/finance_queries.py
 * get_expense_summary over plain row arrays (the phone's local tables).
 * Sums quantize AFTER summation via CPython round() semantics (pyRound,
 * exact-binary ties-to-even); settings use Python 'or 0.0' fallbacks.
 */
import { pyRound } from "./money.ts";
import { monthBounds } from "./periods.ts";

export type SummaryInputs = {
  expenses: Array<{ date: string; amount_eur: number; category: string }>;
  income: Array<{ date: string; actual_eur: number }>;
  budgets: Array<{ year: number; month: number; category: string; subcategory: string; budgeted_eur: number }>;
  settings: { fun_money: number | null; monthly_budget: number | null };
};

export type MonthSummary = {
  month: string;
  month_start: string;
  month_end: string;
  spent_eur: number;
  income_eur: number;
  net_eur: number;
  budget_total_eur: number;
  budget_spent_eur: number;
  budget_remaining_eur: number;
  top_category: { category: string; amount_eur: number } | null;
  fun_money_eur: number;
  monthly_budget_eur: number;
};

/** Mirrors _effective_category_budgets: subs replace the cat-level row. */
function effectiveCategoryBudgets(
  budgets: SummaryInputs["budgets"],
  year: number,
  month: number,
): Map<string, number> {
  const byCat = new Map<string, { subs: number[]; all: number[] }>();
  for (const b of budgets) {
    if (b.year !== year || b.month !== month) continue;
    let e = byCat.get(b.category);
    if (!e) { e = { subs: [], all: [] }; byCat.set(b.category, e); }
    if ((b.subcategory || "").trim() !== "") e.subs.push(b.budgeted_eur || 0);
    e.all.push(b.budgeted_eur || 0);
  }
  const effective = new Map<string, number>();
  for (const [category, e] of byCat) {
    const vals = e.subs.length > 0 ? e.subs : e.all;
    effective.set(category, vals.reduce((a, v) => a + v, 0));
  }
  return effective;
}

export function expenseSummary(
  inputs: SummaryInputs,
  month: string | null | undefined,
): MonthSummary {
  const p = monthBounds(month ?? "current");
  const [ys, ms, ds] = p.start.split("-").map(Number);
  const start = { y: ys, m: ms, d: ds };
  const end = p.end;
  const inMonth = (d: string): boolean => d >= p.start && d < end;
  const [ey, em] = end.split("-").map(Number);

  const monthExpenses = inputs.expenses.filter((e) => inMonth(e.date));
  const spent = monthExpenses.reduce((a, e) => a + (e.amount_eur || 0), 0);
  const earned = inputs.income.filter((i) => inMonth(i.date)).reduce(
    (a, i) => a + (i.actual_eur || 0), 0,
  );

  // top category: groupby sum then idxmax (first max wins on ties).
  const byCat = new Map<string, number>();
  for (const e of monthExpenses) {
    byCat.set(e.category, (byCat.get(e.category) || 0) + (e.amount_eur || 0));
  }
  let top: { category: string; amount_eur: number } | null = null;
  for (const [cat, amt] of byCat) {
    if (top === null || amt > top.amount_eur) top = { category: cat, amount_eur: amt };
  }
  if (top !== null) top = { category: top.category, amount_eur: pyRound(top.amount_eur, 2) };

  // Mirrors budget_total_and_spent: an overall budget covers all spending,
  // category budgets only the spending in those categories.
  const categoryBudgets = effectiveCategoryBudgets(inputs.budgets, start.y, start.m);
  const overall = inputs.settings.monthly_budget || 0;
  let budgetTotal = overall;
  let budgetSpent = spent;
  if (!(overall > 0)) {
    budgetTotal = [...categoryBudgets.values()].reduce((a, v) => a + v, 0);
    budgetSpent = monthExpenses.filter((e) => categoryBudgets.has(e.category))
      .reduce((a, e) => a + (e.amount_eur || 0), 0);
  }
  const pad = (n: number): string => (n < 10 ? "0" + String(n) : String(n));
  return {
    month: pad(start.y) + "-" + pad(start.m),
    month_start: p.start,
    month_end: p.end,
    spent_eur: pyRound(spent, 2),
    income_eur: pyRound(earned, 2),
    net_eur: pyRound(earned - spent, 2),
    budget_total_eur: pyRound(budgetTotal, 2),
    budget_spent_eur: pyRound(budgetSpent, 2),
    budget_remaining_eur: pyRound(budgetTotal - budgetSpent, 2),
    top_category: top,
    fun_money_eur: inputs.settings.fun_money || 0,
    monthly_budget_eur: inputs.settings.monthly_budget || 0,
  };
}
