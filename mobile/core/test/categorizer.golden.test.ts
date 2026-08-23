/**
 * Categorizer inference goldens: TS replays predicted labels from weights
 * exported by tools/categorizer_fixtures.py.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fixturePath = join(here, "..", "..", "..", "protocol", "golden", "categorizer.json");
const fx = JSON.parse(readFileSync(fixturePath, "utf-8"));

import { parseCategorizerModel, predictCategory } from "../src/categorizer.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

const model = parseCategorizerModel(fx);
check("model: four classes exported", model.classes.length === 4, String(model.classes.length));
check("model: coef shape matches feature width",
  model.coef.every((row: number[]) =>
    row.length === fx.word.idf.length + fx.char.idf.length));

for (const c of fx.eval) {
  const got = predictCategory(model, c.prepared);
  check(`categorize: ${c.raw} -> ${c.expected}`, got === c.expected, `got ${got}`);
}

if (failures.length) {
  console.error(`CATEGORIZER PARITY FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`CATEGORIZER PARITY OK: ${pass} checks against protocol/golden/categorizer.json`);
