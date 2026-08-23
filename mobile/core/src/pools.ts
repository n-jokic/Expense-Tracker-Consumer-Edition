/**
 * Fun/travel pool sums - parity twin of utils.fun_spent and
 * utils.travel_spent. Pinned by protocol/golden/pools.json.
 */
import { ALL_SUBCATS, CATEGORIES } from "./taxonomy.ts";

export type PoolRow = { date: string; category?: string | null; subcategory?: string | null; amount_eur?: number | null };

/** Sum of expenses in one month whose category OR subcategory is in the pool. */
export function funSpent(rows: PoolRow[], categories: string[], year: number, month: number): number {
  if (!rows || !rows.length || !categories.length) return 0;
  const mm = String(year).padStart(4, "0") + "-" + String(month).padStart(2, "0");
  const catSet = new Set(categories);
  const subSet = new Set(categories);
  let total = 0;
  for (const r of rows) {
    if (!String(r.date ?? "").startsWith(mm)) continue;
    if (catSet.has(String(r.category ?? "")) || subSet.has(String(r.subcategory ?? ""))) {
      total += Number(r.amount_eur ?? 0) || 0;
    }
  }
  return total;
}

// 'Cat \u203A Sub' separator (single right angle quote)
const SEP = " " + String.fromCharCode(8250) + " ";

/** Year-wide travel sum over pair strings, bare cats and bare subcats. */
export function travelSpentYear(rows: PoolRow[], pairs: string[], year: number): number {
  if (!rows || !rows.length || !pairs.length) return 0;
  const yy = String(year);
  let total = 0;
  for (const r of rows) {
    if (!String(r.date ?? "").startsWith(yy)) continue;
    const cat = String(r.category ?? "");
    const sub = String(r.subcategory ?? "");
    for (const pair of pairs) {
      if (!pair) continue;
      if (pair.includes(SEP)) {
        const idx = pair.indexOf(SEP);
        const pc = pair.slice(0, idx).trim();
        const ps = pair.slice(idx + SEP.length).trim();
        let hit = false;
        if (ps) hit = cat === pc && sub === ps;
        else hit = cat === pc;
        if (hit) {
          total += Number(r.amount_eur ?? 0) || 0;
          break;
        }
      } else {
        const bare = pair.trim();
        if ((bare in CATEGORIES && cat === bare) || (ALL_SUBCATS.includes(bare) && sub === bare)) {
          total += Number(r.amount_eur ?? 0) || 0;
          break;
        }
      }
    }
  }
  return total;
}
