/**
 * merge.ts unit coverage beyond the sync goldens: the pull-side trip mapper
 * must preserve every TRIP_SYNC_FIELDS field the phone model keeps, and the
 * checklist bound must clamp at the server limit of 100 (see sync_core.py
 * NULLABLE_FIELDS / TRIP_SYNC_FIELDS for the wire names).
 */
import assert from "node:assert/strict";
import test from "node:test";

import { rowToTrip } from "../src/merge.ts";

test("rowToTrip round-trips envelope_rate_at from the snapshot row", () => {
  const t = rowToTrip({
    id: "t1",
    name: "Rome",
    envelope_rate: 1.0875,
    envelope_rate_at: "2026-01-03T10:00:00",
  });
  assert.equal(t.envelopeRate, 1.0875);
  assert.equal(t.envelopeRateAt, "2026-01-03T10:00:00");
});

test("rowToTrip defaults envelope_rate_at to null when the row omits it", () => {
  assert.equal(rowToTrip({ id: "t2", name: "Paris" }).envelopeRateAt, null);
  assert.equal(rowToTrip({ id: "t3", envelope_rate_at: null }).envelopeRateAt, null);
});

test("trip checklist_json clamps to the 100-entry cap at the boundary", () => {
  const items = Array.from({ length: 101 }, (_, i) => ({ text: `item ${i}`, done: i % 2 === 0 }));
  const t = rowToTrip({ id: "t4", checklist_json: items });
  assert.equal(t.checklist.length, 100);
  assert.deepEqual(t.checklist[99], { text: "item 99", done: false });
});

test("trip checklist_json keeps exactly 100 entries intact and filters invalid ones", () => {
  const items = Array.from({ length: 100 }, (_, i) => ({ text: `item ${i}`, done: true }));
  assert.equal(rowToTrip({ id: "t5", checklist_json: items }).checklist.length, 100);
  assert.deepEqual(rowToTrip({ id: "t5", checklist_json: items }).checklist[0],
    { text: "item 0", done: true });

  const mixed = [{ text: "keep", done: true }, { nope: 1 }, null, "x", { text: "also keep", done: false }];
  assert.deepEqual(rowToTrip({ id: "t6", checklist_json: mixed }).checklist,
    [{ text: "keep", done: true }, { text: "also keep", done: false }]);
  assert.deepEqual(rowToTrip({ id: "t7" }).checklist, []);
});
