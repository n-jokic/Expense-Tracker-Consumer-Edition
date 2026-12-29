import { originalAmount } from "../core/src/conversion.ts";
import type { Expense } from "./store";

export const ALL_CATEGORIES = "All categories";
export const NO_CATEGORY = "No category";

const day = (row: { createdAt: string }) => row.createdAt.slice(0, 10);

/** The latest day first. Within one day, the entry that was added last is first. */
export function newestFirst<T extends { createdAt: string }>(entries: T[]): T[] {
  return [...entries].reverse().sort((a, b) => day(a) < day(b) ? 1 : day(a) > day(b) ? -1 : 0);
}

/** The names in the category filter. They come from the stored expenses, so it also works before pairing.
 *  The chosen name stays in the list when its last expense is gone. */
export function categoryNames(expenses: Expense[], chosen: string): string[] {
  const names = [...expenses.map((row) => row.category), chosen].filter(Boolean).sort();
  return [...new Set([ALL_CATEGORIES, NO_CATEGORY, ...names])];
}

/** The expenses with this text in the description, notes, category or subcategory, in every month. */
export function findExpenses(expenses: Expense[], text: string, category: string): Expense[] {
  const wanted = text.trim().toLowerCase();
  return newestFirst(expenses.filter((row) =>
    (category === ALL_CATEGORIES || (row.category || NO_CATEGORY) === category)
    && [row.description, row.notes, row.category, row.subcategory].some((value) => (value ?? "").toLowerCase().includes(wanted))));
}

/** The small text below an expense: the day, the category, and the typed amount if the row shows another currency. */
export function expenseNote(row: Expense, shownCurrency: string): string {
  const original = row.amount != null && row.currency !== shownCurrency ? originalAmount(row.amount, row.currency) : "";
  return [day(row), row.description && row.category, original].filter(Boolean).join(" · ");
}

export const inMonth = (expenses: Expense[], month: string) => expenses.filter((row) => row.createdAt.startsWith(month));

const count = (found: number, filtered: boolean) =>
  `${found} ${filtered ? "matching " : ""}expense${found === 1 ? "" : "s"}`;

/** Says how many expenses the list has and where it looked. `month` is null for all months. */
export function resultText(found: number, elsewhere: number, filtered: boolean, month: string | null): string {
  if (month === null) return `${count(found, filtered)} in all months`;
  const others = filtered && elsewhere > 0 ? `, ${elsewhere} in other months` : "";
  return `${count(found, filtered)} in ${month}${others}`;
}
