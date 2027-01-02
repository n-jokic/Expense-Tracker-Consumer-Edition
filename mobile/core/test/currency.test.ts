/** Expenses in their original currency (NJO-102): the estimate, the queue, the stored row and the value of the PC. */
import { DatabaseSync } from "node:sqlite";
import assert from "node:assert/strict";
import test from "node:test";

import { correctedEstimates, estimateEur, isEstimated } from "../src/conversion.ts";
import { displayMoney } from "../src/displayMoney.ts";
import { applySnapshotRows, rowToExpense } from "../src/merge.ts";
import { Outbox } from "../src/outbox.ts";
import { changedFields, expenseToFields } from "../src/pushmap.ts";
import { saveNewEntry } from "../../src/entrySave.ts";
import { expenseNote } from "../../src/expenseHistory.ts";
import { makeDraftStore, makeSyncStateStore, MemoryKV } from "../../src/persist.ts";
import { initializeEncryptedDatabase, serializeDatabase, SQLiteKV, SQLiteStore } from "../../src/sqliteStore.ts";

const TODAY = "2026-12-29";
const pc = (rates: Record<string, unknown>, updated: string | null = "2026-12-28T08:00:00", shown = "EUR") =>
  ({ settings: { default_currency: shown, rates_updated_at: updated }, rates: rates as Record<string, number> });

function openFile(file: DatabaseSync) {
  const db = serializeDatabase({
    execAsync: async (sql) => file.exec(sql),
    runAsync: async (sql, ...params) => file.prepare(sql).run(...params),
    getFirstAsync: async <T>(sql: string, ...params: Array<string | number | null>) =>
      (sql.includes("cipher_version") ? { cipher_version: "test" } : file.prepare(sql).get(...params) ?? null) as T | null,
    getAllAsync: async <T>(sql: string, ...params: Array<string | number | null>) => file.prepare(sql).all(...params) as T[],
  });
  return { db, store: new SQLiteStore(db), start: () => initializeEncryptedDatabase(db, "a".repeat(64)) };
}
const usd = { id: "e1", amount: 100, amountEur: 80, currency: "USD", category: "Food", subcategory: "", description: "Dinner",
              notes: "", createdAt: TODAY, tripId: null, recTemplateId: "", recurring: false };

test("the estimate uses the rate of the last sync and names it", () => {
  assert.deepEqual(estimateEur(null, 12.5, "EUR", TODAY), { eur: 12.5, text: null });
  const { eur, text } = estimateEur(pc({ USD: 1.25 }), 100, "USD", TODAY);
  assert.equal(eur, 80);
  assert.equal(text, "About €80.00, with 1 EUR = 1.25 USD of 2026-12-28. The PC calculates the final value at the sync.");
});

test("an old rate or a rate without a day still gives an estimate, and says so", () => {
  const old = estimateEur(pc({ USD: 1.25 }, "2026-12-21T08:00:00"), 100, "USD", TODAY);
  assert.equal(old.eur, 80);
  assert.match(old.text!, /of 2026-12-21\. This rate is more than 7 days old\./);
  assert.match(estimateEur(pc({ USD: 1.25 }, null), 100, "USD", TODAY).text!, /1\.25 USD of an unknown day/);
});

test("a missing rate is never guessed", () => {
  for (const rates of [{}, { USD: 0 }, { USD: -1 }, { USD: null }, { USD: "bad" }]) {
    const { eur, text } = estimateEur(pc(rates), 100, "USD", TODAY);
    assert.equal(eur, null);
    assert.match(text!, /no USD rate/);
  }
  assert.equal(estimateEur(null, 100, "USD", TODAY).eur, null); // before pairing
});

test("the draft that waits for a rate survives a restart", async () => {
  const kv = new MemoryKV();
  const draft = { amount: "100", text: "Dinner", category: "Food", currency: "USD", date: TODAY };
  assert.equal(await makeDraftStore(kv).load(), null);
  await makeDraftStore(kv).save(draft);
  assert.deepEqual(await makeDraftStore(kv).load(), draft);
  await makeDraftStore(kv).save(null);
  assert.equal(await makeDraftStore(kv).load(), null);
});

