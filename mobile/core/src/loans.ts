/**
 * Loan schedule simulator - parity twin of finance.loan_schedule.
 * Interest books when a due date passes OR a payment lands in that
 * month; missed or partial payments extend payoff; surcharges count
 * as interest but only principal reduces the balance.
 * Pinned by protocol/golden/loans.json.
 */
import { annuityPayment } from "./finance.ts";
import { pyRound } from "./money.ts";

function daysInMonth(year: number, month: number): number {
  return new Date(year, month, 0).getDate();
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function normIso(d: string | null | undefined): string | null {
  return typeof d === "string" && /^\d{4}-\d{2}-\d{2}$/.test(d) ? d : null;
}

/** First occurrence of payment_day after start, clamped. */
export function firstDue(startISO: string, paymentDay: number): string {
  const parts = startISO.split("-");
  const y = Number(parts[0]), m = Number(parts[1]), d = Number(parts[2]);
  let ay = y, am = m;
  if (Math.min(paymentDay, daysInMonth(y, m)) <= d) {
    ay = y + Math.floor(m / 12);
    am = (m % 12) + 1;
  }
  return ay + "-" + pad2(am) + "-" + pad2(Math.min(paymentDay, daysInMonth(ay, am)));
}

/** The (k+1)-th due date: k months after first due, clamped. */
export function nextDue(startISO: string, paymentDay: number, k: number): string {
  const first = firstDue(startISO, paymentDay);
  const fp = first.split("-");
  const fy = Number(fp[0]), fm = Number(fp[1]);
  const total = fm - 1 + k;
  const year = fy + Math.floor(total / 12);
  const month = (total % 12) + 1;
  return year + "-" + pad2(month) + "-" + pad2(Math.min(paymentDay, daysInMonth(year, month)));
}

export type LoanPaymentRow = {
  date?: string | null;
  amount_eur?: number | null;
  surcharge_eur?: number | null;
  principal_eur?: number | null;
};
export type LoanScheduleResult = {
  monthlyPayment: number; remainingBalance: number; payoffAmount: number; remainingMonths: number;
  payoffDate: string | null; totalInterestPaid: number; scheduledInterestPaid: number;
  totalSurchargePaid: number; totalInterestRemaining: number | null;
  nextPayment: number; nextPaymentInterest: number; nextPaymentPrincipal: number;
  monthsPaid: number; totalCost: number;
};

export function loanSchedule(
  principal: number,
  annualRatePct: number,
  termMonths: number,
  startDate: string,
  paymentDay: number,
  payments: LoanPaymentRow[],
  asofISO: string,
): LoanScheduleResult {
  const monthly = annuityPayment(principal, annualRatePct, termMonths);
  const r = (annualRatePct / 100) / 12;
  const monthIndex = (iso: string, baseISO: string): number => {
    const p1 = iso.split("-");
    const p0 = baseISO.split("-");
    return (Number(p1[0]) - Number(p0[0])) * 12 + (Number(p1[1]) - Number(p0[1]));
  };
  const byDue: Record<string, number> = {};
  let surchargePaid = 0;
  const fd = firstDue(startDate, paymentDay);
  for (const p of payments ?? []) {
    const pDate = normIso(p.date);
    if (!pDate) continue;
    if (pDate > asofISO) continue;
    const total = Number(p.amount_eur ?? 0) || 0;
    const surcharge = Math.max(Number(p.surcharge_eur ?? 0) || 0, 0);
    let principalPaid = p.principal_eur == null ? total - surcharge : Number(p.principal_eur) || 0;
    principalPaid = Math.max(principalPaid, 0);
    const kk = monthIndex(pDate, fd);
    const due = nextDue(startDate, paymentDay, Math.max(kk, 0));
    byDue[due] = (byDue[due] ?? 0) + principalPaid;
    surchargePaid += surcharge;
  }
  let bal = Number(principal);
  let interestPaid = 0;
  let monthsPaid = 0;
  let payoff: string | null = null;
  const curK = monthIndex(asofISO, fd);
  let k = 0;
  while (bal > 0.005 && k <= Math.max(curK, 0) && k < 1200) {
    const due = nextDue(startDate, paymentDay, k);
    const bucketPay = byDue[due] ?? 0;
    if (due <= asofISO || bucketPay > 0.005) {
      const interestDue = bal * r;
      interestPaid += interestDue;
      bal += interestDue;
      monthsPaid += 1;
    }
    bal -= bucketPay;
    if (bal <= 0.005) {
      bal = 0;
      payoff = due;
      break;
    }
    k += 1;
  }
  // The payment of the current month is open, and not missed, up to and on its
  // due date. base = balance without the interest of that month; a payment made
  // now books that interest (growth).
  const dueLast = nextDue(startDate, paymentDay, k - 1);
  const isOpen = dueLast >= asofISO && (byDue[dueLast] ?? 0) <= 0.005;
  const growth = isOpen ? 1 + r : 1;
  const bookedToday = isOpen && dueLast === asofISO;
  const base = bookedToday ? bal / growth : bal;
  const settled = monthsPaid - (bookedToday ? 1 : 0);
  const payoffAmount = base * growth;
  // Up to half a cent per settled month, plus interest, is left over from
  // payments in whole cents: it goes into the last payment, not one more month.
  // 1e-6: floating-point remainder when each payment leaves exactly half a cent.
  const rounding = 0.005 * (r ? ((1 + r) ** settled - 1) / r : settled) + 1e-6;
  let remainingMonths = 0;
  if (bal > 0.005 && monthly > base * r) {
    const [exact, least] = [base, base - rounding].map((b) => Math.ceil(
      (r ? -Math.log(1 - b * r / monthly) / Math.log(1 + r) : b / monthly) - 1e-5));
    remainingMonths = Math.max(least, Math.min(exact, termMonths - settled), 1);
  }
  if (remainingMonths) {
    payoff = nextDue(startDate, paymentDay, (isOpen ? k - 1 : k) + remainingMonths - 1);
  }
  const interestRemaining = remainingMonths ? monthly * remainingMonths - bal : null;
  const nextInterest = bal > 0.005 ? Math.min(Math.max(base * r, 0), monthly) : 0;
  const nextPrincipal = bal > 0.005 ? Math.min(Math.max(monthly - nextInterest, 0), base) : 0;
  const nextPayment = (base - rounding) * growth <= monthly ? payoffAmount : monthly;
  const totalInterest = interestPaid + surchargePaid;
  return {
    monthlyPayment: pyRound(monthly, 2),
    remainingBalance: pyRound(bal, 2),
    payoffAmount: pyRound(payoffAmount, 2),
    remainingMonths,
    payoffDate: payoff,
    totalInterestPaid: pyRound(totalInterest, 2),
    scheduledInterestPaid: pyRound(interestPaid, 2),
    totalSurchargePaid: pyRound(surchargePaid, 2),
    totalInterestRemaining: interestRemaining === null ? null : pyRound(Math.max(interestRemaining, 0), 2),
    nextPayment: pyRound(nextPayment, 2),
    nextPaymentInterest: pyRound(nextInterest, 2),
    nextPaymentPrincipal: pyRound(nextPrincipal, 2),
    monthsPaid,
    totalCost: pyRound(principal + totalInterest + (interestRemaining === null ? 0 : Math.max(interestRemaining, 0)), 2),
  };
}

export type PaymentSplit = {
  balanceBefore: number; availableEur: number; principalEur: number;
  interestEur: number; surchargeEur: number; paysOff: boolean;
};

/**
 * Schedule-derived split for ONE new payment (parity twin of
 * finance.loan_payment_split). principal+interest+surcharge == amount,
 * cent-exact by construction.
 */
export function loanPaymentSplit(
  principal: number,
  annualRatePct: number,
  termMonths: number,
  startDate: string,
  paymentDay: number,
  payments: LoanPaymentRow[],
  paymentDateISO: string,
  amountEur: number,
  surchargeEur = 0,
): PaymentSplit {
  const total = pyRound(Number(amountEur ?? 0) || 0, 2);
  const surcharge = pyRound(Math.min(Math.max(Number(surchargeEur ?? 0) || 0, 0), total), 2);
  const available = pyRound(total - surcharge, 2);
  const sched = loanSchedule(principal, annualRatePct, termMonths, startDate, paymentDay, payments, paymentDateISO);
  const balBefore = sched.remainingBalance;
  const r = (annualRatePct / 100.0) / 12.0;
  let interest = Math.min(Math.max(balBefore, 0) * r, Math.max(available, 0));
  interest = Math.min(Math.max(pyRound(interest, 2), 0), Math.max(available, 0));
  return {
    balanceBefore: balBefore,
    availableEur: available,
    principalEur: pyRound(available - interest, 2),
    interestEur: interest,
    surchargeEur: surcharge,
    // Locked payoff invariant: |remaining| within EUR 0.01 counts as paid off.
    paysOff: available >= sched.payoffAmount - 0.01,
  };
}

/** Non-negative early-repayment surcharge (percent of amount, or fixed). */
export function calculateEarlyRepaymentSurcharge(amount: number, mode: string, value: number): number {
  const amt = Math.max(Number(amount ?? 0) || 0, 0);
  const val = Math.max(Number(value ?? 0) || 0, 0);
  if (mode === "percent") return amt * val / 100;
  return val;
}

/**
 * Weighted hourly income rate (parity twin of finance.derive_hourly_rate):
 * only Hourly rows with positive hours and finite EUR actuals contribute;
 * salary fallback divides by 160.
 */
export function deriveHourlyRate(
  incomeRows: Array<{ income_type?: string | null; hours?: unknown; actual_eur?: unknown }>,
  salaryEur = 0,
): { rate: number; source: "income" | "salary" | "none" } {
  let totalHours = 0;
  let totalActual = 0;
  for (const row of incomeRows ?? []) {
    if (String(row.income_type ?? "") !== "Hourly") continue;
    if (row.hours == null || row.actual_eur == null) continue;
    const hours = Number(row.hours);
    const actual = Number(row.actual_eur);
    if (!(hours > 0) || !Number.isFinite(hours) || !Number.isFinite(actual)) continue;
    totalHours += hours;
    totalActual += actual;
  }
  if (totalHours > 0) return { rate: totalActual / totalHours, source: "income" };
  const sal = Number(salaryEur ?? 0) || 0;
  if (sal > 0 && Number.isFinite(sal)) return { rate: sal / 160, source: "salary" };
  return { rate: 0, source: "none" };
}
