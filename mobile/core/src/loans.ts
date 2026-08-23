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

/** First occurrence of payment_day on/after start, clamped. */
export function firstDue(startISO: string, paymentDay: number): string {
  const parts = startISO.split("-");
  const y = Number(parts[0]), m = Number(parts[1]), d = Number(parts[2]);
  let ay = y, am = m;
  if (paymentDay < d) {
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
  monthlyPayment: number; remainingBalance: number; remainingMonths: number;
  payoffDate: string | null; totalInterestPaid: number; scheduledInterestPaid: number;
  totalSurchargePaid: number; totalInterestRemaining: number | null;
  nextPaymentInterest: number; nextPaymentPrincipal: number;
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
  let remainingMonths = 0;
  if (bal > 0.005) {
    if (r === 0) {
      remainingMonths = monthly > 0 ? Math.ceil(bal / monthly - 1e-9) : 0;
    } else if (monthly > bal * r) {
      remainingMonths = Math.ceil(-Math.log(1 - bal * r / monthly) / Math.log(1 + r));
    }
  }
  if (remainingMonths) {
    const lastIdx = k - 1;
    const dueLast = nextDue(startDate, paymentDay, lastIdx);
    const nextIdx = (dueLast > asofISO && (byDue[dueLast] ?? 0) <= 0.005) ? lastIdx : lastIdx + 1;
    payoff = nextDue(startDate, paymentDay, nextIdx + remainingMonths - 1);
  }
  const interestRemaining = remainingMonths ? monthly * remainingMonths - bal : null;
  const nextInterest = bal > 0.005 ? Math.min(Math.max(bal * r, 0), monthly) : 0;
  const nextPrincipal = bal > 0.005 ? Math.min(Math.max(monthly - nextInterest, 0), bal) : 0;
  const totalInterest = interestPaid + surchargePaid;
  return {
    monthlyPayment: pyRound(monthly, 2),
    remainingBalance: pyRound(bal, 2),
    remainingMonths,
    payoffDate: payoff,
    totalInterestPaid: pyRound(totalInterest, 2),
    scheduledInterestPaid: pyRound(interestPaid, 2),
    totalSurchargePaid: pyRound(surchargePaid, 2),
    totalInterestRemaining: interestRemaining === null ? null : pyRound(Math.max(interestRemaining, 0), 2),
    nextPaymentInterest: pyRound(nextInterest, 2),
    nextPaymentPrincipal: pyRound(nextPrincipal, 2),
    monthsPaid,
    totalCost: pyRound(principal + totalInterest + (interestRemaining === null ? 0 : Math.max(interestRemaining, 0)), 2),
  };
}
