import { formatAmount } from "../core/src/displayMoney.ts";
import { monthLabel, shiftMonth, dayLabel } from "../core/src/periods.ts";
import type { AskOutcome } from "./syncClient.ts";

/** The PC answers all of these without an AI model. */
export const SUGGESTIONS = [
  "How much did I spend this month?",
  "How does this month compare to last month?",
  "What was my biggest expense category?",
  "How much budget is left?",
  "What did I spend at Lidl?",
];

// The same names as SOURCE_LABELS in desktop_ui/src/app/AskPage.tsx.
const SOURCES: Record<string, string> = {
  search_transactions: "Matching transactions",
  aggregate_spending: "Monthly spending",
  spending_series: "Spending by month",
  compare_periods: "Period comparison",
  category_breakdown: "Spending by category",
  merchant_breakdown: "Spending by merchant",
  budget_status: "Budgets",
  budget_runway: "Budget runway",
  cashflow_summary: "Income and spending",
  fun_money_status: "Fun money",
  savings_status: "Savings",
  project_savings: "Savings projection",
  debt_summary: "Debt",
  recurring_costs: "Recurring bills",
  subscription_changes: "Subscription price changes",
  anomalies: "Unusual expenses",
  forecast: "Forecast",
  purchase_scenario: "Purchase check",
};

// The PC sends no dates with these.
const PERIODS: Record<string, string> = {
  search_transactions: "all months",
  fun_money_status: "this month",
  savings_status: "today",
  debt_summary: "today",
  recurring_costs: "today",
  forecast: "next month",
};

/** "November 2026", or the first and the last day. The end is the day after the last one. */
function span(period: string): string {
  const [start = "", end = ""] = period.split("..");
  if (start.endsWith("-01") && end === `${shiftMonth(start.slice(0, 7), 1)}-01`) return monthLabel(start);
  const last = new Date(Date.parse(`${end}T00:00:00Z`) - 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
  return `${dayLabel(start)} to ${dayLabel(last)}`;
}

/** What was calculated, for which period: "Monthly spending, Groceries, November 2026". */
function source({ tool, result }: AskOutcome["toolCalls"][number]): string {
  const { period, previous_period: previous, filters } = (result._provenance ?? {}) as {
    period?: string | null; previous_period?: string | null; filters?: Record<string, unknown>;
  };
  let when = PERIODS[tool];
  if (period && previous) when = `${span(period)} against ${span(previous)}`;
  else if (tool === "spending_series" && period) when = period.split("..").map(monthLabel).join(" to ");
  else if (typeof result.year === "number" && typeof result.month === "number") when = monthLabel(`${result.year}-${String(result.month).padStart(2, "0")}`);
  else if (typeof result.month === "string") when = monthLabel(result.month);
  return [SOURCES[tool] ?? tool, ...Object.values(filters ?? {}).filter(Boolean).map(String), when].filter(Boolean).join(", ");
}

export type AskResult = { title: string; text: string; sources: string[] };

/** The reply of the PC in words. The phone only reads: a request for a change gets
 *  directions to the place on the PC, and never a button that applies it. */
export function askResult({ answer, error, proposal, requiresLocalModel, toolCalls }: AskOutcome): AskResult {
  if (requiresLocalModel) {
    return { title: "No answer on the phone", sources: [], text:
      "This screen answers common questions that need no AI model, and it cannot change anything. "
      + "For other questions, use Ask on the PC, with an AI provider set up in the Settings of the PC. "
      + "To add, change or delete an expense, use Activity." };
  }
  if (error) return { title: "The PC could not answer", text: error, sources: [] };
  // The PC sends an answer without a calculation only when it asks for the amount or the month of a new budget.
  if (proposal || toolCalls.length === 0) {
    const { type, category, amount_eur: amount, current_eur: current, year, month } = proposal ?? {};
    const wanted = type === "budget_change" && amount != null && year && month
      ? `set the ${category ? `${category} ` : ""}budget to ${formatAmount(amount, "EUR")} for ${monthLabel(`${year}-${String(month).padStart(2, "0")}`)}${current != null ? ` (now ${formatAmount(current, "EUR")})` : ""}`
      : "change a budget";
    return { title: "Nothing was changed", text: `The phone can only ask questions. To ${wanted}, use the PC: Plan, then Budgets.`, sources: [] };
  }
  const sources = toolCalls.map(source);
  // A PC from before NJO-127 sends its raw data for some calculations.
  if (!answer || answer.startsWith("Based on your data (")) {
    return { title: "No answer in words", text: "The PC has data for this question, but no text that the phone can show. Look for it on the PC.", sources };
  }
  // The sources are shown apart, so their technical names leave the text.
  return { title: "Answer", text: toolCalls.reduce((text, { tool }) => text.replaceAll(` [${tool}]`, ""), answer), sources };
}
