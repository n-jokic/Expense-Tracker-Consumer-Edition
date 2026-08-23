/**
 * Travel parity goldens: replays trip pacing + windowed spend from
 * protocol/golden/travel.json (tools/travel_fixtures.py).
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/travel.json"), "utf-8"));

import { cumulativeVsIdeal, travelSpentInRange, tripBadge, tripDays, tripElapsedDays,
  tripPace, tripPerDay } from "../src/travel.ts";
import type { TravelRow } from "../src/travel.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

for (const c of fx.trip_cases) {
  const [s, e, td] = c.label === "wrap_year"
    ? ["2025-12-28", "2026-01-04", "2026-01-01"]
    : c.label === "first_day" ? ["2026-03-10", "2026-03-19", "2026-03-10"]
    : c.label === "after" ? ["2026-03-10", "2026-03-19", "2026-04-01"]
    : c.label === "before" ? ["2026-03-10", "2026-03-19", "2026-03-01"]
    : ["2026-03-10", "2026-03-19", "2026-03-15"];
  check(`trip ${c.label}`, tripDays(s, e) === c.days &&
    tripBadge(s, e, td) === c.badge &&
    tripElapsedDays(s, td, c.days) === c.elapsed &&
    Math.abs(tripPerDay(900.0, c.days) - c.per_day) < 1e-9);
}

// pace cases replayed with explicit inputs mirroring PACE_CASES order:
const paceInputs: Array<[boolean, number, number, number, number]> = [
  [true, 500.0, 1000.0, 10, 5],
  [true, 501.0, 1000.0, 10, 5],
  [true, 100.0, 0.0, 10, 5],
  [false, 9999.0, 1000.0, 10, 5],
  [true, 0.0, 800.0, 8, 8],
];
paceInputs.forEach(([act, spent, env, days, el], i) => {
  const per = tripPerDay(env, days);
  const got = tripPace(act, spent, per, el, env);
  const mark = per * el;
  check(`pace case ${i} -> ${fx.pace_cases[i].pace}`, got === fx.pace_cases[i].pace &&
    Math.abs(mark - fx.pace_cases[i].mark) < 1e-9, got);
});

const rows: TravelRow[] = fx.daily_series.length >= 0 ? [
  { date: "2026-03-11", category: "Groceries", subcategory: "Supermarket", amount_eur: 60.0 },
  { date: "2026-03-12", category: "Transport", subcategory: null, amount_eur: 12.5 },
  { date: "2026-03-13", category: "Dining Out", subcategory: "Restaurant", amount_eur: 45.0 },
  { date: "2026-03-14", category: "Travel", subcategory: "Flights", amount_eur: 320.0 },
  { date: "2026-04-02", category: "Groceries", subcategory: "Supermarket", amount_eur: 30.0 },
] : [];

fx.spend_cases.forEach((c: { pairs: string[]; spent: number }, i: number) => {
  const v = travelSpentInRange(rows, c.pairs as string[], "2026-03-10", "2026-03-19",
    fx.categories, fx.all_subcats);
  check(`spend case ${i} (${JSON.stringify(c.pairs)})`, Math.abs(v - c.spent) < 1e-9, String(v));
});

const series = cumulativeVsIdeal(rows, "2026-03-10", "2026-03-15", tripPerDay(900.0, 10));
check("series length", series.length === fx.daily_series.length, String(series.length));
series.forEach((pt, i) => {
  const e = fx.daily_series[i];
  check(`series[${i}] ${pt.day}`, pt.day === e.day &&
    Math.abs(pt.spent - e.spent) < 1e-9 && Math.abs(pt.ideal - e.ideal) < 1e-9);
});

if (failures.length) {
  console.error(`TRAVEL PARITY FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`TRAVEL PARITY OK: ${pass} checks against protocol/golden/travel.json`);
