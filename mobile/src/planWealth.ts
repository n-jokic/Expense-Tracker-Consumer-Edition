import type { BudgetBoardRow } from "../core/src/budgets.ts";
import { unallocatedBreakdown } from "../core/src/invariant.ts";
import { pyRound } from "../core/src/money.ts";
import type { Holding, Loan, SavingsEntry, TermAccount } from "./store.ts";

const euros = new Intl.NumberFormat("en", { style: "currency", currency: "EUR" });
const percentages = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });

export function formatEuros(value: number) {
  const rounded = pyRound(value, 2);
  return euros.format(rounded === 0 ? 0 : rounded);
}

export function formatShare(part: number) {
  return percentages.format(part);
}

export function summarizeBudgets(rows: readonly BudgetBoardRow[]) {
  const budget = pyRound(rows.reduce((sum, row) => sum + row.budgetEur, 0), 2);
  const spent = pyRound(rows.reduce((sum, row) => sum + row.spentEur, 0), 2);
  const remaining = pyRound(budget - spent, 2);
  // Scale both bars together so extra spending extends beyond the budget bar.
  const chartMaximum = budget > 0 && spent >= 0 ? Math.max(budget, spent) : null;
  return { budget, spent, remaining, chartMaximum };
}

export type SavingsGoalBalance = { name: string; liquid: number; term: number; total: number };

export function summarizeSavings(savings: readonly SavingsEntry[], accounts: readonly TermAccount[]) {
  const byGoal = new Map<string, { liquid: number; term: number }>();
  function balance(name: string) {
    const existing = byGoal.get(name);
    if (existing) return existing;
    const next = { liquid: 0, term: 0 };
    byGoal.set(name, next);
    return next;
  }

  // The signed ledger includes the debits that moved cash into term accounts.
  for (const row of savings) balance(row.goalName).liquid += row.amountEur;
  for (const row of accounts) {
    if (row.status !== "closed") balance(row.goalName).term += row.amountEur;
  }
  const goals: SavingsGoalBalance[] = [];
  let chartMinimum = 0;
  let chartMaximum = 0;
  for (const [name, values] of byGoal) {
    const liquid = pyRound(values.liquid, 2);
    const term = pyRound(values.term, 2);
    goals.push({ name, liquid, term, total: pyRound(liquid + term, 2) });
    chartMinimum = Math.min(chartMinimum, Math.min(liquid, 0) + Math.min(term, 0));
    chartMaximum = Math.max(chartMaximum, Math.max(liquid, 0) + Math.max(term, 0));
  }
  goals.sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));

  const { savings_allocations_eur: liquidSavings, term_allocations_eur: openTermPrincipal } = unallocatedBreakdown({
    income: [], expenses: [], loans: [], holdings: [],
    savings: savings.map(({ amountEur }) => ({ deposited_eur: amountEur })),
    accounts: accounts.map(({ amountEur, status }) => ({ amount_eur: amountEur, status })),
  });
  const totalSaved = pyRound(liquidSavings + openTermPrincipal, 2);
  return { goals, liquidSavings, openTermPrincipal, totalSaved, chartMinimum, chartMaximum };
}

export function summarizeWealth(
  savings: readonly SavingsEntry[],
  accounts: readonly TermAccount[],
  holdings: readonly Holding[],
  loans: readonly Loan[],
) {
  const { liquidSavings, openTermPrincipal, totalSaved } = summarizeSavings(savings, accounts);
  const investmentCost = pyRound(holdings.reduce((sum, row) => sum + row.costEur, 0), 2);
  const loanPrincipal = pyRound(loans.reduce((sum, row) => sum + row.principalEur, 0), 2);
  const recordedAssets = pyRound(totalSaved + investmentCost, 2);
  const hasAssetShares = recordedAssets > 0 && liquidSavings >= 0 && openTermPrincipal >= 0 && investmentCost >= 0;
  return { liquidSavings, openTermPrincipal, investmentCost, recordedAssets, loanPrincipal, hasAssetShares };
}
