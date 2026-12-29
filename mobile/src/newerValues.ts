import { originalAmount } from "../core/src/conversion.ts";
import { dayLabel } from "../core/src/periods.ts";

/** The values of a stored entry that the edit sheet shows. `date` is a day (YYYY-MM-DD), or "" for an entry type without one. */
export type Shown = { amount: number; date: string; currency: string; label: string; subcategory: string; description: string; notes: string };
/** What the inputs of the sheet contain. */
export type Typed = Omit<Shown, "amount"> & { amount: string };

const quote = (text: string) => !text ? "(empty)" : `“${text.length > 60 ? `${text.slice(0, 60)}…` : text}”`;

/** A sync changed the stored entry while the sheet is open. An input that the user did not
 *  touch gets the new value. An input that the user changed keeps its text, and `newer` says what
 *  the PC has now, because a save would replace a value that the user has not seen. `unseen` is the
 *  `newer` of earlier syncs. Amount and currency are one value, and so are category and subcategory. */
export function takeNewer(opened: Shown, stored: Shown, typed: Typed, labelName: string, unseen: Record<string, string> = {}): { typed: Typed; newer: Record<string, string> } {
  const next = { ...typed };
  const newer = { ...unseen };
  const amountIs = (value: number) => typed.amount.trim() !== "" && Number(typed.amount.replace(",", ".")) === value;
  const merge = (keys: (keyof Shown)[], name: string, value: string) => {
    if (keys.every((key) => stored[key] === opened[key])) return;
    delete newer[name];
    const typedIs = (values: Shown) => keys.every((key) => key === "amount" ? amountIs(values.amount) : typed[key] === values[key]);
    if (typedIs(opened)) for (const key of keys) next[key] = String(stored[key]);
    else if (!typedIs(stored)) newer[name] = value;
  };
  merge(["amount", "currency"], "Amount", originalAmount(stored.amount, stored.currency));
  merge(["date"], "Date", stored.date && dayLabel(stored.date));
  merge(["label", "subcategory"], labelName, quote([stored.label, stored.subcategory].filter(Boolean).join(", ")));
  merge(["description"], "Description", quote(stored.description));
  merge(["notes"], "Notes", quote(stored.notes));
  return { typed: next, newer };
}
