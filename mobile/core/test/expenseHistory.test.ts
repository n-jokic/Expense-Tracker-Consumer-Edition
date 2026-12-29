/** The phone finds expenses in its own ledger, in one month or in all months. */
import test from "node:test";
import assert from "node:assert/strict";

import { rowToExpense } from "../src/merge.ts";
import { ALL_CATEGORIES, categoryNames, findExpenses, inMonth, newestFirst, NO_CATEGORY, resultText } from "../../src/expenseHistory.ts";

const expense = (id: string, createdAt: string, description: string, category = "", details: { subcategory?: string; notes?: string } = {}) =>
  ({ id, createdAt, description, category, ...details, amountEur: 5, currency: "EUR" });
const rows = [
  expense("a", "2026-12-03", "Coffee", "Food"),
  expense("b", "2026-11-20T09:00:00Z", "Coffee", "Food"),
  expense("c", "2026-12-03T23:00:00Z", "Bus"),
  expense("d", "2026-12-28", "", "Food"),
  expense("e", "2025-12-03", "Čaj", "Health"),
];
const ids = (found: { id: string }[]) => found.map((row) => row.id).join("");

test("the latest day is first, and the last added first within a day", () => {
  assert.equal(ids(newestFirst(rows)), "dcabe"); // c and a are on the same day
  assert.equal(ids(rows), "abcde"); // the ledger itself is not changed
});

test("text finds the description or the category in every month, without case", () => {
  assert.equal(ids(findExpenses(rows, " COFFEE ", ALL_CATEGORIES)), "ab");
  assert.equal(ids(findExpenses(rows, "food", ALL_CATEGORIES)), "dab");
  assert.equal(ids(findExpenses(rows, "čaj", ALL_CATEGORIES)), "e");
  assert.equal(ids(findExpenses(rows, "", ALL_CATEGORIES)), "dcabe");
  assert.equal(ids(findExpenses(rows, "taxi", ALL_CATEGORIES)), "");
});

test("text finds the notes and the subcategory too", () => {
  const found = [expense("f", "2026-12-04", "Lunch", "Food", { subcategory: "Restaurants", notes: "with Ana" }), ...rows];
  assert.equal(ids(findExpenses(found, "ana", ALL_CATEGORIES)), "f");
  assert.equal(ids(findExpenses(found, "restau", ALL_CATEGORIES)), "f");
});

test("the category filter has the uncategorized expenses", () => {
  assert.equal(ids(findExpenses(rows, "", NO_CATEGORY)), "c");
  assert.equal(ids(findExpenses(rows, "coffee", "Health")), "");
  const synced = rowToExpense({ id: "s", amount_eur: 1, category: null, description: null, date: "2026-12-01" });
  assert.equal(ids(findExpenses([synced], "", NO_CATEGORY)), "s");
});

test("the filter keeps a chosen category whose last expense was deleted", () => {
  assert.deepEqual(categoryNames(rows, ALL_CATEGORIES), [ALL_CATEGORIES, NO_CATEGORY, "Food", "Health"]);
  assert.deepEqual(categoryNames(rows.slice(0, 4), "Health"), [ALL_CATEGORIES, NO_CATEGORY, "Food", "Health"]);
});

test("one month is a part of the search", () => {
  assert.equal(ids(inMonth(findExpenses(rows, "coffee", ALL_CATEGORIES), "2026-12")), "a");
});

test("the result says where the app looked", () => {
  assert.equal(resultText(0, 5, false, "October 2026"), "0 expenses in October 2026");
  assert.equal(resultText(1, 1, true, "December 2026"), "1 matching expense in December 2026, 1 in other months");
  assert.equal(resultText(0, 0, true, "December 2026"), "0 matching expenses in December 2026");
  assert.equal(resultText(2, 0, true, null), "2 matching expenses in all months");
});
