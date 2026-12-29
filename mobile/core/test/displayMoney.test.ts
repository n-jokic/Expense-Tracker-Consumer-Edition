import assert from "node:assert/strict";
import test from "node:test";

import { displayMoney } from "../src/displayMoney.ts";
import { describeChange } from "../../src/syncText.ts";

const TODAY = "2026-12-29";
const pc = (currency: unknown, rates: Record<string, unknown>, updated: unknown = "2026-12-28T08:00:00") =>
  displayMoney({ settings: { default_currency: currency, rates_updated_at: updated }, rates: rates as Record<string, number> }, TODAY);

// The expected texts are those of the PC (desktop_ui/src/app/money.test.tsx), with the longer minus.
test("amounts have the format of the PC", () => {
  const eur = pc("EUR", { EUR: 1 }).money;
  assert.deepEqual([1234.5, -5, -0.001, 0, 1_000_000, 1.005, -1e-9].map(eur),
    ["€1,234.50", "−€5.00", "€0.00", "€0.00", "€1,000,000.00", "€1.01", "€0.00"]);
  const rsd = pc("RSD", { EUR: 1, RSD: 117.2 }).money;
  assert.deepEqual([10, -10, 0, -0.001, 1_000_000].map(rsd), ["1,172 din", "−1,172 din", "0 din", "0 din", "117,200,000 din"]);
  const usd = pc("USD", { EUR: 1, USD: 1.1 }).money;
  assert.deepEqual([1000, 0.5, 999.999].map(usd), ["$1,100.00", "$0.55", "$1,100.00"]);
  assert.equal(pc("CHF", { CHF: 0.94 }).money(100), "CHF94.00");
});

test("before pairing, and with EUR on the PC, there is nothing to convert or to warn about", () => {
  for (const shown of [displayMoney(null, TODAY), pc("EUR", {}, null), pc(null, {}, null)]) {
    assert.equal(shown.money(12.5), "€12.50");
    assert.equal(shown.warning, null);
  }
});

test("without a usable rate the amounts are in EUR, and a warning says so", () => {
  for (const rate of [undefined, null, 0, -3, Number.NaN, "bad"]) {
    const shown = pc("RSD", { EUR: 1, RSD: rate });
    assert.equal(shown.currency, "EUR");
    assert.equal(shown.money(10), "€10.00");
    assert.match(shown.warning ?? "", /PC shows RSD, but there is no usable rate/);
  }
});

test("an old rate still converts, with a warning", () => {
  assert.equal(pc("RSD", { RSD: 100 }, "2026-12-22T23:00:00").warning, null); // 7 days
  const old = pc("RSD", { RSD: 100 }, "2026-12-21T08:00:00"); // 8 days
  assert.equal(old.money(10), "1,000 din");
  assert.match(old.warning ?? "", /from 2026-12-21, more than 7 days ago/);
  // Never updated from the internet, or an older PC that does not send the day.
  for (const updated of [null, undefined]) {
    const shown = displayMoney({ settings: { default_currency: "RSD", rates_updated_at: updated }, rates: { RSD: 100 } }, TODAY);
    assert.equal(shown.money(10), "1,000 din");
    assert.match(shown.warning ?? "", /no date for the RSD rate/);
  }
});

test("a queued change is shown in the display currency and stays in EUR", () => {
  const change = { table: "expenses", id: "e1", fields: { amount: 12.5, currency: "EUR", amount_eur: 12.5 } };
  const before = structuredClone(change);
  const ledger = { incomes: [], savings: [], accounts: [], loans: [], holdings: [],
    expenses: [{ id: "e1", amountEur: 12.5, currency: "EUR", category: "Food", subcategory: "", description: "Lunch", notes: "", createdAt: "2026-12-29" }] };
  assert.equal(describeChange(change, ledger, pc("RSD", { RSD: 100 }).money).text, "Expense 1,250 din · Food · Lunch · 2026-12-29");
  assert.deepEqual(change, before);
});
