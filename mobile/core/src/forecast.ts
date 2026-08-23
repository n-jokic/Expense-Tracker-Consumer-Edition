/**
 * Burn-rate forecast primitives (mobile parity with forecasting.py).
 * Pinned by protocol/golden/forecast.json (tools/forecast_fixtures.py):
 * period_days, period_average_projection, seven_day_projection
 * (empty-window falls back to period average), budget_status, and the
 * naive +-15% projection band.
 */

export type YMD = { year: number; month: number; day: number };

export function daysBetween(a: Date, b: Date): number {
  const MS = 86400000;
  const ua = Date.UTC(a.getFullYear(), a.getMonth(), a.getDate());
  const ub = Date.UTC(b.getFullYear(), b.getMonth(), b.getDate());
  return Math.round((ub - ua) / MS);
}

export function periodDays(periodStart: Date, periodEnd: Date, today: Date): {
  daysInPeriod: number; daysElapsed: number; daysRemaining: number;
} {
  const daysInPeriod = daysBetween(periodStart, periodEnd) + 1;
  const daysElapsed = Math.max(daysBetween(periodStart, today) + 1, 1);
  const daysRemaining = Math.max(daysBetween(today, periodEnd), 0);
  return { daysInPeriod, daysElapsed, daysRemaining };
}

export function periodAverageProjection(
  totalSpent: number, daysElapsed: number, daysInPeriod: number,
): { dailyAvg: number; projected: number } {
  const dailyAvg = daysElapsed > 0 ? totalSpent / daysElapsed : 0.0;
  return { dailyAvg, projected: dailyAvg * daysInPeriod };
}

export function sevenDayProjection(
  recentSum: number, recentCount: number, totalSpent: number,
  daysElapsed: number, daysInPeriod: number, window = 7,
): { dailyAvg: number; projected: number } {
  const nDays = Math.min(Math.max(daysElapsed, 1), window);
  if (recentCount === 0) {
    // Empty recent window falls back to the period average — a zero
    // daily average would project a zero total.
    return periodAverageProjection(totalSpent, daysElapsed, daysInPeriod);
  }
  const dailyAvg = recentSum / nDays;
  return { dailyAvg, projected: dailyAvg * daysInPeriod };
}

export type BudgetStatus = { overUnder: number; onTrack: boolean; targetPerDay: number };

export function budgetStatus(
  projected: number, spent: number, budget: number, daysRemaining: number,
): BudgetStatus {
  const overUnder = projected - budget;
  const onTrack = budget === 0 || projected <= budget;
  const targetPerDay = budget > 0 ? (budget - spent) / Math.max(daysRemaining, 1) : 0.0;
  return { overUnder, onTrack, targetPerDay };
}

export function projectionBand(projectedTotal: number): { lower: number; upper: number } {
  const p = Math.max(Number(projectedTotal ?? 0) || 0.0, 0.0);
  return { lower: p * 0.85, upper: p * 1.15 };
}

export type ProjectionBreakdown = {
  fixed: number;
  discretionary: number;
  underFixed: boolean;
};

/** Fixed bills vs discretionary split; clamps and flags under-consumption. */
export function projectionBreakdown(
  projectedTotal: number | null,
  recurringTotal: number | null,
): ProjectionBreakdown {
  const proj = Math.max(Number(projectedTotal ?? 0) || 0.0, 0.0);
  const fixed = Math.max(Number(recurringTotal ?? 0) || 0.0, 0.0);
  const discretionary = Math.max(proj - fixed, 0.0);
  return { fixed, discretionary, underFixed: proj < fixed };
}

export type SavingsScenario = {
  projectedSpend: number;
  fixed: number;
  discretionary: number;
  monthlySavings: number;
  savingsRate: number | null;
};

/** What-if % change on fixed bills; salary<=0 yields rate null. */
export function savingsScenario(
  monthlySalary: number | null,
  fixedSpend: number | null,
  discretionarySpend: number | null,
  recurringDeltaPct = 0.0,
): SavingsScenario {
  const salary = Math.max(Number(monthlySalary ?? 0) || 0.0, 0.0);
  // Clamp AFTER the multiplier so an extreme cut (-150%) can't flip the
  // fixed slice negative — bills can shrink to zero, not below.
  const fixed = Math.max(
    (Number(fixedSpend ?? 0) || 0.0) * (1 + (Number(recurringDeltaPct ?? 0) || 0.0) / 100.0),
    0.0,
  );
  const disc = Math.max(Number(discretionarySpend ?? 0) || 0.0, 0.0);
  const spend = fixed + disc;
  return {
    projectedSpend: spend,
    fixed,
    discretionary: disc,
    monthlySavings: salary - spend,
    savingsRate: salary > 0 ? (salary - spend) / salary : null,
  };
}
