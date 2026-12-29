import type { SpendingChange } from "../core/src/insights.ts";
import { monthLabel } from "../core/src/periods.ts";

export const expenseCount = (count: number) => count === 0 ? "no expenses" : `${count} expense${count === 1 ? "" : "s"}`;

/** What changed, in words, so that it needs no color or arrow. `more` says what the percentage
 *  compares with, or why there is none. */
export function changeText(change: SpendingChange, previousMonth: string, money: (eur: number) => string): { main: string; more: string } {
  const before = monthLabel(previousMonth);
  if (change.previousCount === 0) {
    return { main: "No comparison", more: `There are no expenses in ${before}.` };
  }
  const { changeEur, changePct } = change;
  const main = changeEur === 0 ? "No change" : `${money(Math.abs(changeEur))} ${changeEur < 0 ? "less" : "more"}`;
  if (changePct === null) {
    return { main, more: `No percentage, because the total of ${before} is not above zero.` };
  }
  const sign = changePct < 0 ? "−" : changePct > 0 ? "+" : "";
  return { main, more: `${sign}${Math.abs(changePct).toFixed(1)}% compared with ${before}` };
}
