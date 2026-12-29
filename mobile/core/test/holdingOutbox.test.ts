import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import test from "node:test";
import assert from "node:assert/strict";

import { Outbox } from "../src/outbox.ts";
import { holdingDeletionFields, loanDeletionFields, newHoldingFields } from "../src/pushmap.ts";

const here = dirname(fileURLToPath(import.meta.url));
const app = readFileSync(join(here, "..", "..", "App.tsx"), "utf8")
  + readFileSync(join(here, "..", "..", "src", "editSheet.tsx"), "utf8");
test("holding mutations enqueue the matching holdings record", () => {
  assert.match(app, /add\("holdings", holdingId, \{ \.\.\.newHoldingFields\(holding\), quantity: 1 \},/);
  assert.match(app, /queue\("holdings", h\.id, \{ symbol: updated\.symbol \}\)/);
  assert.match(app, /queue\("holdings", h\.id, holdingDeletionFields\(h\.symbol, new Date\(\)\.toISOString\(\)\)\)/);
  assert.match(app, /symbol: editLabel\.trim\(\)\.toUpperCase\(\) \|\| "ASSET"/);
  assert.match(app, /Edit quantity and cost basis on desktop/);
});

test("loan deletions enqueue the matching loans record", () => {
  assert.match(app, /queue\("loans", l\.id, loanDeletionFields\(l\.name, new Date\(\)\.toISOString\(\)\)\)/);
});

test("a queued loan or holding deletion survives restart", () => {
  const outbox = new Outbox();
  outbox.push("loans", "l1", loanDeletionFields("Car", "2026-12-01T10:00:00.000Z"));
  outbox.push("holdings", "h1", holdingDeletionFields("VWCE", "2026-12-01T10:00:00.000Z"));
  const restored = Outbox.fromJSON(JSON.parse(JSON.stringify(outbox.toJSON())));
  assert.deepEqual(restored.toJSON(), [
    { table: "loans", id: "l1", fields: { name: "Car", deleted_at: "2026-12-01T10:00:00.000Z" } },
    { table: "holdings", id: "h1", fields: { symbol: "VWCE", deleted_at: "2026-12-01T10:00:00.000Z" } },
  ]);
});

test("deleting a new holding keeps a server-valid outbox replacement", () => {
  const outbox = new Outbox();
  outbox.push("holdings", "new", { ...newHoldingFields({ symbol: "VWCE", costEur: 100 }), quantity: 1 });
  outbox.push("holdings", "new", holdingDeletionFields("VWCE", "2026-12-01T10:00:00.000Z"));

  assert.deepEqual(outbox.drain()[0].fields, {
    symbol: "VWCE", currency: "EUR", quantity: 1, cost_total: 100, cost_eur: 100,
    deleted_at: "2026-12-01T10:00:00.000Z",
  });
});
