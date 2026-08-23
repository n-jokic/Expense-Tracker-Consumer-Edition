/**
 * Savings-goal FIN-04 timeline - parity twin of finance.goal_balance_timeline.
 * Posted balance starts at first deposit; unrealized interest NEVER
 * compounds into posted; ACT/365 daily accrual, final segment INCLUDES
 * asof; earning rate established by DEPOSIT rows only.
 * Pinned by protocol/golden/savings.json.
 */
import { q2 } from "./portfolio.ts";

export type GoalEventRow = {
  date?: string | null;
  deposited_eur?: number | null;
  interest_rate?: number | null;
};
export type GoalTimeline = { postedBalanceEur: number; accruedInterestEur: number; totalValueEur: number };

function finite(v: unknown): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
}

export function goalBalanceTimeline(rows: GoalEventRow[], asofISO: string | null = null): GoalTimeline {
  type Ev = { d: string | null; dep: number; rate: number };
  const events: Ev[] = [];
  for (const row of rows ?? []) {
    const raw = row.date ?? null;
    const d = typeof raw === "string" && /^\d{4}-\d{2}-\d{2}$/.test(raw) ? raw : null;
    events.push({ d, dep: finite(row.deposited_eur), rate: finite(row.interest_rate) });
  }
  // stable sort: unusable dates first, then ascending by ISO date
  const order = events.map((e, i) => ({ e, i }));
  order.sort((x, y) => {
    const xn = x.e.d === null ? 0 : 1;
    const yn = y.e.d === null ? 0 : 1;
    if (xn !== yn) return xn - yn;
    if (xn === 0) return x.i - y.i;
    if (x.e.d! < y.e.d!) return -1;
    if (x.e.d! > y.e.d!) return 1;
    return x.i - y.i;
  });
  for (let k = 0; k < order.length; k++) events[k] = order[k].e;
  let bal = 0;
  let ratePct = 0;
  let accrued = 0;
  let lastD: string | null = null;
  const daysBetween = (fromISO: string, toISO: string): number =>
    Math.round((Date.parse(toISO + "T00:00:00Z") - Date.parse(fromISO + "T00:00:00Z")) / 86400000);
  const accrue = (b: number, r: number, startISO: string, endISO: string): number => {
    const days = daysBetween(startISO, endISO);
    if (days <= 0 || b === 0) return 0;
    return b * r / 36500 * days;
  };
  for (const ev of events) {
    if (ev.d !== null && lastD !== null && ev.d > lastD) {
      accrued += accrue(bal, ratePct, lastD, ev.d);
    }
    bal += ev.dep;
    if (ev.d !== null) {
      lastD = ev.d;
      if (ev.dep > 0) ratePct = ev.rate;
    }
  }
  const posted = q2(bal);
  if (asofISO !== null && lastD !== null && asofISO >= lastD) {
    accrued += accrue(bal, ratePct, lastD, asofISO);
    accrued += bal * ratePct / 36500;
  }
  return { postedBalanceEur: posted, accruedInterestEur: q2(accrued),
    totalValueEur: q2(posted + accrued) };
}
