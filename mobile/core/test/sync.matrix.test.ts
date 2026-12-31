/** Two phones replay a recorded conversation with the real sync API
 *  (protocol/golden/sync_matrix.json, written by tools/sync_matrix_fixtures.py). */
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import test from "node:test";

import { applySnapshotRows, rowToExpense } from "../src/merge.ts";
import { Outbox } from "../src/outbox.ts";
import { changedFields, deletionFields, expenseToFields } from "../src/pushmap.ts";
import type { SyncSnapshot } from "../src/sync.ts";
import { MemoryStore } from "../../src/store.ts";
import { completeSnapshotPages, pushChanges } from "../../src/syncClient.ts";

const { steps } = JSON.parse(readFileSync(
  new URL("../../../protocol/golden/sync_matrix.json", import.meta.url), "utf8"));
const step = (name: string) => steps.find((s: { name: string }) => s.name === name);
const newPhone = () => ({ store: new MemoryStore(), outbox: new Outbox(), cursor: null as string | null });
type Phone = ReturnType<typeof newPhone>;

/** The sync of AppProvider.send, against one recorded response. */
async function replay(phone: Phone, s: any, duringSync = () => {}) {
  const original = globalThis.fetch;
  let request: unknown;
  globalThis.fetch = async (_url, init) => {
    request = JSON.parse(String(init?.body));
    duringSync();
    if (s.lost) throw new TypeError("network lost");
    return new Response(JSON.stringify(s.response), { status: s.status });
  };
  try {
    const drained = phone.outbox.drain(500);
    const result = await pushChanges("http://pc:8502", "token", drained, phone.cursor);
    const complete = await completeSnapshotPages("http://pc:8502", "token", result);
    await applySnapshotRows(phone.store, complete.snapshot as SyncSnapshot, phone.outbox.pendingAfter(drained));
    phone.outbox.ack(result.appliedEntries, drained, result.newIdMap, complete.cursor, result.conflictEntries);
    phone.outbox = Outbox.fromJSON(JSON.parse(JSON.stringify(phone.outbox.toJSON()))); // app restart
    phone.cursor = complete.cursor;
  } finally {
    globalThis.fetch = original;
    assert.deepEqual(request, s.request, `request of "${s.name}"`);
  }
}

test("the phone builds the recorded requests and both phones converge", async () => {
  const phones: Record<string, Phone> = { A: newPhone(), B: newPhone() };
  const created = { amountEur: 12.5, category: "Groceries", description: "Shop", createdAt: "2026-01-10" };
  // What the user of a later app version queues before each step. A step
  // without an entry sends what is still queued, for example after a loss.
  const edits: Record<string, Record<string, unknown>> = {
    "offline create, response lost": {
      ...expenseToFields(created), x_tag: { label: "later version", weights: [1, 2.5, null] } },
    "phone A edits": { description: "From A", x_tag: { label: "A" } },
    "stale edit conflicts": { description: "From B", x_tag: { label: "B" } },
    "deletion, response lost": deletionFields("2026-02-01T10:00:00.000Z"),
    "second entry": { ...expenseToFields(created), x_tag: { label: "later version", weights: [1, 2.5, null] } },
    "third entry": { ...expenseToFields(created), x_tag: { label: "later version", weights: [1, 2.5, null] } },
    "third entry edited, response lost": { notes: "A note" },
    "last deletion": deletionFields("2026-02-01T10:00:00.000Z"),
  };
  const separate = ["v3 phone is rejected", "repeated stale edit adds no second conflict", "a protected name is rejected"];
  for (const s of steps) {
    const phone = phones[s.phone];
    if (separate.includes(s.name)) {
      if (s.status === 200) phone.cursor = s.response.cursor; // covered by the tests below
      continue;
    }
    if (edits[s.name]) phone.outbox.push("expenses", s.request.changes[0].id, edits[s.name], phone.cursor);
    if (s.name === "retry during another edit") {
      await replay(phone, s, () => phone.outbox.push("expenses", "m-3", { description: "From A" }, phone.cursor));
      assert.equal(phone.outbox.size, 1);
      continue;
    }
    if (s.name === "the other edit conflicts") {
      await replay(phone, s);
      const [row] = await phone.store.listExpenses();
      assert.deepEqual([row.description, row.notes], ["From the PC", "A note"], "the PC change is not lost");
      continue;
    }
    const typed = { "PC edit reaches phone B during an edit": ["m-1", "B note"],
      "PC deletion reaches phone B during an edit": ["m-2", "Same"] }[s.name as string];
    if (typed) {
      const [id, notes] = typed;
      await replay(phone, s, () => phone.outbox.push("expenses", id, { notes }, phone.cursor));
      assert.equal((await phone.store.listExpenses())[0].notes, notes, "the waiting edit stays on top");
      continue;
    }
    if (s.lost) {
      await assert.rejects(replay(phone, s), /network lost/);
      assert.equal(phone.outbox.size, 1, "a lost response keeps the change queued");
    } else {
      await replay(phone, s);
      assert.equal(phone.outbox.size, 0);
    }
    if (s.name === "PC edit reaches phone A") {
      const rows = await phones.A.store.listExpenses();
      const [other] = await phones.B.store.listExpenses(); // it did not sync after the PC edit
      assert.deepEqual(rows, [{ ...other, notes: "PC note" }]);
      assert.equal(rows[0].description, "From B");
    }
    if (s.name === "waiting edit of a deleted entry") {
      assert.deepEqual(await phone.store.listExpenses(), [], "the phone has no entry that the PC deleted");
    }
    if (s.name === "waiting edit conflicts" || s.name === "phone B after Keep PC") {
      assert.deepEqual(await phones.B.store.listExpenses(), await phones.A.store.listExpenses());
    }
  }
  assert.deepEqual(await phones.A.store.listExpenses(), []);
  assert.deepEqual(await phones.B.store.listExpenses(), []);
});

test("this phone version does not send or erase fields it does not know", () => {
  const row = step("first sync of phone B").response.snapshot.expenses[0];
  assert.ok("x_tag" in row);
  const before = rowToExpense(row);
  assert.deepEqual(
    changedFields("expenses", expenseToFields(before), expenseToFields({ ...before, description: "new" })),
    { description: "new" });
});

test("a rejected change stays queued unchanged", async () => {
  const phone = newPhone();
  const s = step("a protected name is rejected");
  phone.cursor = s.request.since;
  phone.outbox.push("expenses", "m-1", { revision: 1 }, phone.cursor);
  await replay(phone, s);
  assert.deepEqual(phone.outbox.toJSON(), s.request.changes);
});

test("a protocol mismatch keeps the queue and the cursor (v3 to v4, v4 to v3)", async () => {
  const { response } = step("v3 phone is rejected");
  for (const [required, received] of [[4, 3], [3, 4]]) {
    const phone = newPhone();
    phone.cursor = "T1";
    phone.outbox.push("expenses", "e1", { x_tag: 1 }, "T1");
    const request = { since: "T1", schema_version: 4, snapshot_page: 0, changes: phone.outbox.toJSON() };
    const error = { ...response.error, details: { ...response.error.details, required, received } };
    await assert.rejects(replay(phone, { name: "mismatch", status: 426, request, response: { error } }),
      new RegExp(`required ${required}, received ${received}`));
    assert.deepEqual([phone.cursor, phone.outbox.toJSON()], ["T1", request.changes]);
  }
});
