import { pyRound } from "../core/src/money.ts";

export type EntryMode = "expense" | "income" | "savings" | "account" | "loan" | "holding";
export type EntryDraft = { amount: string; note: string; category: string; amountError?: string; saveError?: string;
  /** The day the user chose (YYYY-MM-DD). Only expenses have it. */
  date?: string; dateError?: string };

const EMPTY: EntryDraft = { amount: "", note: "", category: "" };
/** What the user typed for each entry type. It lives only in memory. */
export const EMPTY_DRAFTS: Record<EntryMode, EntryDraft> = {
  expense: EMPTY, income: EMPTY, savings: EMPTY, account: EMPTY, loan: EMPTY, holding: EMPTY,
};

/** The amount in euros, rounded to cents, or what the user must change. */
export function readAmount(text: string, mode: EntryMode): { eur: number; error?: undefined } | { eur?: undefined; error: string } {
  if (!text.trim()) return { error: "Enter an amount, for example 12,50." };
  const value = Number(text.replace(",", "."));
  if (!Number.isFinite(value)) {
    return { error: "This is not a valid amount. Use only digits and one comma or point, for example 1234,50." };
  }
  const eur = pyRound(value, 2);
  if (mode === "savings") {
    return eur === 0 ? { error: "The amount cannot be 0. Enter 12,50 to deposit or -12,50 to withdraw." } : { eur };
  }
  return eur <= 0 ? { error: "Enter an amount of at least 0,01." } : { eur };
}

/** The day a new expense gets. In the month of today it is today, unless the user
 *  chose a day. In another month the user must choose, so it is undefined. */
export function entryDay(chosen: string | undefined, shownMonth: string, today: string): string | undefined {
  return chosen ?? (today.startsWith(shownMonth) ? today : undefined);
}

/** Empties the saved draft. A field that changed after the save started is not saved, so it stays. */
export function clearSaved(current: EntryDraft, saved: EntryDraft): EntryDraft {
  return {
    amount: current.amount === saved.amount ? "" : current.amount,
    note: current.note === saved.note ? "" : current.note,
    category: current.category === saved.category ? "" : current.category,
    amountError: current.amountError,
    date: current.date === saved.date ? undefined : current.date,
  };
}
