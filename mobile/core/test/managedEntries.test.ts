/** Entries that another part of the PC app wrote (NJO-130). The PC side is tests/test_sync_managed_entries.py. */
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { applySnapshotRows, managedBy } from "../src/merge.ts";
import { makeSyncStateStore } from "../../src/persist.ts";
import { initializeEncryptedDatabase, SQLiteKV, SQLiteStore, type SQLiteDatabase } from "../../src/sqliteStore.ts";

test("the phone knows who owns an entry", () => {
  const savings = (row: Record<string, unknown>) => managedBy("savings", row);
  assert.equal(savings({ accrual_key: "savings-interest:1:2026-01:Car" }), "monthly interest");
  assert.equal(savings({ settlement_ref: "term-settle:t1:p" }), "term deposit");
  assert.equal(savings({ settlement_ref: "term-settle:t1:i" }), "term deposit interest");
  assert.equal(savings({ settlement_ref: "term-edit:t1:1" }), "term deposit");
  assert.equal(savings({ settlement_ref: "wishlist-buy:p1" }), "planned purchase");
  assert.equal(savings({ settlement_ref: "later:1" }), "automatic entry");
  assert.equal(savings({ notes: "Term opened: Bank (0a1b2c3d)", deposited_eur: -50 }), "term deposit");
  assert.equal(savings({ notes: "my note", settlement_ref: null, accrual_key: null }), null);
  const income = (settlement_ref: string | null) => managedBy("income", { settlement_ref });
  assert.equal(income("savings-interest:1:2026-01:Car"), "monthly interest");
  assert.equal(income("term-settle:t1"), "term deposit interest");
  assert.equal(income("sell:h1:2026-01-01:1:2"), "investment sale");
  assert.equal(income("portfolio-import:1:k"), "investment sale");
  assert.equal(income("opening-snapshot:1:k:h"), "automatic entry");
  assert.equal(income("tpl:card:2026:1"), null);
  assert.equal(income(null), null);
});

test("after the app update one complete sync marks the stored entries, and an edit keeps the mark", async () => {
  const file = new DatabaseSync(":memory:");
  const db: SQLiteDatabase = {
    execAsync: async (sql) => file.exec(sql.replace(/PRAGMA key = "x'[0-9a-f]+'";/, "")),
    runAsync: async (sql, ...params) => file.prepare(sql).run(...params),
    getFirstAsync: async <T>(sql: string, ...params: (string | number | null)[]) =>
      (sql.includes("cipher_version") ? { cipher_version: "x" } : file.prepare(sql).get(...params) ?? null) as T | null,
    getAllAsync: async <T>(sql: string, ...params: (string | number | null)[]) => file.prepare(sql).all(...params) as T[],
  };
  file.exec(`CREATE TABLE income (id TEXT PRIMARY KEY, source TEXT NOT NULL, amount_eur REAL NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE savings (id TEXT PRIMARY KEY, goal_name TEXT NOT NULL, amount_eur REAL NOT NULL, created_at TEXT NOT NULL, term_transfer INTEGER);
    CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    INSERT INTO kv VALUES ('sync.v3.url', 'https://pc:8502');
    INSERT INTO income VALUES ('i1', 'Term interest', 5, '2026-01-10');
    INSERT INTO savings VALUES ('s1', 'Car', 5, '2026-01-10', 0);
    PRAGMA user_version = 8;`);
  await initializeEncryptedDatabase(db, "a".repeat(64));
  await initializeEncryptedDatabase(db, "a".repeat(64)); // the next start changes nothing
  const store = new SQLiteStore(db);
  assert.equal(await makeSyncStateStore(new SQLiteKV(db)).needsCompleteSync(), true);
  assert.deepEqual([(await store.listIncomes())[0].managedBy, (await store.listSavings())[0].managedBy], [null, null]);

  await applySnapshotRows(store, {
    income: [{ id: "i1", source: "Term interest", actual_eur: 5, date: "2026-01-10", settlement_ref: "term-settle:t1" }],
    savings: [{ id: "s1", goal_name: "Car", deposited_eur: 5, date: "2026-01-10", accrual_key: "savings-interest:x" }],
  });
  await store.updateSavings({ ...(await store.listSavings())[0], goalName: "Bike" });
  assert.equal((await store.listIncomes())[0].managedBy, "term deposit interest");
  const [entry] = await store.listSavings();
  assert.deepEqual([entry.goalName, entry.managedBy], ["Bike", "monthly interest"]);
});
