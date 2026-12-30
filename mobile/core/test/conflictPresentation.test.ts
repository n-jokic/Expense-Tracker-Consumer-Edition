import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { describeConflict, formatConflictFields } from "../../src/conflictPresentation.ts";
import type { Ledger } from "../../src/syncText.ts";
import { displayMoney } from "../src/displayMoney.ts";

const golden = JSON.parse(readFileSync(new URL("../../../protocol/golden/sync_matrix.json", import.meta.url), "utf8")) as {
  conflicts: Array<{ device_value: Record<string, unknown>; server_value: Record<string, unknown> }>;
};
/** An expense as the PC records it in a conflict, with all its columns. */
const onPc: Record<string, unknown> = { ...golden.conflicts[0].server_value, description: "Lunch", notes: "PC note" };
const empty: Ledger = { expenses: [], incomes: [], savings: [], accounts: [], loans: [], holdings: [] };
const euro = displayMoney(null, "2026-12-30");
const describe = (device_value: Record<string, unknown> | null, server_value: Record<string, unknown> | null, table_name = "expenses", ledger = empty) =>
  describeConflict({ table_name, record_id: "e1", device_value, server_value }, ledger, euro);

test("one changed amount shows one field, with a readable name and no database columns", () => {
  assert.ok(Object.keys(onPc).length > 20);
  assert.deepEqual(formatConflictFields({ amount: 15, currency: "EUR", amount_eur: 15 }, onPc), [
    { name: "Amount", device: "15.00 EUR", server: "12.50 EUR" },
  ]);
});

test("every field that the phone changed is shown, and the ones that are equal on both sides are not", () => {
  assert.deepEqual(
    formatConflictFields(
      { date: "2026-01-12", category: "Transport", subcategory: "", description: "Bus", notes: "", is_deleted: false },
      onPc,
    ),
    [
      { name: "Category", device: "Transport", server: "Groceries" },
      { name: "Date", device: "Mon, 12 January 2026", server: "Sat, 10 January 2026" },
      { name: "Description", device: "Bus", server: "Lunch" },
      { name: "Notes", device: "(empty)", server: "PC note" },
    ],
  );
});

test("another currency is shown with the amount, also when the number is the same", () => {
  assert.deepEqual(formatConflictFields({ amount: 12.5, currency: "RSD", amount_eur: 0.11 }, onPc), [
    { name: "Amount", device: "12.50 RSD", server: "12.50 EUR" },
  ]);
  // A phone that sends no currency means the one of the entry on the PC.
  assert.deepEqual(formatConflictFields({ amount: 15 }, { amount: 12.5, currency: "RSD" }), [
    { name: "Amount", device: "15.00 RSD", server: "12.50 RSD" },
  ]);
  // Only the calculated value differs: it is not hidden.
  assert.deepEqual(formatConflictFields({ amount: 12.5, currency: "EUR", amount_eur: 13 }, onPc), [
    { name: "Amount (EUR)", device: "13", server: "12.5" },
  ]);
  // A difference that two decimals do not show.
  assert.deepEqual(formatConflictFields({ amount: 12.501 }, onPc)[0], { name: "Amount", device: "12.501 EUR", server: "12.50 EUR" });
});

test("the amounts and names of the other entry types are readable", () => {
  const names = (device: Record<string, unknown>) => formatConflictFields(device, {}).map((field) => field.name);
  assert.deepEqual(names({ source: "Job", actual: 5, currency: "EUR", actual_eur: 5 }), ["Amount", "Source"]);
  assert.deepEqual(names({ goal_name: "Car", deposited: 5, currency: "EUR", deposited_eur: 5 }), ["Amount", "Goal"]);
  assert.deepEqual(names({ name: "Car", principal: 5, currency: "EUR", principal_eur: 5 }), ["Name", "Principal"]);
  assert.deepEqual(names({ symbol: "ABC", cost_total: 5, currency: "EUR", cost_eur: 5 }), ["Cost basis", "Symbol"]);
});

test("a field that this app version does not know is shown too", () => {
  const [conflict] = golden.conflicts;
  assert.deepEqual(formatConflictFields(conflict.device_value, conflict.server_value), [
    { name: "Description", device: "From B", server: "From A" },
    { name: "X tag", device: "{label: B}", server: "{label: A}" },
  ]);
  assert.deepEqual(formatConflictFields({ x_mood: "good" }, onPc), [{ name: "X mood", device: "good", server: "Not present" }]);
});

