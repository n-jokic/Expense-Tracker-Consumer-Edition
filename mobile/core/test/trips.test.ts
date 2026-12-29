/** Trips on the phone (NJO-108): the numbers of the PC, deletions, and what is stored and sent. */
import { DatabaseSync } from "node:sqlite";
import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";

import { applySnapshotRows } from "../src/merge.ts";
import { displayMoney } from "../src/displayMoney.ts";
import { changedFields, expenseToFields } from "../src/pushmap.ts";
import type { ChangeInput, SyncSnapshot } from "../src/sync.ts";
import { travelPairs, travelSpentInRange, tripBoard } from "../src/travel.ts";
import { makeSyncStateStore } from "../../src/persist.ts";
import { initializeEncryptedDatabase, SQLiteKV, SQLiteStore, type SQLiteDatabase } from "../../src/sqliteStore.ts";
import { MemoryStore, type LocalStore } from "../../src/store.ts";
import { tripFacts, tripState, tripValue } from "../../src/tripDetails.ts";

type PcTrip = { spent_eur: number; remaining_eur: number; status: string; days: number; elapsed_days: number; per_day_eur: number; pace: string };
type PcState = { snapshot: SyncSnapshot; years: Record<string, number>;
                 days: Record<string, { trips: Record<string, PcTrip>; total_envelope_eur: number; total_spent_eur: number }> };
/** Rows and answers recorded from the PC code by tools/travel_fixtures.py. */
const { board: pc } = JSON.parse(readFileSync(new URL("../../../protocol/golden/travel.json", import.meta.url), "utf-8")) as {
  board: { pairs: string[]; before: PcState; after: PcState };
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
  return Object.assign(new SQLiteStore(db), { syncState: makeSyncStateStore(new SQLiteKV(db)) });
}
const travelRows = async (store: LocalStore) => (await store.listExpenses()).map((row) => ({
  date: row.createdAt.slice(0, 10), category: row.category, subcategory: row.subcategory, amount_eur: row.amountEur, trip_id: row.tripId ?? null,
}));
const board = async (store: LocalStore, today: string) => tripBoard(await store.listTrips(), await travelRows(store), pc.pairs, today);

async function assertSameAsPc(store: LocalStore, state: PcState) {
  const near = (got: number, want: number, text: string) => assert.ok(Math.abs(got - want) < 0.006, `${text}: ${got}, PC ${want}`);
  for (const [day, want] of Object.entries(state.days)) {
    const got = await board(store, day);
    assert.deepEqual(got.trips.map(({ trip }) => trip.id).sort(), Object.keys(want.trips).sort());
    near(got.envelopeEur, want.total_envelope_eur, `${day} envelopes`);
    near(got.spentEur, want.total_spent_eur, `${day} spent`);
    for (const row of got.trips) {
      const trip = want.trips[row.trip.id]!;
      assert.deepEqual([row.state, row.days, row.elapsed, row.pace], [trip.status.toLowerCase(), trip.days, trip.elapsed_days, trip.pace], `${day} ${row.trip.id}`);
      near(row.spentEur, trip.spent_eur, `${day} ${row.trip.id} spent`);
      near(row.leftEur, trip.remaining_eur, `${day} ${row.trip.id} left`);
      near(row.perDayEur, trip.per_day_eur, `${day} ${row.trip.id} per day`);
    }
  }
  for (const [year, spent] of Object.entries(state.years)) {
    near(travelSpentInRange(await travelRows(store), pc.pairs, `${year}-01-01`, `${year}-12-31`), spent, year);
  }
}

test("every day has the numbers of the PC, also after a repeated sync, a restart and a deletion", async () => {
  const file = new DatabaseSync(":memory:");
  for (const store of [await openPhone(file), new MemoryStore()]) {
    await applySnapshotRows(store, pc.before.snapshot);
    await applySnapshotRows(store, pc.before.snapshot);
    await assertSameAsPc(store, pc.before);
  }
  const restarted = await openPhone(file);
  await assertSameAsPc(restarted, pc.before);
  for (let i = 0; i < 2; i++) {
    await applySnapshotRows(restarted, pc.after.snapshot);
    await assertSameAsPc(restarted, pc.after);
  }
});

