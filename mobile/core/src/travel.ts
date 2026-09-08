/**
 * Trip pacing + windowed spend (mobile parity with utils.py #14 slice).
 * Pinned by protocol/golden/travel.json (tools/travel_fixtures.py).
 */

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

/** Mirror of travel_spent_in_range pair matching ('Cat › Sub', '(all)'). */
export function travelSpentInRange(
  rows: TravelRow[],
  pairs: string[],
  startISO: string,
  endISO: string,
  categories: readonly string[],
  allSubcats: readonly string[],
): number {
  if (!rows.length || !pairs.length) return 0.0;
  const s = Date.parse(startISO), e = Date.parse(endISO);
  const inWin = rows.filter((r) => {
    const d = Date.parse(String(r.date));
    return d >= s && d <= e;
  });
  if (!inWin.length) return 0.0;
  const catSet = new Set(categories);
  const subSet = new Set(allSubcats);
  let total = 0.0;
  for (const r of inWin) {
    const cat = String(r.category ?? "");
    const sub = String(r.subcategory ?? "");
    let hit = false;
    for (const pair of pairs) {
      if (!pair) continue;
      if (pair.includes(" › ")) {
        const idx = pair.indexOf(" › ");
        const c = pair.slice(0, idx).trim();
        const sub2 = pair.slice(idx + 3).trim();
        if (sub2 && sub2 !== "(all)") {
          if (cat === c && sub === sub2) { hit = true; break; }
        } else if (cat === c) { hit = true; break; }
      } else {
        const bare = pair.trim();
        if (catSet.has(bare)) {
          if (cat === bare) { hit = true; break; }
        } else if (subSet.has(bare)) {
          if (sub === bare) { hit = true; break; }
        }
      }
    }
    if (hit) total += Number(r.amount_eur ?? 0);
  }
  return total;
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
