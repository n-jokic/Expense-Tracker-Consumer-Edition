/**
 * Term-deposit FIN-05 chain - parity twin of finance.py:
 * months_between / compound_months / maturity_value / accrued_value /
 * calculate_term_payout with the locked early-withdrawal policy.
 * Pinned by protocol/golden/terms.json.
 */
import { pyRound } from "./money.ts";
import { q2 } from "./portfolio.ts";

function normDate(d: string | null | undefined): string | null {
  return typeof d === "string" && /^\d{4}-\d{2}-\d{2}$/.test(d) ? d : null;
}
function daysBetween(fromISO: string, toISO: string): number {
  return Math.round((Date.parse(toISO + "T00:00:00Z") - Date.parse(fromISO + "T00:00:00Z")) / 86400000);
}

/** Whole calendar months start to end; partial month does NOT count. */
export function monthsBetween(startISO: string, endISO: string): number {
  const s = new Date(startISO + "T00:00:00Z");
  const e = new Date(endISO + "T00:00:00Z");
  if (endISO <= startISO) return 0;
  let months = (e.getUTCFullYear() - s.getUTCFullYear()) * 12 + (e.getUTCMonth() - s.getUTCMonth());
  if (e.getUTCDate() < s.getUTCDate()) months -= 1;
  return Math.max(months, 0);
}

/** Value after N whole months of monthly compounding (banker round). */
export function compoundMonths(amount: number, annualRatePct: number, months: number): number {
  if (!(amount > 0) || !(months > 0)) return pyRound(amount, 2);
  return pyRound(amount * Math.pow(1 + annualRatePct / 100 / 12, months), 2);
}

export function maturityValue(amount: number, annualRatePct: number,
  startISO: string, maturityISO: string): number {
  return compoundMonths(amount, annualRatePct, monthsBetween(startISO, maturityISO));
}

export function accruedValue(amount: number, annualRatePct: number,
  startISO: string, asofISO: string | null): number {
  const asof = normDate(asofISO);
  if (!asof || asof <= startISO) return pyRound(amount, 2);
  return compoundMonths(amount, annualRatePct, monthsBetween(startISO, asof));
}

export type TermPayoutInput = {
  amountEur: number;
  annualRatePct: number;
  startDate?: string | null;
  endDate?: string | null;
  maturityDate?: string | null;
  earlyAnnualRatePct?: number | null;
  withdrawalKind?: "matured" | "early" | "no_dates" | null;
};
export type TermPayout = { payoutEur: number; principalEur: number;
  interestEur: number; rateApplied: number; kind: string };

export function calculateTermPayout(input: TermPayoutInput): TermPayout {
  const p = q2(Number(input.amountEur) || 0);
  let kind: string = input.withdrawalKind ?? "early";
  if (kind !== "matured" && kind !== "early" && kind !== "no_dates") kind = "early";
  const start = normDate(input.startDate);
  const end = normDate(input.endDate);
  if (kind === "no_dates" || !start || !end) {
    return { payoutEur: p, principalEur: p, interestEur: 0, rateApplied: 0, kind: "no_dates" };
  }
  const mat = normDate(input.maturityDate);
  if (kind === "matured" && mat !== null && end >= mat) {
    const mv = maturityValue(p, Number(input.annualRatePct) || 0, start, mat);
    let interest = mv - p;
    if (interest < 0) interest = 0;
    interest = q2(interest);
    return { payoutEur: q2(p + interest), principalEur: p, interestEur: interest,
      rateApplied: Number(input.annualRatePct) || 0, kind: "matured" };
  }
  // early withdrawal
  if (input.earlyAnnualRatePct == null) {
    return { payoutEur: p, principalEur: p, interestEur: 0, rateApplied: 0, kind: "early" };
  }
  let days = daysBetween(start, end);
  if (days < 0) days = 0;
  const rate = Number(input.earlyAnnualRatePct);
  const interest = q2(p * rate / 36500 * days);
  return { payoutEur: q2(p + interest), principalEur: p, interestEur: interest,
    rateApplied: rate, kind: "early" };
}
