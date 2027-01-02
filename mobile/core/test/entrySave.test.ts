import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import assert from "node:assert/strict";

import { Outbox } from "../src/outbox.ts";
import { deletionFields, expenseToFields } from "../src/pushmap.ts";
import { saveChange, saveNewEntry, saveOutbox } from "../../src/entrySave.ts";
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

for (const [step, table] of [["entry", "expenses"], ["queue", "kv"]]) {
  test(`if the ${step} of an edit or a deletion cannot be stored, the old entry stays and nothing is queued`, async () => {
    const phone = await openPhone();
    await phone.store.addExpense({ ...lunch, id: "e1" });
    const edit = () => saveChange(phone.db, phone.outbox, "c1", "expenses", "e1", { description: "Dinner" },
      (s) => s.updateExpense({ ...lunch, id: "e1", description: "Dinner" }));
    const remove = () => saveChange(phone.db, phone.outbox, "c2", "expenses", "e1", deletionFields("2026-12-29T10:00:00.000Z"), (s) => s.deleteExpense("e1"));
    const stored = async () => (await phone.store.listExpenses()).map((e) => e.description);
    for (const event of ["INSERT", "UPDATE", "DELETE"]) {
      phone.file.exec(`CREATE TRIGGER fail_${event} BEFORE ${event} ON ${table} BEGIN SELECT RAISE(ABORT, 'disk is full'); END`);
    }
    await assert.rejects(edit(), /disk is full/);
    await assert.rejects(remove(), /disk is full/);
    assert.equal(phone.outbox.size, 0);
    assert.deepEqual([await stored(), await phone.queued()], [["Lunch"], []]);

    for (const event of ["INSERT", "UPDATE", "DELETE"]) phone.file.exec(`DROP TRIGGER fail_${event}`);
    await edit();
    assert.deepEqual([await stored(), await phone.queued()], [["Dinner"], ["e1"]]);
    await remove();
    assert.deepEqual([await stored(), await phone.queued()], [[], ["e1"]]);
    assert.deepEqual(phone.outbox.toJSON(), [{ table: "expenses", id: "e1", base: "c1",
      fields: { description: "Dinner", ...deletionFields("2026-12-29T10:00:00.000Z") } }]);
  });
}

test("an edit of an entry that gets another id in a sync is refused and not stored twice", async () => {
  const phone = await openPhone();
  await phone.store.addExpense({ ...lunch, id: "e1" });
  const synced = phone.store.remapSyncedId("expenses", "e1", "pc1");
  await assert.rejects(saveChange(phone.db, phone.outbox, "c1", "expenses", "e1", { description: "Dinner" },
    (s) => s.updateExpense({ ...lunch, id: "e1", description: "Dinner" })), /A sync has just changed this entry/);
  await synced;
  assert.equal(phone.outbox.size, 0);
  assert.deepEqual([await phone.rows(), await phone.queued()], [["pc1"], []]);
});
