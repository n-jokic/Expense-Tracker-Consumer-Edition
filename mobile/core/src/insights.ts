/**
 * Rule-based insight scans (mobile parity with finance_queries.py):
 * month_over_month, top_category_this_month, unusual_expenses.
 * Pinned by protocol/golden/insights.json.
 */
import { pyRound } from "./money.ts";
import { shiftMonth } from "./periods.ts";

export type ScanRow = { date: string } & Record<string, unknown>;
export type MomResult = {
  current: number;
  previous: number;
  changePct: number;
  trend: "up" | "down" | "same";
};

/** Compare a column's current-month total vs previous month. */
export function monthOverMonth(
  rows: ScanRow[],
  col: string,
  currentYear: number,
  currentMonth: number,
): MomResult {
  if (!Array.isArray(rows) || rows.length === 0) {
    return { current: 0.0, previous: 0.0, changePct: 0.0, trend: "same" };
  }
  const inMonth = (r: ScanRow, y: number, mo: number): boolean => {
    const d = String(r.date ?? "");
    return d.slice(0, 4) === String(y).padStart(4, "0") &&
      d.slice(5, 7) === String(mo).padStart(2, "0");
  };
  const prevMonth = currentMonth > 1 ? currentMonth - 1 : 12;
  const prevYear = currentMonth > 1 ? currentYear : currentYear - 1;
  let cur = 0.0, prev = 0.0;
  for (const r of rows) {
    if (!(col in r)) continue;
    const v = Number(r[col]);
    if (!Number.isFinite(v)) continue;
    if (inMonth(r, currentYear, currentMonth)) cur += v;
    if (inMonth(r, prevYear, prevMonth)) prev += v;
  }
  if (prev === 0) {
    return { current: cur, previous: prev,
      changePct: cur > 0 ? 100.0 : 0.0,
      trend: cur > 0 ? "up" : "same" };
  }
  return { current: cur, previous: prev,
    changePct: pyRound(((cur - prev) / prev) * 100, 1),
    trend: cur > prev ? "up" : cur < prev ? "down" : "same" };
}

/** Category with the highest total in the month; ties -> sorted-first. */
export function topCategoryThisMonth(
  rows: ScanRow[],
  year: number,
  month: number,
): { category: string; amountEur: number } | null {
  if (!Array.isArray(rows) || rows.length === 0) return null;
  const sums = new Map<string, number>();
  for (const r of rows) {
    const d = String(r.date ?? "");
    if (d.slice(0, 4) !== String(year).padStart(4, "0") ||
        d.slice(5, 7) !== String(month).padStart(2, "0")) continue;
    const cat = String(r.category ?? "");
    const v = Number(r.amount_eur);
    if (!Number.isFinite(v)) continue;
    sums.set(cat, (sums.get(cat) ?? 0) + v);
  }
  if (sums.size === 0) return null;
  const cats = [...sums.keys()].sort(); // pandas groupby sorts keys
  let best = cats[0];
  for (const cat of cats) {
    if ((sums.get(cat) ?? 0) > (sums.get(best) ?? 0)) best = cat;
  }
  return { category: best, amountEur: sums.get(best) ?? 0 };
}

/** Rows whose amount strictly exceeds avg(category)*multiplier. */
export function unusualExpenses(
  rows: ScanRow[],
  multiplier = 2.0,
): ScanRow[] {
  if (!Array.isArray(rows) || rows.length === 0) return [];
  const sums = new Map<string, { s: number; n: number }>();
  for (const r of rows) {
    const cat = String(r.category ?? "");
    const v = Number(r.amount_eur);
    if (!Number.isFinite(v)) continue;
    const e = sums.get(cat) ?? { s: 0, n: 0 };
    e.s += v; e.n += 1;
    sums.set(cat, e);
  }
  return rows.filter((r) => {
    const cat = String(r.category ?? "");
    const e = sums.get(cat);
    if (!e || e.n === 0) return false;
    const avg = e.s / e.n;
    const v = Number(r.amount_eur);
    return avg > 0 && v > avg * multiplier;
  });
}

/** The spending of one month against the month before, for all expenses or for one category. */
export type SpendingChange = {
  currentEur: number;
  previousEur: number;
  currentCount: number;
  previousCount: number;
  /** Rounded to cents, once, from the exact totals. */
  changeEur: number;
  /** One decimal, as Insights and Ask on the PC. null = there is no earlier total above zero. */
  changePct: number | null;
};
export type MonthComparison = SpendingChange & {
  previousMonth: string;
  /** Every category of the two months. The highest spending of the month is first. "" = no category. */
  categories: Array<SpendingChange & { category: string }>;
};

export function compareMonths(expenses: Array<{ date: string; category: string; amount_eur: number }>, month: string): MonthComparison {
  const previousMonth = shiftMonth(month, -1);
  const rows = expenses.filter((row) => row.date.startsWith(month) || row.date.startsWith(previousMonth));
  const [year = 0, monthNumber = 0] = month.split("-").map(Number);
  const change = (some: typeof rows): SpendingChange => {
    const { current, previous, changePct } = monthOverMonth(some, "amount_eur", year, monthNumber);
    const currentCount = some.filter((row) => row.date.startsWith(month)).length;
    return {
      currentEur: current, previousEur: previous, currentCount, previousCount: some.length - currentCount,
      changeEur: pyRound(current - previous, 2), changePct: previous > 0 ? changePct : null,
    };
  };
  return {
    ...change(rows), previousMonth,
    categories: [...new Set(rows.map((row) => row.category))]
      .map((category) => ({ category, ...change(rows.filter((row) => row.category === category)) }))
      .sort((a, b) => b.currentEur - a.currentEur || b.previousEur - a.previousEur || (a.category < b.category ? -1 : 1)),
  };
}

/** Savings of one month as a part of its income. A move to or from a term deposit is not a saving. */
export function savingsRate(
  incomes: Array<{ createdAt: string; amountEur: number }>,
  savings: Array<{ createdAt: string; amountEur: number; termTransfer?: boolean }>,
  month: string,
): { incomeEur: number; savedEur: number; pct: number | null } {
  const total = (rows: Array<{ createdAt: string; amountEur: number }>) =>
    rows.filter((row) => row.createdAt.startsWith(month)).reduce((sum, row) => sum + row.amountEur, 0);
  const incomeEur = total(incomes);
  const savedEur = total(savings.filter((row) => !row.termTransfer));
  return { incomeEur, savedEur, pct: incomeEur > 0 ? pyRound(savedEur / incomeEur * 100, 1) : null };
}
