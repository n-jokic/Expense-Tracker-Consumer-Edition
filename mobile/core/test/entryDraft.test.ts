import test from "node:test";
import assert from "node:assert/strict";

import { clearSaved, EMPTY_DRAFTS, entryDay, readAmount, readEditedAmount, type EntryMode } from "../../src/entryDraft.ts";

const MODES = Object.keys(EMPTY_DRAFTS) as EntryMode[];

test("a blank, zero or invalid amount explains what to change in all six modes", () => {
  assert.equal(MODES.length, 6);
  for (const mode of MODES) {
    assert.match(readAmount("  ", mode).error!, /^Enter an amount/);
    assert.match(readAmount("0,00", mode).error!, mode === "savings" ? /cannot be 0/ : /at least 0,01/);
    for (const text of ["abc", "-", "1.234,50", "1,2,3"]) assert.match(readAmount(text, mode).error!, /not a valid amount/);
    // It would be stored as 0.
    assert.ok(readAmount("0,001", mode).error);
  }
});

test("comma and point decimals are accepted and rounded to cents", () => {
  for (const mode of MODES) {
    assert.deepEqual(readAmount("12,50", mode), { amount: 12.5 });
    assert.deepEqual(readAmount(" 12.505 ", mode), { amount: 12.51 });
  }
});

test("an expense has the limit of the PC, which counts in its own currency", () => {
  assert.deepEqual(readAmount("1000000", "expense"), { amount: 1_000_000 });
  assert.match(readAmount("1000000,01", "expense").error!, /at most 1000000\./);
});

test("only savings accepts a negative amount", () => {
  for (const mode of MODES) {
    const result = readAmount("-12,50", mode);
    if (mode === "savings") assert.deepEqual(result, { amount: -12.5 });
    else assert.match(result.error!, /at least 0,01/);
  }
});

test("an amount that the user did not touch keeps its exact stored value", () => {
  for (const mode of MODES) {
    for (const stored of [12.345, 0, 0.001, -5, 2_000_000]) assert.deepEqual(readEditedAmount(String(stored), stored, mode), { amount: stored });
    assert.deepEqual(readEditedAmount("12,345", 12.345, mode), { amount: 12.345 });
  }
});

test("a changed amount in the edit sheet has the rules of the entry form", () => {
  for (const mode of MODES) {
    assert.deepEqual(readEditedAmount("12,505", 12.345, mode), { amount: 12.51 });
    for (const text of ["", " ", "0", "0,001", "abc"]) assert.equal(readEditedAmount(text, 5, mode).error, readAmount(text, mode).error);
    assert.match(readEditedAmount("", 0, mode).error!, /^Enter an amount/); // a cleared field is not the stored 0
  }
  assert.deepEqual(readEditedAmount("-5", 5, "savings"), { amount: -5 });
});

test("a save clears the saved text and keeps text typed after it started", () => {
  const saved = { amount: "12", text: "Lunch", category: "Food", date: "2026-11-05", subcategory: "Bakery", notes: "a" };
  const empty = { ...EMPTY_DRAFTS.expense, amountError: undefined, date: undefined, subcategory: undefined, notes: undefined, currency: undefined };
  assert.deepEqual(clearSaved(saved, saved), empty);
  assert.deepEqual(clearSaved({ ...saved, text: "Taxi" }, saved), { ...empty, text: "Taxi" });
  assert.deepEqual(clearSaved({ ...saved, date: "2026-11-06" }, saved), { ...empty, date: "2026-11-06" });
  assert.equal(clearSaved({ ...saved, currency: "USD" }, { ...saved, currency: "USD" }).currency, "USD");
  assert.deepEqual(clearSaved({ ...saved, notes: "b" }, saved), { ...empty, notes: "b" });
  assert.deepEqual(clearSaved({ ...saved, category: "Travel" }, saved), { ...empty, category: "Travel", subcategory: "Bakery" });
});

test("a new expense gets today only in the month of today; in another month the user must choose", () => {
  assert.equal(entryDay(undefined, "2026-12", "2026-12-29"), "2026-12-29");
  assert.equal(entryDay(undefined, "2026-11", "2026-12-29"), undefined);
  assert.equal(entryDay(undefined, "2025-12", "2026-12-29"), undefined);
  assert.equal(entryDay("2026-11-05", "2026-11", "2026-12-29"), "2026-11-05");
  assert.equal(entryDay("2026-11-05", "2026-12", "2026-12-29"), "2026-11-05"); // the choice stays when the month changes
});
