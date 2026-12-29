/**
 * Milestone catalog + earned evaluation - parity twin of
 * gamification.MILESTONES / get_earned_milestones.
 * NOTE: the sub_detective branch needs forecasting.detect_subscriptions
 * (M6) which is not yet ported; both engines skip it while frames stay
 * under 12 expenses (the pinned scenarios do).
 * Pinned by protocol/golden/milestones.json.
 */
import { budgetAdherenceStreak, detectRaise, getLoggingStreak, type SpendRow } from "./gamification.ts";
import { isTermTransfer } from "./merge.ts";
import { funSpent, type PoolRow } from "./pools.ts";

export type MilestoneDef = { id: string; icon: string; title: string; desc: string; reward?: number };

export const MILESTONES: MilestoneDef[] = [
  { id: "first_expense", icon: "🎯", title: "First Step", desc: "Logged your first expense" },
  { id: "first_income", icon: "💵", title: "Income Aware", desc: "Logged your first income entry" },
  { id: "week_streak", icon: "🔥", title: "Week Warrior", desc: "7-day logging streak" },
  { id: "month_streak", icon: "🏆", title: "Month Master", desc: "30-day logging streak" },
  { id: "budget_keeper", icon: "💚", title: "Budget Keeper", desc: "Stayed under budget for a full month" },
  { id: "saver_100", icon: "💰", title: "First Hundred", desc: "Saved your first €100" },
  { id: "saver_1000", icon: "🏦", title: "Four Figures", desc: "Saved €1,000 total" },
  { id: "saver_10000", icon: "🚀", title: "Ten Grand", desc: "Saved €10,000 total" },
  { id: "expenses_50", icon: "📊", title: "Data Driven", desc: "Logged 50 expenses" },
  { id: "expenses_200", icon: "📈", title: "Power Tracker", desc: "Logged 200 expenses" },
  { id: "goal_reached", icon: "🎉", title: "Goal Crusher", desc: "Reached a savings goal" },
  { id: "no_luxury_month", icon: "🧘", title: "Mindful Month", desc: "A full month with zero Entertainment spend" },
  { id: "first_budget", icon: "📋", title: "Budget Setter", desc: "Set your first category budget" },
  { id: "first_salary", icon: "💼", title: "Salary Sorted", desc: "Logged your first salary" },
  { id: "raise_earned", icon: "📈", title: "Level Up", desc: "Got a raise", reward: 20 },
  { id: "first_bonus", icon: "🎁", title: "Bonus Time", desc: "Logged a bonus" },
  { id: "first_hourly", icon: "⏱️", title: "Side Hustle", desc: "Logged hourly income" },
  { id: "fun_keeper", icon: "🎈", title: "Fun Master", desc: "Stayed within your fun money for a full month", reward: 10 },
  { id: "budget_keeper_3", icon: "🏅", title: "Budget Champion", desc: "Stayed under budget 3 months in a row", reward: 25 },
  { id: "debt_free", icon: "🕊️", title: "Debt Free", desc: "Paid off all your loans", reward: 50 },
  { id: "coffee_connoisseur", icon: "☕", title: "Caffeine Addict", desc: "10+ coffee & snack runs in one month" },
  { id: "gym_rat", icon: "🏋️", title: "Gym Rat", desc: "8+ gym visits in one month" },
  { id: "transit_pro", icon: "🚌", title: "City Slicker", desc: "15+ public-transit rides in one month" },
  { id: "grocery_guru", icon: "🥕", title: "Grocery Guru", desc: "8+ grocery trips in one month" },
  { id: "lunch_legend", icon: "🥪", title: "Lunch Legend", desc: "10+ work lunches in one month" },
  { id: "early_bird", icon: "🌅", title: "Early Bird", desc: "Logged 5 expenses before 9:00" },
  { id: "night_owl", icon: "🦉", title: "Night Owl", desc: "Logged 5 expenses after 23:00" },
  { id: "weekend_spender", icon: "🛍️", title: "Weekend Warrior", desc: "10+ weekend expenses in one month" },
  { id: "micro_spender", icon: "🪙", title: "Micro Spender", desc: "20+ expenses under €5 in one month" },
  { id: "big_ticket", icon: "💎", title: "Big Spender", desc: "Logged a single expense over €500" },
  { id: "penny_pincher", icon: "📉", title: "Penny Pincher", desc: "A full month at least 30% below your average", reward: 5 },
  { id: "category_explorer", icon: "🌈", title: "Category Explorer", desc: "Spent in at least 10 distinct categories", reward: 5 },
  { id: "charity_champion", icon: "❤️", title: "Kind Heart", desc: "Made a charity donation" },
  { id: "gift_giver", icon: "🎁", title: "Santa's Helper", desc: "3+ gifts in one month" },
  { id: "travel_bug", icon: "✈️", title: "Jet Setter", desc: "Booked flights or a hotel" },
  { id: "currency_hopper", icon: "🌍", title: "Globe Trotter", desc: "Spent in 3+ different currencies" },
  { id: "home_steady", icon: "🏠", title: "Home Steady", desc: "Housing costs in 12 different months" },
  { id: "hustler", icon: "🎭", title: "Hustler", desc: "Income from 3+ sources in one month" },
  { id: "squirrel_mode", icon: "🐿️", title: "Squirrel Mode", desc: "3 months in a row of net-positive savings", reward: 10 },
  { id: "sub_detective", icon: "🔁", title: "Sub Detective", desc: "Spotted 3+ recurring subscriptions", reward: 5 },
  { id: "achievement_hunter", icon: "🧭", title: "Achievement Hunter", desc: "Earned 10 different badges", reward: 15 },
];

