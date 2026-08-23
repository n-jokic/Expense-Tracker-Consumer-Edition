import assert from "node:assert/strict";
import test from "node:test";

import { makeBootstrapStore, makeSyncStateStore, MemoryKV } from "../../src/persist.ts";

const bootstrap = {
  user_id: 7,
  protocol_version: 3,
  revision: 42,
  settings: { default_currency: "EUR" },
  rates: { EUR: 1, USD: 1.2 },
  taxonomy: { categories: ["Travel"], subcategories: { Travel: ["Flights"] } },
  server_time: "2026-08-23T12:00:00Z",
};

test("bootstrap survives restart and malformed storage fails closed", async () => {
  const kv = new MemoryKV();
  const store = makeBootstrapStore(kv);
  assert.equal(await store.load(), null);
  await store.save(bootstrap);
  assert.deepEqual(await makeBootstrapStore(kv).load(), bootstrap);
  await kv.set("sync.v3.bootstrap", "{bad json");
  assert.equal(await store.load(), null);
  await store.save(bootstrap);
  await store.clear();
  assert.equal(await store.load(), null);
});

test("last successful sync time survives restart and clears with pairing", async () => {
  const kv = new MemoryKV();
  const store = makeSyncStateStore(kv);
  await store.saveLastSuccess("2026-08-23T12:34:00Z");
  assert.equal((await makeSyncStateStore(kv).load()).lastSuccessAt,
               "2026-08-23T12:34:00Z");
  await store.clear();
  assert.equal((await store.load()).lastSuccessAt, null);
});
