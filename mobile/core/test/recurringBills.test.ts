/** Recurring bills on the phone (NJO-105): the states of the PC, deletions, and what is stored and sent. */
import { DatabaseSync } from "node:sqlite";
import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";

import { applySnapshotRows } from "../src/merge.ts";
import { expenseToFields } from "../src/pushmap.ts";
import { recurringBills } from "../src/recurring.ts";
import type { ChangeInput, SyncSnapshot } from "../src/sync.ts";
import { initializeEncryptedDatabase, SQLiteStore, type SQLiteDatabase } from "../../src/sqliteStore.ts";
import { COMPLETE_SYNC_KEY } from "../../src/persist.ts";
import { MemoryStore, type LocalStore } from "../../src/store.ts";

/** Rows and states recorded from the PC code by tools/recurring_fixtures.py. */
const { board } = JSON.parse(readFileSync(new URL("../../../protocol/golden/recurring.json", import.meta.url), "utf-8")) as {
  board: { snapshot: SyncSnapshot; days: Record<string, Record<string, [string, string | null]>> };
};

async function openPhone(file = new DatabaseSync(":memory:")) {
  const db: SQLiteDatabase = {
    execAsync: async (sql) => file.exec(sql),
    runAsync: async (sql, ...params) => file.prepare(sql).run(...params),
    getFirstAsync: async <T>(sql: string, ...params: Array<string | number | null>) =>
      (sql.includes("cipher_version") ? { cipher_version: "test" } : file.prepare(sql).get(...params) ?? null) as T | null,
    getAllAsync: async <T>(sql: string, ...params: Array<string | number | null>) => file.prepare(sql).all(...params) as T[],
  };
  await initializeEncryptedDatabase(db, "a".repeat(64));
  return new SQLiteStore(db);
}

async function bills(store: LocalStore, today: string) {
  const expenses = (await store.listExpenses()).map((row) => ({
    date: row.createdAt.slice(0, 10), rec_template_id: row.recTemplateId, description: row.description,
    amount_eur: row.amountEur, recurring: row.recurring,
  }));
  return recurringBills(await store.listRecurring(), expenses, today);
}
const states = async (store: LocalStore, today: string) =>
  Object.fromEntries((await bills(store, today)).map((bill) => [bill.id, [bill.state, bill.dueDate]]));
/** The phone leaves out the bills that were removed on the PC. */
const onPc = (day: string) => Object.fromEntries(Object.entries(board.days[day]!).filter(([, [state]]) => state !== "inactive"));

test("every day has the states of the PC, also after a repeated sync and a restart", async () => {
  const file = new DatabaseSync(":memory:");
  for (const store of [await openPhone(file), new MemoryStore()]) {
    await applySnapshotRows(store, board.snapshot);
    await applySnapshotRows(store, board.snapshot);
    for (const day of Object.keys(board.days)) assert.deepEqual(await states(store, day), onPc(day), day);
  }
  const restarted = await openPhone(file);
  for (const day of Object.keys(board.days)) assert.deepEqual(await states(restarted, day), onPc(day), day);
});

test("the recorded days contain the special cases", () => {
  assert.deepEqual(board.days["2027-02-28"]!["b-end"], ["due", "2027-02-28"]);
  assert.deepEqual(board.days["2028-02-28"]!["b-later"], ["logged", "2028-02-29"]);
  assert.deepEqual(board.days["2028-01-31"]!["b-later"]![0], "upcoming");
  assert.deepEqual(board.days["2026-06-16"]!["b-usd"]![0], "overdue"); // its expense was deleted
  assert.ok(!("b-deleted" in board.days["2026-06-16"]!));
  // An average has nothing to log (NJO-181). Other notes change nothing.
  assert.deepEqual(["b-year", "b-quarter", "b-notes"].map((id) => board.days["2026-12-31"]![id]![0]), ["logged", "average", "overdue"]);
  assert.deepEqual(board.days["2027-02-28"]!["b-year"], ["average", "2027-02-05"]);
});

test("the most urgent bill comes first", async () => {
  const store = await openPhone();
  await applySnapshotRows(store, board.snapshot);
  assert.deepEqual((await bills(store, "2026-06-16")).map((bill) => [bill.state, bill.id]), [
    ["overdue", "b-usd"], ["due", "b-notes"], ["due", "b-any"], ["logged", "b-rent"], ["logged", "b-end"],
    ["average", "b-year"], ["upcoming", "b-later"], ["upcoming", "b-quarter"],
  ]);
});

test("a bill and an expense that the PC deletes later disappear, and stay away", async () => {
  const store = await openPhone();
  await applySnapshotRows(store, board.snapshot);
  const deleted = (table: string, id: string) => board.snapshot[table]!.filter((row) => row.id === id).map((row) => ({ ...row, is_deleted: true }));
  for (let i = 0; i < 2; i++) {
    await applySnapshotRows(store, { recurring: deleted("recurring", "b-any"), expenses: deleted("expenses", "x-1") });
    const now = await states(store, "2026-06-16");
    assert.ok(!("b-any" in now));
    assert.deepEqual(now["b-rent"], ["overdue", "2026-06-01"]);
    assert.equal(Object.keys(now).length, 7);
  }
});

