import assert from "node:assert/strict";
import test from "node:test";

import { budgetBoardRows } from "../src/budgets.ts";
import { formatEuros, formatShare, summarizeBudgets, summarizeSavings, summarizeWealth } from "../../src/planWealth.ts";

test("the plan comparison uses the same month and categories as the local budget board", () => {
  const rows = budgetBoardRows([
    { date: "2026-06-02", category: "Food", amount_eur: 82.5 },
    { date: "2026-06-10", category: "Transport", amount_eur: 26 },
    { date: "2026-06-20", category: "Other", amount_eur: 50 },
    { date: "2026-07-01", category: "Food", amount_eur: 400 },
  ], [
    { category: "Food", budgeted_eur: 100 },
    { category: "Food", subcategory: "Groceries", budgeted_eur: 75 },
    { category: "Transport", budgeted_eur: 25 },
  ], 2026, 6);

  assert.deepEqual(summarizeBudgets(rows), {
    budget: 100, spent: 108.5, remaining: -8.5, chartMaximum: 108.5,
  });
});

test("the budget comparison retains refunds and omits the chart without comparable amounts", () => {
  const rows = budgetBoardRows([
    { date: "2026-06-03", category: "Food", amount_eur: -10 },
  ], [{ category: "Food", budgeted_eur: 80 }], 2026, 6);

  assert.deepEqual(summarizeBudgets(rows), { budget: 80, spent: -10, remaining: 90, chartMaximum: null });
  assert.equal(summarizeBudgets([]).chartMaximum, null);
});

test("Plan and Wealth include liquid savings and count transferred principal once", () => {
  const savings = [
    { id: "deposit", goalName: "Emergency", amountEur: 1000, createdAt: "2026-06-01" },
    { id: "trip", goalName: "Trip", amountEur: 425, createdAt: "2026-06-01" },
    { id: "transfer", goalName: "Emergency", amountEur: -500, createdAt: "2026-06-03", termTransfer: true },
  ];
  const accounts = [
    { id: "term", goalName: "Emergency", status: "active", amountEur: 500 },
    { id: "closed", goalName: "Former goal", status: "closed", amountEur: 800 },
  ];
  const plan = summarizeSavings(savings, accounts);
  assert.deepEqual(plan.goals, [
    { name: "Emergency", liquid: 500, term: 500, total: 1000 },
    { name: "Trip", liquid: 425, term: 0, total: 425 },
  ]);
  assert.equal(plan.totalSaved, 1425);
  assert.equal(plan.chartMinimum, 0);
  assert.equal(plan.chartMaximum, 1000);

  const wealth = summarizeWealth(savings, accounts, [
    { id: "investment", symbol: "TEST", costEur: 330 },
  ], [
    { id: "loan", name: "Car", principalEur: 4500 },
  ]);
  assert.deepEqual(wealth, {
    liquidSavings: 925, openTermPrincipal: 500, investmentCost: 330,
    recordedAssets: 1755, loanPrincipal: 4500, hasAssetShares: true,
  });
  assert.equal(formatShare(wealth.openTermPrincipal / wealth.recordedAssets), "28.5%");
});

test("active term-only goals and negative liquid savings stay visible on the same allocation scale", () => {
  const savings = [
    { id: "withdrawal", goalName: "Repairs", amountEur: -30, createdAt: "2026-06-01" },
    { id: "settlement", goalName: "Repairs", amountEur: 10, createdAt: "2026-06-01", termTransfer: true },
  ];
  const accounts = [{ id: "open-term", goalName: "Trip", status: "active", amountEur: 200 }];
  const summary = summarizeSavings(savings, accounts);
  assert.deepEqual(summary.goals, [
    { name: "Trip", liquid: 0, term: 200, total: 200 },
    { name: "Repairs", liquid: -20, term: 0, total: -20 },
  ]);
  assert.equal(summary.chartMinimum, -20);
  assert.equal(summary.chartMaximum, 200);
  assert.equal(summary.totalSaved, 180);

  const wealth = summarizeWealth(savings, accounts, [], []);
  assert.equal(wealth.liquidSavings, -20);
  assert.equal(wealth.recordedAssets, summary.totalSaved);
  assert.equal(wealth.hasAssetShares, false);
});

test("the asset mix shares require a positive total and nonnegative component amounts", () => {
  assert.equal(summarizeWealth([], [], [], []).hasAssetShares, false);
  const data = summarizeWealth([], [
    { id: "term", goalName: "Trip", status: "active", amountEur: 800 },
  ], [
    { id: "credit", symbol: "TEST", costEur: -5 },
  ], []);

  assert.equal(data.recordedAssets, 795);
  assert.equal(data.hasAssetShares, false);
  assert.equal(formatEuros(data.investmentCost), "-€5.00");
  assert.equal(formatEuros(-0.001), "€0.00");
});