test("the recorded days contain the special cases", () => {
  const { trips } = pc.before.days["2026-06-19"]!;
  assert.deepEqual([trips["t-rome"]!.status, trips["t-alps"]!.status, trips["t-old"]!.status, trips["t-free"]!.status], ["ACTIVE", "ACTIVE", "PAST", "UPCOMING"]);
  const all = Object.values(trips).reduce((sum, trip) => sum + trip.spent_eur, 0);
  assert.ok(all > pc.before.days["2026-06-19"]!.total_spent_eur); // an expense in two trips
  assert.ok("t-gone" in trips && !("t-gone" in pc.after.days["2026-06-19"]!.trips));
});

test("the active trips come first and the archived one last", async () => {
  const store = await openPhone();
  await applySnapshotRows(store, pc.after.snapshot);
  const got = await board(store, "2026-07-02");
  assert.deepEqual(got.trips.map(({ trip }) => trip.id), ["t-open", "t-idea", "t-free", "t-alps", "t-rome", "t-old"]);
  assert.equal(got.countedTwice, true);
  assert.equal(tripState(got.trips.at(-1)!), "Archived · Past");
  const rome = got.trips.find(({ trip }) => trip.id === "t-rome")!.trip;
  assert.deepEqual(rome.participants, ["Ana", "Ben"]);
  assert.deepEqual(rome.checklist, [{ text: "Passport", done: true }, { text: "Adapter", done: false }]);
});

test("a deletion alone clears the links, keeps the expenses, and a retry does not bring the trip back", async () => {
  const deleted = pc.after.snapshot.trips!.filter((row) => row.id === "t-gone");
  assert.equal(deleted.length, 1);
  for (const store of [await openPhone(), new MemoryStore()]) {
    await applySnapshotRows(store, pc.before.snapshot);
    const count = (await store.listExpenses()).length;
    for (let i = 0; i < 2; i++) {
      await applySnapshotRows(store, { trips: deleted });
      const expenses = await store.listExpenses();
      assert.equal(expenses.length, count);
      assert.deepEqual(expenses.filter((row) => row.tripId).map((row) => [row.id, row.tripId]).sort(), [["x-flight", "t-rome"], ["x-ski", "t-alps"]]);
      await assertSameAsPc(store, pc.after);
    }
    // An edit sheet that was open during the sync stores the old row with its link.
    await store.updateExpense({ ...(await store.listExpenses()).find((row) => row.id === "x-train")!, tripId: "t-gone" });
    await assertSameAsPc(store, pc.after);
  }
});

test("queued edits survive a sync and never send the link or a trip", async () => {
  const store = await openPhone();
  await applySnapshotRows(store, pc.before.snapshot);
  const before = (await store.listExpenses()).find((row) => row.id === "x-train")!;
  const fields = changedFields("expenses", expenseToFields(before), expenseToFields({ ...before, description: "Night train" }));
  assert.deepEqual(fields, { description: "Night train" });
  const queued: ChangeInput[] = [{ table: "expenses", id: "x-train", fields }, { table: "expenses", id: "x-hotel", fields: { is_deleted: true } }];
  await store.deleteExpense("x-hotel");
  await applySnapshotRows(store, pc.after.snapshot, queued);
  const rows = await store.listExpenses();
  const train = rows.find((row) => row.id === "x-train")!;
  assert.deepEqual([train.description, train.tripId], ["Night train", null]);
  assert.ok(!rows.some((row) => row.id === "x-hotel"));
  // 400 less than on the PC: the deletion on the phone waits for the sync.
  assert.equal((await board(store, "2026-06-20")).trips.find(({ trip }) => trip.id === "t-rome")!.spentEur, 333.25);
});

