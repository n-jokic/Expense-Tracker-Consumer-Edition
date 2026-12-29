/** Phone edits push only what changed (payloads shared with tests/test_mobile_edits.py). */
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import test from "node:test";

import { rowToExpense, rowToIncome, rowToLoan, rowToSavingsEntry, rowToTermAccount } from "../src/merge.ts";
import { Outbox } from "../src/outbox.ts";
import { changedFields, deletionFields, expenseToFields, incomeToFields, loanToFields,
  savingsEntryToFields, termAccountToFields } from "../src/pushmap.ts";

const { cases } = JSON.parse(readFileSync(
  new URL("../../../protocol/golden/mobile_edits.json", import.meta.url), "utf8"));
const mappers: Record<string, [(row: any) => any, (record: any) => Record<string, unknown>]> = {
  expenses: [rowToExpense, expenseToFields],
  income: [rowToIncome, incomeToFields],
  savings: [rowToSavingsEntry, savingsEntryToFields],
  savings_accounts: [rowToTermAccount, termAccountToFields],
  loans: [rowToLoan, loanToFields],
};

for (const c of cases) {
  test(`edit payload: ${c.name}`, () => {
    const [fromRow, toFields] = mappers[c.table];
    const before = fromRow({ id: "r1", ...c.row });
    assert.deepEqual(changedFields(c.table, toFields(before), toFields({ ...before, ...c.edit })), c.fields);
    assert.deepEqual(changedFields(c.table, toFields(before), toFields(before)), {});
  });
}

test("offline create, edits and restart keep one entry with every field", () => {
  const created = { amountEur: 10, category: "Groceries", description: "a", createdAt: "2026-01-10", tripId: "t1" };
  const noted = { ...created, description: "b" };
  const repriced = { ...noted, amountEur: 12 };
  let outbox = new Outbox();
  outbox.push("expenses", "e1", expenseToFields(created));
  outbox.push("expenses", "e1", changedFields("expenses", expenseToFields(created), expenseToFields(noted)));
  outbox = Outbox.fromJSON(JSON.parse(JSON.stringify(outbox.toJSON())));
  outbox.push("expenses", "e1", changedFields("expenses", expenseToFields(noted), expenseToFields(repriced)));

  assert.equal(outbox.size, 1);
  assert.deepEqual(outbox.drain()[0].fields, expenseToFields(repriced));

  outbox.push("expenses", "e1", deletionFields("2026-01-11T00:00:00Z"));
  assert.equal(outbox.drain()[0].fields.is_deleted, true);
});
