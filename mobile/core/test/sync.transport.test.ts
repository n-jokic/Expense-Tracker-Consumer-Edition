import assert from "node:assert/strict";
import test from "node:test";

import { Outbox } from "../src/outbox.ts";
import { completeSnapshotPages, getBootstrap, pullAll, pushChanges } from "../../src/syncClient.ts";

test("self-signed HTTPS sync is rejected before network access", async () => {
  await assert.rejects(
    () => pullAll("https://127.0.0.1:8502", "token"),
    /HTTPS sync is not supported by the mobile client/,
  );
});

test("bootstrap mismatch fails before pairing state can be accepted", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({
    user_id: 7, protocol_version: 3, revision: 42, settings: {}, rates: {},
    taxonomy: { categories: [], subcategories: {} }, server_time: "2026-08-30T00:00:00Z",
  });
  try {
    await assert.rejects(
      () => getBootstrap("http://127.0.0.1:8502", "token"),
      /bootstrap protocol_version mismatch: expected 4, received 3/,
    );
  } finally {
    globalThis.fetch = original;
  }
});

function response(body: Record<string, unknown>, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status, headers: { "Content-Type": "application/json" },
  });
}

test("426 upgrade-required surfaces the server error envelope (v3 client / v4 server)", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({
    error: {
      code: "SYNC_PROTOCOL_INCOMPATIBLE",
      message: "schema version mismatch — update the app",
      details: { required: 4, received: 3, client: "mobile-v3", supported_versions: [4] },
    },
  }, 426);
  try {
    await assert.rejects(
      () => pushChanges("http://127.0.0.1:8502", "token", [], null, 0),
      (err: unknown) => {
        const message = (err as Error).message;
        return message.includes("schema version mismatch")
          && message.includes("SYNC_PROTOCOL_INCOMPATIBLE")
          && message.includes("required 4")
          && message.includes("received 3");
      },
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("non-426 sync failures surface the envelope code and message", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({
    error: { code: "SNAPSHOT_SESSION_EXPIRED", message: "snapshot session expired; restart at page 0", details: null },
  }, 409);
  try {
    await assert.rejects(
      () => pushChanges("http://127.0.0.1:8502", "token", [], null, 1),
      /sync failed \(409\) SNAPSHOT_SESSION_EXPIRED: snapshot session expired/,
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("pullAll requests explicit continuation pages and merges them", async () => {
  const original = globalThis.fetch;
  const bodies: Array<Record<string, unknown>> = [];
  globalThis.fetch = async (_url, init) => {
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    bodies.push(body);
    const page = Number(body.snapshot_page);
    return response({
      applied: [], conflicts: [], failed: [], snapshot_page: page,
      truncated: page === 0,
      snapshot: { expenses: [{ id: page === 0 ? "first" : "second" }] },
    });
  };
  try {
    const result = await pullAll("http://127.0.0.1:8502", "token", 3);
    assert.equal(result.pages, 2);
    assert.deepEqual(
      (result.snapshot.expenses as Array<{ id: string }>).map((row) => row.id),
      ["first", "second"],
    );
    assert.deepEqual(bodies.map((body) => body.snapshot_page), [0, 1]);
    assert.deepEqual(bodies[1].changes, []);
  } finally {
    globalThis.fetch = original;
  }
});

test("page bound rejects an incomplete snapshot instead of silently accepting it", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({
    applied: [], conflicts: [], failed: [], snapshot_page: 0,
    truncated: true, snapshot: { expenses: [{ id: "x" }] },
  });
  try {
    const first = await pushChanges("http://127.0.0.1:8502", "token", [], null, 0);
    await assert.rejects(
      completeSnapshotPages("http://127.0.0.1:8502", "token", first, 2),
      /nothing was marked fully synced/,
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("a conflicted change leaves the outbox and is not sent again", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({
    applied: [{ table: "loans", id: "ok", status: "updated" }],
    conflicts: [{ table: "loans", id: "stale" }],
    failed: [{ table: "loans", id: "bad", error: "unknown status" }],
    snapshot: {}, truncated: false, snapshot_page: 0,
  });
  try {
    const outbox = new Outbox();
    for (const id of ["ok", "stale", "bad"]) outbox.push("loans", id, { name: id });
    const drained = outbox.drain();
    const result = await pushChanges("http://127.0.0.1:8502", "token", drained, null);
    outbox.ack([...result.appliedEntries, ...result.conflictEntries], drained, result.newIdMap);
    assert.deepEqual(outbox.toJSON().map((e) => e.id), ["bad"]);
  } finally {
    globalThis.fetch = original;
  }
});
