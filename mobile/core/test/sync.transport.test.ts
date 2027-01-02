import assert from "node:assert/strict";
import test from "node:test";

import { Outbox } from "../src/outbox.ts";
import { CannotReachPc, completeSnapshotPages, getBootstrap, pair, pullAll, pushChanges, resolveConflict, setPinnedRequest } from "../../src/syncClient.ts";

const CERT = "0a".repeat(32);

test("HTTPS goes only through the pinned request, never through fetch", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => { throw new Error("fetch must not be used"); };
  const sent: unknown[][] = [];
  try {
    await assert.rejects(pullAll(`https://127.0.0.1:8502#${CERT}`, "token", null), /cannot sync over HTTPS/);

    setPinnedRequest(async (...request) => {
      sent.push(request);
      return { status: 200, body: JSON.stringify({ token: "t", user_id: 7, protocol_version: 4 }) };
    });
    await assert.rejects(pullAll("https://127.0.0.1:8502", "token", null), /Scan the pairing QR code/);
    assert.equal(sent.length, 0);

    assert.equal((await pair(`https://127.0.0.1:8502/#${CERT}`, " code ")).token, "t");
    assert.deepEqual(sent, [["https://127.0.0.1:8502/api/pair", "POST",
      { "Content-Type": "application/json" },
      JSON.stringify({ code: "code", device_name: "Phone" }), CERT]]);

    setPinnedRequest(async () => { throw Object.assign(new Error("handshake"), { code: "ERR_CERTIFICATE_CHANGED" }); });
    await assert.rejects(pullAll(`https://127.0.0.1:8502#${CERT}`, "token", null),
      (error) => /pair again/.test(String(error)) && !(error instanceof CannotReachPc));

    setPinnedRequest(async () => { throw Object.assign(new Error("timeout"), { code: "ERR_PINNED_HTTP" }); });
    await assert.rejects(pullAll(`https://127.0.0.1:8502#${CERT}`, "token", null), (error) => error instanceof CannotReachPc &&
      /^Error: Cannot reach the PC at https:\/\/127\.0\.0\.1:8502\. .*same network.*\(timeout\)$/.test(String(error)));
  } finally {
    globalThis.fetch = original;
    setPinnedRequest(null);
  }
});

test("a blocked plain HTTP request says what to do on the PC", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new TypeError("fetch failed: CLEARTEXT communication to 192.168.1.4 not permitted by network security policy");
  };
  try {
    await assert.rejects(pair("http://192.168.1.4:8502", "code"),
      (error) => /Update and restart the PC app/.test(String(error)) && !(error instanceof CannotReachPc));
    globalThis.fetch = async () => { throw new TypeError("Network request failed"); };
    await assert.rejects(pair("http://192.168.1.4:8502", "code"),
      (error) => /must be in the same network.*Network request failed/.test(String(error)) && error instanceof CannotReachPc);
  } finally {
    globalThis.fetch = original;
  }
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
      truncated: page === 0, cursor: page === 0 ? null : "2026-01-01T00:00:00",
      snapshot: { expenses: [{ id: page === 0 ? "first" : "second" }] },
    });
  };
  try {
    const result = await pullAll("http://127.0.0.1:8502", "token", null, 3);
    assert.equal(result.pages, 2);
    assert.equal(result.cursor, "2026-01-01T00:00:00");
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

test("a sync sends the stored cursor and the base of each edit", async () => {
  const original = globalThis.fetch;
  const bodies: Array<Record<string, unknown>> = [];
  globalThis.fetch = async (_url, init) => {
    bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
    return response({ applied: [], conflicts: [], failed: [], truncated: false, snapshot: {} });
  };
  try {
    const outbox = new Outbox();
    outbox.push("expenses", "e1", { notes: "a" }, "T1");
    outbox.push("expenses", "e2", { notes: "b" });
    await pushChanges("http://127.0.0.1:8502", "token", outbox.drain(), "T2");
    // An older PC app sends no cursor, so the phone still has none.
    assert.equal((await pullAll("http://127.0.0.1:8502", "token", null)).cursor, null);
    assert.equal(bodies[0].since, "T2");
    assert.deepEqual(bodies[0].changes, [
      { table: "expenses", id: "e1", fields: { notes: "a" }, base: "T1" },
      { table: "expenses", id: "e2", fields: { notes: "b" } },
    ]);
    assert.equal(bodies[1].since, "1970-01-01T00:00:00");
  } finally {
    globalThis.fetch = original;
  }
});

test("a choice that was already made on the PC is not an error, but another refusal is", async () => {
  const original = globalThis.fetch;
  const answer = (status: number, code: string) => { globalThis.fetch = async () => new Response(JSON.stringify({ error: { code, message: "no", details: null } }), { status }); };
  const choose = () => resolveConflict("http://127.0.0.1:8502", "token", { id: 3 }, "device");
  try {
    for (const [status, code] of [[409, "CONFLICT_ALREADY_RESOLVED"], [404, "CONFLICT_NOT_FOUND"]] as const) {
      answer(status, code);
      assert.deepEqual(await choose(), { resolved: false, applied: false });
    }
    answer(409, "CONFLICT_CHANGED");
    assert.deepEqual(await choose(), { resolved: false, applied: false, changed: true });
    answer(422, "CONFLICT_RESOLVE_INVALID");
    await assert.rejects(choose(), /CONFLICT_RESOLVE_INVALID/);
  } finally {
    globalThis.fetch = original;
  }
});

test("a choice names the version the user saw and reuses its key on retry", async () => {
  const original = globalThis.fetch;
  const sent: unknown[] = [];
  globalThis.fetch = async (url, init) => {
    const headers = init?.headers as Record<string, string>;
    sent.push([url, headers["If-Match"], headers["Idempotency-Key"], init?.body]);
    return new Response(JSON.stringify({ resolved: true, applied: true }));
  };
  try {
    for (const conflict of [{ id: 3, revision: "r1" }, { id: 3, revision: "r1" }, { id: 4 }]) {
      assert.equal((await resolveConflict("http://127.0.0.1:8502", "token", conflict, "device")).resolved, true);
    }
  } finally {
    globalThis.fetch = original;
  }
  const url = (id: number) => `http://127.0.0.1:8502/api/v2/conflicts/${id}/resolve`;
  assert.deepEqual(sent, [
    [url(3), "r1", "phone-conflict:3:device:r1", '{"choice":"device"}'],
    [url(3), "r1", "phone-conflict:3:device:r1", '{"choice":"device"}'],
    [url(4), undefined, undefined, '{"choice":"device"}'],
  ]);
});
