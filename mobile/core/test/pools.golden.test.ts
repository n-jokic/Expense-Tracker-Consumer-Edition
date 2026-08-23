/** Pools goldens: protocol/golden/pools.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/pools.json"), "utf-8"));

import { funSpent, travelSpentYear, type PoolRow } from "../src/pools.ts";
import { ALL_SUBCATS, CAT_LIST } from "../src/taxonomy.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

check("taxonomy shape", CAT_LIST.length === fx.taxonomy_shape.cat_count &&
  ALL_SUBCATS.length === fx.taxonomy_shape.subcat_count &&
  JSON.stringify(CAT_LIST) === JSON.stringify(fx.taxonomy_shape.cat_list),
  "cats=" + CAT_LIST.length);

const rows: PoolRow[] = [
  { date: "2026-03-01", category: "Dining Out", subcategory: "Restaurants & Takeaway", amount_eur: 30 },
  { date: "2026-03-05", category: "Entertainment", subcategory: "Cinema & Theater", amount_eur: 12.5 },
  { date: "2026-04-02", category: "Dining Out", subcategory: "Food Delivery", amount_eur: 45 },
  { date: "2026-04-10", category: "Shopping", subcategory: "Clothing & Accessories", amount_eur: 80 },
  { date: "2026-05-20", category: "Housing & Utilities", subcategory: "Rent / Mortgage", amount_eur: 500 },
  { date: "2025-06-01", category: "Dining Out", subcategory: "Restaurants & Takeaway", amount_eur: 99 },
];
const SEPCH = String.fromCharCode(8250);
for (const c of fx.fun) {
  const m: Record<string, [string[], number, number]> = { dining_only: [["Dining Out"], 2026, 3], fun_pool: [["Dining Out", "Entertainment", "Shopping"], 2026, 3], subcat_member: [["Restaurants & Takeaway"], 2026, 3], mixed_cat_sub: [["Dining Out", "Cinema & Theater"], 2026, 3], empty_pool: [[], 2026, 3], other_month: [["Dining Out"], 2026, 4] };
  const inp = m[c.label];
  const got = funSpent(rows, inp[0], inp[1], inp[2]);
  check("fun/" + c.label, Math.abs(got - c.spent) < 1e-9, String(got));
}
for (const c of fx.travel) {
  const m: Record<string, [string[], number]> = {
    pair_exact: [["Dining Out " + SEPCH + " Restaurants & Takeaway"], 2026],
    pair_blank_sub: [["Dining Out " + SEPCH + " "], 2026],
    bare_category: [["Entertainment"], 2026],
    bare_subcat: [["Clothing & Accessories"], 2026],
    multi_pairs: [["Entertainment " + SEPCH + " Cinema & Theater", "Shopping"], 2026],
    unknown_pair: [["Nonexistent"], 2026],
    wrong_year: [["Dining Out " + SEPCH + " Restaurants & Takeaway"], 2025],
  };
  const inp = m[c.label];
  const got = travelSpentYear(rows, inp[0], inp[1]);
  check("travel/" + c.label, Math.abs(got - c.spent) < 1e-9, String(got));
}

if (failures.length) {
  console.error("POOLS PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("POOLS PARITY OK: " + pass + " checks");
