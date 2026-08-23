/** Recurring board goldens: protocol/golden/recurring.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/recurring.json"), "utf-8"));

import { dueDateFor, filterStartedTemplates, recurringDueStatus, unloggedRecurringTemplates, type ExpenseRowRec, type RecurringTemplate } from "../src/recurring.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

const templates: RecurringTemplate[] = [
  { id: "r1", description: "Rent", amount_eur: 900, active: true, start_month: "", due_day: 1 },
  { id: "r2", description: "Netflix", amount_eur: 12, active: true, start_month: "", due_day: 20 },
  { id: "r3", description: "Power", amount_eur: 80, active: true, start_month: "", due_day: null },
  { id: "r4", description: "Gym", amount_eur: 30, active: true, start_month: "2026-09-01", due_day: 5 },
  { id: "r5", description: "Car", amount_eur: 60, active: false, start_month: "", due_day: 10 },
  { id: "r6", description: "Mobile", amount_eur: 25, active: true, start_month: "", due_day: 31 },
];
const expenses: ExpenseRowRec[] = [
  { date: "2026-06-01", rec_template_id: "r1", description: "Rent", amount_eur: 900, recurring: true },
  { date: "2026-06-03", rec_template_id: null, description: "netflix", amount_eur: 12, recurring: true },
  { date: "2026-06-04", rec_template_id: null, description: "Power", amount_eur: 80, recurring: false },
  { date: "2025-06-05", rec_template_id: "r6", description: "Mobile", amount_eur: 25, recurring: true },
];

const got = unloggedRecurringTemplates(templates, expenses, 2026, 6).sort();
check("unlogged ids", JSON.stringify(got) === JSON.stringify([...fx.unlogged_ids].sort()), JSON.stringify(got));
const started = filterStartedTemplates(templates.filter((t) => t.active === true), 2026, 6).map((t) => t.id).sort();
check("started ids (future gated)", JSON.stringify(started) === JSON.stringify([...fx.started_ids].sort()), JSON.stringify(started));

// due-status cases replayed with explicit inputs mirroring the generator:
const ddInputs: Array<[number | null, string]> = [[1, ""], [15, ""], [31, ""], [0, ""], [null, ""]];
ddInputs.forEach(([dd], i) => {
  const c = fx.due_cases[i] as { due_day: number | null; status: string; clamped_iso: string | null };
  const done = dd !== null && dd > 0 ? false : dd === 0;
  const label = recurringDueStatus(done, dd, fx.today);
  check("due case " + i + " dd=" + String(dd) + " -> " + c.status, label === c.status, label);
  if (c.clamped_iso) {
    const d = dueDateFor(dd as number, 2026, 6);
    const iso = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    check("clamped " + i, iso === c.clamped_iso, iso);
  }
});

check("done wins over due day", recurringDueStatus(true, 20, fx.today) === "paid this month");
check("no due day label", recurringDueStatus(false, null, fx.today) === "no due day");

if (failures.length) {
  console.error("RECURRING PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("RECURRING PARITY OK: " + pass + " checks");
