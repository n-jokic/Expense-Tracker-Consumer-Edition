import type { DisplayMoney } from "../core/src/displayMoney.ts";
import type { ChangeInput } from "../core/src/sync.ts";
import type { Expense, Holding, Income, Loan, SavingsEntry, TermAccount } from "./store.ts";

/** The most changes that one sync sends. */
export const MAX_CHANGES = 500;
export const STALE_MS = 24 * 60 * 60 * 1000;

export type SyncFacts = {
  paired: boolean;
  busy: boolean;
  /** Changes in the queue. The entries that the PC refused are still in it. */
  pending: number;
  rejected: number;
  conflicts: number;
  error: string | null;
  /** The last automatic sync could not connect. */
  unreachable: boolean;
  lastSyncAt: string | null;
};

const many = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;

/** The state of the sync in one short title and one line. The most urgent fact is the title.
 *  It never shows the error text: that is in Settings. The tone "neutral" is for a PC that
 *  is only away: no fault, but also not the state after a good sync. */
export function syncStatus(facts: SyncFacts, now: number): { title: string; detail: string; tone: "muted" | "neutral" | "warning" | "danger" } {
  const { paired, busy, pending, rejected, conflicts, error, unreachable, lastSyncAt } = facts;
  if (busy) return { title: "Connecting to the PC…", detail: "You can continue to use the app.", tone: "muted" };
  const waiting = pending - rejected;
  const problems = [
    error && "Sync problem",
    conflicts > 0 && `${many(conflicts, "entry needs", "entries need")} your choice`,
    rejected > 0 && `${many(rejected, "entry", "entries")} not accepted by the PC`,
  ].filter((text) => typeof text === "string");
  const old = paired && (!lastSyncAt || now - Date.parse(lastSyncAt) > STALE_MS);
  const away = paired && unreachable && "PC not reachable";
  const notes = [
    !paired && "Only on this phone",
    !old && away,
    paired && waiting > 0 && `${many(waiting, "change")} not sent to the PC`,
    paired && !lastSyncAt && "No sync yet",
    old && lastSyncAt && "No sync for more than a day",
    old && away,
  ].filter((text) => typeof text === "string");
  if (!paired && problems.length === 0) {
    return { title: "Only on this phone", detail: "Everything works offline. To sync, pair with the PC in Settings.", tone: "muted" };
  }
  const [title, ...others] = [...problems, ...notes];
  if (paired && lastSyncAt) others.push(`Last sync ${new Date(lastSyncAt).toLocaleString()}`);
  return {
    title: title ?? "No changes to send",
    detail: others.join(" · "),
    tone: problems.length > 0 ? "danger" : away && !old ? "neutral" : notes.length > 0 ? "warning" : "muted",
  };
}

/** When the phone got the budgets. `serverTime` is the UTC time of the PC in the last bootstrap. */
export function budgetsRefreshed(serverTime: string, now: number): { text: string; old: boolean } {
  // Python sends microseconds, which not every JavaScript engine can read.
  const at = Date.parse(`${serverTime.slice(0, 19)}Z`);
  if (Number.isNaN(at)) return { text: "The time of the last refresh from the PC is unknown.", old: true };
  const old = now - at > STALE_MS;
  return { text: `Last refresh from the PC: ${new Date(at).toLocaleString()}.${old ? " The budgets can have changed since. Sync to refresh them." : ""}`, old };
}

/** What a tap on "Sync now" does. */
export function syncAction(pending: number): string {
  if (pending === 0) return "Gets the changes of the PC. This phone has nothing to send.";
  if (pending > MAX_CHANGES) return `Sends the first ${MAX_CHANGES} of ${pending} changes to the PC, then gets the changes of the PC. Sync again for the rest.`;
  return `Sends ${many(pending, "change")} to the PC, then gets the changes of the PC.`;
}

export function syncResult(sent: number, conflicts: number, failed: number): string {
  return [
    sent > 0 ? `The last sync sent ${many(sent, "change")} to the PC and got the changes of the PC.` : "The last sync got the changes of the PC.",
    conflicts > 0 && `${many(conflicts, "entry needs", "entries need")} your choice.`,
    failed > 0 && `${many(failed, "entry was", "entries were")} not accepted.`,
  ].filter(Boolean).join(" ");
}

export type Ledger = {
  expenses: Expense[]; incomes: Income[]; savings: SavingsEntry[];
  accounts: TermAccount[]; loans: Loan[]; holdings: Holding[];
};
export type RecordKind = "expense" | "income" | "savings" | "account" | "loan" | "holding";

const NAMES: Record<string, string> = {
  expenses: "Expense", income: "Income", savings: "Savings move",
  savings_accounts: "Term account", loans: "Loan", holdings: "Asset",
};
export const tableName = (table: string) => NAMES[table] ?? table;

/** A queued change in words. `kind` is the form that can correct it; a deleted record has none. */
export function describeChange({ table, id, fields }: ChangeInput, ledger: Ledger, { money, expenseMoney }: Pick<DisplayMoney, "money" | "expenseMoney">): { text: string; kind: RecordKind | null } {
  const line = (kind: RecordKind, value: number | string, ...parts: string[]) =>
    ({ text: [`${tableName(table)} ${typeof value === "string" ? value : money(value)}`, ...parts.filter(Boolean)].join(" · "), kind });
  if (table === "expenses") {
    const row = ledger.expenses.find((x) => x.id === id);
    if (row) return line("expense", expenseMoney(row), row.category, row.description, row.createdAt.slice(0, 10));
  } else if (table === "income") {
    const row = ledger.incomes.find((x) => x.id === id);
    if (row) return line("income", row.amountEur, row.source, row.createdAt.slice(0, 10));
  } else if (table === "savings") {
    const row = ledger.savings.find((x) => x.id === id);
    if (row) return line("savings", row.amountEur, row.goalName, row.createdAt.slice(0, 10));
  } else if (table === "savings_accounts") {
    const row = ledger.accounts.find((x) => x.id === id);
    if (row) return line("account", row.amountEur, row.goalName);
  } else if (table === "loans") {
    const row = ledger.loans.find((x) => x.id === id);
    if (row) return line("loan", row.principalEur, row.name);
  } else if (table === "holdings") {
    const row = ledger.holdings.find((x) => x.id === id);
    if (row) return line("holding", row.costEur, row.symbol);
  }
  const name = fields.name ?? fields.symbol;
  return { text: `${tableName(table)}${fields.deleted_at ? " deleted" : ""}${name ? ` · ${String(name)}` : ""}`, kind: null };
}