test("a bill removed on the PC goes away, and comes back when it is active again", async () => {
  const store = await openPhone();
  const [rent] = board.snapshot.recurring!.filter((row) => row.id === "b-rent");
  for (const active of [true, false, true]) {
    await applySnapshotRows(store, { recurring: [{ ...rent!, active }] });
    assert.equal((await bills(store, "2026-06-16")).length, active ? 1 : 0);
  }
});

test("an expense with a queued edit keeps its bill, and the phone never sends the link", async () => {
  const store = await openPhone();
  const queued: ChangeInput[] = [{ table: "expenses", id: "x-1", fields: { description: "My rent" } }];
  await applySnapshotRows(store, board.snapshot, queued);
  const row = (await store.listExpenses()).find((expense) => expense.id === "x-1")!;
  assert.deepEqual([row.description, row.recTemplateId, row.recurring], ["My rent", "b-rent", true]);
  for (const key of ["rec_template_id", "recurring"]) assert.ok(!(key in expenseToFields(row)));
  // The edit sheet stores the whole row again.
  await store.updateExpense({ ...row, description: "Rent" });
  assert.equal((await states(store, "2026-06-16"))["b-rent"]![0], "logged");
  // A deletion that waits for the sync opens the bill again.
  await store.deleteExpense("x-1");
  await applySnapshotRows(store, board.snapshot, [{ table: "expenses", id: "x-1", fields: { is_deleted: true } }]);
  assert.equal((await states(store, "2026-06-16"))["b-rent"]![0], "overdue");
});

test("after the app update the links are unknown until a complete sync", async () => {
  const file = new DatabaseSync(":memory:");
  file.exec(`
    CREATE TABLE expenses (id TEXT PRIMARY KEY, amount_eur REAL NOT NULL, currency TEXT NOT NULL, category TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, trip_id TEXT, subcategory TEXT, notes TEXT, amount REAL);
    CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    INSERT INTO expenses VALUES ('x-1', 950, 'EUR', 'Rent', 'Rent June', '2026-06-01', NULL, '', '', 950), ('here', 1, 'EUR', 'Food', '', '2026-06-01', NULL, '', '', 1);
    INSERT INTO kv VALUES ('sync.v3.url', 'https://pc:8502');
    PRAGMA user_version = 6;`);
  await openPhone(file);
  const store = await openPhone(file); // the next start changes nothing
  const links = async () => (await store.listExpenses()).filter((row) => ["x-1", "here"].includes(row.id)).map((row) => row.recTemplateId);
  assert.deepEqual(await links(), [null, null]);
  assert.deepEqual(await store.listRecurring(), []);
  await applySnapshotRows(store, board.snapshot);
  await store.settleExpenseDetails();
  assert.deepEqual(await links(), ["b-rent", ""]);
  assert.deepEqual(await states(store, "2026-06-16"), onPc("2026-06-16"));
});

test("after the app update a stored average is due until the next sync brings its notes", async () => {
  const file = new DatabaseSync(":memory:");
  file.exec(`
    CREATE TABLE recurring (id TEXT PRIMARY KEY, description TEXT NOT NULL, category TEXT NOT NULL, amount REAL, currency TEXT NOT NULL, amount_eur REAL NOT NULL, due_day INTEGER, start_month TEXT, active INTEGER NOT NULL);
    CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    INSERT INTO recurring VALUES ('b-year', 'Domain', 'Housing & Utilities', 10, 'EUR', 10, 5, NULL, 1);
    INSERT INTO kv VALUES ('sync.v3.url', 'https://pc:8502');
    PRAGMA user_version = 9;`);
  await openPhone(file);
  const store = await openPhone(file); // the next start changes nothing
  assert.deepEqual(await states(store, "2026-06-16"), { "b-year": ["overdue", "2026-06-05"] });
  // Every sync has all bills, so the phone does not ask for everything again.
  assert.equal(file.prepare("SELECT value FROM kv WHERE key = ?").get(COMPLETE_SYNC_KEY), undefined);
  await applySnapshotRows(store, board.snapshot);
  assert.deepEqual((await states(store, "2026-06-16"))["b-year"], ["average", "2026-06-05"]);
});

test("the user can remove the sentence from the notes for a normal bill", async () => {
  const store = await openPhone();
  await applySnapshotRows(store, board.snapshot);
  const [year] = board.snapshot.recurring!.filter((row) => row.id === "b-year");
  assert.deepEqual((await states(store, "2026-06-16"))["b-year"], ["average", "2026-06-05"]);
  await applySnapshotRows(store, { recurring: [{ ...year!, notes: "" }] });
  assert.deepEqual((await states(store, "2026-06-16"))["b-year"], ["overdue", "2026-06-05"]);
});
