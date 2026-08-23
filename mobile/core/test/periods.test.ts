import { customPeriod, monthPeriod, quarterPeriod, yearPeriod } from "../src/periods.ts";

function check(label: string, ok: boolean): void {
  if (!ok) throw new Error(label);
}

check("month", JSON.stringify(monthPeriod("2026-02")) === JSON.stringify({ start: "2026-02-01", endExclusive: "2026-03-01" }));
check("quarter rollover", JSON.stringify(quarterPeriod(2026, 4)) === JSON.stringify({ start: "2026-10-01", endExclusive: "2027-01-01" }));
check("year", JSON.stringify(yearPeriod(2026)) === JSON.stringify({ start: "2026-01-01", endExclusive: "2027-01-01" }));
check("custom", JSON.stringify(customPeriod("2026-02-01", "2026-02-02")) === JSON.stringify({ start: "2026-02-01", endExclusive: "2026-02-02" }));

let rejected = false;
try { customPeriod("2026-02-01", "2026-02-01"); } catch { rejected = true; }
check("empty rejected", rejected);