test("fields that the phone does not know do no harm, and a changed trip replaces the old one", async () => {
  const store = await openPhone();
  const [rome] = pc.before.snapshot.trips!.filter((row) => row.id === "t-rome");
  await applySnapshotRows(store, { trips: [{ ...rome!, x_later: { a: 1 }, checklist_json: null, participants_json: null }] });
  assert.deepEqual((await store.listTrips()).map((trip) => [trip.name, trip.checklist, trip.participants]), [["Rome", [], []]]);
  await applySnapshotRows(store, { trips: [{ ...rome!, name: "Roma", envelope_eur: 5, revision: 2 }] });
  assert.deepEqual((await store.listTrips()).map((trip) => [trip.name, trip.envelopeEur, trip.revision]), [["Roma", 5, 2]]);
});

for (const paired of [true, false]) {
  test(`after the app update a ${paired ? "paired" : "never paired"} phone ${paired ? "gets everything once" : "has nothing to get"}`, async () => {
    const file = new DatabaseSync(":memory:");
    await openPhone(file);
    file.exec(`DROP TABLE trips; PRAGMA user_version = 7;
      INSERT INTO kv VALUES ('sync.v3.cursor', 'T1')${paired ? ", ('sync.v3.url', 'https://pc:8502')" : ""};
      INSERT INTO expenses(id, amount_eur, currency, category, note, created_at, trip_id, subcategory, notes, amount, rec_template_id) VALUES ('x-ski', 90, 'EUR', 'Travel', 'Ski', '2026-06-19', 't-alps', '', '', 90, '');`);
    await openPhone(file);
    const store = await openPhone(file); // the next start changes nothing
    assert.equal(await store.syncState.needsCompleteSync(), paired);
    assert.equal((await store.syncState.load()).cursor, "T1"); // a queued edit still needs it as its base
    assert.deepEqual(await store.listTrips(), []);
    assert.deepEqual((await store.listExpenses()).map((row) => row.tripId), ["t-alps"]);
    await store.syncState.saveCursor("T2");
    assert.equal(await store.syncState.needsCompleteSync(), false);
    assert.equal(await (await openPhone(file)).syncState.needsCompleteSync(), false);
  });
}

test("the PC setting for travel is used, and its default without one", () => {
  assert.deepEqual(travelPairs(undefined), ["Travel"]);
  assert.deepEqual(travelPairs({ travel_categories: [] }), ["Travel"]);
  assert.deepEqual(travelPairs({ travel_categories: ["Camping"] }), ["Camping"]);
});

test("the texts have the right currency and claim nothing without an envelope", async () => {
  const store = await openPhone();
  await applySnapshotRows(store, pc.after.snapshot);
  const find = async (id: string, day: string) => (await board(store, day)).trips.find(({ trip }) => trip.id === id)!;
  const euro = displayMoney(null, "2026-06-18");
  const dollar = displayMoney({ settings: { default_currency: "USD", rates_updated_at: "2026-06-18" }, rates: { USD: 1.2 } }, "2026-06-18");
  const rome = await find("t-rome", "2026-06-18");
  assert.equal(tripValue(rome, euro), "€246.75 left");
  assert.equal(tripValue(rome, dollar), "$296.10 left");
  const facts = Object.fromEntries(tripFacts(rome, euro));
  assert.equal(facts.Envelope, "€1,000.00 (set as $1,250.00)");
  assert.equal(Object.fromEntries(tripFacts(rome, dollar)).Envelope, "$1,200.00 (set as $1,250.00)"); // set with an older rate
  assert.equal(facts.Status, "Active, day 9 of 10");
  assert.equal(facts.Spent, "€753.25 in 4 expenses");
  assert.equal(facts.Pace, "On pace. The plan until today is €900.00, €100.00 a day.");
  assert.equal(tripValue(await find("t-alps", "2026-07-02"), euro), "€60.00 over");
  const free = await find("t-free", "2026-07-02");
  assert.equal(tripValue(free, euro), "€0.00 spent");
  assert.deepEqual(tripFacts(free, euro).map(([label]) => label), ["Status", "Dates", "Destination", "Envelope", "Spent"]);
});
