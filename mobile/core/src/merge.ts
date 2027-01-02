/**
 * Server snapshot row -> local store record mappers. Field names follow the
 * ORM serialization captured in protocol/golden/sync.json; EUR values are
 * authoritative (the server recomputes them). Business `date` wins over
 * created_at so month filtering matches desktop semantics.
 */

import type { RecurringTemplate } from "./recurring.ts";
import { planSnapshotMerge, type ChangeInput, type SyncSnapshot } from "./sync.ts";

function str(v: unknown, fallback = ""): string {
  return typeof v === "string" ? v : v == null ? fallback : String(v);
}
function num(v: unknown): number {
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : 0;
}
function day(v: unknown): string {
  return typeof v === "string" && v.length >= 10 ? v.slice(0, 10) : "";
}
function nullableStr(v: unknown): string | null {
  return typeof v === "string" && v.length > 0 ? v : null;
}
function nullableNum(v: unknown): number | null {
  if (v == null) return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}
function boundedParticipants(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((p): p is string => typeof p === "string").slice(0, 100) : [];
}
function boundedChecklist(v: unknown): Array<{ text: string; done: boolean }> {
  return Array.isArray(v)
    ? v
        .filter((c): c is { text: string; done: boolean } =>
          typeof c === "object" && c !== null && typeof (c as { text?: unknown }).text === "string")
        .map((c) => ({ text: c.text, done: c.done === true }))
        .slice(0, 100)
    : [];
}

export type ExpenseRow = { id: string; amount: number | null; amountEur: number; currency: string; category: string; subcategory: string | null; description: string; notes: string | null; createdAt: string; tripId: string | null; recTemplateId: string | null; recurring: boolean };
export function rowToExpense(row: Record<string, unknown>): ExpenseRow {
  return {
    id: str(row.id),
    amount: nullableNum(row.amount),
    amountEur: num(row.amount_eur),
    currency: str(row.currency, "EUR"),
    category: str(row.category),
    // An empty value on the PC is known to be empty. A missing one is unknown.
    subcategory: row.subcategory === undefined ? null : str(row.subcategory),
    description: str(row.description),
    notes: row.notes === undefined ? null : str(row.notes),
    createdAt: str(row.date ?? row.created_at ?? "").slice(0, 10),
    tripId: nullableStr(row.trip_id),
    // Like the subcategory: "" is no bill, null is unknown.
    recTemplateId: row.rec_template_id === undefined ? null : str(row.rec_template_id),
    recurring: row.recurring === true,
  };
}

/** Names the part of the PC app that wrote a savings or income entry, or null for an entry of the
 *  user. The PC refuses changes of its money and its day, and its deletion. Mirrors
 *  _system_leg_owner and _owned_by_other_flow. */
export function managedBy(table: "income" | "savings", row: Record<string, unknown>): string | null {
  const ref = str(row.settlement_ref);
  if (table === "savings" && isTermTransfer(row)) return "term deposit";
  if (str(row.accrual_key) || ref.startsWith("savings-interest:")) return "monthly interest";
  if (ref.startsWith("term-settle:")) return "term deposit interest";
  if (ref.startsWith("wishlist-buy:")) return "planned purchase";
  if (ref.startsWith("sell:") || ref.startsWith("portfolio-import:")) return "investment sale";
  // An entry of an income card is the user's own.
  return ref && !(table === "income" && ref.startsWith("tpl:")) ? "automatic entry" : null;
}

export type IncomeRow = { id: string; source: string; amountEur: number; createdAt: string; managedBy: string | null };
export function rowToIncome(row: Record<string, unknown>): IncomeRow {
  return {
    id: str(row.id),
    source: str(row.source),
    amountEur: num(row.actual_eur),
    createdAt: str(row.date ?? row.created_at ?? "").slice(0, 10),
    managedBy: managedBy("income", row),
  };
}

export type LoanRow = { id: string; name: string; principalEur: number; status: string | null };
export function rowToLoan(row: Record<string, unknown>): LoanRow {
  return { id: str(row.id), name: str(row.name), principalEur: num(row.principal_eur),
    // The PC reads an empty status as active. A missing one is unknown.
    status: row.status === undefined ? null : str(row.status, "active") };
}

