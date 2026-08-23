/**
 * Forecast primitive goldens: replays forecasting.py burn-rate math from
 * protocol/golden/forecast.json (tools/forecast_fixtures.py).
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/forecast.json"), "utf-8"));

import { budgetStatus, mlForecastEligible, monthlyTotals,
  periodAverageProjection, periodDays, projectionBand,
  projectionBreakdown, savingsScenario, elapsedMonths,
  sevenDayProjection } from "../src/forecast.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

function d(iso: string): Date {
  const [y, mo, da] = iso.split("-").map(Number);
  return new Date(y, mo - 1, da);
}

for (const c of fx.days_cases) {
  const [psIso, tdIso] = c.label.split("|");
  const ps = d(psIso);
  const td = d(tdIso);
  // periodEnd derived as start + daysInPeriod-1 days:
  const pe2 = new Date(ps); pe2.setDate(pe2.getDate() + c.days_in_period - 1);
  const r = periodDays(ps, pe2, td);
  check(`days ${c.label}`, r.daysInPeriod === c.days_in_period &&
    r.daysElapsed === c.days_elapsed && r.daysRemaining === c.days_remaining,
    JSON.stringify(r));
}

function approx(a: number, b: number): boolean { return Math.abs(a - b) < 1e-9; }

for (const c of fx.projection_cases) {
  const p = periodAverageProjection(c.total_spent, c.days_elapsed, c.days_in_period);
  check(`period proj de=${c.days_elapsed} spent=${c.total_spent}`,
    approx(p.dailyAvg, c.period_daily_avg) && approx(p.projected, c.period_projected),
    JSON.stringify(p));
  const s = sevenDayProjection(c.recent_sum, c.recent_count, c.total_spent,
    c.days_elapsed, c.days_in_period);
  check(`seven proj rc=${c.recent_count} rs=${c.recent_sum}`,
    approx(s.dailyAvg, c.seven_daily_avg) && approx(s.projected, c.seven_projected),
    JSON.stringify(s));
}

for (const c of fx.band_cases) {
  const b = projectionBand(c.x);
  check(`band x=${c.x}`, approx(b.lower, c.lower) && approx(b.upper, c.upper));
}

for (const c of fx.breakdown_cases ?? []) {
  const b = projectionBreakdown(c.projected as number | null,
    c.recurring as number | null);
  check(`breakdown p=${c.projected} r=${c.recurring}`,
    b.fixed === c.fixed && b.discretionary === c.discretionary &&
    b.underFixed === c.under_fixed, JSON.stringify(b));
}

for (const c of fx.scenario_cases ?? []) {
  const s = savingsScenario(c.salary as number | null, c.fixed as number | null,
    c.disc as number | null, c.delta_pct);
  const rateOk = (s.savingsRate === null && c.savings_rate === null) ||
    (s.savingsRate !== null && c.savings_rate !== null &&
      Math.abs(s.savingsRate - c.savings_rate) < 1e-9);
  check(`scenario s=${c.salary} d=${c.delta_pct}`,
    Math.abs(s.projectedSpend - c.projected_spend) < 1e-9 &&
    Math.abs(s.fixed - c.fixed_out) < 1e-9 &&
    Math.abs(s.monthlySavings - c.monthly_savings) < 1e-9 && rateOk,
    JSON.stringify(s));
}

for (const c of fx.monthly_cases ?? []) {
  const rows = (c.rows as Array<[string, number]>).map(([date, amount]) => ({
    date,
    amount_eur: amount,
  }));
  const totals = monthlyTotals(rows);
  const wantMonths = c.months as Array<{ ym: string; total_eur: number }>;
  check(`monthly ${c.label}: count`, totals.length === wantMonths.length,
    JSON.stringify(totals));
  totals.forEach((t, i) => {
    check(`monthly ${c.label}[${i}]`, t.ym === wantMonths[i]?.ym &&
      Math.abs(t.totalEur - (wantMonths[i]?.total_eur ?? NaN)) < 1e-6);
  });
  check(`monthly ${c.label}: elapsed`, elapsedMonths(totals) === c.elapsed_months,
    String(elapsedMonths(totals)));
  check(`monthly ${c.label}: eligibility`,
    mlForecastEligible(totals) === c.ets_has_point,
    String(mlForecastEligible(totals)));
}

for (const c of fx.budget_cases) {
  const st = budgetStatus(c.projected, c.spent, c.budget, c.days_remaining);
  check(`budget b=${c.budget} p=${c.projected}`,
    approx(st.overUnder, c.over_under) && st.onTrack === c.on_track &&
    approx(st.targetPerDay, c.target_per_day), JSON.stringify(st));
}

if (failures.length) {
  console.error(`FORECAST PARITY FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`FORECAST PARITY OK: ${pass} checks against protocol/golden/forecast.json`);
