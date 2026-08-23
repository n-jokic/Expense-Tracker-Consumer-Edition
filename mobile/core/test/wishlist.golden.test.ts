/** Wishlist funding goldens: protocol/golden/wishlist.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/wishlist.json"), "utf-8"));

import { buyDebitRef, fundingSummary, isSelectableStatus, type GoalRowLike } from "../src/wishlist.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

const goals: GoalRowLike[] = [
  { id: "g1", goal_name: "Laptop", target_eur: 2000, date: "2026-01-15", deposited_eur: 1200, interest_rate: 0 },
  { id: "g2", goal_name: "Laptop", target_eur: 2500, date: "2026-03-01", deposited_eur: 300, interest_rate: 0 },
  { id: "g3", goal_name: "Open", target_eur: null, date: "2026-02-01", deposited_eur: 75.5, interest_rate: 0 },
];
for (const c of fx.cases) {
  const src = c.label === "unallocated" ? "unallocated" :
    c.label === "unknown_source" ? "cash" : "savings_goal";
  const ref = c.label === "goal_with_target" ? "g1" :
    c.label === "goal_no_target" ? "g3" :
    c.label === "vanished" ? "gone" : null;
  const s2 = fundingSummary({ funding_source: src, funding_goal_ref: ref }, goals);
  check(c.label, s2.label === c.summary, JSON.stringify(s2.label));
}

check("selectable wishlist/saving/bought",
  isSelectableStatus("wishlist") === fx.selectable.wishlist &&
  isSelectableStatus("saving") === fx.selectable.saving &&
  isSelectableStatus("bought") === fx.selectable.bought);
check("debit refs", buyDebitRef("p1") === fx.debit_refs[0] && buyDebitRef("p42") === fx.debit_refs[1]);

if (failures.length) {
  console.error("WISHLIST PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("WISHLIST PARITY OK: " + pass + " checks");
