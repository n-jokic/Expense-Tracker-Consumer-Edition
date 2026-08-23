import assert from "node:assert/strict";
import test from "node:test";

import { applySnapshotRows } from "../src/merge.ts";
import { MemoryStore } from "../../src/store.ts";

test("snapshot merge deletes server tombstones and zero-position holdings", async () => {
  const store = new MemoryStore();
  await store.addExpense({ id: "exp-deleted", amountEur: 10, currency: "EUR", category: "Food", note: "", createdAt: "2026-01-01" });
  await store.addExpense({ id: "exp-preserve", amountEur: 10, currency: "EUR", category: "Food", note: "", createdAt: "2026-01-01" });
  await store.addIncome({ id: "inc-deleted", source: "Salary", amountEur: 10, createdAt: "2026-01-01" });
  await store.addSavings({ id: "sav-deleted", goalName: "Emergency", amountEur: 10, createdAt: "2026-01-01" });
  await store.addAccount({ id: "acct-deleted", goalName: "Emergency", amountEur: 10, status: "active" });
  await store.addLoan({ id: "loan-deleted", name: "Car", principalEur: 10 });
  await store.addHolding({ id: "holding-deleted", symbol: "VWCE", costEur: 10 });

  await applySnapshotRows(store, {
    expenses: [
      { id: "exp-normal", amount_eur: 25, currency: "EUR", category: "Travel", description: "new", date: "2026-01-02", is_deleted: false },
      { id: "exp-deleted", amount_eur: 10, currency: "EUR", category: "Food", description: "", date: "2026-01-01", is_deleted: true },
      { id: "exp-preserve", amount_eur: 10, currency: "EUR", category: "Food", description: "", date: "2026-01-01", is_deleted: true },
    ],
    income: [{ id: "inc-deleted", source: "Salary", actual_eur: 10, date: "2026-01-01", is_deleted: true }],
    savings: [{ id: "sav-deleted", goal_name: "Emergency", deposited_eur: 10, date: "2026-01-01", is_deleted: true }],
    savings_accounts: [{ id: "acct-deleted", goal_name: "Emergency", amount_eur: 10, annual_rate: 2, status: "active", is_deleted: true }],
    loans: [{ id: "loan-deleted", name: "Car", principal_eur: 10, is_deleted: true }],
    holdings: [{ id: "holding-deleted", symbol: "VWCE", quantity: 0, cost_total: 0, cost_eur: 0 }],
  }, [{ table: "expenses", id: "exp-preserve", fields: {
    amount_eur: 99, currency: "EUR", category: "Food", description: "local edit", date: "2026-01-01",
  } }]);

  assert.deepEqual((await store.listExpenses()).map((row) => row.id).sort(), ["exp-normal", "exp-preserve"]);
  assert.equal((await store.listExpenses()).find((row) => row.id === "exp-preserve")?.amountEur, 99);
  assert.equal((await store.listIncomes()).length, 0);
  assert.equal((await store.listSavings()).length, 0);
  assert.equal((await store.listAccounts()).length, 0);
  assert.equal((await store.listLoans()).length, 0);
  assert.equal((await store.listHoldings()).length, 0);
});
