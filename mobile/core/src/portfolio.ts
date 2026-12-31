/**
 * Portfolio sell math mirroring services/portfolio_commands.py
 * sell_holding_units (pure slice: FIFO consumption + realized-gain legs).
 * Rounding: lot mutations use CPython round(x, 6) (exact-binary half-even,
 * pyRound); money legs use Decimal(str(x)).quantize(0.01, ROUND_HALF_UP)
 * (_q2) — three distinct rounding semantics are now pinned by goldens.
 */
import { decimalStringToScaled, pyRound } from "./money.ts";

export const LOT_EPS = 1e-6;

export type Lot = { quantity: number; cost_total: number; cost_eur: number };
export type HoldingBasis = { quantity: number; cost_total: number; cost_eur: number };

/** Python str(float) shortest-repr: integral values keep a trailing ".0". */
function pyRepr(n: number): string {
  const s = String(n);
  return Number.isInteger(n) && Math.abs(n) < 1e21 ? s + ".0" : s;
}

/** Mirrors services.commands._q2 (ROUND_HALF_UP on repr string). */
export function q2(v: number): number {
  if (!Number.isFinite(v)) return v;
  return Number(decimalStringToScaled(String(v), 2, "half-up")) / 100;
}

/** Mirrors portfolio_commands._holding_fx for a holding with a cost. */
function holdingFx(h: HoldingBasis): number {
  const ce = h.cost_eur || 0;
  const ct = h.cost_total || 0;
  if (ce > 0 && ct > 0) return ct / ce;
  return 1.0;
}

export type FifoResult = {
  consumedBasisEur: number;
  proceedsEur: number;
  gainEur: number;
  taxEur: number;
  legEur: number;
  lotsAfter: Lot[];
  holdingAfter: HoldingBasis | null;
  saleLeg: { actual_eur: number; budgeted_eur: number };
};

/**
 * FIFO oldest-first consumption over the given pre-sorted open lots.
 * Throws "cannot sell ..." on oversell (parity with the command guard).
 */
export function fifoSell(
  holding: HoldingBasis,
  lots: Lot[],
  qty: number,
  price: number,
  taxRate: number,
): FifoResult {
  if (qty > holding.quantity + 1e-9) {
    throw new Error(
      "cannot sell " + pyRepr(qty) + " - you hold " + pyRound(holding.quantity, 4));
  }
  const fx = holdingFx(holding) || 1.0;
  let remaining = qty;
  let cOrig = 0.0;
  let cEur = 0.0;
  const working = lots.map((l) => ({ ...l, deleted: false }));
  for (const lot of working) {
    if (remaining <= LOT_EPS) break;
    const take = Math.min(remaining, lot.quantity);
    const share = take / lot.quantity;
    cOrig += (take * lot.cost_total) / lot.quantity;
    cEur += (take * lot.cost_eur) / lot.quantity;
    lot.quantity = pyRound(lot.quantity - take, 6);
    lot.cost_total = pyRound(lot.cost_total * (1 - share), 6);
    lot.cost_eur = pyRound(lot.cost_eur * (1 - share), 6);
    if (lot.quantity <= LOT_EPS) lot.deleted = true;
    remaining -= take;
  }
  cEur = q2(cEur);
  const proceedsEur = q2((qty * price) / (fx || 1.0));
  const rate = Math.max(0, Math.min(taxRate, 1));
  const gainEur = proceedsEur - cEur;
  const taxEur = q2(Math.max(0, gainEur) * rate);
  const legEur = q2(proceedsEur - taxEur - cEur);
  const newQty = pyRound(holding.quantity - qty, 6);
  const holdingDeleted = newQty <= LOT_EPS;
  const holdingAfter = holdingDeleted ? null : {
    quantity: newQty,
    cost_total: pyRound(holding.cost_total - cOrig, 6),
    cost_eur: pyRound(holding.cost_eur - cEur, 6),
  };
  return {
    consumedBasisEur: cEur,
    proceedsEur,
    gainEur,
    taxEur,
    legEur,
    lotsAfter: working
      .filter((l) => !l.deleted)
      .map((l) => ({ quantity: l.quantity, cost_total: l.cost_total, cost_eur: l.cost_eur })),
    holdingAfter,
    saleLeg: { actual_eur: legEur, budgeted_eur: legEur },
  };
}
