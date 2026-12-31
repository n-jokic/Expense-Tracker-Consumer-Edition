/**
 * Recurring board dedup + due status — parity with
 * notifications._unlogged_templates and domain.periods helpers.
 * Pinned by protocol/golden/recurring.json.
 */
import { pyRound } from "./money.ts";

export type RecurringTemplate = {
  id: string;
  description: string;
  amount_eur?: number | null;
  active?: boolean | null;
  start_month?: string | null;
  due_day?: number | null;
  notes?: string | null;
};

export type ExpenseRowRec = {
  date: string;
  rec_template_id?: string | null;
  description?: string | null;
  amount_eur?: number | null;
  recurring?: boolean | null;
};

/** start_month (YYYY-MM) on/before ym; blank = always active. */
export function filterStartedTemplates<T extends { start_month?: string | null }>(
  rows: T[], year: number, month: number): T[] {
  const cur = String(year).padStart(4, "0") + "-" + String(month).padStart(2, "0");
  return (rows ?? []).filter((r) => {
    const sm = String(r.start_month ?? "").trim();
    return sm === "" || sm <= cur;
  });
}

/** Active templates with nothing logged this month (id or flagged-legacy match). */
export function unloggedRecurringTemplates(
  templates: RecurringTemplate[],
  expenses: ExpenseRowRec[],
  year: number,
  month: number,
): string[] {
  const mm = String(year).padStart(4, "0") + "-" + String(month).padStart(2, "0");
  const started = filterStartedTemplates(
    (templates ?? []).filter((t) => t.active === true), year, month);
  if (!started.length) return [];
  const templateIds = new Set<string>();
  const descAmounts = new Set<string>();
  for (const e of expenses ?? []) {
    if (!String(e.date ?? "").startsWith(mm)) continue;
    if (e.rec_template_id != null && e.rec_template_id !== "") {
      templateIds.add(String(e.rec_template_id));
    }
    // Legacy fallback restricted to recurring-flagged rows so a random
    // manual expense with the same description+amount cannot hide it.
    if (e.recurring !== true) continue;
    const label = String(e.description ?? "").trim().toLowerCase();
    const amt = Number(e.amount_eur);
    if (label !== "" && Number.isFinite(amt)) {
      descAmounts.add(label + "|" + String(pyRound(Number.isFinite(amt) ? amt : 0, 2)));
    }
  }
  const out: string[] = [];
  for (const t of started) {
    const tid = String(t.id);
    const key = String(t.description ?? "").trim().toLowerCase() + "|" +
      String(pyRound(Number(t.amount_eur) || 0, 2));
    if (templateIds.has(tid) || descAmounts.has(key)) continue;
    out.push(tid);
  }
  return out;
}

/** domain/periods.AVERAGE_NOTE: the PC writes this sentence into the notes of a bill with the
 *  average per month of another payment. There is nothing to pay or to log for such a bill. */
const AVERAGE_NOTE = /Average of \d+\.\d\d [A-Z]{3} (?:each week|every 3 months|each year)\./;

export type BillState = "overdue" | "due" | "logged" | "average" | "upcoming";
export type Bill<T> = T & { state: BillState; /** YYYY-MM-DD, null without a due day. */ dueDate: string | null };

/** The bills of the month of `todayISO`, the most urgent first. The states are those of the PC
 *  (services/recurring_commands.list_recurring); a removed bill is left out. */
export function recurringBills<T extends RecurringTemplate>(templates: T[], expenses: ExpenseRowRec[], todayISO: string): Bill<T>[] {
  const month = todayISO.slice(0, 7);
  const [year, monthNo] = month.split("-").map(Number);
  const unlogged = new Set(unloggedRecurringTemplates(templates, expenses, year, monthNo));
  const order: BillState[] = ["overdue", "due", "logged", "average", "upcoming"];
  return templates.filter((t) => t.active === true).map((t) => {
    const dueDate = t.due_day ? `${month}-${String(dueDateFor(t.due_day, year, monthNo).getDate()).padStart(2, "0")}` : null;
    const state: BillState = String(t.start_month ?? "").trim() > month ? "upcoming"
      : !unlogged.has(String(t.id)) ? "logged"
        : AVERAGE_NOTE.test(t.notes ?? "") ? "average"
        : dueDate !== null && dueDate < todayISO ? "overdue" : "due";
    return { ...t, state, dueDate };
  }).sort((a, b) => order.indexOf(a.state) - order.indexOf(b.state)
    || (a.dueDate ?? "9999").localeCompare(b.dueDate ?? "9999")
    || a.description.localeCompare(b.description));
}

/** Clamp a due day into the month (31 -> Feb 28/29 etc.). */
export function dueDateFor(dueDay: number, year: number, month: number): Date {
  const last = new Date(year, month, 0).getDate();
  return new Date(year, month - 1, Math.min(Math.trunc(dueDay), last));
}

export type DueLabel =
  | "paid this month"
  | "no due day"
  | "overdue"
  | "due today"
  | string; // 'due in Nd'

/** Board label for one card (done flag wins; mirrors app_pages/recurring.py). */
export function recurringDueStatus(
  done: boolean,
  dueDay: number | null | undefined,
  todayISO: string,
): DueLabel {
  if (done) return "paid this month";
  if (dueDay == null || !Number.isFinite(Number(dueDay)) || Number(dueDay) <= 0) {
    return "no due day";
  }
  const d = dueDateFor(Number(dueDay), Number(todayISO.slice(0, 4)), Number(todayISO.slice(5, 7)));
  const daysLeft = Math.round((d.getTime() - Date.parse(todayISO)) / 86400000);
  if (daysLeft < 0) return "overdue";
  if (daysLeft === 0) return "due today";
  return "due in " + daysLeft + "d";
}