export type HoldingRow = { id: string; symbol: string; costEur: number; quantity: number | null };
export function rowToHolding(row: Record<string, unknown>): HoldingRow {
  return { id: str(row.id), symbol: str(row.symbol), costEur: num(row.cost_eur), quantity: nullableNum(row.quantity) };
}

/** Mirrors finance.without_term_transfers: a move between a goal and its term
 *  deposit is not a new deposit or withdrawal. */
export function isTermTransfer(row: Record<string, unknown>): boolean {
  return /^(Term opened|Term amount changed|Term settlement|Opening term allocation): /.test(str(row.notes))
    || /^(term-edit:|term-settle:.*:p$)/.test(str(row.settlement_ref));
}

export type SavingsEntryRow = { id: string; goalName: string; amountEur: number; createdAt: string; termTransfer?: boolean; managedBy: string | null };
export function rowToSavingsEntry(row: Record<string, unknown>): SavingsEntryRow {
  return {
    id: str(row.id),
    goalName: str(row.goal_name),
    amountEur: num(row.deposited_eur),
    createdAt: day(row.date ?? row.created_at),
    termTransfer: isTermTransfer(row),
    managedBy: managedBy("savings", row),
  };
}

export type TermAccountRow = { id: string; goalName: string; amountEur: number; annualRate: number; status: "active" | "closed" };
export function rowToTermAccount(row: Record<string, unknown>): TermAccountRow {
  const status = str(row.status, "active");
  return {
    id: str(row.id),
    goalName: str(row.goal_name),
    amountEur: num(row.amount_eur),
    annualRate: num(row.annual_rate),
    status: status === "closed" ? "closed" : "active",
  };
}

export type Trip = {
  id: string;
  name: string;
  destination: string;
  startDate: string | null;
  endDate: string | null;
  envelopeEur: number;
  envelopeAmount: number | null;
  envelopeCurrency: string | null;
  envelopeRate: number | null;
  /** Wire: trips.envelope_rate_at (TRIP_SYNC_FIELDS) — when the rate was set. */
  envelopeRateAt: string | null;
  destCurrency: string;
  latitude: number | null;
  longitude: number | null;
  geocodedAt: string | null;
  archivedAt: string | null;
  deletedAt: string | null;
  revision: number;
  participants: string[];
  checklist: Array<{ text: string; done: boolean }>;
};
export function rowToTrip(row: Record<string, unknown>): Trip {
  return { id: str(row.id), name: str(row.name), destination: str(row.destination), startDate: nullableStr(row.start_date), endDate: nullableStr(row.end_date), envelopeEur: num(row.envelope_eur), envelopeAmount: nullableNum(row.envelope_amount), envelopeCurrency: nullableStr(row.envelope_currency), envelopeRate: nullableNum(row.envelope_rate), envelopeRateAt: nullableStr(row.envelope_rate_at), destCurrency: str(row.dest_currency, "EUR"), latitude: nullableNum(row.latitude), longitude: nullableNum(row.longitude), geocodedAt: nullableStr(row.geocoded_at), archivedAt: nullableStr(row.archived_at), deletedAt: nullableStr(row.deleted_at), revision: Math.max(0, Math.trunc(num(row.revision))), participants: boundedParticipants(row.participants_json), checklist: boundedChecklist(row.checklist_json) };
}

/** A recurring bill of the PC. The phone only reads it. */
export type RecurringRow = RecurringTemplate & {
  category: string; amount: number | null; amount_eur: number; currency: string;
};
export function rowToRecurring(row: Record<string, unknown>): RecurringRow {
  return {
    id: str(row.id),
    description: str(row.description),
    category: str(row.category),
    amount: nullableNum(row.amount),
    currency: str(row.currency, "EUR"),
    amount_eur: num(row.amount_eur),
    active: row.active === true,
    start_month: nullableStr(row.start_month),
    due_day: nullableNum(row.due_day),
    notes: nullableStr(row.notes),
  };
}

