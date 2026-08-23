import assert from "node:assert/strict";
import test from "node:test";

import { formatConflictFields } from "../../src/conflictPresentation.ts";

test("formats conflict fields in stable order with explicit missing-side text", () => {
  assert.deepEqual(
    formatConflictFields(
      { zulu: 1, alpha: "device", nested: { b: 2, a: 1 } },
      { zulu: 2, beta: "PC" },
    ),
    [
      { key: "alpha", device: "device", server: "Not present" },
      { key: "beta", device: "Not present", server: "PC" },
      { key: "nested", device: "{a: 1, b: 2}", server: "Not present" },
      { key: "zulu", device: "1", server: "2" },
    ],
  );
});

test("bounds untrusted strings, nested values, and field count", () => {
  const device: Record<string, unknown> = {};
  for (let i = 0; i < 30; i++) device[`field-${String(i).padStart(2, "0")}`] = "x".repeat(500);
  device.deep = { level1: { level2: { level3: "hidden" } } };

  const fields = formatConflictFields(device, null);

  assert.equal(fields.length, 20);
  assert.equal(fields[0]?.key, "deep");
  assert.ok(fields.every(({ key, device: value }) => key.length <= 48 && value.length <= 160));
  assert.ok(fields.some(({ device: value }) => value.includes("…")));
  assert.equal(formatConflictFields({ nested: { level: { deeper: { deepest: true } } } }, {}).at(0)?.device, "{level: {deeper: {deepest: [depth limited]}}}");
});

test("does not throw for malformed top-level conflict values", () => {
  assert.deepEqual(formatConflictFields("not an object", []), []);
});
