/**
 * Auto-allocation SPLIT PREVIEW (D2) - pure parity twin of
 * services/commands.plan_auto_allocation. Execution stays PC-side;
 * the phone shows this split when logging income offline.
 * Pinned by protocol/golden/autoalloc.json.
 */
import { q2 } from "./portfolio.ts";

export type AllocTarget = { type?: string; ref?: string; pct?: number | null };
export type AllocEntry = { type: string; ref: string; pct: number; amountEur: number };
export type AllocPlan = {
  enabled: boolean;
  requested: number;
  scale: number;
  scaled: boolean;
  entries: AllocEntry[];
  skipped: AllocEntry[];
};

export function planAutoAllocation(
  incomeAmountEur: number,
  targets: unknown,
  poolEur: number,
): AllocPlan {
  const summary: AllocPlan = { enabled: false, requested: 0, scale: 1, scaled: false, entries: [], skipped: [] };
  if (!Array.isArray(targets)) return summary;
  const usable = targets.filter((t): t is AllocTarget =>
    typeof t === "object" && t !== null && Number((t as AllocTarget).pct ?? 0) > 0);
  if (!usable.length) return summary;
  summary.enabled = true;
  const totalPct = usable.reduce((s2, t) => s2 + Number(t.pct), 0);
  const requested = q2(incomeAmountEur * totalPct / 100);
  summary.requested = requested;
  let scale = 1;
  if (requested > poolEur + 0.005 && requested > 0) {
    scale = Math.max(0, poolEur) / requested;
    summary.scaled = true;
  }
  summary.scale = scale;
  for (const t of usable) {
    const entry: AllocEntry = { type: String(t.type ?? ""), ref: String(t.ref ?? ""),
      pct: Number(t.pct),
      amountEur: q2(incomeAmountEur * Number(t.pct) / 100 * scale) };
    if (entry.amountEur < 0.005) { summary.skipped.push(entry); continue; }
    summary.entries.push(entry);
  }
  return summary;
}
