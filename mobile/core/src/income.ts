/**
 * IncomeTemplate Log-now dedup (#25) — parity with notifications.py
 * _unlogged_income_templates + app_pages/log_income.py settlement refs.
 * Pinned by protocol/golden/income.json.
 */
import { pyRound } from "./money.ts";

/** 'tpl:{id}:{year}:{month}' — the per-month once-guard written on rows. */
export function incomeSettlementRef(templateId: string, year: number, month: number): string {
  return `tpl:${templateId}:${year}:${month}`;
}

export type TemplateCard = {
  id: string;
  description: string;
  amount_eur: number | null;
  active?: boolean | null;
};

export type IncomeRowLite = {
  date: string;
  template_id?: string | null;
  description?: string | null;
  actual_eur?: number | null;
};

function normDesc(s: string | null | undefined): string {
  return String(s ?? "").trim().toLowerCase();
}

/** Active cards with NOTHING logged this month (id or desc+amount match). */
export function unloggedIncomeTemplates(
  templates: TemplateCard[],
  incomeRows: IncomeRowLite[],
  year: number,
  month: number,
): string[] {
  const active = templates.filter((t) => t.active !== false && t.active !== null);
  const mm = `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}`;
  const templateIds = new Set<string>();
  const descAmounts = new Set<string>();
  for (const r of incomeRows ?? []) {
    if (!String(r.date ?? "").startsWith(mm)) continue;
    if (r.template_id != null && r.template_id !== "") templateIds.add(String(r.template_id));
    const label = normDesc(r.description as string | null);
    const amt = Number(r.actual_eur);
    if (label !== "" && Number.isFinite(amt)) {
      descAmounts.add(label + "|" + String(pyRound(Number.isFinite(amt) ? amt : 0, 2)));
    }
  }
  const out: string[] = [];
  for (const row of active) {
    const tid = String(row.id);
    const key = normDesc(row.description) + "|" + String(pyRound(Number(row.amount_eur) || 0, 2));
    if (templateIds.has(tid) || descAmounts.has(key)) continue;
    out.push(tid);
  }
  return out;
}
