/**
 * Wishlist funding line (FIN-06) - parity twin of
 * services/purchase_commands.funding_summary + status/ref helpers.
 * Uses the canonical goalBalanceTimeline math on caller rows.
 */
import { goalBalanceTimeline, type GoalEventRow } from "./savingsGoal.ts";

export const FUNDING_UNALLOCATED = "unallocated";
export const FUNDING_SAVINGS_GOAL = "savings_goal";
export const FUNDING_SOURCES: readonly string[] = [FUNDING_UNALLOCATED, FUNDING_SAVINGS_GOAL];

// FIN-07: bought is reachable ONLY through a buy command (desktop parity).
export const SELECTABLE_STATUSES: readonly string[] = ["wishlist", "saving"];

export function isSelectableStatus(value: string): boolean {
  return SELECTABLE_STATUSES.includes(String(value));
}

/** Stable debit reference linking a buy expense back to its purchase. */
export function buyDebitRef(purchaseId: string): string {
  return "wishlist-buy:" + purchaseId;
}

export type PurchaseLike = { funding_source?: string | null; funding_goal_ref?: string | null };
export type GoalRowLike = GoalEventRow & { id?: string | null; goal_name?: string | null; target_eur?: number | null };

function finite(v: unknown): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
}

/** Python f-string thousands grouping twin for 2dp values. */
export function pyGrouped2(x: number): string {
  const neg = x < 0 ? "-" : "";
  const s = Math.abs(Number(x)).toFixed(2);
  const parts = s.split(".");
  const grouped = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return neg + grouped + "." + parts[1];
}

export type FundingSummary = { label: string; postedBalanceEur: number; targetEur: number };

export function fundingSummary(purchase: PurchaseLike, goalRows: GoalRowLike[]): FundingSummary {
  const src = String(purchase.funding_source ?? "");
  if (!FUNDING_SOURCES.includes(src)) return { label: "", postedBalanceEur: 0, targetEur: 0 };
  if (src === FUNDING_UNALLOCATED) return { label: "Funding: unallocated funds", postedBalanceEur: 0, targetEur: 0 };
  const ref = purchase.funding_goal_ref;
  const rows = (goalRows ?? []).map((r) => ({ ...r }));
  const anchor = rows.find((r) => String(r.id ?? "") === String(ref ?? "")) ?? null;
  if (anchor === null) return { label: "\u26A0\uFE0F Linked savings goal no longer exists", postedBalanceEur: 0, targetEur: 0 };
  const goal = String(anchor.goal_name ?? "");
  const grows = rows.filter((r) => String(r.goal_name ?? "") === goal);
  const tl = goalBalanceTimeline(grows);
  const targets = grows.map((r) => finite(r.target_eur));
  const target = targets.length ? Math.max(...targets) : 0;
  if (target > 0) {
    return { label: "Funding: " + goal + " \u2014 \u20AC" + pyGrouped2(tl.postedBalanceEur) +
      " of \u20AC" + pyGrouped2(target) + " saved",
      postedBalanceEur: tl.postedBalanceEur, targetEur: target };
  }
  return { label: "Funding: " + goal + " \u2014 \u20AC" + pyGrouped2(tl.postedBalanceEur) + " saved",
    postedBalanceEur: tl.postedBalanceEur, targetEur: 0 };
}
