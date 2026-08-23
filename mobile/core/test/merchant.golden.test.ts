/** Merchant goldens: protocol/golden/merchants.json replay. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(join(here, "../../..", "protocol/golden/merchants.json"), "utf-8"));

import { matchMerchant, normalizeMerchant } from "../src/merchant.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(name + (detail ? " — " + detail : ""));
}

for (const c of fx.normalize) {
  const got = normalizeMerchant(c.raw);
  check("normalize [" + c.raw + "]", got === c.normalized, JSON.stringify(got));
}
for (const m of fx.matches) {
  const got = matchMerchant(m.raw, fx.known_list);
  const ok = got.normalized === m.normalized && got.canonical === m.canonical &&
    Math.abs(got.confidence - m.confidence) < 1e-9 && got.source === m.source;
  check("match [" + m.raw + "]", ok, JSON.stringify(got));
}

if (failures.length) {
  console.error("MERCHANT PARITY FAILED (" + failures.length + "):");
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log("MERCHANT PARITY OK: " + pass + " checks");
