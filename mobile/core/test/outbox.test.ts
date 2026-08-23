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
