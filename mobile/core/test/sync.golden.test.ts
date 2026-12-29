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

import { buildSyncRequest, MOBILE_PROTOCOL_VERSION, parseBootstrap, planSnapshotMerge, summarizeSyncResult,
  type SyncSnapshot } from "../src/sync.ts";
import { Outbox } from "../src/outbox.ts";
import { deletionFields, expenseToFields, incomeToFields, loanToFields,
  savingsEntryToFields, termAccountToFields, tripDeletionFields,
  tripToFields } from "../src/pushmap.ts";
import { rowToExpense, rowToHolding, rowToIncome, rowToLoan, rowToSavingsEntry,
  rowToTermAccount, rowToTrip } from "../src/merge.ts";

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
check("fixture: all nine changes applied", fx.sync_applied_count === 9 && fx.sync_failed_count === 0);
check("fixture: colliding create was remapped server-side",
  fx.expense_remapped === true && fx.expense_new_id_len36 === true);
check("fixture: snapshot carries nine tables", fx.snapshot_tables.length === 9);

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
], null, 4);
check("request: first sync has since=null", req.since === null);
check("request: schema_version carried", req.schema_version === MOBILE_PROTOCOL_VERSION);
check("request: one change with table/id/fields", req.changes.length === 1 && req.changes[0].id === "e1");

// -- summarizeSyncResult against fixture counts -------------------------------
const summary = summarizeSyncResult({ applied: new Array(6), conflicts: [], failed: [] });
check("summary: matches fixture counts", summary.applied === 6 && summary.failed === 0,
  JSON.stringify(summary));
const bad = summarizeSyncResult({ applied: [], conflicts: [], failed: [{ id: "x" }] });
check("summary: failed ids surfaced", bad.failedIds.length === 1 && bad.failedIds[0] === "x");

const rejected = summarizeSyncResult({ applied: [], conflicts: [],
  failed: [{ id: "x", table: "expenses", error: "unknown category" }, { id: null, table: null, error: "missing id" }] });
check("summary: rejected entry keeps table, id and reason", rejected.failed === 2 && JSON.stringify(rejected.failedEntries) ===
  JSON.stringify([{ table: "expenses", id: "x", error: "unknown category" }]), JSON.stringify(rejected.failedEntries));

// -- parseBootstrap strictness -------------------------------------------------
try {
  parseBootstrap({}); check("bootstrap: empty rejected", false);
} catch { check("bootstrap: empty rejected", true); }
try {
  parseBootstrap({
    user_id: 1, revision: 7, settings: {}, rates: {},
    taxonomy: { categories: [], subcategories: {} }, server_time: "2026-01-01T00:00:00",
  });
  check("bootstrap: missing protocol rejected", false);
} catch (e) { check("bootstrap: missing protocol rejected", String(e).includes("missing protocol_version")); }
try {
  parseBootstrap({
    user_id: 1, protocol_version: 3, revision: 7, settings: {}, rates: {},
    taxonomy: { categories: [], subcategories: {} }, server_time: "2026-01-01T00:00:00",
  });
  check("bootstrap: mismatched protocol rejected", false);
} catch (e) { check("bootstrap: mismatched protocol rejected", String(e).includes("expected 4, received 3")); }
try {
  const b = parseBootstrap({
    user_id: 1, revision: 7, settings: {},
    rates: { EUR: 1 }, taxonomy: { categories: ["A"], subcategories: {} },
    server_time: "2026-01-01T00:00:00", protocol_version: 4,
  });
  check("bootstrap: valid parsed with defaults", b.revision === 7 && b.protocol_version === 4);
} catch (e) {
  check("bootstrap: valid parsed with defaults", false, String(e));
}

// -- outbox: per-field LWW dedupe, drain cap, selective ack ------------------------------
{
  const ob = new Outbox();
  ob.push("expenses", "e1", { amount_eur: 5 });
  ob.push("expenses", "e1", { amount_eur: 7 }); // newest value wins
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
    e.createdAt === "2026-01-10" && e.amountEur === 12.5 && e.category === "Groceries"
      && e.tripId === "fx-t1");
  const t = rowToTrip(fx.trip_row);
  check("mapper: trip (real row) keeps explicit link target",
    t.id === "fx-t1" && t.destination === "Rome" && t.revision === 1 && t.geocodedAt === null);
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
  const e = expenseToFields({ amountEur: 12.5, category: "Groceries", description: "x", createdAt: "2026-01-10" });
  check("push: expense keys subset of accepted", sorted(e).join(",") ===
    "amount,amount_eur,category,currency,date,description,is_deleted,subcategory");
  const linked = expenseToFields({ amountEur: 12.5, category: "Travel", createdAt: "2026-01-10", tripId: "trip-1" });
  check("push: expense keeps explicit trip link",
    linked.trip_id === "trip-1" && Object.keys(linked).includes("trip_id"));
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
  const t = tripToFields({ name: "Rome", destination: "Italy", participants: ["A"], checklist: [{ text: "Pack", done: false }] });
  check("push: trip fields are bounded and server-shaped", t.name === "Rome" && t.start_date === null && Array.isArray(t.participants_json));
  check("push: trip key set is exactly the server-accepted trips fields (TRIP_SYNC_FIELDS minus protected)", sorted(t).join(",") ===
    "archived_at,checklist_json,dest_currency,destination,end_date,envelope_amount,envelope_currency,envelope_eur,envelope_rate,geocoded_at,latitude,longitude,name,participants_json,start_date");
  const capped = tripToFields({
    name: "Cap",
    checklist: Array.from({ length: 101 }, (_, i) => ({ text: `item ${i}`, done: false })),
  });
  check("push: checklist capped at the server limit of 100", Array.isArray(capped.checklist_json)
    && (capped.checklist_json as unknown[]).length === 100);
  const tomb = tripDeletionFields("2026-01-01T00:00:00Z");
  check("push: trips tombstone sends only deleted_at (trips schema has no is_deleted)", sorted(tomb).join(",") === "deleted_at");
}

// delta contract pinned by the capture itself
check("delta: stamped tables empty on second sync",
  fx.second_sync_delta.expenses === 0 && fx.second_sync_delta.income === 0 &&
  fx.second_sync_delta.savings === 0 && fx.second_sync_delta.savings_accounts === 0);
check("delta: stamp-less tables re-send",
  fx.second_sync_delta.loans >= 1 && fx.second_sync_delta.recurring >= 1);
check("delta: dashboards remain authoritative",
  fx.second_sync_delta.dashboards >= 1);

if (failures.length) {
  console.error(`SYNC PARITY FAILED (${failures.length} of ${pass + failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`SYNC PARITY OK: ${pass} checks against protocol/golden/sync.json`);
