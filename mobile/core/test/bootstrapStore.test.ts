import assert from "node:assert/strict";
import test from "node:test";

import { expenseSummary } from "../src/summary.ts";
import { makeBootstrapStore, makeSyncStateStore, MemoryKV } from "../../src/persist.ts";

const bootstrap = {
  user_id: 7,
  protocol_version: 4,
  revision: 42,
  settings: { default_currency: "EUR" },
  rates: { EUR: 1, USD: 1.2 },
  taxonomy: { categories: ["Travel"], subcategories: { Travel: ["Flights"] } },
  server_time: "2026-08-23T12:00:00Z",
};

test("bootstrap survives restart and malformed storage fails closed", async () => {
  const kv = new MemoryKV();
  const store = makeBootstrapStore(kv);
  assert.equal(await store.load(), null);
  await store.save(bootstrap);
  assert.deepEqual(await makeBootstrapStore(kv).load(), bootstrap);
  await kv.set("sync.v3.bootstrap", "{bad json");
  assert.equal(await store.load(), null);
  await store.save(bootstrap);
  await store.clear();
  assert.equal(await store.load(), null);
});

test("last successful sync time survives restart and clears with pairing", async () => {
  const kv = new MemoryKV();
  const store = makeSyncStateStore(kv);
  await store.saveLastSuccess("2026-08-23T12:34:00Z");
  assert.equal((await makeSyncStateStore(kv).load()).lastSuccessAt,
               "2026-08-23T12:34:00Z");
  await store.clear();
  assert.equal((await store.load()).lastSuccessAt, null);
});

test("the sync cursor survives a restart and a new pairing, whose first sync is complete", async () => {
  const kv = new MemoryKV();
  await makeSyncStateStore(kv).saveCursor("2026-01-01T00:00:00");
  assert.equal((await makeSyncStateStore(kv).load()).cursor, "2026-01-01T00:00:00");
  assert.equal(await makeSyncStateStore(kv).needsCompleteSync(), false);
  await makeSyncStateStore(kv).saveToken("http://pc:8502", "token");
  // The phone still has the entries of this cursor, so it is the base of their edits (NJO-157).
  assert.equal((await makeSyncStateStore(kv).load()).cursor, "2026-01-01T00:00:00");
  assert.equal(await makeSyncStateStore(kv).needsCompleteSync(), true);
  await makeSyncStateStore(kv).saveCursor("2026-02-01T00:00:00");
  assert.equal(await makeSyncStateStore(kv).needsCompleteSync(), false);
});

test("open conflicts survive a restart and a new pairing clears them", async () => {
  const kv = new MemoryKV();
  const conflicts = [{ id: 3, table_name: "expenses", record_id: "e1", device_value: { description: "phone" },
                       server_value: { description: "PC" }, created_at: "2026-01-01T00:00:00" }];
  assert.deepEqual(await makeSyncStateStore(kv).loadConflicts(), []);
  await makeSyncStateStore(kv).saveConflicts(conflicts);
  assert.deepEqual(await makeSyncStateStore(kv).loadConflicts(), conflicts);
  await makeSyncStateStore(kv).saveToken("http://other-pc:8502", "token");
  assert.deepEqual(await makeSyncStateStore(kv).loadConflicts(), []);
  await kv.set("sync.v3.conflicts", "{bad json");
  assert.deepEqual(await makeSyncStateStore(kv).loadConflicts(), []);
});

test("the budgets of the PC survive a restart and give what is left to spend", async () => {
  const kv = new MemoryKV();
  await makeBootstrapStore(kv).save({ ...bootstrap, budgets: [
    { year: 2026, month: 6, category: "Groceries", subcategory: "", budgeted_eur: 400 },
    { year: 2026, month: 6, category: "Groceries", subcategory: "Fresh", budgeted_eur: 150 },
    { year: 2026, month: 7, category: "Groceries", subcategory: "", budgeted_eur: 999 },
  ] });
  const saved = await makeBootstrapStore(kv).load();
  const summary = expenseSummary({
    expenses: [
      { date: "2026-06-03", amount_eur: 60, category: "Groceries" },
      { date: "2026-06-04", amount_eur: 500, category: "Travel" }, // no budget, so it does not count
    ],
    income: [], budgets: saved?.budgets ?? [], settings: { fun_money: 0, monthly_budget: 0 },
  }, "2026-06");
  assert.equal(summary.budget_remaining_eur, 90);
});
