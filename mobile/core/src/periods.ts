/**
 * Period helpers mirroring services/finance_queries.py month_bounds/parse_date
 * (deterministic branches pinned by goldens; today-relative branches mirror
 * Python's local date.today()). Dates are 'YYYY-MM-DD' strings.
 */

function pad2(n: number): string {
  return n < 10 ? "0" + String(n) : String(n);
}
const iso = (y: number, m: number, d: number): string => pad2(y) + "-" + pad2(m) + "-" + pad2(d);

function todayLocal(): string {
  const t = new Date();
  return iso(t.getFullYear(), t.getMonth() + 1, t.getDate());
}

function firstOfNextMonth(y: number, m: number): string {
  let y2 = y;
  let m2 = m + 1;
  if (m2 > 12) { y2 += 1; m2 = 1; }
  return iso(y2, m2, 1);
}

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December",
];
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
// UTC, so that the time zone of the phone cannot move the day.
const weekday = (day: string): number => new Date(day + "T00:00:00Z").getUTCDay();

export function shiftMonth(month: string, delta: number): string {
  let [y, m] = month.split("-").map(Number);
  m += delta;
  if (m < 1) { y -= 1; m = 12; }
  if (m > 12) { y += 1; m = 1; }
  return y + "-" + pad2(m);
}

/** "November 2026" for 2026-11 or a day in it. */
export function monthLabel(month: string): string {
  return MONTH_NAMES[Number(month.slice(5, 7)) - 1] + " " + month.slice(0, 4);
}

/** "Sun, 1 November 2026" for 2026-11-01. */
export function dayLabel(day: string): string {
  return `${WEEKDAYS[weekday(day)]}, ${Number(day.slice(8, 10))} ${monthLabel(day)}`;
}

/** The days of a YYYY-MM month, after one null for each weekday before the 1st (weeks start on Monday). */
export function monthDays(month: string): Array<string | null> {
  const [y, m] = month.split("-").map(Number);
  const count = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return [
    ...Array<null>((weekday(iso(y, m, 1)) + 6) % 7).fill(null),
    ...Array.from({ length: count }, (_, i) => iso(y, m, i + 1)),
  ];
}

export type MonthPeriod = { start: string; end: string };
export type Period = { start: string; endExclusive: string };

function period(start: string, endExclusive: string): Period {
  const parsedStart = parseDate(start);
  const parsedEnd = parseDate(endExclusive);
  if (parsedEnd <= parsedStart) throw new Error("period endExclusive must be after start");
  return { start: parsedStart, endExclusive: parsedEnd };
}

/** Mirrors fq.month_bounds: 'current'/'last' or strict-ish YYYY-MM. */
export function monthBounds(month: string | null | undefined): MonthPeriod {
  const m = (month ?? "current").trim().toLowerCase();
  if (m === "current" || m === "this" || m === "now") {
    const t = new Date();
    const y = t.getFullYear();
    const mo = t.getMonth() + 1;
    return { start: iso(y, mo, 1), end: firstOfNextMonth(y, mo) };
  }
  if (m === "last" || m === "previous") {
    const t = new Date();
    let y = t.getFullYear();
    let mo = t.getMonth() + 1; // 1-based
    mo -= 1;
    if (mo < 1) { y -= 1; mo = 12; }
    return { start: iso(y, mo, 1), end: firstOfNextMonth(y, mo) };
  }
  // strptime('%Y-%m') is lenient on zero-padding but strict on ranges.
  const mm = /^(\d{4})-(\d{1,2})$/.exec(m);
  const y = mm ? Number(mm[1]) : NaN;
  const mo = mm ? Number(mm[2]) : NaN;
  if (!mm || !(mo >= 1 && mo <= 12)) {
    throw new Error("month must be 'current', 'last', or 'YYYY-MM'");
  }
  return { start: iso(y, mo, 1), end: firstOfNextMonth(y, mo) };
}

export function monthPeriod(month: string | null | undefined): Period {
  const value = monthBounds(month);
  return period(value.start, value.end);
}

export function quarterPeriod(year: number, quarter: number): Period {
  if (![1, 2, 3, 4].includes(quarter)) throw new Error("quarter must be 1, 2, 3, or 4");
  const firstMonth = 1 + (quarter - 1) * 3;
  const endYear = quarter === 4 ? year + 1 : year;
  const endMonth = quarter === 4 ? 1 : firstMonth + 3;
  return period(iso(year, firstMonth, 1), iso(endYear, endMonth, 1));
}

export function yearPeriod(year: number): Period {
  return period(iso(year, 1, 1), iso(year + 1, 1, 1));
}

export function customPeriod(start: string, endExclusive: string): Period {
  return period(start, endExclusive);
}

/** Mirrors fq.parse_date: 'today'/'yesterday'/'' or YYYY-MM-DD. */
export function parseDate(d: string | null | undefined): string {
  if (!d) return todayLocal();
  const s = d.trim().toLowerCase();
  if (s === "today" || s === "now") return todayLocal();
  if (s === "yesterday") {
    const t = new Date();
    t.setDate(t.getDate() - 1);
    return iso(t.getFullYear(), t.getMonth() + 1, t.getDate());
  }
  const md = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(s);
  if (!md) {
    throw new Error("date must be 'YYYY-MM-DD', 'today', or 'yesterday'");
  }
  const y = Number(md[1]);
  const mo = Number(md[2]);
  const day = Number(md[3]);
  const probe = new Date(Date.UTC(y, mo - 1, day));
  if (probe.getUTCFullYear() !== y || probe.getUTCMonth() !== mo - 1 || probe.getUTCDate() !== day) {
    throw new Error("date must be 'YYYY-MM-DD', 'today', or 'yesterday'");
  }
  return iso(y, mo, day);
}

/**
 * Salary cycle bounds (parity with domain/periods.compute_salary_cycle):
 * latest-salary anchor wins; otherwise the salary day of the current or
 * previous month; period_end = day before the next clamped salary date.
 */
export function computeSalaryCycle(
  todayISO: string,
  salaryDay = 10,
  latestSalaryISO: string | null = null,
): { start: string; end: string } {
  const iso = (d: Date): string =>
    d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const today = parseDate(todayISO);
  const latest = latestSalaryISO ? parseDate(latestSalaryISO) : null;
  const day = latest ? Number(latest.slice(8, 10)) : salaryDay;
  // In a short month the cycle starts on the last day.
  const starts = (y: number, m: number): Date =>
    new Date(y, m - 1, Math.min(day, new Date(y, m, 0).getDate()));
  let [y, m] = (latest && latest > today ? latest : today).split("-").map(Number);
  if (iso(starts(y, m)) > today && !(latest && latest > today)) m -= 1;
  const end = starts(y, m + 1);
  end.setDate(end.getDate() - 1);
  return { start: iso(starts(y, m)), end: iso(end) };
}
