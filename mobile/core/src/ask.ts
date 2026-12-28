/**
 * Deterministic Ask port (T0): ai/router.py's fast_route +
 * repair_missing_dates, pinned against protocol/golden/ask.json.
 * The routing table ORDER is semantic — first match wins — so the array
 * below must stay a literal transcription of DETERMINISTIC_PATTERNS.
 * Known quirks pinned on purpose: '50,00' parses as 5000 (Python strips
 * commas before floats); relative periods wrap years at January.
 */

export type Args = Record<string, number | string | boolean | null>;

const PATTERNS: Array<[RegExp, string]> = [
    [/fun money/, "fun_money_status"],
    [/improve.*financ|financial.*improve|doing financially|help.*financ/, "__coach__"],
    [/search my|find my|show my .*(?:purchases?|transactions?|expenses?)/, "search_transactions"],
    [/can i afford|afford.*(?:€|eur|euro)|purchase/, "purchase_scenario"],
    [/compare|higher.*than|more expensive|(?:spen[dt]|how much) (?:more|less)\b.*than|spending.*vs|vs.*spending/, "compare_periods"],
    [/top.*merchant|merchant.*breakdown|where.*shop/, "merchant_breakdown"],
    [/category.*breakdown|biggest expense category|top spending categor/, "category_breakdown"],
    [/search.*(?:purchase|transaction)|spend at|spent at|how much at/, "search_transactions"],
    [/how much.*spen/, "aggregate_spending"],
    [/spen.*this month|this month.*spen/, "aggregate_spending"],
    [/spending.*this month/, "aggregate_spending"],
    [/budget.*left|budget.*remaining|remaining budget/, "budget_status"],
    [/how much budget/, "budget_status"],
    [/budget runway|days.*budget|budget.*days/, "budget_runway"],
    [/subscriptions?.*(?:chang|increase|recently|went up)|changed price|price increases?|(?:that|this) period/, "subscription_changes"],
    [/recurring.*bill|recurring cost|recurring/, "recurring_costs"],
    [/income.*this month|this month.*income/, "cashflow_summary"],
    [/cashflow|cash flow/, "cashflow_summary"],
    [/months to goal|savings progress|goal progress|when will i reach/, "project_savings"],
    [/savings.*status|savings goal|how.*savings/, "savings_status"],
    [/debt|loan.*summary|how much.*owe/, "debt_summary"],
    [/anomal|unusual.*spending|unusual.*expense/, "anomalies"],
    [/forecast|next month.*spend|predict.*spending/, "forecast"],
    [/chart|plot|graph|visuali[sz]e|over time|trend/, "__series__"],
];

// These tools report what already happened.
const HISTORY_TOOLS = new Set([
  "aggregate_spending", "category_breakdown", "merchant_breakdown", "cashflow_summary",
]);

// Periods that the month-based tools cannot answer.
const OTHER_PERIOD = /\b(?:yesterday|today|tonight|weeks?|weekend|quarters?|years?|days|months|since)\b/;

