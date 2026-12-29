/** What the Ask screen of the phone shows for each reply of the PC (NJO-104). */
import assert from "node:assert/strict";
import test from "node:test";

import { askResult, SUGGESTIONS } from "../../src/askText.ts";
import { askQuestion, type AskOutcome } from "../../src/syncClient.ts";
import { fastRoute } from "../src/ask.ts";

const reply = (over: Partial<AskOutcome>): AskOutcome =>
  ({ answer: null, error: null, proposal: null, requiresLocalModel: false, toolCalls: [], ...over });
const from = (tool: string, answer: string, result: Record<string, unknown>, provenance: Record<string, unknown> = {}) =>
  askResult(reply({ answer, toolCalls: [{ tool, result: { ...result, _provenance: { period: null, previous_period: null, filters: {}, ...provenance } } }] }));

async function asking(answer: () => Promise<Response>, timeoutMs?: number) {
  const original = globalThis.fetch;
  const urls: string[] = [];
  globalThis.fetch = (async (url: string) => { urls.push(url); return answer(); }) as typeof fetch;
  try { return { outcome: await askQuestion("http://pc:8502", "secret-token", "How much did I spend?", timeoutMs), error: "", urls }; }
  catch (error) { return { outcome: null, error: (error as Error).message, urls }; }
  finally { globalThis.fetch = original; }
}

test("the PC answers every suggestion without an AI model", () => {
  for (const question of SUGGESTIONS) assert.ok(fastRoute(question), question);
});

test("an answer has its source and period, and no technical names", () => {
  assert.deepEqual(from("aggregate_spending", "Total €119.00 [aggregate_spending]. Groceries €119.00", { year: 2026, month: 11 },
    { period: "2026-11-01..2026-11-30", filters: { category: "Groceries" } }), {
    title: "Answer", text: "Total €119.00. Groceries €119.00", sources: ["Monthly spending, Groceries, November 2026"],
  });
  assert.deepEqual(from("category_breakdown", "x", { year: 2026, month: 3 }).sources, ["Spending by category, March 2026"]);
  assert.deepEqual(from("cashflow_summary", "x", { month: "2026-12" }).sources, ["Income and spending, December 2026"]);
  assert.deepEqual(from("search_transactions", "x", {}, { filters: { query: "Lidl" } }).sources, ["Matching transactions, Lidl, all months"]);
  assert.deepEqual(from("spending_series", "x", {}, { period: "2026-01-01..2026-12-01" }).sources, ["Spending by month, January 2026 to December 2026"]);
  assert.deepEqual(from("a_new_tool", "x", {}).sources, ["a_new_tool"]);
});

test("a comparison names both periods, and its last day is inside the period", () => {
  assert.deepEqual(from("compare_periods", "x", {}, { period: "2026-12-01..2027-01-01", previous_period: "2026-11-01..2026-12-01" }).sources,
    ["Period comparison, December 2026 against November 2026"]);
  assert.deepEqual(from("compare_periods", "x", {}, { period: "2026-01-01..2027-01-01", previous_period: "2025-01-01..2026-01-01" }).sources,
    ["Period comparison, Thu, 1 January 2026 to Thu, 31 December 2026 against Wed, 1 January 2025 to Wed, 31 December 2025"]);
});

test("raw data of an older PC is not shown", () => {
  const { title, text, sources } = from("budget_runway", 'Based on your data (budget_runway): {"days_remaining": 0', {});
  assert.equal(title, "No answer in words");
  assert.doesNotMatch(text, /[{}]/);
  assert.deepEqual(sources, ["Budget runway"]);
});

test("a question that needs a model, and an error of the PC", () => {
  const { title, text } = askResult(reply({ requiresLocalModel: true }));
  assert.equal(title, "No answer on the phone");
  assert.match(text, /use Ask on the PC/);
  assert.deepEqual(askResult(reply({ error: "Empty question." })), { title: "The PC could not answer", text: "Empty question.", sources: [] });
});

test("a budget request leads to the PC and says that nothing was changed", () => {
  const proposal = { type: "budget_change", category: "Groceries", amount_eur: 1350, current_eur: 300, year: 2026, month: 12, revision: "r" };
  assert.deepEqual(askResult(reply({ answer: "Proposed change — confirm to apply.", proposal })), {
    title: "Nothing was changed", sources: [],
    text: "The phone can only ask questions. To set the Groceries budget to €1,350.00 for December 2026 (now €300.00), use the PC: Plan, then Budgets.",
  });
  // The PC asks for a clear amount or month. The phone does not start that dialog.
  assert.match(askResult(reply({ answer: "I could not read the amount with certainty." })).text, /To change a budget, use the PC/);
});

test("offline, timeout, expired pairing and an error of the PC each have a text, without the token", async () => {
  const envelope = (status: number, code: string, message: string) => async () => Response.json({ error: { code, message, details: null } }, { status });
  const cases: Array<[Awaited<ReturnType<typeof asking>>, RegExp]> = [
    [await asking(async () => { throw new TypeError("Network request failed"); }), /^Cannot reach the PC at http:\/\/pc:8502/],
    [await asking(() => new Promise(() => {}), 20), /^The PC gave no answer in 0.02 seconds/],
    [await asking(envelope(401, "UNAUTHORIZED", "Invalid or expired token")), /Pair it again with a new QR code/],
    [await asking(envelope(500, "INTERNAL_ERROR", "Internal server error")), /^The PC could not answer this question \(500/],
  ];
  for (const [{ error, outcome, urls }, expected] of cases) {
    assert.equal(outcome, null);
    assert.match(error, expected);
    assert.doesNotMatch(error, /secret-token/);
    assert.deepEqual(urls, ["http://pc:8502/api/v2/ask"]);
  }
});