test("long texts are cut, but the place where they differ stays visible", () => {
  const start = "x".repeat(500);
  const [field] = formatConflictFields({ notes: `${start} phone` }, { notes: `${start} PC` });
  assert.match(field.device, /^….* phone$/);
  assert.match(field.server, /^….* PC$/);
  const [cut] = formatConflictFields({ notes: "x".repeat(500) }, { notes: "short" });
  assert.ok(cut.device.length <= 160 && cut.device.endsWith("…"));
  assert.equal(cut.server, "short");
  assert.equal(formatConflictFields({ nested: { level: { deeper: { deepest: true } } } }, {})[0].device, "{level: {deeper: {deepest: [depth limited]}}}");
});

test("more fields than the card shows are counted, not hidden", () => {
  const device = Object.fromEntries(Array.from({ length: 30 }, (_, i) => [`field_${i}`, i]));
  const card = describe(device, onPc);
  assert.equal(card.fields.length, 20);
  assert.equal(card.more, 10);
});

test("a repeated conflict whose values are now equal says so", () => {
  const card = describe({ amount: 12.5, currency: "EUR", amount_eur: 12.5 }, onPc);
  assert.deepEqual([card.fields, card.note], [[], "The values that the phone sent are the same on the PC."]);
});

test("malformed values do not throw", () => {
  assert.deepEqual(formatConflictFields("not an object", []), []);
  assert.deepEqual(describe(null, null), {
    text: "Expense was changed on the phone and on the PC. Choose the version to keep.", note: "No field values available to compare.", fields: [], more: 0 });
});

test("the card names the entry of the phone, and says that the choice is only about the shown values", () => {
  const ledger: Ledger = { ...empty, expenses: [{ id: "e1", amountEur: 12.5, currency: "EUR", category: "Groceries", description: "Lunch", createdAt: "2026-01-10" }] };
  const card = describe({ notes: "Phone note" }, onPc, "expenses", ledger);
  assert.equal(card.text, "Expense €12.50 · Groceries · Lunch · 2026-01-10 was changed on the phone and on the PC. Choose the version to keep.");
  assert.equal(card.note, "The rest of the entry stays as it is on the PC.");
  assert.deepEqual(card.fields, [{ name: "Notes", device: "Phone note", server: "PC note" }]);
});

test("an entry that was deleted on one side or on both reads clearly", () => {
  const entry = "Expense €12.50 · Groceries · Lunch · 2026-01-10";
  const deleted = { is_deleted: true, deleted_at: "2026-12-29T10:00:00" };

  // The phone removed its row, so the name comes from the version of the PC.
  assert.deepEqual(describe({ amount: 15, currency: "EUR", amount_eur: 15 }, { ...onPc, ...deleted }), {
    text: `${entry} was changed on the phone and deleted on the PC.`,
    note: "It stays deleted with either choice, so tap one to finish.",
    fields: [{ name: "Amount", device: "15.00 EUR", server: "12.50 EUR" }], more: 0,
  });
  assert.deepEqual(describe({ ...deleted, notes: "older edit" }, onPc), {
    text: `${entry} was deleted on the phone and changed on the PC. Choose the version to keep.`,
    note: null, fields: [{ name: "Deleted", device: "Yes", server: "No" }], more: 0,
  });
  assert.deepEqual(describe(deleted, { ...onPc, is_deleted: true, deleted_at: "2026-12-30T10:00:00" }), {
    text: `${entry} was deleted on the phone and on the PC.`,
    note: "It stays deleted with either choice, so tap one to finish.", fields: [], more: 0,
  });
  // The PC restored it later, and the phone got it again.
  const restored: Ledger = { ...empty, expenses: [{ id: "e1", amountEur: 12.5, currency: "EUR", category: "Groceries", description: "Lunch", createdAt: "2026-01-10" }] };
  const card = describe({ notes: "Phone note" }, { ...onPc, ...deleted }, "expenses", restored);
  assert.equal(card.text, `${entry} was changed on the phone and on the PC. Choose the version to keep.`);
  assert.equal(card.note, "The rest of the entry stays as it is on the PC.");
  // Loans have only deleted_at, and the phone sends the name with a deletion.
  assert.deepEqual(describe({ name: "Car", deleted_at: "2026-12-29T10:00:00" }, { name: "Car", principal: 900, principal_eur: 900, currency: "EUR", deleted_at: null }, "loans"), {
    text: "Loan €900.00 · Car was deleted on the phone and changed on the PC. Choose the version to keep.",
    note: null, fields: [{ name: "Deleted", device: "Yes", server: "No" }], more: 0,
  });
});
