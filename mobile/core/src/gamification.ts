/**
 * Streaks + milestone evaluators (#rewards) — parity with gamification.py.
 * Pinned by protocol/golden/gamification.json.
 */

export type DayRow = { date: string };

/**
 * Consecutive days with >=1 expense, anchored on today-or-yesterday.
 * Mirrors get_logging_streak incl. the yesterday grace day.
 */
export function getLoggingStreak(rows: DayRow[], todayISO: string): number {
  if (!rows.length) return 0;
  const days = new Set<string>();
  for (const r of rows) {
    const d = String(r.date ?? "");
    if (/^\d{4}-\d{2}-\d{2}/.test(d)) days.add(d.slice(0, 10));
  }
  const DAY = 86400000;
  let check = Date.parse(todayISO);
  if (!days.has(new Date(check).toISOString().slice(0, 10))) {
    check -= DAY;
  }
  let streak = 0;
  const key = (t: number) => new Date(t).toISOString().slice(0, 10);
  while (days.has(key(check))) {
    streak++;
    check -= DAY;
  }
  return streak;
}

export type BudgetRow = {
  year: number;
  month: number;
  category?: string | null;
  subcategory?: string | null;
  budgeted_eur?: number | null;
};
export type SpendRow = { date: string; amount_eur?: number | null };

/** Mirror of utils.effective_category_budgets: sub budgets REPLACE the
 * category-level total when any subcategory row exists for that category.
 */
export function effectiveCategoryBudgets(budgets: BudgetRow[]): Record<string, number> {
  const eff: Record<string, number> = {};
  const byCat = new Map<string, { allSum: number; subSum: number; hasSub: boolean }>();
  for (const b of budgets ?? []) {
    const cat = String(b.category ?? "");
    const sub = String(b.subcategory ?? "").trim();
    const amt = Number(b.budgeted_eur) || 0;
    const e = byCat.get(cat) ?? { allSum: 0, subSum: 0, hasSub: false };
    e.allSum += amt;
    if (sub !== "") { e.subSum += amt; e.hasSub = true; }
    byCat.set(cat, e);
  }
  for (const [cat, e] of byCat) {
    eff[cat] = e.hasSub ? e.subSum : e.allSum;
  }
  return eff;
}

/**
 * Consecutive FULL months before `year/month` where spend stayed within
 * the effective category budget. Missing budget rows and over-budget
 * months both stop the walk; the in-progress current month never counts.
 */
export function budgetAdherenceStreak(
  expenses: SpendRow[],
  budgets: BudgetRow[],
  year: number,
  month: number,
): number {
  if (!expenses.length || !budgets.length) return 0;
  let cy = year, cm = month - 1;
  if (cm === 0) { cm = 12; cy--; }
  let streak = 0;
  for (let i = 0; i < 24; i++) {
    const monthBudgets = budgets.filter((b) => b.year === cy && b.month === cm);
    if (!monthBudgets.length) break;
    const eff = effectiveCategoryBudgets(monthBudgets);
    const totalBudget = Object.values(eff).reduce((a, v) => a + v, 0);
    const mm = `${String(cy).padStart(4, "0")}-${String(cm).padStart(2, "0")}`;
    let spent = 0;
    for (const r of expenses) {
      if (String(r.date ?? "").startsWith(mm)) spent += Number(r.amount_eur) || 0;
    }
    if (totalBudget > 0 && spent <= totalBudget) streak++;
    else break;
    cm--;
    if (cm === 0) { cm = 12; cy--; }
  }
  return streak;
}

export type IncomeRowGam = { date: string; income_type?: string | null; actual_eur?: number | null };

/** True when some Salary entry exceeds every earlier Salary entry. */
export function detectRaise(incomeRows: IncomeRowGam[]): boolean {
  if (!incomeRows.length) return false;
  const sal = incomeRows
    .filter((r) => String(r.income_type ?? "Other") === "Salary")
    .map((r) => ({ date: String(r.date ?? ""), amt: Number(r.actual_eur) || 0 }))
    .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
  if (sal.length < 2) return false;
  let prevMax = sal[0].amt;
  for (let i = 1; i < sal.length; i++) {
    if (sal[i].amt > prevMax) return true;
    prevMax = Math.max(prevMax, sal[i].amt);
  }
  return false;
}
