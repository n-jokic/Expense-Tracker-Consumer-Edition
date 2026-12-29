import { pyRound } from "../core/src/money.ts";
import { parseDate, shiftMonth } from "../core/src/periods.ts";
import type { Expense } from "./store.ts";

type SpendingEntry = Pick<Expense, "amountEur" | "category" | "createdAt">;

export type SpendingCategory = {
  name: string;
  current: number;
  previous: number;
  change: number;
};

function dateForDay(month: string, day: number) {
  return `${month}-${String(day).padStart(2, "0")}`;
}

function runningTotal(daily: number[]) {
  let cents = 0;
  return daily.map((amount) => (cents += Math.round(pyRound(amount, 2) * 100)) / 100);
}

export function analyzeSpending(expenses: readonly SpendingEntry[], today = parseDate("today")) {
  const currentMonth = today.slice(0, 7);
  const previousMonth = shiftMonth(currentMonth, -1);
  const [year, month] = currentMonth.split("-").map(Number);
  const throughDay = Number(today.slice(8, 10));
  const matchedDays = Math.min(throughDay, new Date(Date.UTC(year, month - 1, 0)).getUTCDate());
  const daily = { current: Array<number>(throughDay).fill(0), previous: Array<number>(matchedDays).fill(0) };
  const hasEntries = { current: false, previous: false };
  const hasMatchedEntries = { current: false, previous: false };
  const totals = new Map<string, { current: number; previous: number }>();

  for (const { createdAt, amountEur, category } of expenses) {
    const date = createdAt.slice(0, 10);
    const dateMonth = date.slice(0, 7);
    const period = dateMonth === currentMonth ? "current" : dateMonth === previousMonth ? "previous" : null;
    const day = Number(date.slice(8, 10));
    if (period === null || !Number.isInteger(day) || day < 1 || day > daily[period].length || !Number.isFinite(amountEur)) continue;
    daily[period][day - 1] += amountEur;
    hasEntries[period] = true;
    if (day > matchedDays) continue;

    hasMatchedEntries[period] = true;
    const name = category.trim() || "Uncategorized";
    const total = totals.get(name) ?? { current: 0, previous: 0 };
    total[period] += amountEur;
    totals.set(name, total);
  }

  const categories = Array.from(totals, ([name, amounts]): SpendingCategory => {
    const current = pyRound(amounts.current, 2) + 0;
    const previous = pyRound(amounts.previous, 2) + 0;
    return { name, current, previous, change: pyRound(current - previous, 2) + 0 };
  }).sort((a, b) => Math.max(Math.abs(b.current), Math.abs(b.previous))
    - Math.max(Math.abs(a.current), Math.abs(a.previous)) || a.name.localeCompare(b.name));

  return {
    current: runningTotal(daily.current),
    previous: runningTotal(daily.previous),
    currentMonth,
    previousMonth,
    matchedDays,
    currentMatchDate: dateForDay(currentMonth, matchedDays),
    previousMatchDate: dateForDay(previousMonth, matchedDays),
    hasEntries,
    hasMatchedEntries,
    categories,
  };
}

export type SpendingAnalysis = ReturnType<typeof analyzeSpending>;

export function spendingScale(values: readonly number[]) {
  const min = Math.min(0, ...values);
  const max = Math.max(0, ...values);
  const roughStep = Math.max(0.01, (max - min || 1) / 3);
  const power = 10 ** Math.floor(Math.log10(roughStep));
  const step = power * ([1, 2, 2.5, 5, 10].find((unit) => unit * power >= roughStep) ?? 10);
  const low = Math.floor(min / step);
  const high = Math.max(low + 1, Math.ceil(max / step));
  const ticks = Array.from({ length: high - low + 1 }, (_, index) => pyRound((high - index) * step, 2));
  return { floor: ticks[ticks.length - 1], ceiling: ticks[0], ticks };
}

type CashEntry = Pick<Expense, "amountEur" | "createdAt">;

/** Six calendar months of income less spending. A missing month has no bar. */
export function monthlyCashFlow(incomes: readonly CashEntry[], expenses: readonly CashEntry[], through: string) {
  const months = [through.slice(0, 7)];
  while (months.length < 6) months.unshift(shiftMonth(months[0], -1));
  const totals = new Map(months.map(month => [month, { income: 0, spending: 0, count: 0 }]));
  function add(entries: readonly CashEntry[], key: "income" | "spending") {
    for (const entry of entries) {
      const row = totals.get(entry.createdAt.slice(0, 7));
      if (!row || entry.createdAt.slice(0, 10) > through || !Number.isFinite(entry.amountEur)) continue;
      row[key] += entry.amountEur;
      row.count++;
    }
  }
  add(incomes, "income");
  add(expenses, "spending");
  return months.map(month => {
    const { income, spending, count } = totals.get(month)!;
    return { month, income: pyRound(income, 2), spending: pyRound(spending, 2),
      net: count ? pyRound(income - spending, 2) + 0 : null };
  });
}
