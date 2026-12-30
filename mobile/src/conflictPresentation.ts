import type { DisplayMoney } from "../core/src/displayMoney.ts";
import { originalAmount } from "../core/src/conversion.ts";
import { isDeletion, rowToExpense, rowToHolding, rowToIncome, rowToLoan, rowToSavingsEntry, rowToTermAccount } from "../core/src/merge.ts";
import { dayLabel } from "../core/src/periods.ts";
import type { ConflictJson } from "./syncClient.ts";
import { describeChange, type Ledger } from "./syncText.ts";

const MAX_FIELDS = 20;
const MAX_KEY_LENGTH = 48;
const MAX_VALUE_LENGTH = 160;
const MAX_DEPTH = 2;
const MAX_NESTED_KEYS = 8;

/** Names for the user. Every other field gets its own name without the underscores. */
const NAMES: Record<string, string> = {
  actual: "Amount", deposited: "Amount", rate: "Hourly rate", cost_total: "Cost basis", goal_name: "Goal", trip_id: "Trip",
  early_repayment_surcharge_value: "Early repayment fee",
};
/** The numbers in the currency of the entry, each with the field of its value in EUR. */
const MONEY: Record<string, string> = {
  amount: "amount_eur", actual: "actual_eur", budgeted: "budgeted_eur", rate: "", deposited: "deposited_eur",
  principal: "principal_eur", cost_total: "cost_eur", early_repayment_surcharge_value: "",
};

export type ConflictField = {
  name: string;
  device: string;
  server: string;
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function truncate(value: string, max: number): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

function keysOf(value: Record<string, unknown>): string[] {
  try {
    return Object.keys(value).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  } catch {
    return [];
  }
}

function read(value: Record<string, unknown>, key: string): unknown {
  try {
    return value[key];
  } catch {
    return "[unavailable]";
  }
}

function formatValue(value: unknown, depth = 0, seen = new WeakSet<object>()): string {
  if (depth > MAX_DEPTH) return "[depth limited]";
  if (value === null || value === undefined || value === "") return "(empty)";
  if (typeof value === "string") return truncate(value, MAX_VALUE_LENGTH);
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "bigint") {
    return String(value);
  }
  if (typeof value === "function" || typeof value === "symbol") return `[${typeof value}]`;
  if (seen.has(value)) return "[circular]";
  seen.add(value);

  const record = value as Record<string, unknown>;
  const keys = keysOf(record);
  const parts = keys
    .slice(0, MAX_NESTED_KEYS)
    .map((key) => `${truncate(key, MAX_KEY_LENGTH)}: ${formatValue(read(record, key), depth + 1, seen)}`);
  if (keys.length > MAX_NESTED_KEYS) parts.push("…");
  seen.delete(value);
  return truncate(`{${parts.join(", ")}}`, MAX_VALUE_LENGTH);
}

function has(value: Record<string, unknown>, key: string): boolean {
  try {
    return Object.prototype.hasOwnProperty.call(value, key);
  } catch {
    return false;
  }
}

/** The fields that the phone sent and that are different on the PC, with readable names.
 *  "Keep mine" writes only fields that the phone sent. */
