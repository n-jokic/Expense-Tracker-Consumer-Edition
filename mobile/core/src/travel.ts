/**
 * Trip pacing + windowed spend (mobile parity with utils.py #14 slice).
 * Pinned by protocol/golden/travel.json (tools/travel_fixtures.py).
 */
import type { Trip } from "./merge.ts";
import { pyRound } from "./money.ts";

export function tripDays(startISO: string, endISO: string): number {
  const s = Date.parse(startISO), e = Date.parse(endISO);
  return Math.max(Math.round((e - s) / 86400000) + 1, 1);
}

export type TripBadge = "ongoing" | "upcoming" | "past";

export function tripBadge(startISO: string, endISO: string, todayISO: string): TripBadge {
  const s = Date.parse(startISO), e = Date.parse(endISO), t = Date.parse(todayISO);
  if (s <= t && t <= e) return "ongoing";
  return s > t ? "upcoming" : "past";
}

export function tripElapsedDays(startISO: string, todayISO: string, days: number): number {
  const diff = Math.round((Date.parse(todayISO) - Date.parse(startISO)) / 86400000) + 1;
  return Math.min(Math.max(diff, 0), days);
}

export function tripPerDay(envelopeEur: number, days: number): number {
  return envelopeEur > 0 ? envelopeEur / days : 0.0;
}

export type TripPace = "fast" | "on" | "none";

export function tripPace(
  isActive: boolean, spent: number, perDay: number, elapsed: number, envelopeEur: number,
): TripPace {
  if (isActive && envelopeEur > 0 && spent > perDay * elapsed) return "fast";
  if (isActive && envelopeEur > 0) return "on";
  return "none";
}

export type TravelRow = {
  date: string;
  category?: string | null;
  subcategory?: string | null;
  amount_eur?: number;
};

/** What the PC counts as travel when the user chose nothing (domain/money.py). */
const DEFAULT_TRAVEL_CATEGORIES = ["Travel"];

export function travelPairs(settings: Record<string, unknown> | undefined): string[] {
  const chosen = settings?.travel_categories;
  return Array.isArray(chosen) && chosen.length > 0 ? chosen.map(String) : DEFAULT_TRAVEL_CATEGORIES;
}

/** Mirror of the matching in services/travel_queries.travel_rows: "Category › Subcategory",
 *  "Category › (all)", or the name of a category or a subcategory. */
function isTravel(row: TravelRow, pairs: string[]): boolean {
  const category = row.category ?? "", subcategory = row.subcategory ?? "";
  return pairs.some((pair) => {
    const name = pair.trim();
    if (!name) return false;
    const cut = name.indexOf("›");
    if (cut < 0) return category === name || subcategory === name;
    const sub = name.slice(cut + 1).trim();
    return category === name.slice(0, cut).trim() && (!sub || sub === "(all)" || subcategory === sub);
  });
}

/** The travel spending from the first to the last day, with or without a trip. */
export function travelSpentInRange(rows: TravelRow[], pairs: string[], startISO: string, endISO: string): number {
  return rows.filter((r) => r.date >= startISO && r.date <= endISO && isTravel(r, pairs))
    .reduce((sum, r) => sum + Number(r.amount_eur ?? 0), 0);
}

export type TripSummary = {
  trip: Trip;
  state: "active" | "upcoming" | "past";
  spentEur: number;
  leftEur: number;
  /** How many expenses `spentEur` has. */
  count: number;
  /** 0 when the trip has no first or last day. */
  days: number;
  elapsed: number;
  perDayEur: number;
  pace: TripPace;
};

/** The trips as the Travel page of the PC shows them (server/desktop/travel.py): the active ones
 *  first, then the next ones, the past ones and the archived ones. A trip has the expenses that
 *  are linked to it, and the travel expenses without a link inside its dates, up to today. */
export function tripBoard(trips: Trip[], expenses: Array<TravelRow & { trip_id: string | null }>, pairs: string[], todayISO: string): {
  trips: TripSummary[]; envelopeEur: number; /** Each expense once. */ spentEur: number; countedTwice: boolean;
} {
  const ids = new Set(trips.map((trip) => trip.id));
  const counted = new Set<TravelRow>();
  const sum = (rows: Iterable<TravelRow>) => pyRound([...rows].reduce((total, r) => total + Number(r.amount_eur ?? 0), 0), 2);
  const summaries = trips.map((trip): TripSummary => {
    const { startDate: start, endDate: end, envelopeEur } = trip;
    const through = end !== null && end < todayISO ? end : todayISO;
    // The PC clears the links to a deleted trip, so a link to an unknown trip is no link.
    const rows = expenses.filter((r) => r.trip_id !== null && ids.has(r.trip_id) ? r.trip_id === trip.id
      : start !== null && r.date >= start && r.date <= through && isTravel(r, pairs));
    for (const r of rows) counted.add(r);
    const spentEur = sum(rows);
    const state = end !== null && end < todayISO ? "past" : start !== null && start > todayISO ? "upcoming" : "active";
    const days = start !== null && end !== null ? tripDays(start, end) : 0;
    const elapsed = start !== null && days > 0 ? tripElapsedDays(start, todayISO, days) : 0;
    const perDayEur = days > 0 ? tripPerDay(envelopeEur, days) : 0;
    return { trip, state, spentEur, leftEur: pyRound(envelopeEur - spentEur, 2), count: rows.length, days, elapsed, perDayEur,
             pace: days > 0 ? tripPace(state === "active", spentEur, perDayEur, elapsed, envelopeEur) : "none" };
  });
  const rank = ({ trip, state }: TripSummary) => trip.archivedAt ? 3 : ["active", "upcoming", "past"].indexOf(state);
  summaries.sort((a, b) => {
    const byStart = (a.trip.startDate ?? "9999").localeCompare(b.trip.startDate ?? "9999");
    return rank(a) - rank(b) || (rank(a) < 2 ? byStart : -byStart) || a.trip.name.localeCompare(b.trip.name);
  });
  const spentEur = sum(counted);
  return {
    trips: summaries, envelopeEur: pyRound(trips.reduce((total, trip) => total + trip.envelopeEur, 0), 2), spentEur,
    countedTwice: summaries.reduce((total, trip) => total + trip.count, 0) > counted.size,
  };
}

export type DailyPoint = { day: string; spent: number; ideal: number };

/** Cumulative spend vs ideal line over the window up to min(today,end). */
export function cumulativeVsIdeal(
  rows: TravelRow[],
  startISO: string,
  windowEndISO: string,
  perDay: number,
): DailyPoint[] {
  const s = Date.parse(startISO), wEnd = Date.parse(windowEndISO);
  const sums = new Map<string, number>();
  for (const r of rows) {
    const d = Date.parse(String(r.date));
    if (!(d >= s && d <= wEnd)) continue;
    const v = Number(r.amount_eur ?? 0);
    if (!Number.isFinite(v)) continue;
    const key = String(r.date);
    sums.set(key, (sums.get(key) ?? 0) + v);
  }
  const days = [...sums.keys()].sort();
  let run = 0;
  const out: DailyPoint[] = [];
  days.forEach((day, i) => {
    run += sums.get(day) ?? 0;
    out.push({ day, spent: run, ideal: perDay * i });
  });
  return out;
}
