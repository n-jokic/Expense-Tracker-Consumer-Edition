/** Rate-cache policy tests (no network). */
import { emptyRateCache, isStale, mergeRates, rateCaption, ratesForLogging } from "../src/rateCache.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

const empty = emptyRateCache();
check("empty is stale", isStale(empty, "2026-06-15") === true);
check("empty caption null", rateCaption(empty) === null);

const c1 = mergeRates(empty, { RSD: 118.2, USD: 1.09, EUR: 9, GARBAGE: -3 }, "2026-06-10");
check("merge keeps valid", c1.rates.RSD === 118.2 && c1.rates.USD === 1.09);
check("merge pins/drops", c1.rates.EUR === undefined && c1.rates.GARBAGE === undefined);
check("fresh not stale", isStale(c1, "2026-06-15") === false);
check("stale after 8d", isStale(c1, "2026-06-18") === true);
check("caption format", rateCaption(c1) === "Rates as of 2026-06-10");

const c2 = mergeRates(c1, { RSD: 0 }, "2026-06-11");
check("invalid refetch keeps old", c2.rates.RSD === 118.2 && c2.fetchedAt === "2026-06-11");

const base = { EUR: 1.0, RSD: 117.0 };
check("logging never blocked", ratesForLogging(base, emptyRateCache()) === base);

if (failures.length) {
  console.error(`RATECACHE FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`RATECACHE OK: ${pass} checks`);
