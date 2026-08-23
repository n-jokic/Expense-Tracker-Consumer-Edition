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
