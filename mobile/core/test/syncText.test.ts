import assert from "node:assert/strict";
import test from "node:test";

import { displayMoney } from "../src/displayMoney.ts";
import { Outbox } from "../src/outbox.ts";
import { deletionFields, loanDeletionFields } from "../src/pushmap.ts";
import { describeChange, syncAction, syncResult, syncStatus, type Ledger, type SyncFacts } from "../../src/syncText.ts";

const now = Date.parse("2026-12-29T12:00:00Z");
const synced: SyncFacts = {
  paired: true, busy: false, pending: 0, rejected: 0, conflicts: 0, error: null, unreachable: false, lastSyncAt: "2026-12-29T11:00:00Z",
};
const status = (change: Partial<SyncFacts>) => syncStatus({ ...synced, ...change }, now);

test("each sync state has its own title", () => {
  const states: Array<[Partial<SyncFacts>, string, string]> = [
    [{ paired: false, lastSyncAt: null, pending: 3 }, "Only on this phone", "muted"],
    [{ lastSyncAt: null }, "No sync yet", "warning"],
    [{}, "No changes to send", "muted"],
    [{ pending: 1 }, "1 change not sent to the PC", "warning"],
    [{ pending: 2 }, "2 changes not sent to the PC", "warning"],
    [{ lastSyncAt: "2026-12-28T11:00:00Z" }, "No sync for more than a day", "warning"],
    [{ busy: true, error: "old" }, "Connecting to the PC…", "muted"],
    [{ pending: 1, rejected: 1 }, "1 entry not accepted by the PC", "danger"],
    [{ conflicts: 2 }, "2 entries need your choice", "danger"],
    [{ error: "Cannot reach the PC" }, "Sync problem", "danger"],
    [{ unreachable: true }, "PC not reachable", "neutral"],
    [{ unreachable: true, pending: 2 }, "PC not reachable", "neutral"],
    [{ unreachable: true, busy: true }, "Connecting to the PC…", "muted"],
    [{ unreachable: true, lastSyncAt: "2026-12-28T11:00:00Z" }, "No sync for more than a day", "warning"],
    [{ unreachable: true, lastSyncAt: null }, "No sync yet", "warning"],
    [{ unreachable: true, conflicts: 1 }, "1 entry needs your choice", "danger"],
    [{ unreachable: true, error: "The PC has another certificate" }, "Sync problem", "danger"],
  ];
  for (const [change, title, tone] of states) {
    const shown = status(change);
    assert.equal(shown.title, title);
    assert.equal(shown.tone, tone);
  }
});

test("a problem does not hide the other facts, and a refused entry is not counted twice", () => {
  const { title, detail } = status({ error: "offline", pending: 3, rejected: 1, conflicts: 1 });
  assert.equal(title, "Sync problem");
  assert.match(detail, /^1 entry needs your choice · 1 entry not accepted by the PC · 2 changes not sent to the PC · Last sync /);
});

test("without the PC, the line still tells the changes that wait and the last sync", () => {
  assert.match(status({ unreachable: true, pending: 2 }).detail, /^2 changes not sent to the PC · Last sync /);
  assert.match(status({ unreachable: true, pending: 2, lastSyncAt: "2026-12-28T11:00:00Z" }).detail, /PC not reachable · Last sync /);
});

test("a problem before the first pairing says that nothing is on the PC", () => {
  const { title, detail } = status({ paired: false, lastSyncAt: null, error: "pairing failed", pending: 2 });
  assert.equal(title, "Sync problem");
  assert.equal(detail, "Only on this phone");
});

test("the status outside Settings does not contain the error text", () => {
  const { title, detail } = status({ error: "secret-token" });
  assert.ok(!`${title} ${detail}`.includes("secret-token"));
});

test("Sync now says that it sends and gets, and how many changes one sync sends", () => {
  assert.match(syncAction(0), /nothing to send/);
  assert.equal(syncAction(2), "Sends 2 changes to the PC, then gets the changes of the PC.");
  assert.match(syncAction(501), /^Sends the first 500 of 501 changes/);
  assert.equal(syncResult(1, 0, 0), "The last sync sent 1 change to the PC and got the changes of the PC.");
  assert.match(syncResult(0, 1, 2), /^The last sync got the changes of the PC\. 1 entry needs your choice\. 2 entries were not accepted\.$/);
});

test("a queued change is described from the record on the phone, and after a restart", () => {
  const ledger: Ledger = {
    expenses: [{ id: "e1", amountEur: 12.5, currency: "EUR", category: "Food", description: "Lunch", createdAt: "2026-12-29" }],
    incomes: [], savings: [{ id: "s1", goalName: "Trip", amountEur: -20, createdAt: "2026-12-28T10:00:00Z" }],
    accounts: [], loans: [], holdings: [],
  };
  const outbox = new Outbox();
  outbox.push("expenses", "e1", { category: "Food" });
  outbox.push("savings", "s1", { deposited_eur: -20 });
  outbox.push("expenses", "gone", deletionFields("2026-12-29T10:00:00Z"));
  outbox.push("loans", "l1", loanDeletionFields("Car", "2026-12-29T10:00:00Z"));
  const restored = Outbox.fromJSON(JSON.parse(JSON.stringify(outbox.toJSON())));
  assert.deepEqual(restored.toJSON().map((change) => describeChange(change, ledger, displayMoney(null, "2026-12-29"))), [
    { text: "Expense €12.50 · Food · Lunch · 2026-12-29", kind: "expense" },
    { text: "Savings move −€20.00 · Trip · 2026-12-28", kind: "savings" },
    { text: "Expense deleted", kind: null },
    { text: "Loan deleted · Car", kind: null },
  ]);
});