export const MILESTONE_INDEX: Record<string, MilestoneDef> = Object.fromEntries(
  MILESTONES.map((m) => [m.id, m]));

export type ExpenseMs = PoolRow & { currency?: string | null; created_at?: string | null };
export type IncomeMs = { date: string; income_type?: string | null; source?: string | null; actual_eur?: number | null };
export type SavingsMs = { date: string; goal_name?: string | null; deposited_eur?: number | null; target_eur?: number | null; balance_eur?: number | null; notes?: string | null; settlement_ref?: string | null };
export type BudgetMs = { year: number; month: number; category?: string | null; subcategory?: string | null; budgeted_eur?: number | null };
export type LoanMs = { id: string; status?: string | null };

const DEFAULT_FUN_CATEGORIES = ["Entertainment", "Dining Out"];
const monthKey = (iso: string): string => iso.slice(0, 7);
function shiftMonthKey(key: string, delta: number): string {
  let y = Number(key.slice(0, 4));
  let m = Number(key.slice(5, 7)) + delta;
  while (m <= 0) { y -= 1; m += 12; }
  while (m > 12) { y += 1; m -= 12; }
  return y + "-" + String(m).padStart(2, "0");
}
const prevMonthKey = (key: string): string => shiftMonthKey(key, -1);

export function getEarnedMilestones(
  expenses: ExpenseMs[],
  income: IncomeMs[],
  savings: SavingsMs[],
  budgets: BudgetMs[],
  settings: Record<string, unknown> | null,
  loans: LoanMs[] | null,
  todayISO: string,
): MilestoneDef[] {
  const ty = Number(todayISO.slice(0, 4));
  const tm = Number(todayISO.slice(5, 7));
  const py = tm > 1 ? ty : ty - 1;
  const pm = tm > 1 ? tm - 1 : 12;
  const pmKey = py + "-" + String(pm).padStart(2, "0");
  const curKey = todayISO.slice(0, 7);
  const exps = expenses ?? [];
  const incs = income ?? [];
  const savs = savings ?? [];
  const deposits = savs.filter((r) => !isTermTransfer(r));
  const earned: string[] = [];
  const add = (id: string): void => { earned.push(id); };
  if (exps.length) add("first_expense");
  if (incs.length) add("first_income");
  if (incs.length) {
    const types = incs.map((r) => String(r.income_type ?? "Other"));
    if (types.includes("Salary")) add("first_salary");
    if (types.includes("Hourly")) add("first_hourly");
    if (types.some((t) => t === "Bonus / Raise" || t === "Bonus")) add("first_bonus");
    if (detectRaise(incs as never)) add("raise_earned");
  }
  if (exps.length >= 50) add("expenses_50");
  if (exps.length >= 200) add("expenses_200");
  const streak = getLoggingStreak(exps as SpendRow[], todayISO);
  if (streak >= 7) add("week_streak");
  if (streak >= 30) add("month_streak");
  if ((budgets ?? []).length) {
    add("first_budget");
    const adh = budgetAdherenceStreak(exps as SpendRow[], budgets, ty, tm);
    if (adh >= 1) add("budget_keeper");
    if (adh >= 3) add("budget_keeper_3");
  }
  const funRaw = Number((settings ?? {}).fun_money ?? 0) || 0;
  if (Number.isFinite(funRaw) && funRaw > 0) {
    const catsRaw = (settings ?? {}).fun_categories;
    const cats = Array.isArray(catsRaw) && catsRaw.length ? catsRaw.map(String) : DEFAULT_FUN_CATEGORIES;
    const spent = funSpent(exps as PoolRow[], cats, py, pm);
    const anyPrev = exps.some((r) => monthKey(String(r.date ?? "")) === pmKey);
    if (spent <= funRaw && exps.length && anyPrev) add("fun_keeper");
  }
  if (loans && loans.length && loans.every((l) => l.status === "paid_off")) add("debt_free");
  if (savs.length) {
    const totalSaved = deposits.reduce((s2, r) => s2 + (Number(r.deposited_eur ?? 0) || 0), 0);
    if (totalSaved >= 100) add("saver_100");
    if (totalSaved >= 1000) add("saver_1000");
    if (totalSaved >= 10000) add("saver_10000");
    const goals = [...new Set(savs.map((r) => String(r.goal_name ?? "")))];
    for (const g of goals) {
      const rows = savs.filter((r) => String(r.goal_name ?? "") === g)
        .slice().sort((x, y) => (String(x.date) < String(y.date) ? -1 : 1));
      if (!rows.length) continue;
      const latest = rows[rows.length - 1];
      const target = Number(latest.target_eur ?? 0) || 0;
      const bal = Number(latest.balance_eur ?? 0) || 0;
      if (target > 0 && bal >= target) { add("goal_reached"); break; }
    }
  }
  if (exps.length) {
    const inPrev = exps.filter((r) => monthKey(String(r.date ?? "")) === pmKey);
    if (!inPrev.some((r) => r.category === "Entertainment") && inPrev.length) add("no_luxury_month");
    const cur = exps.filter((r) => monthKey(String(r.date ?? "")) === curKey);
    const subCount = (sub: string): number =>
      cur.filter((r) => String(r.subcategory ?? "") === sub).length;
    if (subCount("Coffee & Snacks") >= 10) add("coffee_connoisseur");
    if (subCount("Gym & Fitness") >= 8) add("gym_rat");
    if (subCount("Public Transit") >= 15) add("transit_pro");
    if (subCount("Groceries") >= 8) add("grocery_guru");
    if (subCount("Work Lunch") >= 10) add("lunch_legend");
    const dow = (iso: string): number => new Date(iso + "T00:00:00Z").getUTCDay();
    if (cur.filter((r) => { const d = dow(String(r.date ?? "")); return d === 0 || d === 6; }).length >= 10) add("weekend_spender");
    if (cur.filter((r) => { const v = Number(r.amount_eur ?? 0); return v >= 0 && v < 5; }).length >= 20) add("micro_spender");
    if (exps.some((r) => Number(r.amount_eur ?? 0) > 500)) add("big_ticket");
    const withCreated = exps.filter((r) => typeof r.created_at === "string" && r.created_at.length >= 13);
    if (withCreated.length) {
      const hours = withCreated.map((r) => Number(String(r.created_at).slice(11, 13)));
      if (hours.filter((h) => h < 9).length >= 5) add("early_bird");
      if (hours.filter((h) => h >= 23).length >= 5) add("night_owl");
    }
    const subsAll = exps.map((r) => String(r.subcategory ?? ""));
    if (subsAll.includes("Charity & Donations")) add("charity_champion");
    if (cur.filter((r) => String(r.subcategory ?? "") === "Gifts").length >= 3) add("gift_giver");
    if (subsAll.some((s2) => s2 === "Flights & Trains" || s2 === "Hotels & Lodging")) add("travel_bug");
    const currencies = new Set(exps.map((r) => String(r.currency ?? "")).filter(Boolean));
    if (currencies.size >= 3) add("currency_hopper");
    const catSet = new Set(exps.map((r) => String(r.category ?? "")).filter(Boolean));
    if (catSet.size >= 10) add("category_explorer");
    const housingMonths = new Set(exps.filter((r) => r.category === "Housing & Utilities")
      .map((r) => monthKey(String(r.date ?? ""))));
    if (housingMonths.size >= 12) add("home_steady");
    // sub_detective needs forecasting.detect_subscriptions (M6), not yet
    // ported: skipped identically on frames under the 12-row guard, and
    // pinned scenarios never reach it.
  }
  if (incs.length) {
    const byMonth: Record<string, Set<string>> = {};
    for (const r of incs) {
      const src = String(r.source ?? "Other");
      const k = monthKey(String(r.date ?? ""));
      if (!byMonth[k]) byMonth[k] = new Set();
      byMonth[k].add(src);
    }
    if (Object.values(byMonth).some((s2) => s2.size >= 3)) add("hustler");
  }
  // squirrel_mode: net-positive savings months ending at the previous month.
  {
    const netBy: Record<string, number> = {};
    for (const r of deposits) {
      const k = monthKey(String(r.date ?? ""));
      netBy[k] = (netBy[k] ?? 0) + (Number(r.deposited_eur ?? 0) || 0);
    }
    delete netBy[curKey];
    const keys = Object.keys(netBy).sort();
    if (keys.length && keys[keys.length - 1] === prevMonthKey(curKey)) {
      let streakN = 0;
      let kIter = keys[keys.length - 1];
      while (kIter in netBy && netBy[kIter] > 0) {
        streakN += 1;
        kIter = prevMonthKey(kIter);
      }
      if (streakN >= 3) add("squirrel_mode");
    }
  }
  const seen = new Set<string>();
  const uniqueEarned: MilestoneDef[] = [];
  for (const id of earned) {
    if (!seen.has(id)) { seen.add(id); uniqueEarned.push(MILESTONE_INDEX[id]); }
  }
  if (uniqueEarned.length >= 10 && !seen.has("achievement_hunter")) {
    uniqueEarned.push(MILESTONE_INDEX["achievement_hunter"]);
  }
  return uniqueEarned;
}
