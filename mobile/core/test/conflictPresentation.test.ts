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

test("an amount is shown with its currency, and with its value in EUR", () => {
  assert.deepEqual(formatConflictFields({ notes: "Phone", amount: 12.5, currency: "RSD", amount_eur: 0.11 }, onPc), [
    { name: "Amount", device: "12.50 RSD (0.11 EUR)", server: "12.50 EUR" },
    { name: "Notes", device: "Phone", server: "PC note" },
  ]);
  // A phone that sends no currency means the one of the entry on the PC.
  assert.deepEqual(formatConflictFields({ amount: 15 }, { amount: 12.5, currency: "RSD" }), [
    { name: "Amount", device: "15.00 RSD", server: "12.50 RSD" },
  ]);
  // Only the calculated value differs: it is not hidden.
  assert.deepEqual(formatConflictFields({ amount: 1500, currency: "RSD", amount_eur: 13 }, { amount: 1500, currency: "RSD", amount_eur: 12.8 }), [
    { name: "Amount", device: "1500.00 RSD (13.00 EUR)", server: "1500.00 RSD (12.80 EUR)" },
  ]);
  // A difference that two decimals do not show.
  assert.deepEqual(formatConflictFields({ amount: 12.501 }, onPc), [{ name: "Amount", device: "12.501 EUR", server: "12.50 EUR" }]);
  // A currency without an amount.
  assert.deepEqual(formatConflictFields({ currency: "RSD" }, onPc), [{ name: "Currency", device: "RSD", server: "EUR" }]);
});

test("the numbers that the PC converts with the new currency keep their unit", () => {
  // The phone edits an income in EUR, so the PC adds the converted budget and rate to what it sent.
  assert.deepEqual(formatConflictFields(
    { actual: 105, currency: "EUR", actual_eur: 105, budgeted: 100, budgeted_eur: 100, rate: 5 },
    { actual: 11700, currency: "RSD", actual_eur: 100, budgeted: 11700, budgeted_eur: 100, rate: 585 },
  ), [
    { name: "Amount", device: "105.00 EUR", server: "11700.00 RSD (100.00 EUR)" },
    { name: "Budgeted", device: "100.00 EUR", server: "11700.00 RSD (100.00 EUR)" },
    { name: "Hourly rate", device: "5.00 EUR", server: "585.00 RSD" },
  ]);
  const fee = (type: string) => formatConflictFields({ early_repayment_surcharge_value: 2 }, { early_repayment_surcharge_value: 3, early_repayment_surcharge_type: type, currency: "EUR" });
  assert.deepEqual(fee("fixed"), [{ name: "Early repayment fee", device: "2.00 EUR", server: "3.00 EUR" }]);
  assert.deepEqual(fee("percent"), [{ name: "Early repayment fee", device: "2", server: "3" }]);
});

test("a new day of an expense in another currency says that its value in EUR can change", () => {
  const note = (device: Record<string, unknown>, currency: string) => describe(device, { ...onPc, currency }).note;
  assert.match(note({ date: "2026-02-02" }, "RSD") ?? "", /value in EUR can change too/);
  assert.equal(note({ date: "2026-02-02" }, "EUR"), null);
  assert.equal(note({ notes: "Phone" }, "RSD"), null);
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

test("the card names the entry as the phone shows it", () => {
  const ledger: Ledger = { ...empty, expenses: [{ id: "e1", amountEur: 12.5, currency: "EUR", category: "Groceries", description: "Lunch", createdAt: "2026-01-10" }] };
  const card = describe({ notes: "Phone note" }, { ...onPc, description: "Older text" }, "expenses", ledger);
  assert.equal(card.text, "Expense €12.50 · Groceries · Lunch · 2026-01-10 was changed on the phone and on the PC. Choose the version to keep.");
  assert.equal(card.note, null);
  assert.deepEqual(card.fields, [{ name: "Notes", device: "Phone note", server: "PC note" }]);
});

test("an entry that was deleted on one side or on both reads clearly", () => {
  const entry = "Expense €12.50 · Groceries · Lunch · 2026-01-10";
  const deleted = { is_deleted: true, deleted_at: "2026-12-29T10:00:00" };

  // The phone removed its row, so the name comes from the version of the PC.
  assert.deepEqual(describe({ amount: 15, currency: "EUR", amount_eur: 15 }, { ...onPc, ...deleted }), {
    text: `${entry} was changed on the phone and deleted on the PC.`,
    note: "It stays deleted with either choice.",
    fields: [{ name: "Amount", device: "15.00 EUR", server: "12.50 EUR" }], more: 0,
  });
  assert.deepEqual(describe({ ...deleted, notes: "older edit" }, onPc), {
    text: `${entry} was deleted on the phone and changed on the PC. Choose the version to keep.`,
    note: null, fields: [{ name: "Deleted", device: "Yes", server: "No" }], more: 0,
  });
  assert.deepEqual(describe(deleted, { ...onPc, is_deleted: true, deleted_at: "2026-12-30T10:00:00" }), {
    text: `${entry} was deleted on the phone and on the PC.`,
    note: "It stays deleted with either choice.", fields: [], more: 0,
  });
  // The PC restored it later, and the phone got it again.
  const restored: Ledger = { ...empty, expenses: [{ id: "e1", amountEur: 12.5, currency: "EUR", category: "Groceries", description: "Lunch", createdAt: "2026-01-10" }] };
  const card = describe({ notes: "Phone note" }, { ...onPc, ...deleted }, "expenses", restored);
  assert.equal(card.text, `${entry} was changed on the phone and on the PC. Choose the version to keep.`);
  assert.equal(card.note, null);
  // Every entry type of the phone has a name, and loans and assets have only deleted_at.
  const day = { date: "2026-01-10", currency: "EUR" };
  for (const [table, row, name] of [
    ["income", { ...day, ...deleted, source: "Job", actual_eur: 5 }, "Income €5.00 · Job · 2026-01-10"],
    ["savings", { ...day, ...deleted, goal_name: "Car", deposited_eur: 5 }, "Savings move €5.00 · Car · 2026-01-10"],
    ["savings_accounts", { ...deleted, goal_name: "Car", amount_eur: 5 }, "Term account €5.00 · Car"],
    ["loans", { name: "Car", principal_eur: 5, deleted_at: deleted.deleted_at }, "Loan €5.00 · Car"],
    ["holdings", { symbol: "ABC", cost_eur: 5, deleted_at: deleted.deleted_at }, "Asset €5.00 · ABC"],
  ] as const) {
    const gone = describe({ x_mood: "good" }, row, table);
    assert.deepEqual([gone.text, gone.note], [`${name} was changed on the phone and deleted on the PC.`, "It stays deleted with either choice."]);
  }
  // The phone sends the name with a deletion.
  assert.deepEqual(describe({ name: "Car", deleted_at: "2026-12-29T10:00:00" }, { name: "Car", principal: 900, principal_eur: 900, currency: "EUR", deleted_at: null }, "loans"), {
    text: "Loan €900.00 · Car was deleted on the phone and changed on the PC. Choose the version to keep.",
    note: null, fields: [{ name: "Deleted", device: "Yes", server: "No" }], more: 0,
  });
});
