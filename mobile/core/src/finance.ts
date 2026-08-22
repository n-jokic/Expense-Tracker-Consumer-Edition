/**
 * mobile/core/src/finance.ts -- canonical loan math (TS mirror).
 *
 * Mirrors finance.py::annuity_payment and
 * services/finance_queries.py::loan_scenario cent-exact; verified against
 * protocol/golden/money.json. Regenerate fixtures before touching this.
 */
import { pyRound } from "./money.ts";

/** Mirrors finance.annuity_payment: amortized monthly payment. */
export function annuityPayment(
  principal: number,
  annualRatePct: number,
  termMonths: number,
): number {
  if (principal <= 0 || termMonths <= 0) return 0.0;
  const r = annualRatePct / 100 / 12;
  if (r === 0) return principal / termMonths;
  const growth = Math.pow(1 + r, termMonths);
  return (principal * r * growth) / (growth - 1);
}

export type LoanScenario = {
  principal_eur: number;
  annual_rate_pct: number;
  term_months: number;
  monthly_payment: number;
} & Partial<{
  extra_monthly_eur: number;
  monthly_with_extra: number;
  months_needed_with_extra: number;
  months_saved: number;
  interest_saved_eur: number;
}>;

/** Mirrors services.finance_queries.loan_scenario (pure, no DB). */
export function loanScenario(
  principalEur: number,
  annualRatePct: number,
  termMonths: number,
  extraMonthlyEur = 0.0,
): LoanScenario {
  const principal = Number(principalEur);
  const rate = Number(annualRatePct);
  const term = Math.trunc(termMonths);
  const extra = Number(extraMonthlyEur) || 0;
  const monthly = annuityPayment(principal, rate, term);
  const out: LoanScenario = {
    principal_eur: principal,
    annual_rate_pct: rate,
    term_months: term,
    monthly_payment: pyRound(monthly, 2),
  };
  if (extra <= 0) return out;
  const monthlyRate = rate / 1200;
  const payment = monthly + extra;
  let months: number;
  if (monthlyRate === 0) {
    months = Math.ceil(principal / payment);
  } else if (payment <= principal * monthlyRate) {
    months = term;
  } else {
    months = Math.max(
      1,
      Math.ceil(
        -Math.log(1 - (principal * monthlyRate) / payment) /
          Math.log(1 + monthlyRate),
      ),
    );
  }
  const normalInterest = monthly * term - principal;
  const extraInterest = payment * months - principal;
  out.extra_monthly_eur = pyRound(extra, 2);
  out.monthly_with_extra = pyRound(payment, 2);
  out.months_needed_with_extra = months;
  out.months_saved = Math.max(0, term - months);
  out.interest_saved_eur = pyRound(Math.max(0, normalInterest - extraInterest), 2);
  return out;
}
