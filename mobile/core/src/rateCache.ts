/**
 * FX rate cache policy (plan: 'cached rates with rates-as-of captions;
 * stale rates never block logging').
 *
 * Pure policy + storage shape. The network fetch itself lives at the
 * sync call site; this module decides what to keep, when it is stale,
 * and what the UI caption says.
 */

export const STALE_AFTER_DAYS = 7;

export type RateCache = {
  /** Merged rate table as last fetched (EUR always 1.0). */
  rates: Record<string, number>;
  /** ISO date of the fetch, null = defaults only (never fetched). */
  fetchedAt: string | null;
};

export function emptyRateCache(): RateCache {
  return { rates: {}, fetchedAt: null };
}

/** Merge freshly fetched rates over the cache; invalid entries dropped. */
export function mergeRates(
  cache: RateCache,
  fetched: Record<string, number>,
  todayISO: string,
): RateCache {
  const merged: Record<string, number> = { ...cache.rates };
  for (const [k, v] of Object.entries(fetched)) {
    const f = Number(v);
    if (!Number.isFinite(f) || f <= 0) continue; // never store garbage
    if (k === "EUR") continue; // pinned by getRates anyway
    merged[k] = f;
  }
  return { rates: merged, fetchedAt: todayISO };
}

export function daysBetween(aISO: string, bISO: string): number {
  const a = Date.parse(aISO), b = Date.parse(bISO);
  return Math.round((b - a) / 86400000);
}

/** Stale = fetched more than STALE_AFTER_DAYS ago (or never fetched). */
export function isStale(cache: RateCache, todayISO: string): boolean {
  if (!cache.fetchedAt) return true;
  return daysBetween(cache.fetchedAt, todayISO) > STALE_AFTER_DAYS;
}

/** Caption for the logging header; null when defaults are in play. */
export function rateCaption(cache: RateCache): string | null {
  if (!cache.fetchedAt) return null;
  return `Rates as of ${cache.fetchedAt}`;
}

/** Logging NEVER blocks: always usable rates (cache overlay only). */
export function ratesForLogging(
  baseRates: Record<string, number>,
  _cache: RateCache,
): Record<string, number> {
  // The desktop engine (getRates) already overlays stored rates over
  // DEFAULT_RATES; the cache exists purely for the caption/staleness UI,
  // so logging simply uses the effective table and cannot fail on age.
  return baseRates;
}
