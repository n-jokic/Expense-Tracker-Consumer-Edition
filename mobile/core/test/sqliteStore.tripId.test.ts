/**
 * Storage-boundary coverage for the trip link: the sync pull path maps
 * server expenses.trip_id into ExpenseRow.tripId (merge.ts), so the encrypted
 * store must persist and restore it. Also pins the additive v1 -> v2 schema
 * migration (user_version pragma + ALTER TABLE) against a legacy on-device
 * store that predates trip_id.
 */
import assert from "node:assert/strict";
import test from "node:test";

import { rowToExpense, rowToSavingsEntry } from "../src/merge.ts";
import { initializeEncryptedDatabase, SQLiteStore, type SQLiteDatabase } from "../../src/sqliteStore.ts";
import type { Expense } from "../../src/store.ts";

type Row = Record<string, unknown>;
type TableState = { columns: string[]; rows: Row[] };

/** Minimal functional stand-in for the expo-sqlite async surface. */
function fakeDb() {
  const tables = new Map<string, TableState>();
  const statements: string[] = [];
  let userVersion = 0;
  const table = (name: string): TableState => {
    let t = tables.get(name);
    if (!t) { t = { columns: [], rows: [] }; tables.set(name, t); }
    return t;
  };
  const db: SQLiteDatabase & { userVersion: () => number; statements: string[] } = {
    statements,
    userVersion: () => userVersion,
    execAsync: async (sql) => {
      for (const raw of sql.split(";")) {
        const stmt = raw.trim();
        if (!stmt) continue;
        statements.push(stmt);
        if (/^PRAGMA (key|journal_mode|foreign_keys)/.test(stmt)) continue;
        const create = stmt.match(/^CREATE TABLE IF NOT EXISTS (\w+) \((.+)\)$/s);
        if (create) {
          const t = table(create[1]);
          if (!t.columns.length) t.columns = create[2].split(",").map((c) => c.trim().split(/\s+/)[0]);
          continue;
        }
        const alter = stmt.match(/^ALTER TABLE (\w+) ADD COLUMN (\w+)/);
        if (alter) {
          const t = table(alter[1]);
          if (t.columns.includes(alter[2])) throw new Error(`duplicate column name: ${alter[2]}`);
          t.columns.push(alter[2]);
          continue;
        }
        // The app was never paired in these tests, so the old rows have empty details.
        if (stmt.startsWith("UPDATE expenses SET subcategory")) {
          for (const row of table("expenses").rows) { row.subcategory ??= ""; row.notes ??= ""; row.rec_template_id ??= ""; }
          continue;
        }
        const stamped = stmt.match(/^PRAGMA user_version = (\d+)$/);
        if (stamped) { userVersion = Number(stamped[1]); continue; }
        throw new Error(`fake db: unsupported execAsync statement: ${stmt}`);
      }
    },
    runAsync: async (sql, ...params) => {
      statements.push(sql.trim());
      const insert = sql.match(/^INSERT INTO (\w+)\(([^)]*)\) VALUES ?\(([^)]*)\)/s);
      if (insert) {
        const cols = insert[2].split(",").map((c) => c.trim());
        const row: Row = {};
        cols.forEach((c, i) => { row[c] = params[i] ?? null; });
        const t = table(insert[1]);
        const idx = t.rows.findIndex((r) => r.id === row.id);
        if (idx >= 0) t.rows[idx] = row; else t.rows.push(row);
        return;
      }
      const del = sql.match(/^DELETE FROM (\w+) WHERE id=\?$/);
      if (del) {
        const t = table(del[1]);
        t.rows = t.rows.filter((r) => r.id !== params[0]);
        return;
      }
      throw new Error(`fake db: unsupported runAsync statement: ${sql.trim()}`);
    },
    getFirstAsync: async <T,>(sql: string) => {
      if (sql.includes("cipher_version")) return { cipher_version: "4.5.0" } as T;
      if (/^PRAGMA user_version;?$/.test(sql.trim())) return { user_version: userVersion } as T;
      return null;
    },
    getAllAsync: async <T,>(sql: string) => {
      const select = sql.match(/^SELECT \* FROM (\w+) ORDER BY rowid$/);
      if (select) return (tables.get(select[1])?.rows.map((r) => ({ ...r })) ?? []) as T[];
      const info = sql.match(/^PRAGMA table_info\((\w+)\);?$/);
      if (info) return (tables.get(info[1])?.columns.map((name) => ({ name })) ?? []) as T[];
      throw new Error(`fake db: unsupported getAllAsync statement: ${sql.trim()}`);
    },
  };
  return db;
}

/** Legacy v1 expenses DDL: the shape on devices before trip_id existed. */
const V1_EXPENSES_DDL = `CREATE TABLE IF NOT EXISTS expenses (id TEXT PRIMARY KEY, amount_eur REAL NOT NULL, currency TEXT NOT NULL, category TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL); PRAGMA user_version = 1;`;

