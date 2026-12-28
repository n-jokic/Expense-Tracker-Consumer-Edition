/** Milestones goldens: protocol/golden/milestones.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/milestones.json"), "utf-8"));

import { MILESTONES, getEarnedMilestones, type ExpenseMs, type IncomeMs, type SavingsMs } from "../src/milestones.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

check("catalog count", MILESTONES.length === fx.catalog.length);
for (let i = 0; i < Math.min(MILESTONES.length, fx.catalog.length); i++) {
  const g = MILESTONES[i];
  const e = fx.catalog[i];
  check("catalog[" + i + "] " + e.id,
    g.id === e.id && g.icon === e.icon && g.title === e.title && g.desc === e.desc &&
    (g.reward ?? null) === (e.reward ?? null));
}

type Row = [string, string, string, number, string, string | null];
const toExp = (rows: Row[]): ExpenseMs[] => rows.map(([d, c, s2, a2, cur, cr]) => ({ date: d, category: c, subcategory: s2, amount_eur: a2, currency: cur, created_at: cr }));
const SCEN: Record<string, { e: Row[]; incs: Array<[string, string, string, number]>; savs: Array<[string, string, number, number, number, string?]>; buds: Array<[number, number, string, string, number]>; settings: Record<string, unknown>; loans: Array<[string, string]> }> = {
  empty: { e: [], incs: [], savs: [], buds: [], settings: {}, loans: [] },
  firsts_and_counts: { e: [["2026-06-14", "Groceries", "Groceries", 10, "EUR", null], ["2026-06-15", "Other", "Miscellaneous", 600, "EUR", null]], incs: [["2026-06-01", "Salary", "Primary Salary", 2000]], savs: [], buds: [], settings: {}, loans: [] },
  bonus_and_hourly: { e: [["2026-05-20", "Dining Out", "Coffee & Snacks", 4, "EUR", null]], incs: [["2026-04-01", "Hourly", "Freelance", 120], ["2026-05-01", "Bonus", "Primary Salary", 300]], savs: [], buds: [], settings: {}, loans: [] },
  fun_keeper_ok: { e: [["2026-05-02", "Entertainment", "Cinema & Theater", 8, "EUR", null], ["2026-05-25", "Dining Out", "Food Delivery", 12, "EUR", null], ["2026-06-10", "Entertainment", "Streaming Services", 15, "EUR", null]], incs: [], savs: [], buds: [], settings: { fun_money: 50 }, loans: [] },
  debt_free_all_paid: { e: [], incs: [], savs: [], buds: [], settings: {}, loans: [["L1", "paid_off"], ["L2", "paid_off"]] },
  savings_tiers_goal_reached: { e: [], incs: [], savs: [["2026-01-10", "Emergency Fund", 400, 500, 400], ["2026-03-10", "Emergency Fund", 150, 500, 550], ["2025-11-02", "Vacation / Travel", 700, 700, 700]], buds: [], settings: {}, loans: [] },
  term_deposit_keeps_saved: { e: [], incs: [], savs: [["2026-03-10", "Car", 60, 0, 60], ["2026-04-10", "Car", 60, 0, 120], ["2026-05-10", "Car", 60, 0, 180], ["2026-05-11", "Car", -150, 0, 30, "Term opened: Lock (0a1b2c3d)"]], buds: [], settings: {}, loans: [] },
  no_luxury_prev_month: { e: [["2026-05-01", "Groceries", "Groceries", 40, "EUR", null], ["2026-06-08", "Transport", "Fuel", 55, "EUR", null]], incs: [], savs: [], buds: [], settings: {}, loans: [] },
  micro_weekend_charity: { e: [["2026-06-06", "Other", "Charity & Donations", 3, "EUR", null], ["2026-06-07", "Other", "Charity & Donations", 2, "EUR", null], ["2026-06-13", "Shopping", "Gifts", 1.5, "EUR", null], ["2026-06-14", "Dining Out", "Coffee & Snacks", 1, "EUR", null]], incs: [], savs: [], buds: [], settings: {}, loans: [] },
};
for (const c of fx.scenarios) {
  const s2 = SCEN[c.label];
  const earned = getEarnedMilestones(toExp(s2.e),
    s2.incs.map(([d, t, src, amt]) => ({ date: d, income_type: t, source: src, actual_eur: amt })),
    s2.savs.map(([d, g, dep, tgt, bal, notes]) => ({ date: d, goal_name: g, deposited_eur: dep, target_eur: tgt, balance_eur: bal, notes })),
    s2.buds.map(([y, m2, cat, sub, amt]) => ({ year: y, month: m2, category: cat, subcategory: sub, budgeted_eur: amt })),
    s2.settings,
    s2.loans.map(([id, status]) => ({ id, status })),
    fx.today);
  const got = earned.map((m) => m.id);
  check("scenario " + c.label, JSON.stringify(got) === JSON.stringify(c.earned_ids), JSON.stringify(got));
}

if (failures.length) {
  console.error("MILESTONES PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("MILESTONES PARITY OK: " + pass + " checks");
