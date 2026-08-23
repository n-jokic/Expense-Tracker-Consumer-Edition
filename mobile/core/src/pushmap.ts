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

export type ExpenseLike = { amountEur: number; category: string; note?: string | null; createdAt: string };
export type IncomeLike = { source: string; amountEur: number; createdAt: string };
export type SavingsEntryLike = { goalName: string; amountEur: number; createdAt: string };
export type TermAccountLike = { goalName: string; amountEur: number; annualRate?: number; status: string };
export type LoanLike = { name: string; principalEur: number };
export type HoldingLike = { symbol: string; costEur: number };

export function expenseToFields(e: ExpenseLike): Record<string, unknown> {
  return {
    date: e.createdAt,
    category: e.category,
    subcategory: "",
    description: e.note ?? "",
    amount: e.amountEur,
    currency: "EUR",
    amount_eur: e.amountEur,
    is_deleted: false,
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

/** Symbol is required when a create is replaced by a pre-sync delete. */
export function holdingDeletionFields(symbol: string): Record<string, unknown> {
  return { symbol, quantity: 0, cost_total: 0, cost_eur: 0 };
}

/** Soft-delete marker for tombstone tables (expenses/income/savings/
 *  savings_accounts/recurring). Server validates deleted_at as datetime. */
export function deletionFields(deletedAtIso: string): Record<string, unknown> {
  return { is_deleted: true, deleted_at: deletedAtIso };
}
