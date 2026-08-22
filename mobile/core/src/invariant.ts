/**
 * Canonical virtual unallocated-funds invariant (FIN-01) — TS mirror.
 *
 * Mirrors services.finance_queries.unallocated_breakdown over plain row
 * arrays (the phone's local tables): column sums quantize to cents on the
 * SUMMED float via Decimal(str(x)).quantize, then combine exactly.
 * Verified against protocol/golden/money.json (seeded real DB).
 */
import { decimalStringToScaled } from "./money.ts";

export type UnallocatedInputs = {
  income: Array<Record<string, unknown>>;
  expenses: Array<Record<string, unknown>>;
  savings: Array<Record<string, unknown>>;
  accounts: Array<Record<string, unknown>>;
  loans: Array<Record<string, unknown>>;
  holdings: Array<Record<string, unknown>>;
};

function coerce(v: unknown): number {
  // pandas to_numeric(errors=coerce).fillna(0) equivalent for our data:
  if (v === null || v === undefined || v === "") return 0;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : 0;
}

/** float column sum -> cents BigInt, mirroring _sum_col/_to_cents. */
function sumCents(rows: Array<Record<string, unknown>>, key: string): bigint {
  let total = 0;
  for (const r of rows) total += coerce(r[key]);
  if (!Number.isFinite(total)) return 0n;
  return decimalStringToScaled(String(total), 2);
}

export function unallocatedBreakdown(inputs: UnallocatedInputs): Record<string, number> {
  const inflows = sumCents(inputs.income, "actual_eur");
  const financing = sumCents(inputs.loans, "principal_eur");
  const outflows = sumCents(inputs.expenses, "amount_eur");
  const savingsAlloc = sumCents(inputs.savings, "deposited_eur");
  let termAlloc = 0n;
  if (inputs.accounts.length > 0) {
    const active = inputs.accounts.filter(
      (a) => (a["status"] ?? "active") !== "closed",
    );
    termAlloc = sumCents(active, "amount_eur");
  }
  const holdingsAlloc = sumCents(inputs.holdings, "cost_eur");
  const unallocated = inflows + financing - outflows - (savingsAlloc + termAlloc + holdingsAlloc);
  const f = (c: bigint): number => Number(c) / 100;
  return {
    inflows_eur: f(inflows),
    financing_inflows_eur: f(financing),
    outflows_eur: f(outflows),
    savings_allocations_eur: f(savingsAlloc),
    term_allocations_eur: f(termAlloc),
    holdings_allocations_eur: f(holdingsAlloc),
    unallocated_eur: f(unallocated),
  };
}
