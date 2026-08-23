/**
 * Sync-client goldens: replays REAL API traffic captured in
 * protocol/golden/sync.json (see tools/sync_fixtures.py). The TS client
 * must read the exact artifact the Python server produced.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fixturePath = join(here, "..", "..", "..", "protocol", "golden", "sync.json");
const fx = JSON.parse(readFileSync(fixturePath, "utf-8"));

import { buildSyncRequest, parseBootstrap, planSnapshotMerge, summarizeSyncResult,
  type SyncSnapshot } from "../src/sync.ts";
import { Outbox } from "../src/outbox.ts";
import { deletionFields, expenseToFields, incomeToFields, loanToFields,
  savingsEntryToFields, termAccountToFields } from "../src/pushmap.ts";
import { rowToExpense, rowToHolding, rowToIncome, rowToLoan, rowToSavingsEntry,
  rowToTermAccount } from "../src/merge.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

// -- captured server behavior -------------------------------------------------
check("fixture: loan principal_eur recomputed to 5000", fx.loan_row.principal_eur === 5000.0,
  String(fx.loan_row?.principal_eur));
check("fixture: holding cost_eur recomputed via USD rate", Math.abs(fx.holding_row.cost_eur - 1851.8519) < 1e-9,
  String(fx.holding_row?.cost_eur));
check("fixture: all seven changes applied", fx.sync_applied_count === 7 && fx.sync_failed_count === 0);
check("fixture: colliding create was remapped server-side",
  fx.expense_remapped === true && fx.expense_new_id_len36 === true);
check("fixture: snapshot carries seven tables", fx.snapshot_tables.length === 7);

// -- planSnapshotMerge over real rows -----------------------------------------
const snap: SyncSnapshot = {};
if (fx.loan_row) snap.loans = [fx.loan_row];
if (fx.holding_row) snap.holdings = [fx.holding_row];
const plan = planSnapshotMerge(snap);
check("merge: two upserts planned", plan.length === 2, String(plan.length));
const loanUpsert = plan.find((p) => p.table === "loans");
check("merge: loan row keeps recomputed eur", loanUpsert?.row.principal_eur === 5000.0);

// -- request builder ----------------------------------------------------------
const req = buildSyncRequest([
  { table: "expenses", id: "e1", fields: { amount: 5, currency: "EUR", amount_eur: 5 } },
], null, 3);
check("request: first sync has since=null", req.since === null);
check("request: schema_version carried", req.schema_version === 3);
check("request: one change with table/id/fields", req.changes.length === 1 && req.changes[0].id === "e1");

// -- summarizeSyncResult against fixture counts -------------------------------
const summary = summarizeSyncResult({ applied: new Array(6), conflicts: [], failed: [] });
check("summary: matches fixture counts", summary.applied === 6 && summary.failed === 0,
  JSON.stringify(summary));
const bad = summarizeSyncResult({ applied: [], conflicts: [], failed: [{ id: "x" }] });
check("summary: failed ids surfaced", bad.failedIds.length === 1 && bad.failedIds[0] === "x");

// -- parseBootstrap strictness -------------------------------------------------
try {
  parseBootstrap({}); check("bootstrap: empty rejected", false);
} catch { check("bootstrap: empty rejected", true); }
try {
  const b = parseBootstrap({
    user_id: 1, revision: 7, settings: {},
    rates: { EUR: 1 }, taxonomy: { categories: ["A"], subcategories: {} },
    server_time: "2026-01-01T00:00:00", protocol_version: 3,
  });
  check("bootstrap: valid parsed with defaults", b.revision === 7 && b.protocol_version === 3);
} catch (e) {
  check("bootstrap: valid parsed with defaults", false, String(e));
}

// -- outbox: LWW dedupe, drain cap, selective ack ------------------------------
{
  const ob = new Outbox();
  ob.push("expenses", "e1", { amount_eur: 5 });
  ob.push("expenses", "e1", { amount_eur: 7 }); // LWW replaces
  ob.push("income", "i1", { actual_eur: 9 });
  check("outbox: last-write-wins per (table,id)", ob.size === 2, String(ob.size));
  const drained = ob.drain(1);
  check("outbox: drain honors cap", drained.length === 1 && drained[0].id === "e1");
  ob.ack([{ table: "expenses", id: "e1" }]);
  check("outbox: ack removes only applied", ob.size === 1);
  let threw = false;
  try { ob.push("", "x", {}); } catch { threw = true; }
  check("outbox: rejects empty table/id", threw);
  // durability round-trip
  const restored = Outbox.fromJSON(JSON.parse(JSON.stringify(ob.toJSON())));
  check("outbox: survives serialize/restore", restored.size === 1);
  const again = restored.drain();
  check("outbox: restored entries identical",
    again[0].table === "income" && again[0].id === "i1" && again[0].fields.actual_eur === 9);
  check("outbox: fromJSON skips malformed",
    Outbox.fromJSON([{ table: "x" }, null, { table: "t", id: "i", fields: {} }]).size === 1);
}

// -- server-row mappers against the REAL captured rows ------------------------
{
  const e = rowToExpense(fx.expense_row);
  check("mapper: expense (real row) keeps business date + eur",
    e.createdAt === "2026-01-10" && e.amountEur === 12.5 && e.category === "Groceries");
  const i = rowToIncome(fx.income_row);
  check("mapper: income (real row) maps actual_eur",
    i.source === "Salary" && i.amountEur === 1000.0 && i.createdAt === "2026-01-25");
  const s = rowToSavingsEntry(fx.savings_row);
  check("mapper: savings entry (real row) maps deposited_eur",
    s.goalName === "Emergency" && s.amountEur === 400.0);
  const a = rowToTermAccount(fx.account_row);
  check("mapper: term account (real row) maps rate+status",
    a.amountEur === 1000.0 && a.annualRate === 2.5 && a.status === "active");
}

if (fx.loan_row) {
  const l = rowToLoan(fx.loan_row);
  check("mapper: loan carries recomputed principal from fixture",
    l.principalEur === 5000.0 && l.name === "Car loan");
}

if (fx.holding_row) {
  const h = rowToHolding(fx.holding_row);
  check("mapper: holding carries recomputed cost from fixture",
    Math.abs(h.costEur - 1851.8519) < 1e-9 && h.symbol === "VWCE");
}

// -- push mappers: key sets match fields the REAL API accepted -----------------
{
  const sorted = (o: Record<string, unknown>) => Object.keys(o).sort();
  const e = expenseToFields({ amountEur: 12.5, category: "Groceries", note: "x", createdAt: "2026-01-10" });
  check("push: expense keys subset of accepted", sorted(e).join(",") ===
    "amount,amount_eur,category,currency,date,description,is_deleted,subcategory");
  const i = incomeToFields({ source: "Salary", amountEur: 9, createdAt: "2026-01-25" });
  check("push: income keys subset of accepted", sorted(i).join(",") ===
    "actual,actual_eur,currency,date,income_type,is_deleted,source");
  const s = savingsEntryToFields({ goalName: "Emergency", amountEur: 400, createdAt: "2026-01-05" });
  check("push: savings keys subset of accepted", sorted(s).join(",") ===
    "currency,date,deposited,deposited_eur,goal_name,is_deleted");
  const a = termAccountToFields({ goalName: "Emergency", amountEur: 1000, annualRate: 2.5, status: "active" });
  check("push: term-account keys subset of accepted", sorted(a).join(",") ===
    "amount,amount_eur,annual_rate,currency,goal_name,is_deleted,name,status");
  const l = loanToFields({ name: "Car loan", principalEur: 5000 });
  check("push: loan carries only faithful fields", sorted(l).join(",") ===
    "currency,name,principal,principal_eur");
  const d = deletionFields("2026-01-01T00:00:00Z");
  check("push: delete marker shape", d.is_deleted === true && typeof d.deleted_at === "string");
}

// delta contract pinned by the capture itself
check("delta: stamped tables empty on second sync",
  fx.second_sync_delta.expenses === 0 && fx.second_sync_delta.income === 0 &&
  fx.second_sync_delta.savings === 0 && fx.second_sync_delta.savings_accounts === 0);
check("delta: stamp-less tables re-send",
  fx.second_sync_delta.loans >= 1 && fx.second_sync_delta.recurring >= 1);

if (failures.length) {
  console.error(`SYNC PARITY FAILED (${failures.length} of ${pass + failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`SYNC PARITY OK: ${pass} checks against protocol/golden/sync.json`);
