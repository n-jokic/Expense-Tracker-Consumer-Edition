import assert from "node:assert/strict";
import test from "node:test";

import { completeSnapshotPages, pullAll, pushChanges } from "../../src/syncClient.ts";

function response(body: Record<string, unknown>, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status, headers: { "Content-Type": "application/json" },
  });
}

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
