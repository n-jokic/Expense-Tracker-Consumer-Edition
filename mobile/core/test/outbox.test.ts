import assert from "node:assert/strict";
import test from "node:test";

import { Outbox } from "../src/outbox.ts";

test("ack keeps a replacement queued after an in-flight drain", () => {
  const outbox = new Outbox();
  outbox.push("expenses", "e1", { amount_eur: 5, description: "old" });
  const drained = outbox.drain();

  outbox.push("expenses", "e1", { amount_eur: 7, description: "new" });
  assert.deepEqual(outbox.pendingAfter(drained), [
    { table: "expenses", id: "e1", fields: { amount_eur: 7, description: "new" } },
  ]);
  outbox.ack([{ table: "expenses", id: "e1" }], drained);

  const pending = outbox.drain();
  assert.equal(pending.length, 1);
  assert.deepEqual(pending[0].fields, { amount_eur: 7, description: "new" });
});

test("ack removes an unchanged drained entry", () => {
  const outbox = new Outbox();
  outbox.push("expenses", "e1", { amount_eur: 5 });
  const drained = outbox.drain();

  outbox.ack([{ table: "expenses", id: "e1" }], drained);

  assert.equal(outbox.size, 0);
});

test("a newer replacement follows a server id remap", () => {
  const outbox = new Outbox();
  outbox.push("expenses", "local", { amount_eur: 5 });
  const drained = outbox.drain();
  outbox.push("expenses", "local", { amount_eur: 7 });

  const remap = [{ table: "expenses", from: "local", to: "server" }];
  const pending = outbox.pendingAfter(drained, remap);
  assert.equal(pending.length, 1);
  assert.equal(pending[0].id, "server");
  assert.deepEqual(pending[0].fields, { amount_eur: 7 });
  outbox.ack([{ table: "expenses", id: "local" }], drained, remap);
  assert.equal(outbox.drain()[0].id, "server");
});

test("an entry keeps the cursor of its first edit, also after a restart", () => {
  let outbox = new Outbox();
  for (let i = 0; i < 501; i++) outbox.push("expenses", `e${i}`, { notes: "x" }, "T1");
  const drained = outbox.drain(500);
  outbox.ack(drained, drained, [], "T2");
  outbox = Outbox.fromJSON(JSON.parse(JSON.stringify(outbox.toJSON())));
  outbox.push("expenses", "e500", { notes: "y" }, "T2");
  outbox.push("expenses", "new", { notes: "z" }, "T2");
  assert.deepEqual(outbox.drain().map((e) => [e.id, e.base]), [["e500", "T1"], ["new", "T2"]]);
});

test("an entry edited during its sync continues from the new cursor", () => {
  const outbox = new Outbox();
  outbox.push("expenses", "e1", { notes: "x" }, "T1");
  const drained = outbox.drain();
  outbox.push("expenses", "e1", { notes: "y" }, "T1");
  outbox.ack([{ table: "expenses", id: "e1" }], drained, [], "T2");
  assert.equal(outbox.drain()[0].base, "T2");
});

test("an entry edited during its sync takes the base that the PC gave, or keeps its own", () => {
  for (const [given, expected] of [["T1.5", "T1.5"], [null, "T1"]] as const) {
    const outbox = new Outbox();
    outbox.push("expenses", "e1", { notes: "x" }, "T1");
    const drained = outbox.drain();
    outbox.push("expenses", "e1", { description: "y" }, "T1");
    outbox.ack([{ table: "expenses", id: "e1", base: given }], drained, [], "T2");
    assert.equal(outbox.drain()[0].base, expected);
  }
});

test("an entry edited during a sync that conflicted keeps its old base", () => {
  const outbox = new Outbox();
  outbox.push("expenses", "e1", { description: "x" }, "T1");
  const drained = outbox.drain();
  outbox.push("expenses", "e1", { description: "y" }, "T1");
  outbox.ack([], drained, [], "T2", [{ table: "expenses", id: "e1" }]);
  assert.deepEqual(outbox.toJSON(), [
    { table: "expenses", id: "e1", fields: { description: "y" }, base: "T1" },
  ]);
});
