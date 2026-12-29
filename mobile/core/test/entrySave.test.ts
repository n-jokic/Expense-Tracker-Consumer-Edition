import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import assert from "node:assert/strict";

import { Outbox } from "../src/outbox.ts";
import { expenseToFields } from "../src/pushmap.ts";
import { saveNewEntry, saveOutbox } from "../../src/entrySave.ts";
import { makeSyncStateStore } from "../../src/persist.ts";
import { initializeEncryptedDatabase, serializeDatabase, SQLiteKV, SQLiteStore } from "../../src/sqliteStore.ts";

const lunch = { amountEur: 12.5, currency: "EUR", category: "Food", description: "Lunch", createdAt: "2026-12-29" };

async function openPhone() {
  const file = new DatabaseSync(":memory:");
  const db = serializeDatabase({
    execAsync: async (sql) => file.exec(sql),
    runAsync: async (sql, ...params) => file.prepare(sql).run(...params),
    getFirstAsync: async <T>(sql: string, ...params: Array<string | number | null>) =>
      (sql.includes("cipher_version") ? { cipher_version: "test" } : file.prepare(sql).get(...params) ?? null) as T | null,
    getAllAsync: async <T>(sql: string, ...params: Array<string | number | null>) => file.prepare(sql).all(...params) as T[],
  });
  await initializeEncryptedDatabase(db, "a".repeat(64));
  const store = new SQLiteStore(db);
  const outbox = new Outbox();
  return {
    file, db, store, outbox,
    save: (id: string) => saveNewEntry(db, outbox, "c1", "expenses", id, expenseToFields(lunch), (s) => s.addExpense({ ...lunch, id })),
    rows: async () => (await store.listExpenses()).map((e) => e.id),
    queued: async () => (await makeSyncStateStore(new SQLiteKV(db)).load()).outbox.toJSON().map((e) => e.id),
  };
}

for (const [step, table] of [["entry", "expenses"], ["queue", "kv"]]) {
  test(`if the ${step} cannot be stored, nothing is saved or queued, and a retry gives one entry`, async () => {
    const phone = await openPhone();
    phone.file.exec(`CREATE TRIGGER fail BEFORE INSERT ON ${table} BEGIN SELECT RAISE(ABORT, 'disk is full'); END`);
    await assert.rejects(phone.save("e1"), /disk is full/);
    assert.equal(phone.outbox.size, 0);
    assert.deepEqual([await phone.rows(), await phone.queued()], [[], []]);

    phone.file.exec("DROP TRIGGER fail");
    await phone.save("e2");
    assert.deepEqual(phone.outbox.drain().map((e) => [e.id, e.base]), [["e2", "c1"]]);
    assert.deepEqual([await phone.rows(), await phone.queued()], [["e2"], ["e2"]]);
  });
}

test("a sync that writes during a save keeps its rows and the queued entry", async () => {
  const phone = await openPhone();
  phone.file.exec("CREATE TRIGGER fail BEFORE INSERT ON expenses WHEN NEW.id = 'bad' BEGIN SELECT RAISE(ABORT, 'disk is full'); END");
  const failed = assert.rejects(phone.save("bad"));
  const good = phone.save("good");
  const synced = phone.store.addExpense({ ...lunch, id: "from-pc" });
  const syncQueue = saveOutbox(phone.db, phone.outbox); // called while "good" is not yet in the outbox
  assert.equal(phone.outbox.size, 0);
  await Promise.all([failed, good, synced, syncQueue]);
  assert.deepEqual([await phone.rows(), await phone.queued()], [["good", "from-pc"], ["good"]]);
});