test("sqlite store persists ExpenseRow.tripId across the sync pull round-trip", async () => {
  const db = fakeDb();
  await initializeEncryptedDatabase(db, "a".repeat(64));
  const store = new SQLiteStore(db);

  // Exactly what applySnapshotRows feeds the store after a pull.
  await store.upsertSynced({
    expenses: [rowToExpense({
      id: "exp-linked", amount_eur: 12.5, currency: "EUR", category: "Travel",
      description: "dinner", date: "2026-01-10", trip_id: "trip-1",
    })],
  });
  const linked = (await store.listExpenses()).find((e) => e.id === "exp-linked");
  assert.equal(linked?.tripId, "trip-1");

  // Server later clears the link (trip_id arrives null) -> local row follows.
  await store.upsertSynced({
    expenses: [rowToExpense({
      id: "exp-linked", amount_eur: 12.5, currency: "EUR", category: "Travel",
      description: "dinner", date: "2026-01-10", trip_id: null,
    })],
  });
  assert.equal((await store.listExpenses()).find((e) => e.id === "exp-linked")?.tripId, null);
});

test("sqlite store persists tripId through addExpense/updateExpense", async () => {
  const db = fakeDb();
  await initializeEncryptedDatabase(db, "a".repeat(64));
  const store = new SQLiteStore(db);

  const expense: Expense = {
    id: "exp-local", amountEur: 30, currency: "EUR", category: "Travel",
    description: "", createdAt: "2026-02-01", tripId: "trip-9",
  };
  await store.addExpense(expense);
  assert.equal((await store.listExpenses()).find((e) => e.id === "exp-local")?.tripId, "trip-9");

  await store.updateExpense({ ...expense, tripId: null });
  assert.equal((await store.listExpenses()).find((e) => e.id === "exp-local")?.tripId, null);
});

test("v1 store migrates additively: existing rows read back with tripId null", async () => {
  const db = fakeDb();
  await db.execAsync(V1_EXPENSES_DDL);
  // A row written before trip_id existed.
  await db.runAsync(
    "INSERT INTO expenses(id,amount_eur,currency,category,note,created_at) VALUES(?,?,?,?,?,?)",
    "exp-legacy", 7, "EUR", "Food", "pre-trip", "2025-12-24",
  );

  await initializeEncryptedDatabase(db, "a".repeat(64));
  assert.equal(db.userVersion(), 10);
  assert.deepEqual(
    (await db.getAllAsync<{ name: string }>("PRAGMA table_info(expenses);")).map((c) => c.name),
    ["id", "amount_eur", "currency", "category", "note", "created_at", "trip_id", "subcategory", "notes", "amount", "rec_template_id", "recurring"],
  );

  const store = new SQLiteStore(db);
  const legacy = (await store.listExpenses()).find((e) => e.id === "exp-legacy");
  assert.equal(legacy?.tripId, null);
  assert.equal(legacy?.amountEur, 7);

  // Post-migration writes persist the new column; re-initializing is idempotent.
  await store.addExpense({
    id: "exp-new", amountEur: 3, currency: "EUR", category: "Travel",
    description: "", createdAt: "2026-01-02", tripId: "trip-2",
  });
  await initializeEncryptedDatabase(db, "a".repeat(64));
  assert.equal((await store.listExpenses()).find((e) => e.id === "exp-new")?.tripId, "trip-2");
  assert.equal(db.userVersion(), 10);
});

test("a move into a term deposit keeps its mark, also in a migrated store", async () => {
  const db = fakeDb();
  await db.execAsync("CREATE TABLE IF NOT EXISTS savings (id TEXT PRIMARY KEY, goal_name TEXT NOT NULL, amount_eur REAL NOT NULL, created_at TEXT NOT NULL); PRAGMA user_version = 2;");
  await initializeEncryptedDatabase(db, "a".repeat(64));
  const store = new SQLiteStore(db);
  const row = { goal_name: "Car", date: "2026-08-02" };
  await store.upsertSynced({ savingsEntries: [
    rowToSavingsEntry({ ...row, id: "in", deposited_eur: 500, notes: "" }),
    rowToSavingsEntry({ ...row, id: "open", deposited_eur: -200, notes: "Term opened: 1Y (0a1b2c3d)" }),
    rowToSavingsEntry({ ...row, id: "back", deposited_eur: 200, notes: "x", settlement_ref: "term-settle:t1:p" }),
    rowToSavingsEntry({ ...row, id: "interest", deposited_eur: 5, notes: "Term interest: 1Y", settlement_ref: "term-settle:t1:i" }),
  ] });
  assert.deepEqual((await store.listSavings()).map((s) => [s.id, s.termTransfer]),
    [["in", false], ["open", true], ["back", true], ["interest", false]]);
});
