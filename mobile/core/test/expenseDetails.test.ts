/** Notes and subcategory of an expense (NJO-96): the update of an existing phone, and unknown against empty. */
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import assert from "node:assert/strict";

import { applySnapshotRows } from "../src/merge.ts";
import { Outbox } from "../src/outbox.ts";
import { changedFields, expenseToFields } from "../src/pushmap.ts";
import { makeSyncStateStore } from "../../src/persist.ts";
import { initializeEncryptedDatabase, SQLiteKV, SQLiteStore, type SQLiteDatabase } from "../../src/sqliteStore.ts";

/** The tables of the app before this change, with one expense from the PC and its queued edit. */
function phoneV3(paired: boolean) {
  const file = new DatabaseSync(":memory:");
  file.exec(`
    CREATE TABLE expenses (id TEXT PRIMARY KEY, amount_eur REAL NOT NULL, currency TEXT NOT NULL, category TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, trip_id TEXT);
    CREATE TABLE savings (id TEXT PRIMARY KEY, goal_name TEXT NOT NULL, amount_eur REAL NOT NULL, created_at TEXT NOT NULL, term_transfer INTEGER);
    CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    INSERT INTO expenses VALUES ('e1', 85, 'USD', 'Groceries', 'Shop', '2026-01-10', 'trip-1');
    INSERT INTO kv VALUES ('sync.v3.outbox', '[{"table":"expenses","id":"e1","fields":{"description":"Shop"},"base":"T1"}]');
    PRAGMA user_version = 3;`);
  if (paired) file.exec("INSERT INTO kv VALUES ('sync.v3.url', 'https://pc:8502'), ('sync.v3.cursor', 'T1')");
  const db: SQLiteDatabase = {
    execAsync: async (sql) => file.exec(sql),
    runAsync: async (sql, ...params) => file.prepare(sql).run(...params),
    getFirstAsync: async <T>(sql: string, ...params: Array<string | number | null>) =>
      (sql.includes("cipher_version") ? { cipher_version: "test" } : file.prepare(sql).get(...params) ?? null) as T | null,
    getAllAsync: async <T>(sql: string, ...params: Array<string | number | null>) => file.prepare(sql).all(...params) as T[],
  };
  return { file, db, store: new SQLiteStore(db), open: () => initializeEncryptedDatabase(db, "a".repeat(64)) };
}
const old = { id: "e1", amountEur: 85, currency: "USD", category: "Groceries", description: "Shop", createdAt: "2026-01-10", tripId: "trip-1" };
/** An expense in USD from before the original amount was stored. */
const migrated = { ...old, amount: null, recurring: false };

for (const paired of [true, false]) {
  test(`an update of a ${paired ? "paired" : "never paired"} phone keeps the expense and the queue`, async () => {
    const { file, db, store, open } = phoneV3(paired);
    await open();
    const details = paired ? { subcategory: null, notes: null, recTemplateId: null } : { subcategory: "", notes: "", recTemplateId: "" };
    assert.deepEqual(await store.listExpenses(), [{ ...migrated, ...details }]);
    const { outbox, cursor } = await makeSyncStateStore(new SQLiteKV(db)).load();
    assert.deepEqual(outbox.toJSON(), [{ table: "expenses", id: "e1", fields: { description: "Shop" }, base: "T1" }]);
    assert.equal(cursor, paired ? "T1" : null);
    await open(); // the next start changes nothing
    assert.deepEqual(await store.listExpenses(), [{ ...migrated, ...details }]);
    assert.equal(file.prepare("PRAGMA user_version").get()!.user_version, 10);
  });
}

test("an update that stopped halfway is completed at the next start", async () => {
  const { file, store, open } = phoneV3(false);
  file.exec("ALTER TABLE expenses ADD COLUMN subcategory TEXT");
  await open();
  assert.deepEqual(await store.listExpenses(), [{ ...migrated, subcategory: "", notes: "", recTemplateId: "" }]);
});

test("a complete snapshot fills the unknown details and keeps a queued edit", async () => {
  const { store, open } = phoneV3(true);
  await open();
  await store.addExpense({ ...old, id: "only-here", notes: null });
  const row = { id: "e1", date: "2026-01-10", category: "Groceries", subcategory: "Groceries", description: "PC", amount_eur: 85,
                currency: "USD", notes: "Line 1\nLine 2", trip_id: "trip-1", rec_template_id: "r1", recurring: true };
  await applySnapshotRows(store, { expenses: [row] }, [{ table: "expenses", id: "e1", fields: { description: "Phone" } }]);
  await store.settleExpenseDetails();
  assert.deepEqual(await store.listExpenses(), [
    { ...migrated, description: "Phone", subcategory: "Groceries", notes: "Line 1\nLine 2", recTemplateId: "r1", recurring: true },
    { ...migrated, id: "only-here", subcategory: "", notes: "", recTemplateId: "" },
  ]);
});

test("unknown details are never sent; cleared ones are", () => {
  const change = (before: object, after: object) =>
    changedFields("expenses", expenseToFields({ ...old, ...before }), expenseToFields({ ...old, ...before, ...after }));
  const unknown = { subcategory: null, notes: null };
  assert.deepEqual(change(unknown, { description: "x" }), { description: "x" });
  assert.ok(!("notes" in expenseToFields({ ...old, ...unknown })));
  const known = { subcategory: "Groceries", notes: "a" };
  assert.deepEqual(change(known, { description: "x" }), { description: "x" });
  assert.deepEqual(change(known, { notes: "" }), { notes: "" });
  assert.deepEqual(change(known, { subcategory: "" }), { category: "Groceries", subcategory: "" });
});

test("a new expense and its later edits stay one queued entry with every field", () => {
  const created = { ...old, tripId: null, subcategory: "Groceries", notes: "a" };
  const outbox = new Outbox();
  outbox.push("expenses", "n1", expenseToFields(created));
  outbox.push("expenses", "n1", changedFields("expenses", expenseToFields(created), expenseToFields({ ...created, notes: "" })));
  assert.deepEqual(outbox.drain()[0].fields, expenseToFields({ ...created, notes: "" }));
});