// "Delete my Lidl purchase" asks for a change, so no report can answer it.
const CHANGE_REQUEST = /^\W*(?:(?:please|can you|could you|i want to|i would like to|i'd like to)\s+)*(?:add(?! up)|log|record|book|enter|delete|remove|cancel|edit|update(?! me)|rename|correct|change(?! in))\b/;

// Mirrors _COMPARED, _COMPARE_WORDS and _CATEGORY_HINTS in ai/router.py.
const YEAR = (group: string) => `(?:(?: of|,)? (?<${group}>20\\d\\d|this year|last year))?`;
const COMPARED = () => new RegExp(
  `\\b(?:(?<month>${MONTHS.map(([name]) => name).join("|")})${YEAR("month_year")}`
  + `|q(?<quarter>[1-4])${YEAR("quarter_year")}|(?<year>20\\d\\d)`
  + "|same (?:month|quarter|period|time) (?<same>last year)"
  + "|(?<which>this|last|previous) (?<unit>month|quarter|year)"
  + "|(?<season_which>this|last) (?<season>spring|summer|autumn|fall|winter)"
  + "|(?<days_which>last|previous|past) (?<days>[1-9]\\d{0,2}) days)\\b", "g");
const COMPARE_WORDS = new Set((
  "a all and are between by compare compared comparing comparison did do does down "
  + "expense expenses expensive for has have higher how i in is it less lower me more much my "
  + "of on or overall please show s spend spending spent than the to total up versus vs "
  + "was were what with").split(" "));
const CATEGORY_HINTS: Array<[string, string]> = [
  ["groceries", "Groceries"], ["dining out", "Dining Out"], ["transport", "Transport"],
  ["entertainment", "Entertainment"], ["utilities", "Housing & Utilities"], ["healthcare", "Health"],
  ["shopping", "Shopping"], ["travel", "Travel"], ["housing", "Housing & Utilities"],
  ["education", "Education"], ["other", "Other"], ["food & dining", "Food & Dining"], ["grocery", "Groceries"],
];

/** Whether a comparison names two periods of one length, or one that is
 *  relative to today, and nothing else that would change the answer. */
export function namesComparedPeriods(question: string): boolean {
  const q = question.toLowerCase().replace(MAY_VERB, "");
  const named = [...q.matchAll(COMPARED())].map((match) => match.groups ?? {});
  const category = CATEGORY_HINTS.find(([hint]) => q.includes(hint))?.[1];
  let rest = q.replace(COMPARED(), " ");
  for (const [hint, name] of CATEGORY_HINTS) if (name === category) rest = rest.split(hint).join(" ");
  if ((rest.match(/[\p{L}\p{N}_]+/gu) ?? []).some((word) => !COMPARE_WORDS.has(word))) return false;
  if (named.length === 1) return Boolean(named[0].which || named[0].days);
  if (named.length !== 2 || named[0].same) return false;
  const years: Array<string | undefined> = named.filter((m) => m.month || m.quarter).map((m) => m.month_year ?? m.quarter_year);
  if (years.includes(undefined) && years.some((year) => year?.endsWith("year"))) return false;
  const seasons = named.filter((m) => m.season).map((m) => `${m.season_which} ${m.season}`);
  if (seasons.some((s) => s.startsWith("last ") && !seasons.includes(s.replace("last ", "this ")))) return false;
  const length = (m: Record<string, string | undefined>) => m.days ? `${m.days} days`
    : m.month ? "month" : m.quarter || m.season ? "quarter" : m.year ? "year" : m.unit;
  return Boolean(named[1].same) || length(named[0]) === length(named[1]);
}

export function fastRoute(question: string): string | null {
  const q = question.toLowerCase();
  if (CHANGE_REQUEST.test(q)) return null;
  for (const [re, tool] of PATTERNS) {
    if (!re.test(q)) continue;
    const namesMonth = MONTHS.some(([name]) => new RegExp(`\\b${name}\\b`).test(q));
    if (HISTORY_TOOLS.has(tool)
      && (OTHER_PERIOD.test(q) || (/\b20\d{2}\b/.test(q) && !namesMonth))) return null;
    if (tool === "compare_periods" && !namesComparedPeriods(question)) return null;
    return tool;
  }
  return null;
}

const MONTHS: Array<[string, number]> = [
  ["january", 1], ["february", 2], ["march", 3], ["april", 4],
  ["may", 5], ["june", 6], ["july", 7], ["august", 8],
  ["september", 9], ["october", 10], ["november", 11], ["december", 12],
];

export type YearMonth = { year: number; month: number };

// "May I see…" asks for permission and does not name a month (NJO-34).
const MAY_VERB = /\bmay (?=(?:i|we)\b)/g;

export function extractMonth(question: string, today: Date, tool = ""): YearMonth {
  const q = question.toLowerCase().replace(MAY_VERB, "");
  const explicit = q.match(/\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(20\d{2})\b/);
  if (explicit) return { year: Number(explicit[2]), month: MONTHS.find(([n]) => n === explicit[1])![1] };
  for (const [name, month] of MONTHS) {
    if (new RegExp(`\\b${name}\\b`).test(q)) {
      // For a history tool, a month without a year is its latest occurrence.
      if (HISTORY_TOOLS.has(tool) && month > today.getMonth() + 1) {
        return { year: today.getFullYear() - 1, month };
      }
      // A purchase looks forward, to the next occurrence.
      if (tool === "purchase_scenario" && month < today.getMonth() + 1) {
        return { year: today.getFullYear() + 1, month };
      }
      return { year: today.getFullYear(), month };
    }
  }
  if (q.includes("last month") || q.includes("previous month")) {
    return today.getMonth() === 0
      ? { year: today.getFullYear() - 1, month: 12 }
      : { year: today.getFullYear(), month: today.getMonth() };
  }
  return { year: today.getFullYear(), month: today.getMonth() + 1 };
}

const YEAR_MONTH_TOOLS = new Set([
  "aggregate_spending", "category_breakdown", "merchant_breakdown",
  "cashflow_summary", "budget_status", "purchase_scenario",
]);

const INT_FIELDS = ["year", "month", "n", "limit", "term_months"] as const;
const FLOAT_FIELDS = ["total_budget_eur", "principal_eur", "annual_rate_pct",
  "extra_monthly_eur", "purchase_eur", "multiplier"] as const;

export type RepairResult = { args: Args; ambiguous: boolean };

export function repairMissingDates(
  tool: string,
  argumentsIn: Args | null,
  question: string,
  today: Date,
): RepairResult {
  const args: Args = { ...(argumentsIn ?? {}) };
  for (const k of INT_FIELDS) {
    const v = args[k];
    if (typeof v === "string") {
      const n = parseInt(v.trim(), 10);
      if (!Number.isNaN(n)) { args[k] = n; continue; }
      const m = v.match(/^\s*(\d+)/);
      if (m) args[k] = Number(m[1]);
    }
  }
  for (const k of FLOAT_FIELDS) {
    const v = args[k];
    if (typeof v === "string") {
      const f = parseFloat(v.replace(/,/g, "").trim());
      if (!Number.isNaN(f)) args[k] = f;
    }
  }
  const ql = question.toLowerCase().replace(MAY_VERB, "");
  const namedMonths = new Set(MONTHS.filter(([name]) => new RegExp(`\\b${name}\\b`).test(ql)).map(([, m]) => m));
  const ambiguous = namedMonths.size > 1;
  if (YEAR_MONTH_TOOLS.has(tool)) {
    const ym = extractMonth(question, today, tool);
    if (!("year" in args)) args.year = ym.year;
    if (!("month" in args)) args.month = ym.month;
  }
  return { args, ambiguous };
}
