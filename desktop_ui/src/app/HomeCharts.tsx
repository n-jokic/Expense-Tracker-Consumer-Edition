import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import {
  BarChart, CHART_PALETTE, CHART_TONE_COLORS, DonutChart,
  LineChart, Sparkline,
} from '../components/charts';
import type { ApiClient, HomeChartsResponse } from '../api/client';
import { displayCurrency, fromEur } from './money';
import { coveredDates } from './period';

const INCOME_COLOR = CHART_TONE_COLORS.positive;
const EXPENSES_COLOR = CHART_TONE_COLORS.negative;
const SAVINGS_COLOR = CHART_PALETTE[3];
const BALANCE_COLOR = CHART_PALETTE[2];

function sparklineLabel(kind: 'Income' | 'Expenses', points: number[]): string {
  if (points.length === 0) return `${kind} daily trend: no data`;
  return `${kind} daily trend: ${points.length} points between ${fromEur(Math.min(...points))} and ${fromEur(Math.max(...points))}`;
}

/**
 * Home charts section (Wave 5B-2). Fetches the pinned homeCharts contract and
 * renders hand-rolled SVG charts; purely additive to the Home view.
 */
export function HomeCharts({ client, period = 'current' }: { client: ApiClient; period?: string }) {
  const [charts, setCharts] = useState<HomeChartsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    client.homeCharts(period).then((data) => {
      if (active) setCharts(data);
    }).catch((reason) => {
      if (active) setError(reason instanceof Error ? reason.message : 'Could not load Home charts');
    });
    return () => { active = false; };
  }, [client, period]);

  if (error) return <ErrorState message={error} />;
  if (!charts) return <LoadingState message="Loading charts…" />;

  const trend = charts.monthly_trend; // one row for each month of the period
  // Client-derived: cumulative net cash flow = running (income − expenses − savings).
  const cumulative = trend.reduce<Array<{ month: string; value: number }>>((acc, row) => {
    const previous = acc.length > 0 ? acc[acc.length - 1].value : 0;
    return [...acc, { month: row.month, value: previous + row.income_eur - row.expenses_eur - row.savings_eur }];
  }, []);
  // Client-derived: savings rate = savings / income per month, in percent.
  const savingsRates = trend.map((row) => ({
    month: row.month,
    value: row.income_eur > 0 ? (row.savings_eur / row.income_eur) * 100 : 0,
  }));
  const targetLines = [
    ...(charts.savings_target_pct > 0 ? [{ value: charts.savings_target_pct, label: `Target ${charts.savings_target_pct}%` }] : []),
    ...(charts.savings_goal_pct > 0 ? [{ value: charts.savings_goal_pct, label: `Goal ${charts.savings_goal_pct}%` }] : []),
  ];
  const hasSparklines = charts.sparklines.income.length > 0 || charts.sparklines.expenses.length > 0;

  return (
    <section aria-label="Home charts">
      <p className="muted">Budgets and charts for {coveredDates(charts.period)}</p>
      <div className="panel-grid">
        <section className="panel">
          <h2>Budgets</h2>
          {charts.budget_vs_actual.length === 0 ? <EmptyState message="No budgets for this period." /> : (
            <ul className="budget-bars">
              {charts.budget_vs_actual.map((row) => (
                <li key={row.category} data-status={row.status}>
                  <span>{row.category}</span>
                  <span className="bar" aria-hidden="true">
                    <i style={{ width: `${row.budget_eur > 0 ? Math.min(100, row.actual_eur / row.budget_eur * 100) : 0}%` }} />
                  </span>
                  <span className="muted">
                    {row.budget_eur > 0 ? `${fromEur(row.actual_eur)} of ${fromEur(row.budget_eur)}` : `${fromEur(row.actual_eur)}, no budget`}
                    {row.budget_eur > 0 && row.budget_months < trend.length && (
                      <><br /><small>{`${row.budget_months} of ${trend.length} months ${row.budget_months === 1 ? 'has' : 'have'} a budget`}</small></>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section className="panel">
          <h2>Spending by category</h2>
          {charts.category_totals.length === 0 ? <EmptyState message="No expenses for this period." /> : (
            <DonutChart
              ariaLabel={`Spending by category: ${charts.category_totals.map((row) => `${row.category} ${fromEur(row.amount_eur)}`).join('; ')}`}
              slices={charts.category_totals.map((row) => ({ label: row.category, value: row.amount_eur }))}
            />
          )}
        </section>
      </div>
      <details className="panel more-charts">
        <summary>More charts</summary>
      {hasSparklines ? (
        <div className="kpi-grid charts-sparklines">
          <section className="state-card">
            <p className="muted">Income · daily, at most the last 7 days</p>
            <Sparkline points={charts.sparklines.income} color={INCOME_COLOR} ariaLabel={sparklineLabel('Income', charts.sparklines.income)} />
          </section>
          <section className="state-card">
            <p className="muted">Expenses · daily, at most the last 7 days</p>
            <Sparkline points={charts.sparklines.expenses} color={EXPENSES_COLOR} ariaLabel={sparklineLabel('Expenses', charts.sparklines.expenses)} />
          </section>
        </div>
      ) : <EmptyState message="No activity for this period." />}
      <div className="charts-grid">
        <section>
          <h2>Trend</h2>
          {trend.length === 0 ? <EmptyState message="No trend data for this period." /> : (
            <>
              <LineChart
                ariaLabel={`Monthly trend: income, expenses and savings across ${trend.length} months`}
                series={[
                  { label: 'Income', points: trend.map((row) => row.income_eur), color: INCOME_COLOR },
                  { label: 'Expenses', points: trend.map((row) => row.expenses_eur), color: EXPENSES_COLOR },
                  { label: 'Savings', points: trend.map((row) => row.savings_eur), color: SAVINGS_COLOR },
                ]}
                xLabels={trend.map((row) => row.month)}
              />
              <h3>Cumulative net cash flow</h3>
              <LineChart
                ariaLabel={`Cumulative net cash flow across ${cumulative.length} months, ending at ${fromEur(cumulative[cumulative.length - 1].value)}`}
                series={[{ label: 'Cumulative net', points: cumulative.map((row) => row.value), dashed: true }]}
                xLabels={cumulative.map((row) => row.month)}
              />
              <h3>Savings rate by month</h3>
              <BarChart
                ariaLabel={`Savings rate by month; target ${charts.savings_target_pct}%, goal ${charts.savings_goal_pct}%`}
                bars={savingsRates.map((row) => ({
                  label: row.month,
                  value: row.value,
                  tone: row.value >= charts.savings_goal_pct && charts.savings_goal_pct > 0 ? 'positive'
                    : row.value >= charts.savings_target_pct && charts.savings_target_pct > 0 ? 'warn' : 'neutral',
                }))}
                targetLines={targetLines}
                format={(value) => `${value.toFixed(2)}%`}
              />
            </>
          )}
        </section>
        <section>
          <h2>Savings balance</h2>
          {charts.savings_balance.length === 0 ? <EmptyState message="No savings goals yet." /> : charts.savings_balance.map((goal) => (
            <section key={goal.goal}>
              <h3>{goal.goal}</h3>
              <LineChart
                ariaLabel={`Savings balance for ${goal.goal}: ${goal.series.length} points, latest ${fromEur(goal.series[goal.series.length - 1]?.balance_eur ?? 0)}`}
                series={[{ label: goal.goal, points: goal.series.map((entry) => entry.balance_eur), color: BALANCE_COLOR }]}
                xLabels={goal.series.map((entry) => entry.date)}
              />
            </section>
          ))}
        </section>
        <section>
          <h2>Where it is allocated</h2>
          <p className="muted">All time</p>
          {charts.allocation.length === 0 ? <EmptyState message="No allocation data yet." /> : (
            <DonutChart
              ariaLabel={`Where it is allocated: ${charts.allocation.map((row) => `${row.label} ${fromEur(row.amount_eur)}`).join('; ')}`}
              slices={charts.allocation.map((row) => ({ label: row.label, value: row.amount_eur }))}
            />
          )}
        </section>
        <section>
          <h2>Top 10 largest expenses</h2>
          {charts.top_expenses.length === 0 ? <EmptyState message="No large expenses in this period." /> : (
            <div className="table-scroll">
              <table aria-label="Top 10 largest expenses">
                <thead>
                  <tr>
                    <th scope="col">Date</th>
                    <th scope="col">Description</th>
                    <th scope="col">Category</th>
                    <th scope="col">Amount</th>
                    <th scope="col">{displayCurrency()}</th>
                  </tr>
                </thead>
                <tbody>
                  {charts.top_expenses.map((expense, index) => (
                    <tr key={`${expense.date}-${expense.description}-${index}`}>
                      <td>{expense.date}</td>
                      <td>{expense.description || expense.category}</td>
                      <td>{expense.category}</td>
                      <td>{expense.amount.toFixed(2)} {expense.currency}</td>
                      <td>{fromEur(expense.amount_eur)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
      </details>
    </section>
  );
}
