import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import test from "node:test";
import assert from "node:assert/strict";

import { Outbox } from "../src/outbox.ts";
import { holdingDeletionFields, newHoldingFields } from "../src/pushmap.ts";

const here = dirname(fileURLToPath(import.meta.url));
const app = readFileSync(join(here, "..", "..", "App.tsx"), "utf8");
test("holding mutations enqueue the matching holdings record", () => {
  assert.match(app, /queue\("holdings", holdingId, \{ \.\.\.newHoldingFields\(holding\), quantity: 1 \}\)/);
  assert.match(app, /queue\("holdings", h\.id, \{ symbol: updated\.symbol \}\)/);
  assert.match(app, /queue\("holdings", h\.id, holdingDeletionFields\(h\.symbol\)\)/);
  assert.match(app, /symbol: editLabel\.trim\(\)\.toUpperCase\(\) \|\| "ASSET"/);
  assert.match(app, /Edit quantity and cost basis on desktop/);
});

test("deleting a new holding keeps a server-valid outbox replacement", () => {
  const outbox = new Outbox();
  outbox.push("holdings", "new", { ...newHoldingFields({ symbol: "VWCE", costEur: 100 }), quantity: 1 });
  outbox.push("holdings", "new", holdingDeletionFields("VWCE"));

  assert.deepEqual(outbox.drain()[0].fields, {
    symbol: "VWCE", currency: "EUR", quantity: 0, cost_total: 0, cost_eur: 0,
  });
});