test("100 USD offline, a restart, a label edit and the value of the PC", async () => {
  const file = new DatabaseSync(":memory:");
  let { db, store, start } = openFile(file);
  await start();
  let outbox = new Outbox();
  await saveNewEntry(db, outbox, "c1", "expenses", "e1", expenseToFields(usd), (s) => s.addExpense(usd));

  ({ db, store, start } = openFile(file)); // the next start of the app
  await start();
  ({ outbox } = await makeSyncStateStore(new SQLiteKV(db)).load());
  const [row] = await store.listExpenses();
  assert.deepEqual(row, usd);
  outbox.push("expenses", "e1", changedFields("expenses", expenseToFields(row), expenseToFields({ ...row, description: "Pizza" })), "c1");
  const sent = outbox.drain();
  assert.equal(sent.length, 1);
  assert.deepEqual(sent[0].fields, expenseToFields({ ...usd, description: "Pizza" }));
  assert.ok(isEstimated(sent[0]));

  // The PC has a newer rate. A second sync of the same row changes nothing more.
  const snapshot = { expenses: [{ id: "e1", amount: 100, currency: "USD", amount_eur: 90.9091, category: "Food", subcategory: "",
                                  description: "Pizza", notes: "", date: TODAY, trip_id: null, rec_template_id: null, x_later: 1 }] };
  for (let sync = 0; sync < 2; sync++) {
    await applySnapshotRows(store, snapshot);
    assert.deepEqual(await store.listExpenses(), [{ ...usd, description: "Pizza", amountEur: 90.9091 }]);
  }
  const done = [{ table: "expenses", id: "e1" }];
  assert.equal(correctedEstimates(sent, done, [], snapshot), "The PC used its own rate: 100.00 USD is €90.91, not €80.00.");
  assert.equal(correctedEstimates(sent, [], [], snapshot), ""); // refused or in conflict
  assert.equal(correctedEstimates(sent, done, [], { expenses: [{ ...snapshot.expenses[0], amount_eur: 80 }] }), "");
  assert.match(correctedEstimates(sent, done, [{ table: "expenses", from: "e1", to: "e2" }],
    { expenses: [{ ...snapshot.expenses[0], id: "e2" }] }), /€90\.91/);
  assert.equal(correctedEstimates(sent, [{ ...done[0], latestRate: true }], [], { expenses: [] }),
    "The PC has no exchange rate for the day of 1 expense, so it used its latest rate.");
});

test("an amount edit made during a sync stays in its currency", async () => {
  const { store, start } = openFile(new DatabaseSync(":memory:"));
  await start();
  const edit = changedFields("expenses", expenseToFields(usd), expenseToFields({ ...usd, amount: 50, amountEur: 40 }));
  assert.deepEqual(edit, { amount: 50, currency: "USD", amount_eur: 40 });
  await applySnapshotRows(store, { expenses: [{ id: "e1", amount: 100, currency: "USD", amount_eur: 90, category: "Food", notes: "PC", date: TODAY }] },
    [{ table: "expenses", id: "e1", fields: edit }]);
  const [row] = await store.listExpenses();
  assert.deepEqual([row.amount, row.currency, row.amountEur, row.notes], [50, "USD", 40, "PC"]);
});

test("after the app update an unknown original amount is not sent, until the PC gives it", async () => {
  const file = new DatabaseSync(":memory:");
  file.exec(`
    CREATE TABLE expenses (id TEXT PRIMARY KEY, amount_eur REAL NOT NULL, currency TEXT NOT NULL, category TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, trip_id TEXT, subcategory TEXT, notes TEXT);
    INSERT INTO expenses VALUES ('e1', 85, 'USD', 'Food', 'Dinner', '${TODAY}', NULL, '', ''), ('e2', 12.5, 'EUR', 'Food', '', '${TODAY}', NULL, '', '');
    PRAGMA user_version = 4;`);
  const { store, start } = openFile(file);
  await start();
  await start();
  const [old, eur] = await store.listExpenses();
  assert.equal(old.amount, null);
  assert.equal(eur.amount, 12.5); // in EUR the amount is the EUR value
  assert.deepEqual(changedFields("expenses", expenseToFields(old), expenseToFields({ ...old, description: "x" })), { description: "x" });
  for (const key of ["amount", "currency", "amount_eur"]) assert.ok(!(key in expenseToFields(old)));
  await applySnapshotRows(store, { expenses: [{ id: "e1", amount: 100, currency: "USD", amount_eur: 85, category: "Food", date: TODAY }] });
  assert.equal((await store.listExpenses())[0].amount, 100);
});

test("an expense in the display currency is shown as it was typed; another one names its amount", () => {
  const shown = displayMoney(pc({ RSD: 117.2, USD: 1.25 }, undefined, "RSD"), TODAY);
  const rsd = rowToExpense({ id: "r", amount: 1000, currency: "RSD", amount_eur: 8.547, category: "Food", description: "Lunch", date: TODAY });
  assert.equal(shown.money(rsd.amountEur), "1,002 din");
  assert.equal(shown.expenseMoney(rsd), "1,000 din");
  assert.equal(expenseNote(rsd, "RSD"), `${TODAY} · Food`);
  assert.equal(shown.expenseMoney(usd), "9,376 din");
  assert.equal(expenseNote(usd, "RSD"), `${TODAY} · Food · 100.00 USD`);
  assert.equal(shown.expenseMoney({ ...rsd, amount: null }), "1,002 din");
});
