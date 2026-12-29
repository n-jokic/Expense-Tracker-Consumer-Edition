/**
 * Local store records -> server sync fields (the push half of merge.ts).
 *
 * Key sets are pinned in sync.golden.test.ts against changes the REAL API
 * accepted (protocol/golden/sync.json). The server recomputes every *_eur;
 * we still send our best-known EUR value so offline math stays truthful.
 *
 * Holding updates send only the symbol because the compact phone model does
 * not retain desktop quantity, original currency, or original-currency basis.
 */

export type ExpenseLike = { amount?: number | null; currency?: string; amountEur: number; category: string; subcategory?: string | null; description?: string | null; notes?: string | null; createdAt: string; tripId?: string | null };
export type IncomeLike = { source: string; amountEur: number; createdAt: string };
export type SavingsEntryLike = { goalName: string; amountEur: number; createdAt: string };
export type TermAccountLike = { goalName: string; amountEur: number; annualRate?: number; status: string };
export type LoanLike = { name: string; principalEur: number };
export type HoldingLike = { symbol: string; costEur: number };
export type TripLike = { name: string; destination?: string; startDate?: string | null; endDate?: string | null; envelopeEur?: number; envelopeAmount?: number | null; envelopeCurrency?: string | null; envelopeRate?: number | null; destCurrency?: string; latitude?: number | null; longitude?: number | null; geocodedAt?: string | null; archivedAt?: string | null; participants?: string[]; checklist?: Array<{ text: string; done: boolean }> };

export function tripToFields(t: TripLike): Record<string, unknown> {
  return { name: t.name, destination: t.destination ?? "", start_date: t.startDate ?? null, end_date: t.endDate ?? null, envelope_eur: t.envelopeEur ?? 0, envelope_amount: t.envelopeAmount ?? null, envelope_currency: t.envelopeCurrency ?? null, envelope_rate: t.envelopeRate ?? null, dest_currency: t.destCurrency ?? "EUR", latitude: t.latitude ?? null, longitude: t.longitude ?? null, geocoded_at: t.geocodedAt ?? null, archived_at: t.archivedAt ?? null, participants_json: (t.participants ?? []).slice(0, 100), checklist_json: (t.checklist ?? []).slice(0, 100) };
}

/** Trips tombstone: the trips schema has NO is_deleted column — deletion is
 *  deleted_at only (sync_core.py soft-delete cascade keys off deleted_at;
 *  an is_deleted field would be rejected as unknown and strand the outbox). */
export function tripDeletionFields(deletedAtIso: string): Record<string, unknown> {
  return { deleted_at: deletedAtIso };
}

export function expenseToFields(e: ExpenseLike): Record<string, unknown> {
  const currency = e.currency ?? "EUR";
  const amount = e.amount ?? (currency === "EUR" ? e.amountEur : null);
  return {
    date: e.createdAt,
    category: e.category,
    subcategory: e.subcategory ?? "",
    description: e.description ?? "",
    // An original amount that the phone does not know is never sent, and never as EUR.
    ...(amount !== null ? { amount, currency, amount_eur: e.amountEur } : {}),
    is_deleted: false,
    ...(e.notes != null ? { notes: e.notes } : {}),
    ...(e.tripId ? { trip_id: e.tripId } : {}),
  };
}

export function incomeToFields(i: IncomeLike): Record<string, unknown> {
  return {
    date: i.createdAt,
    source: i.source,
    income_type: "Other",
    actual: i.amountEur,
    currency: "EUR",
    actual_eur: i.amountEur,
    is_deleted: false,
  };
}

export function savingsEntryToFields(s: SavingsEntryLike): Record<string, unknown> {
  return {
    date: s.createdAt,
    goal_name: s.goalName,
    deposited: s.amountEur,
    currency: "EUR",
    deposited_eur: s.amountEur,
    is_deleted: false,
  };
}

export function termAccountToFields(a: TermAccountLike): Record<string, unknown> {
  return {
    goal_name: a.goalName,
    name: a.goalName,
    amount: a.amountEur,
    currency: "EUR",
    amount_eur: a.amountEur,
    annual_rate: a.annualRate ?? 0,
    status: a.status === "closed" ? "closed" : "active",
    is_deleted: false,
  };
}

export function loanToFields(l: LoanLike): Record<string, unknown> {
  // Only faithful fields travel: no fabricated rate/term — the server
  // column defaults apply and the user corrects them PC-side if needed.
  return {
    name: l.name,
    principal: l.principalEur,
    currency: "EUR",
    principal_eur: l.principalEur,
  };
}

export function newHoldingFields(h: HoldingLike): Record<string, unknown> {
  return {
    symbol: h.symbol,
    cost_total: h.costEur,
    currency: "EUR",
    cost_eur: h.costEur,
  };
}

/** Loans and holdings have no is_deleted column, only deleted_at. The name or
 *  symbol is required when a create is replaced by a pre-sync delete. */
export function loanDeletionFields(name: string, deletedAtIso: string): Record<string, unknown> {
  return { name, deleted_at: deletedAtIso };
}
export function holdingDeletionFields(symbol: string, deletedAtIso: string): Record<string, unknown> {
  return { symbol, deleted_at: deletedAtIso };
}

/**
 * Push fields for an edit: only what the user changed. The *ToFields mappers
 * above fill create defaults (EUR, no subcategory, "Other" income), which would
 * overwrite real server values if an edit sent them.
 *
 * A changed amount always travels with its currency; sent alone, the server
 * would convert it from the currency that the record has there. An expense has
 * its original currency. The other records are edited in EUR on the phone.
 */
export function changedFields(
  table: string,
  before: Record<string, unknown>,
  after: Record<string, unknown>,
): Record<string, unknown> {
  const fields = Object.fromEntries(Object.entries(after).filter(([k, v]) => v !== before[k]));
  if (table === "expenses") {
    // The EUR value alone is no edit: the PC would calculate it again with the rate of today.
    delete fields.amount_eur;
    if ("amount" in fields || "currency" in fields) {
      Object.assign(fields, { amount: after.amount, currency: after.currency, amount_eur: after.amount_eur });
    }
  } else if (["amount", "actual", "deposited", "principal"].some((k) => k in fields)) fields.currency = "EUR";
  // A subcategory belongs to its category, and the PC clears it when only the category arrives.
  if (table === "expenses" && ("category" in fields || "subcategory" in fields)) {
    fields.category = after.category;
    fields.subcategory = after.subcategory;
  }
  // The phone only knows a deposit's goal; the deposit's own name stays as is.
  if (table === "savings_accounts") delete fields.name;
  return fields;
}

/** Soft-delete marker for tombstone tables (expenses/income/savings/
 *  savings_accounts/recurring). Server validates deleted_at as datetime. */
export function deletionFields(deletedAtIso: string): Record<string, unknown> {
  return { is_deleted: true, deleted_at: deletedAtIso };
}