export function formatConflictFields(deviceValue: unknown, serverValue: unknown): ConflictField[] {
  const device = isRecord(deviceValue) ? deviceValue : {};
  const server = isRecord(serverValue) ? serverValue : {};
  const raw = (value: unknown) => JSON.stringify(value ?? "");
  // The text of the card says what was deleted.
  const keys = new Set(keysOf(device).filter((key) => key !== "is_deleted" && key !== "deleted_at"
    && raw(read(device, key)) !== raw(read(server, key))));
  // An amount, its currency and its value in EUR are one change. A fee can also be a percentage.
  const money = Object.keys(MONEY).filter((key) => has(device, key)
    && !(key === "early_repayment_surcharge_value" && (device.early_repayment_surcharge_type ?? server.early_repayment_surcharge_type) === "percent"));
  const newCurrency = keys.has("currency");
  for (const key of money) {
    if (newCurrency || keys.has(MONEY[key])) keys.add(key);
    keys.delete(MONEY[key]);
  }
  if (money.length > 0) keys.delete("currency");

  return [...keys].map((key) => {
    const [mine, theirs] = [read(device, key), read(server, key)];
    // Long texts can be different only after the part that fits on the card.
    let start = 0;
    if (typeof mine === "string" && typeof theirs === "string" && Math.max(mine.length, theirs.length) > MAX_VALUE_LENGTH) {
      while (start < mine.length && mine[start] === theirs[start]) start += 1;
      start = Math.max(0, start - 40);
    }
    const text = (side: Record<string, unknown>, value: unknown) => {
      if (!has(side, key)) return "Not present";
      if (typeof value === "number" && money.includes(key)) {
        const eur = side[MONEY[key]];
        const amount = Number(value.toFixed(2)) === value ? value.toFixed(2) : String(value);
        return `${amount} ${String(side.currency ?? server.currency ?? "")}`.trim()
          + (typeof eur === "number" && eur !== value ? ` (${originalAmount(eur, "EUR")})` : "");
      }
      if (typeof value !== "string") return formatValue(value);
      return /(^|_)date$/.test(key) && /^\d{4}-\d\d-\d\d$/.test(value) ? dayLabel(value) : formatValue(start > 0 ? `…${value.slice(start)}` : value);
    };
    const name = NAMES[key] ?? `${key.charAt(0).toUpperCase()}${key.slice(1)}`.replaceAll("_", " ").replace(/ eur$/, " (EUR)");
    return { name: truncate(name, MAX_KEY_LENGTH), device: text(device, mine), server: text(server, theirs) };
  }).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
}

/** Everything that the card of a conflict says. `more` counts the fields that it does not list. */
export function describeConflict(
  { table_name: table, record_id: id, device_value, server_value }: Pick<ConflictJson, "table_name" | "record_id" | "device_value" | "server_value">,
  ledger: Ledger, shown: Pick<DisplayMoney, "money" | "expenseMoney">,
): { text: string; note: string | null; fields: ConflictField[]; more: number } {
  const device = device_value ?? {};
  const server = server_value ?? {};
  // An entry that is not on this phone, because it was deleted, is named after the version of the PC.
  const row = { ...server, id };
  const fromPc = <T>(name: string, read: (row: Record<string, unknown>) => T) => server_value && table === name ? [read(row)] : [];
  const change = { table, id, fields: { ...server, ...device, deleted_at: null } };
  const onPhone = describeChange(change, ledger, shown);
  const entry = onPhone.kind ? onPhone.text : describeChange(change, {
    expenses: fromPc("expenses", rowToExpense), incomes: fromPc("income", rowToIncome), savings: fromPc("savings", rowToSavingsEntry),
    accounts: fromPc("savings_accounts", rowToTermAccount), loans: fromPc("loans", rowToLoan), holdings: fromPc("holdings", rowToHolding),
  }, shown).text;

  const deletedHere = isDeletion(table, device);
  // An entry that is on the phone again was restored on the PC after the conflict.
  const deletedOnPc = !onPhone.kind && isDeletion(table, server);
  const fields = !deletedHere ? formatConflictFields(device, server) : deletedOnPc ? [] : [{ name: "Deleted", device: "Yes", server: "No" }];
  const what = deletedHere && deletedOnPc ? "deleted on the phone and on the PC."
    : deletedOnPc ? "changed on the phone and deleted on the PC."
    : `${deletedHere ? "deleted on the phone and changed" : "changed on the phone and"} on the PC. Choose the version to keep.`;
  const note = deletedOnPc ? "It stays deleted with either choice."
    : deletedHere ? null
    : table === "expenses" && "date" in device && !("amount" in device) && device.date !== server.date && server.currency !== "EUR"
      ? "With “Keep mine” the value in EUR can change too, because the rate of the new day can be different."
    : fields.length > 0 ? null
    : Object.keys(device).length > 0 ? "The values that the phone sent are the same on the PC."
    : "No field values available to compare.";
  return { text: `${entry} was ${what}`, note, fields: fields.slice(0, MAX_FIELDS), more: Math.max(0, fields.length - MAX_FIELDS) };
}
