import test from "node:test";
import assert from "node:assert/strict";

import { takeNewer, type Shown } from "../../src/newerValues.ts";

const opened: Shown = { amount: 12.345, date: "2026-12-05", currency: "EUR", label: "Food", subcategory: "Lunch", description: "Old", notes: "" };
const typed = { ...opened, amount: "12.345" };

test("an untouched input gets the new value of the PC", () => {
  const stored = { ...opened, amount: 20, currency: "USD", label: "Travel", subcategory: "", notes: "PC" };
  assert.deepEqual(takeNewer(opened, stored, { ...typed, description: "Mine" }, "Category"),
    { typed: { ...stored, amount: "20", description: "Mine" }, newer: {} });
});

test("a changed input keeps its text and names the new value of the PC", () => {
  const mine = { amount: "15", date: "2026-12-05", currency: "EUR", label: "Food", subcategory: "Dinner", description: "Mine", notes: "My note" };
  const stored = { amount: 12.345, date: "2026-12-05", currency: "USD", label: "Travel", subcategory: "Bus", description: "", notes: "x".repeat(200) };
  const result = takeNewer(opened, stored, mine, "Category");
  assert.deepEqual(result.typed, mine);
  assert.deepEqual(result.newer, { Amount: "12.35 USD", Category: "“Travel, Bus”", Description: "(empty)", Notes: `“${"x".repeat(60)}…”` });
});

test("the same new value on both sides, and a sync without a change, need no question", () => {
  const mine = { ...typed, amount: "20,00", description: "Mine" };
  assert.deepEqual(takeNewer(opened, { ...opened, amount: 20, description: "Mine" }, mine, "Category"), { typed: mine, newer: {} });
  assert.deepEqual(takeNewer(opened, { ...opened }, mine, "Category"), { typed: mine, newer: {} });
});

test("an emptied amount is a change, also when the stored amount is 0", () => {
  const result = takeNewer({ ...opened, amount: 0 }, { ...opened, amount: 5 }, { ...typed, amount: "" }, "Category");
  assert.equal(result.typed.amount, "");
  assert.deepEqual(result.newer, { Amount: "5.00 EUR" });
});

test("a later sync keeps an unseen value of another field, and updates one of the same field", () => {
  const mine = { ...typed, description: "Mine", notes: "My note" };
  const first = { ...opened, description: "PC 1" };
  const { newer } = takeNewer(opened, first, mine, "Category");
  const second = { ...first, notes: "PC note" };
  const both = takeNewer(first, second, mine, "Category", newer).newer;
  assert.deepEqual(both, { Description: "“PC 1”", Notes: "“PC note”" });
  assert.deepEqual(takeNewer(second, { ...second, description: "PC 2" }, mine, "Category", both).newer, { Description: "“PC 2”", Notes: "“PC note”" });
  assert.deepEqual(takeNewer(second, { ...second, description: "Mine" }, mine, "Category", both).newer, { Notes: "“PC note”" });
});

test("the day follows the PC, unless the user chose another day", () => {
  const stored = { ...opened, date: "2026-11-01" };
  assert.deepEqual(takeNewer(opened, stored, typed, "Category"), { typed: { ...typed, date: "2026-11-01" }, newer: {} });
  const mine = { ...typed, date: "2026-12-24" };
  assert.deepEqual(takeNewer(opened, stored, mine, "Category"), { typed: mine, newer: { Date: "Sun, 1 November 2026" } });
  assert.deepEqual(takeNewer(opened, { ...opened, date: "2026-12-24" }, mine, "Category"), { typed: mine, newer: {} });
});
