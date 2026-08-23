/** Taxonomy migration goldens replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/taxonomymigration.json"), "utf-8"));

import { CATEGORY_RENAMES, remapCategorySubcategory, remapFunCategories, remapTravelCategories, TAXONOMY_MIGRATION } from "../src/taxonomyMigration.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

check("migration row count", TAXONOMY_MIGRATION.length === fx.migration_rows, String(TAXONOMY_MIGRATION.length));
check("renames table", Object.keys(fx.renames).every((k) => CATEGORY_RENAMES[k] === fx.renames[k]) &&
  Object.keys(CATEGORY_RENAMES).length === Object.keys(fx.renames).length);
for (const c of fx.remaps) {
  const [nc, ns] = remapCategorySubcategory(c.category, c.subcategory);
  check("remap [" + c.category + "|" + c.subcategory + "]", nc === c.new_category && ns === c.new_subcategory, nc + "|" + ns);
}
for (let i = 0; i < fx.fun.length; i++) {
  const got = remapFunCategories(fx.fun_inputs[i]);
  check("fun case " + i, JSON.stringify(got) === JSON.stringify(fx.fun[i]), JSON.stringify(got));
}
for (let i = 0; i < fx.travel.length; i++) {
  const got = remapTravelCategories(fx.travel_inputs[i]);
  check("travel case " + i, JSON.stringify(got) === JSON.stringify(fx.travel[i]), JSON.stringify(got));
}

if (failures.length) {
  console.error("MIGRATION PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("MIGRATION PARITY OK: " + pass + " checks");
