import { MAX_AMOUNT, pyRound } from "../core/src/money.ts";

export type EntryMode = "expense" | "income" | "savings" | "account" | "loan" | "holding";
export type EntryDraft = { amount: string; text: string; category: string; amountError?: string; saveError?: string;
  /** The day the user chose (YYYY-MM-DD). Only the entry types in `DATED` have it. */
  date?: string; dateError?: string;
  /** Only expenses have these too. Their `text` is the description. */
  subcategory?: string; notes?: string; currency?: string };

const EMPTY: EntryDraft = { amount: "", text: "", category: "" };
/** The PC refuses a longer description or notes. */
export const MAX_TEXT = 500;
/** What the user typed for each entry type. It lives only in memory. */
export const EMPTY_DRAFTS: Record<EntryMode, EntryDraft> = {
  expense: EMPTY, income: EMPTY, savings: EMPTY, account: EMPTY, loan: EMPTY, holding: EMPTY,
};

/** The visible labels of each entry type, in the entry form and in the edit sheet. */
export const FORMS: Record<EntryMode, { title: string; amount: string; text: string; submit: string }> = {
  expense: { title: "Expense", amount: "Amount", text: "Description (optional)", submit: "Log" },
  income: { title: "Income", amount: "Amount received (EUR)", text: "Income source (optional)", submit: "Log income" },
  savings: { title: "Savings", amount: "Deposit, or withdrawal with a minus (EUR)", text: "Goal name (optional)", submit: "Move" },
  account: { title: "Term", amount: "Locked principal (EUR)", text: "Goal or deposit name (optional)", submit: "Open" },
  loan: { title: "Loan", amount: "Principal (EUR)", text: "Loan name (optional)", submit: "Add loan" },
  holding: { title: "Asset", amount: "Cost basis (EUR)", text: "Asset symbol (optional)", submit: "Add asset" },
};

/** The entry types that have a day, and what the form calls them. */
export const DATED: Partial<Record<EntryMode, string>> = { expense: "expense", income: "income", savings: "savings move" };

/** The amount in the currency of the form, rounded to cents, or what the user must change. */
export function readAmount(text: string, mode: EntryMode): { amount: number; error?: undefined } | { amount?: undefined; error: string } {
  if (!text.trim()) return { error: "Enter an amount, for example 12,50." };
  const value = Number(text.replace(",", "."));
  if (!Number.isFinite(value)) {
    return { error: "This is not a valid amount. Use only digits and one comma or point, for example 1234,50." };
  }
  const amount = pyRound(value, 2);
  if (mode === "savings") {
    return amount === 0 ? { error: "The amount cannot be 0. Enter 12,50 to deposit or -12,50 to withdraw." } : { amount };
  }
  if (mode === "expense" && amount > MAX_AMOUNT) return { error: `Enter an amount of at most ${MAX_AMOUNT}. The PC does not accept more.` };
  return amount <= 0 ? { error: "Enter an amount of at least 0,01." } : { amount };
}

/** The amount in the edit sheet. One that the user did not touch keeps its exact stored value, also if `readAmount` refuses it. */
export function readEditedAmount(text: string, stored: number, mode: EntryMode): ReturnType<typeof readAmount> {
  return text.trim() && Number(text.replace(",", ".")) === stored ? { amount: stored } : readAmount(text, mode);
}

/** The day a new entry gets. In the month of today it is today, unless the user
 *  chose a day. In another month the user must choose, so it is undefined. */
export function entryDay(chosen: string | undefined, shownMonth: string, today: string): string | undefined {
  return chosen ?? (today.startsWith(shownMonth) ? today : undefined);
}

/** Empties the saved draft. A field that changed after the save started is not saved, so it stays. */
export function clearSaved(current: EntryDraft, saved: EntryDraft): EntryDraft {
  return {
    amount: current.amount === saved.amount ? "" : current.amount,
    text: current.text === saved.text ? "" : current.text,
    category: current.category === saved.category ? "" : current.category,
    // A new choice of category keeps its own subcategory.
    subcategory: current.category === saved.category && current.subcategory === saved.subcategory ? undefined : current.subcategory,
    notes: current.notes === saved.notes ? undefined : current.notes,
    amountError: current.amountError,
    date: current.date === saved.date ? undefined : current.date,
    // The next expense is often in the same currency. The form shows it.
    currency: current.currency,
  };
}
