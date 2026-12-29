import assert from "node:assert/strict";
import { test } from "node:test";

import { analyzeSpending, monthlyCashFlow, spendingScale } from "../../src/spendingAnalysis.ts";

const expense = (date: string, amountEur: number, category = "Food") => ({
  createdAt: `${date}T20:00:00.000Z`, amountEur, category,
});

test("matches calendar days across years and keeps refunds in both series", () => {
  const result = analyzeSpending([
    expense("2026-01-03", 20), expense("2026-01-04", -5), expense("2026-01-06", 500),
    expense("2025-12-01", 8), expense("2025-12-03", -10), expense("2025-12-31", 600),
    expense("2025-11-01", 300),
  ], "2026-01-04");

  assert.deepEqual(result.current, [0, 0, 20, 15]);
  assert.deepEqual(result.previous, [8, 8, -2, -2]);
  assert.equal(result.previousMatchDate, "2025-12-04");
  assert.deepEqual(result.categories, [{ name: "Food", current: 15, previous: -2, change: 17 }]);
});

test("uses the final day of a shorter prior month and keeps later current days inspectable", () => {
  const result = analyzeSpending([
    expense("2024-02-29", 100, "Rent"),
    expense("2024-03-29", 95, "Rent"),
    expense("2024-03-31", 10, "Transport"),
  ], "2024-03-31");

  assert.equal(result.matchedDays, 29);
  assert.equal(result.currentMatchDate, "2024-03-29");
  assert.equal(result.previousMatchDate, "2024-02-29");
  assert.equal(result.current.at(-1), 105);
  assert.equal(result.previous.length, 29);
  assert.deepEqual(result.categories, [{ name: "Rent", current: 95, previous: 100, change: -5 }]);
});

test("distinguishes no observed entries from expenses that net to zero", () => {
  const result = analyzeSpending([
    expense("2026-02-01", 0.3, ""), expense("2026-02-01", -0.1, ""), expense("2026-02-02", -0.2, ""),
  ], "2026-02-03");

  assert.deepEqual(result.hasEntries, { current: true, previous: false });
  assert.deepEqual(result.current, [0.2, 0, 0]);
  assert.deepEqual(result.categories, [{ name: "Uncategorized", current: 0, previous: 0, change: 0 }]);
  assert.deepEqual(analyzeSpending([], "2026-02-03").categories, []);
});

test("uses a zero reference with signed, flat, and cent-sized chart data", () => {
  assert.deepEqual(spendingScale([-0.01, 0.02]).ticks, [0.02, 0.01, 0, -0.01]);
  assert.deepEqual(spendingScale([-75, 10]).ticks, [50, 0, -50, -100]);
  assert.ok(spendingScale([0]).ceiling > 0);
});

test("cash flow separates missing months from break-even months and omits future entries", () => {
  const rows = monthlyCashFlow([expense("2025-11-03", 150), expense("2026-01-01", 990)], [
    expense("2025-07-31", 45), expense("2025-11-04", 150), expense("2025-12-16", 60),
    expense("2026-01-05", 125), expense("2026-01-05", -25), expense("2026-01-06", 500),
  ], "2026-01-05");
  assert.deepEqual(rows.map(row => row.net), [null, null, null, 0, -60, 890]);
  assert.deepEqual(rows[5], { month: "2026-01", income: 990, spending: 100, net: 890 });
  assert.equal(rows[0].month, "2025-08");
});
