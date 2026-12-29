/** Details of the Wealth rows (NJO-103): the words, and the stored units and loan status. */
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import assert from "node:assert/strict";

import { displayMoney } from "../src/displayMoney.ts";
import { applySnapshotRows } from "../src/merge.ts";
import { changedFields, loanToFields } from "../src/pushmap.ts";
import { initializeEncryptedDatabase, SQLiteStore, type SQLiteDatabase } from "../../src/sqliteStore.ts";
import { closedText, wealthDetails, wealthSource, type WealthRecord } from "../../src/wealthDetails.ts";

const eur = displayMoney(null, "2026-12-29");
const facts = (record: WealthRecord, display = eur) => Object.fromEntries(wealthDetails(record, display).facts);
const holding = { id: "h1", symbol: "VWCE", costEur: 1000 };
const loan = { id: "l1", name: "Car", principalEur: 9000 };
const term = { id: "t1", goalName: "House", amountEur: 500 };

test("a holding shows its cost and units, and never a value", () => {
  assert.deepEqual(facts({ table: "holdings", row: { ...holding, quantity: 7.25 } }), { "Cost basis": "€1,000.00", Units: "7.25" });
  assert.match(facts({ table: "holdings", row: { ...holding, quantity: null } }).Units!, /Not on this phone yet/);
  assert.match(wealthDetails({ table: "holdings", row: holding }, eur).meaning, /not their value today/);
});

test("active, closed and unknown are different", () => {
  const status = (record: WealthRecord) => [closedText(record), facts(record).Status];
  assert.deepEqual(status({ table: "savings_accounts", row: { ...term, status: "active" } }), [null, "Active"]);
  assert.deepEqual(status({ table: "savings_accounts", row: { ...term, status: "closed" } }), ["Closed", "Closed"]);
  assert.deepEqual(status({ table: "loans", row: { ...loan, status: "active" } }), [null, "Active"]);
  assert.deepEqual(status({ table: "loans", row: { ...loan, status: "paid_off" } }), ["Paid off", "Paid off"]);
  assert.match(status({ table: "loans", row: loan })[1]!, /Not on this phone yet/);
});

test("in another display currency the stored amount is shown too", () => {
  const usd = displayMoney({ settings: { default_currency: "USD", rates_updated_at: "2026-12-28T10:00:00" }, rates: { USD: 1.25 } }, "2026-12-29");
  const shown = facts({ table: "loans", row: loan }, usd);
  assert.equal(shown["Original amount"], "$11,250.00");
  assert.equal(shown["Stored amount"], "€9,000.00, shown in USD with the PC rate of 2026-12-28");
});

test("the source says if the values wait or can be old", () => {
  const now = Date.parse("2026-12-29T12:00:00Z");
  assert.match(wealthSource(false, true, null, now), /^Stored on this phone\.$/);
  assert.match(wealthSource(true, true, "2026-12-29T11:00:00Z", now), /does not have the last change/);
  assert.match(wealthSource(true, false, null, now), /No sync yet/);
  assert.doesNotMatch(wealthSource(true, false, "2026-12-29T11:00:00Z", now), /can have changed/);
  assert.match(wealthSource(true, false, "2026-12-27T11:00:00Z", now), /can have changed/);
});

test("an old phone gets units and loan status with the next sync, and an edit keeps them", async () => {
  const file = new DatabaseSync(":memory:");
  file.exec(`
    CREATE TABLE loans (id TEXT PRIMARY KEY, name TEXT NOT NULL, principal_eur REAL NOT NULL);
    CREATE TABLE holdings (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, cost_eur REAL NOT NULL);
    INSERT INTO loans VALUES ('l1', 'Car', 9000);
    INSERT INTO holdings VALUES ('h1', 'VWCE', 1000);
    PRAGMA user_version = 5;`);
  const db: SQLiteDatabase = {
    execAsync: async (sql) => file.exec(sql),
    runAsync: async (sql, ...params) => file.prepare(sql).run(...params),
    getFirstAsync: async <T>(sql: string, ...params: Array<string | number | null>) =>
      (sql.includes("cipher_version") ? { cipher_version: "test" } : file.prepare(sql).get(...params) ?? null) as T | null,
    getAllAsync: async <T>(sql: string, ...params: Array<string | number | null>) => file.prepare(sql).all(...params) as T[],
  };
  const store = new SQLiteStore(db);
  const open = () => initializeEncryptedDatabase(db, "a".repeat(64));
  await open();
  await open(); // the next start changes nothing
  assert.deepEqual(await store.listLoans(), [{ ...loan, status: null }]);
  assert.deepEqual(await store.listHoldings(), [{ ...holding, quantity: null }]);

  // A queued symbol waits, and the PC still sends its own row.
  await applySnapshotRows(store, {
    loans: [{ id: "l1", name: "Car", principal_eur: 9000, status: "paid_off" }],
    holdings: [{ id: "h1", symbol: "VWCE", cost_eur: 1000, quantity: 7.25 }],
  }, [{ table: "holdings", id: "h1", fields: { symbol: "VWRA" } }]);
  assert.deepEqual(await store.listLoans(), [{ ...loan, status: "paid_off" }]);
  assert.deepEqual(await store.listHoldings(), [{ ...holding, symbol: "VWRA", quantity: 7.25 }]);

  const [stored] = await store.listLoans();
  const renamed = { ...stored!, name: "Old car" };
  assert.deepEqual(changedFields("loans", loanToFields(stored!), loanToFields(renamed)), { name: "Old car" });
  await store.updateLoan(renamed);
  assert.equal((await store.listLoans())[0]!.status, "paid_off");

  await applySnapshotRows(store, { loans: [{ id: "l1", deleted_at: "2026-12-29T10:00:00" }], holdings: [] });
  assert.deepEqual(await store.listLoans(), []);
});
