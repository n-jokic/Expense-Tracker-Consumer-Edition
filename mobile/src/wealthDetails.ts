import { formatAmount, type DisplayMoney } from "../core/src/displayMoney.ts";
import type { Holding, Loan, TermAccount } from "./store.ts";
import { STALE_MS } from "./syncText.ts";

export type WealthRecord =
  | { table: "savings_accounts"; row: TermAccount }
  | { table: "holdings"; row: Holding }
  | { table: "loans"; row: Loan };

const NOT_HERE = "Not on this phone yet. Sync with the PC to get it.";

/** null = active, or not known yet. */
export const closedText = ({ table, row }: WealthRecord): string | null =>
  table === "savings_accounts" && row.status === "closed" ? "Closed"
    : table === "loans" && row.status === "paid_off" ? "Paid off" : null;

/** What a Wealth row stands for, in words. The phone has no market price, no interest and no
 *  loan payments, so it says so and calculates nothing from them. */
export function wealthDetails(record: WealthRecord, { currency, money, rateDay }: Pick<DisplayMoney, "currency" | "money" | "rateDay">): {
  title: string; facts: Array<[label: string, value: string]>; meaning: string; onPc: string;
} {
  const amount = (label: string, eur: number): Array<[string, string]> => [
    [label, money(eur)],
    ...(currency === "EUR" ? [] : [["Stored amount", `${formatAmount(eur, "EUR")}, shown in ${currency} with the PC rate${rateDay ? ` of ${rateDay}` : ""}`] as [string, string]]),
  ];
  if (record.table === "holdings") {
    const { symbol, costEur, quantity } = record.row;
    return {
      title: symbol,
      facts: [...amount("Cost basis", costEur), ["Units", quantity == null ? NOT_HERE : String(quantity)]],
      meaning: "The cost basis is what was paid for the units. It is not their value today: this phone has no market price.",
      onPc: "To buy, sell, or see the current value, use the PC: Wealth, then Portfolio.",
    };
  }
  if (record.table === "savings_accounts") {
    const { goalName, amountEur, status } = record.row;
    const closed = status === "closed";
    return {
      title: goalName,
      facts: [...amount("Principal", amountEur), ["Status", closed ? "Closed" : "Active"]],
      meaning: `The principal is the amount of the term deposit, without interest.${closed ? " This deposit is closed, so the money is no longer locked in it." : ""}`,
      onPc: "To change or settle it, or see its rate and end date, use the PC: Plan, then Term deposits.",
    };
  }
  const { name, principalEur, status } = record.row;
  return {
    title: name,
    facts: [...amount("Original amount", principalEur),
      ["Status", status == null ? NOT_HERE : status === "paid_off" ? "Paid off" : "Active"]],
    meaning: "The original amount is what was borrowed. Payments do not change it, and this phone does not know how much is left to pay.",
    onPc: "To change it, log a payment, or see what is left to pay, use the PC: Plan, then Loans.",
  };
}

/** Where the shown values come from, and if they can be old. */
export function wealthSource(paired: boolean, waiting: boolean, lastSyncAt: string | null, now: number): string {
  if (!paired) return "Stored on this phone.";
  if (waiting) return "This phone. The PC does not have the last change yet.";
  if (!lastSyncAt) return "Stored on this phone. No sync yet.";
  const old = now - Date.parse(lastSyncAt) > STALE_MS;
  return `The PC, at the last sync on ${new Date(lastSyncAt).toLocaleString()}.${old ? " It can have changed since." : ""}`;
}
