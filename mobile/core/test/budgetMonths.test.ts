import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { budgetsRefreshed } from "../../src/syncText.ts";
import { budgetMonth, budgetSource } from "../src/budgets.ts";
import { expenseSummary } from "../src/summary.ts";
import { parseBootstrap } from "../src/sync.ts";

const budget = (year: number, month: number, category: string, budgeted_eur: number, subcategory = "") =>
  ({ year, month, category, subcategory, budgeted_eur });
const expense = (date: string, category: string, amount_eur: number, subcategory: string | null = "") =>
  ({ date, category, amount_eur, subcategory });
const old = {
  user_id: 7, protocol_version: 4, revision: 1, settings: { monthly_budget: 0 }, rates: { EUR: 1 },
  taxonomy: { categories: ["Groceries", "Dining"], subcategories: {} }, server_time: "2026-07-02T10:00:00.123456+00:00",
};
const budgets = [budget(2026, 6, "Groceries", 400), budget(2026, 6, "Dining", 120, "Restaurants"),
                 budget(2026, 6, "Dining", 80, "Takeaway"), budget(2026, 6, "Dining", 500), budget(2026, 9, "Transport", 90)];
const expenses = [expense("2026-06-03", "Groceries", 210.5), expense("2026-06-07", "Dining", 45.2, "Restaurants"),
                  expense("2026-06-30", "Dining", 90, "Takeaway"), expense("2026-06-09", "Dining", 100),
                  expense("2026-06-12", "Fun", 1000), expense("2026-07-01", "Groceries", 999)];

test("no pairing, no data, an old PC and an empty list are four different states", () => {
  assert.equal(budgetSource(false, null), "unpaired");
  assert.equal(budgetSource(true, null), "not_loaded");
  assert.equal(budgetSource(true, parseBootstrap(old)), "old_pc");
  assert.equal(budgetSource(true, parseBootstrap({ ...old, budgets: [] })), "known");
});

test("the months go from the first to the last budget and always have the current month", () => {
  const range = (list: typeof budgets, current: string) => {
    const { first, last } = budgetMonth({ ...old, budgets: list }, [], current, current);
    return [first, last];
  };
  assert.deepEqual(range(budgets, "2026-07"), ["2026-06", "2026-09"]);
  assert.deepEqual(range(budgets, "2027-01"), ["2026-06", "2027-01"]);
  assert.deepEqual(range([budget(2025, 12, "Groceries", 1)], "2025-02"), ["2025-02", "2025-12"]);
  assert.deepEqual(range([], "2026-07"), ["2026-07", "2026-07"]);
});

test("a past month has its own budgets and spending, also over the budget", () => {
  const { rows, total } = budgetMonth({ ...old, budgets }, expenses, "2026-06", "2026-07");
  assert.deepEqual(rows.map((r) => [r.category, r.spentEur, r.budgetEur]), [["Dining", 235.2, 200], ["Groceries", 210.5, 400]]);
  // The 1000 of Fun has no budget, so it does not count.
  assert.deepEqual(total, { kind: "categories", budgetEur: 600, spentEur: 445.7, leftEur: 154.3 });
});

test("subcategory budgets replace the one of the category", () => {
  const dining = budgetMonth({ ...old, budgets }, expenses, "2026-06", "2026-07").rows[0]!;
  assert.deepEqual(dining.parts, [{ subcategory: "Restaurants", budgetEur: 120, spentEur: 45.2 },
                                  { subcategory: "Takeaway", budgetEur: 80, spentEur: 90 }]);
  assert.equal(dining.unusedEur, 500);
  assert.equal(budgetMonth({ ...old, budgets }, expenses, "2026-06", "2026-07").rows[1]!.unusedEur, null);
});

test("subcategory spending is unknown while one expense of the month has an unknown subcategory", () => {
  const parts = (date: string) => budgetMonth({ ...old, budgets }, [...expenses, expense(date, "Dining", 5, null)], "2026-06", "2026-07").rows[0]!.parts;
  assert.deepEqual(parts("2026-06-20").map((p) => p.spentEur), [null, null]);
  assert.deepEqual(parts("2026-05-20").map((p) => p.spentEur), [45.2, 90]);
});

test("a subcategory budget that is exactly used is not over", () => {
  const spent = [1, 2, 3].map((day) => expense(`2026-06-0${day}`, "Dining", 20.1, "Takeaway"));
  // The PC rounds both numbers too. A budget that was typed in another currency has more decimals.
  for (const typed of [60.3, 60.2991]) {
    const { rows } = budgetMonth({ ...old, budgets: [budget(2026, 6, "Dining", typed, "Takeaway")] }, spent, "2026-06", "2026-06");
    assert.deepEqual(rows[0]!.parts, [{ subcategory: "Takeaway", budgetEur: 60.3, spentEur: 60.3 }]);
  }
});

test("the overall budget is only for the current month, with the same number as Home", () => {
  const bootstrap = { ...old, budgets, settings: { monthly_budget: 1500 } };
  const now = budgetMonth(bootstrap, expenses, "2026-06", "2026-06").total;
  assert.deepEqual(now, { kind: "overall", budgetEur: 1500, spentEur: 1445.7, leftEur: 54.3 });
  assert.equal(now?.leftEur, expenseSummary({ expenses, income: [], budgets, settings: { fun_money: 0, monthly_budget: 1500 } }, "2026-06").budget_remaining_eur);
  assert.equal(budgetMonth(bootstrap, expenses, "2026-06", "2026-07").total?.kind, "categories");
  assert.equal(budgetMonth(bootstrap, expenses, "2026-08", "2026-07").total, null);
});

test("the budget of a category that is not in the list of the PC stays visible", () => {
  const { rows } = budgetMonth({ ...old, budgets: [budget(2026, 6, "Removed", 10)] }, [], "2026-06", "2026-06");
  assert.deepEqual(rows.map((r) => [r.category, r.budgetEur, r.parts]), [["Removed", 10, []]]);
});

test("the board of the desktop fixture is the same", () => {
  const golden = JSON.parse(readFileSync(new URL("../../../protocol/golden/budgets.json", import.meta.url), "utf-8")) as
    { board_rows: Array<{ category: string; spent_eur: number; budget_eur: number }> };
  const list = [budget(2026, 6, "Groceries", 400), budget(2026, 6, "Dining", 120, "Restaurants"),
                budget(2026, 6, "Dining", 80, "Takeaway"), budget(2026, 6, "Transport", 90)];
  const spent = [expense("2026-06-03", "Groceries", 210.5), expense("2026-06-07", "Dining", 45.2), expense("2026-06-09", "Dining", 30),
                 expense("2026-06-11", "Transport", 95), expense("2026-06-12", "Dining", 60), expense("2026-07-01", "Groceries", 999)];
  assert.deepEqual(budgetMonth({ ...old, budgets: list }, spent, "2026-06", "2026-07").rows.map((r) => [r.category, r.spentEur, r.budgetEur]),
                   golden.board_rows.map((r) => [r.category, r.spent_eur, r.budget_eur]));
});

test("the refresh time is the time of the PC, and is old after one day", () => {
  const at = Date.parse("2026-07-02T10:00:00Z");
  const fresh = budgetsRefreshed(old.server_time, at + 60_000);
  assert.equal(fresh.old, false);
  assert.ok(fresh.text.includes(new Date(at).toLocaleString()));
  assert.equal(budgetsRefreshed(old.server_time, at + 25 * 3600_000).old, true);
  assert.equal(budgetsRefreshed("", at).old, true);
});
