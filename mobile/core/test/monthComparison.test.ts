/** Insights on the phone compares a month with the month before, from the stored entries only. */
import assert from "node:assert/strict";
import test from "node:test";

import { changeText, expenseCount } from "../../src/comparisonText.ts";
import { displayMoney } from "../src/displayMoney.ts";
import { compareMonths, savingsRate } from "../src/insights.ts";

const { money } = displayMoney(null, "2026-12-29");
const expense = (date: string, amount_eur: number, category = "Groceries") => ({ date, category, amount_eur });
const texts = (rows: ReturnType<typeof expense>[], month = "2026-12") => {
  const result = compareMonths(rows, month);
  const { main, more } = changeText(result, result.previousMonth, money);
  return `${main} | ${more}`;
};

test("280 against 290 has the change and percentage of the PC (NJO-84)", () => {
  const rows = [expense("2026-12-01", 200), expense("2026-12-31", 80), expense("2026-11-30", 290),
                expense("2026-10-31", 999), expense("2027-01-01", 999), expense("2025-12-05", 999)];
  const result = compareMonths(rows, "2026-12");
  assert.deepEqual([result.currentEur, result.previousEur, result.currentCount, result.previousCount, result.changeEur, result.changePct],
    [280, 290, 2, 1, -10, -3.4]);
  assert.equal(texts(rows), "€10.00 less | −3.4% compared with November 2026");
  assert.equal(texts([expense("2026-12-01", 290), expense("2026-11-01", 280)]), "€10.00 more | +3.6% compared with November 2026");
});

test("January is compared with December of the year before", () => {
  assert.equal(texts([expense("2027-01-10", 50), expense("2026-12-10", 100)], "2027-01"), "€50.00 less | −50.0% compared with December 2026");
});

test("the percentage is rounded once, and an exact half goes to the even digit", () => {
  assert.equal(compareMonths([expense("2026-12-01", 1002.5), expense("2026-11-01", 1000)], "2026-12").changePct, 0.2);
  assert.equal(compareMonths([expense("2026-12-01", 1003.5), expense("2026-11-01", 1000)], "2026-12").changePct, 0.4);
  // 0.1 + 0.2 is not exactly 0.3.
  assert.equal(texts([expense("2026-12-01", 0.1), expense("2026-12-02", 0.2), expense("2026-11-01", 0.3)]),
    "No change | 0.0% compared with November 2026");
});

test("no percentage without an earlier total above zero", () => {
  assert.equal(texts([expense("2026-12-01", 80)]), "No comparison | There are no expenses in November 2026.");
  assert.equal(texts([expense("2026-12-01", 80), expense("2026-11-01", -5)]),
    "€85.00 more | No percentage, because the total of November 2026 is not above zero.");
  assert.equal(texts([expense("2026-11-01", 80)]), "€80.00 less | −100.0% compared with November 2026");
  assert.deepEqual(compareMonths([], "2026-12").categories, []);
  assert.deepEqual([0, 1, 2].map(expenseCount), ["no expenses", "1 expense", "2 expenses"]);
});

test("the categories of both months are listed, also without a name", () => {
  const { categories } = compareMonths([
    expense("2026-12-01", 30, ""), expense("2026-12-02", 100), expense("2026-11-02", 60),
    expense("2026-11-03", 45, "Transport"), expense("2026-10-03", 45, "Health"),
  ], "2026-12");
  assert.deepEqual(categories.map((row) => [row.category, row.currentEur, row.previousEur, row.changePct]),
    [["Groceries", 100, 60, 66.7], ["", 30, 0, null], ["Transport", 0, 45, -100]]);
});

test("a term transfer is not a saving, and without income there is no rate", () => {
  const incomes = [{ createdAt: "2026-12-01T10:00:00Z", amountEur: 1500 }];
  const savings = [{ createdAt: "2026-12-05", amountEur: 200 }, { createdAt: "2026-12-06", amountEur: -1000, termTransfer: true },
                   { createdAt: "2026-11-06", amountEur: 70 }];
  assert.deepEqual(savingsRate(incomes, savings, "2026-12"), { incomeEur: 1500, savedEur: 200, pct: 13.3 });
  assert.deepEqual(savingsRate(incomes, savings, "2026-11"), { incomeEur: 0, savedEur: 70, pct: null });
});