export type SnapshotStore = {
  upsertSynced(rows: {
    expenses?: ExpenseRow[];
    incomes?: IncomeRow[];
    savingsEntries?: SavingsEntryRow[];
    accounts?: TermAccountRow[];
    loans?: LoanRow[];
    holdings?: HoldingRow[];
    recurring?: RecurringRow[];
    trips?: Trip[];
  }): Promise<void>;
  deleteExpense(id: string): Promise<void>;
  deleteIncome(id: string): Promise<void>;
  deleteSavings(id: string): Promise<void>;
  deleteAccount(id: string): Promise<void>;
  deleteLoan(id: string): Promise<void>;
  deleteHolding(id: string): Promise<void>;
  deleteRecurring(id: string): Promise<void>;
  /** Also removes the link of its expenses, as the PC does. */
  deleteTrip(id: string): Promise<void>;
};

/** True for a server row, or a queued change, that means "deleted".
 *  Loans, holdings and trips have only deleted_at. Older app versions deleted a
 *  holding by setting its position to zero. */
export function isDeletion(table: string, row: Record<string, unknown>): boolean {
  if (row.is_deleted === true) return true;
  if (table !== "loans" && table !== "holdings" && table !== "trips") return false;
  return row.deleted_at != null || (table === "holdings"
    && row.quantity === 0 && row.cost_total === 0 && row.cost_eur === 0);
}

/** Apply server rows without turning delete markers back into ledger rows. */
export async function applySnapshotRows(
  store: SnapshotStore,
  snapshot: SyncSnapshot,
  preserve: ChangeInput[] = [],
): Promise<void> {
  const by: Record<string, Record<string, unknown>[]> = {};
  const tombstones: Array<{ table: string; id: string }> = [];
  const pending = new Map(preserve.map((e) => [`${e.table}:${e.id}`, e.fields]));
  for (const p of planSnapshotMerge(snapshot)) {
    const fields = pending.get(`${p.table}:${p.id}`);
    if (fields && isDeletion(p.table, fields)) continue;
    if (isDeletion(p.table, p.row) && fields === undefined) {
      tombstones.push({ table: p.table, id: p.id });
      continue;
    }
    (by[p.table] ??= []).push(fields ? { ...p.row, ...fields } : p.row);
  }
  // Deliberate silent drop: `by` collects every snapshot table, but only the
  // six on-device ledger tables and the read-only recurring bills and trips are mapped into
  // upsertSynced. Rows of the dashboards (see the fixture's snapshot_tables) are
  // intentionally NOT persisted: the phone keeps no local table for them
  // (dashboards stay server-authoritative). Extending SnapshotStore.upsertSynced
  // and the store schema is the required route if one ever becomes storable.
  await store.upsertSynced({
    expenses: (by.expenses ?? []).map(rowToExpense),
    incomes: (by.income ?? []).map(rowToIncome),
    savingsEntries: (by.savings ?? []).map(rowToSavingsEntry),
    accounts: (by.savings_accounts ?? []).map(rowToTermAccount),
    loans: (by.loans ?? []).map(rowToLoan),
    holdings: (by.holdings ?? []).map(rowToHolding),
    recurring: (by.recurring ?? []).map(rowToRecurring),
    trips: (by.trips ?? []).map(rowToTrip),
  });
  for (const tombstone of tombstones) {
    if (tombstone.table === "expenses") await store.deleteExpense(tombstone.id);
    else if (tombstone.table === "income") await store.deleteIncome(tombstone.id);
    else if (tombstone.table === "savings") await store.deleteSavings(tombstone.id);
    else if (tombstone.table === "savings_accounts") await store.deleteAccount(tombstone.id);
    else if (tombstone.table === "loans") await store.deleteLoan(tombstone.id);
    else if (tombstone.table === "holdings") await store.deleteHolding(tombstone.id);
    else if (tombstone.table === "recurring") await store.deleteRecurring(tombstone.id);
    else if (tombstone.table === "trips") await store.deleteTrip(tombstone.id);
  }
}
