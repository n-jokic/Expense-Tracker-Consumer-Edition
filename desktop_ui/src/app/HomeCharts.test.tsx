import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { HomeCharts } from './HomeCharts';
import type { ApiClient, HomeChartsResponse } from '../api/client';

afterEach(cleanup);

const data: HomeChartsResponse = {
  period: { start: '2026-09-01', end_exclusive: '2026-10-01' },
  savings_target_pct: 10,
  savings_goal_pct: 20,
  sparklines: { income: [100, 120, 80], expenses: [40, 20, 60] },
  category_totals: [
    { category: 'Groceries', amount_eur: 25 },
    { category: 'Other', amount_eur: 75 },
  ],
  budget_vs_actual: [
    { category: 'Groceries', budget_eur: 100, actual_eur: 120, status: 'over', budget_months: 3 },
  ],
  monthly_trend: [
    { month: '2026-07', income_eur: 2000, expenses_eur: 1500, savings_eur: 100 },
    { month: '2026-08', income_eur: 2000, expenses_eur: 1800, savings_eur: 0 },
    { month: '2026-09', income_eur: 2200, expenses_eur: 1400, savings_eur: 200 },
  ],
  savings_balance: [
    { goal: 'Holiday', series: [{ date: '2026-08-01', balance_eur: 500 }, { date: '2026-09-01', balance_eur: 700 }] },
  ],
  allocation: [{ label: 'Fixed costs', amount_eur: 900 }],
  top_expenses: [
    { date: '2026-09-02', description: 'Office chair', category: 'Other', amount: 45, currency: 'EUR', amount_eur: 45 },
    { date: '2026-09-03', description: 'USB cable', category: 'Other', amount: 12.5, currency: 'USD', amount_eur: 11.25 },
  ],
};

const emptyData: HomeChartsResponse = {
  period: { start: '2026-09-01', end_exclusive: '2026-10-01' },
  savings_target_pct: 0,
  savings_goal_pct: 0,
  sparklines: { income: [], expenses: [] },
  category_totals: [],
  budget_vs_actual: [],
  monthly_trend: [],
  savings_balance: [],
  allocation: [],
  top_expenses: [],
};

function clientWith(mock: ReturnType<typeof vi.fn>): ApiClient {
  return { homeCharts: mock } as unknown as ApiClient;
}

describe('HomeCharts', () => {
  it('renders every chart section with data from the client', async () => {
    const mock = vi.fn().mockResolvedValue(data);
    const { container } = render(<HomeCharts client={clientWith(mock)} />);

    await waitFor(() => expect(screen.getByRole('heading', { name: 'Spending by category' })).toBeInTheDocument());
    expect(mock).toHaveBeenCalledWith('current');

    expect(screen.getByText('Spending by category and budgets for 1 Sep 2026 – 30 Sep 2026')).toBeInTheDocument();
    // Sparkline KPI cards (income green, expenses red).
    expect(screen.getByRole('img', { name: 'Income daily trend: 3 points between €80.00 and €120.00' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Expenses daily trend: 3 points between €20.00 and €60.00' })).toBeInTheDocument();

    // Category donut with per-slice legend.
    expect(screen.getByRole('img', { name: 'Spending by category: Groceries €25.00; Other €75.00' })).toBeInTheDocument();
    expect(screen.getByText('Groceries €25.00')).toBeInTheDocument();

    // Budget bar row with status tone.
    expect(screen.getByText('€120.00 of €100.00').closest('li')).toHaveAttribute('data-status', 'over');

    // Monthly trend + client-derived cumulative net cash flow.
    expect(screen.getByRole('img', { name: 'Monthly trend: income, expenses and savings across 3 months' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Cumulative net cash flow' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Cumulative net cash flow across 3 months, ending at €1,200.00' })).toBeInTheDocument();

    // Client-derived savings rate with the pinned target/goal lines. BarChart
    // appends every bar's value to the aria-label (text channel carries data).
    expect(screen.getByRole('heading', { name: 'Savings rate by month' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Savings rate by month; target 10%, goal 20%: 2026-07 5.00%, 2026-08 0.00%, 2026-09 9.09%' })).toBeInTheDocument();
    expect(container.querySelectorAll('line[stroke-dasharray]')).toHaveLength(2);
    expect(screen.getByText('Target 10%')).toBeInTheDocument();
    expect(screen.getByText('Goal 20%')).toBeInTheDocument();

    // Per-goal savings balance, allocation donut, top-expense table.
    expect(screen.getByRole('heading', { name: 'Holiday' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Savings balance for Holiday: 2 points, latest €700.00' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Where it is allocated: Fixed costs €900.00' })).toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'Top 10 largest expenses' });
    expect(table.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(screen.getByText('45.00 EUR')).toBeInTheDocument();
    expect(screen.getByText('€11.25')).toBeInTheDocument();
  });

  it('reports spending outside a budget without drawing empty progress bars', async () => {
    const mock = vi.fn().mockResolvedValue({ ...emptyData, budget_vs_actual: [
      { category: 'Health', actual_eur: 20, budget_eur: 0, status: 'on_track', budget_months: 0 },
      { category: 'Travel', actual_eur: 85, budget_eur: 0, status: 'on_track', budget_months: 0 },
    ] });
    const { container } = render(<HomeCharts client={clientWith(mock)} />);
    expect(await screen.findByText('€105.00 in 2 categories without a budget')).toBeInTheDocument();
    expect(container.querySelectorAll('.budget-bars .bar')).toHaveLength(0);
  });

  it('says how many months have a budget when some have none', async () => {
    const row = { category: 'Fun', budget_eur: 50, actual_eur: 10, status: 'on_track' as const };
    render(<HomeCharts client={clientWith(vi.fn().mockResolvedValue({
      ...data,
      budget_vs_actual: [
        ...data.budget_vs_actual, { ...row, budget_months: 1 }, { ...row, category: 'Travel', budget_months: 2 },
        { ...row, category: 'Gifts', budget_eur: 0, budget_months: 0 },
      ],
    }))} />);

    await screen.findByText('1 of 3 months has a budget');
    expect(screen.getAllByText(/of 3 months/).map((note) => note.textContent)).toEqual([
      '1 of 3 months has a budget', '2 of 3 months have a budget',
    ]);
  });

  it('requests the configured period', async () => {
    const mock = vi.fn().mockResolvedValue(emptyData);
    render(<HomeCharts client={clientWith(mock)} period="2026-08" />);
    await waitFor(() => expect(mock).toHaveBeenCalledWith('2026-08'));
  });

  it('shows the standard error state on a PERIOD_INVALID rejection', async () => {
    const mock = vi.fn().mockRejectedValue(new Error('Period is invalid'));
    render(<HomeCharts client={clientWith(mock)} />);
    await waitFor(() => expect(screen.getByRole('alert', { name: 'Period is invalid' })).toBeInTheDocument());
  });

  it('shows per-section empty states for an empty dataset', async () => {
    const mock = vi.fn().mockResolvedValue(emptyData);
    const { container } = render(<HomeCharts client={clientWith(mock)} />);

    await waitFor(() => expect(screen.getByRole('heading', { name: 'Spending by category' })).toBeInTheDocument());
    expect(screen.getByRole('status', { name: 'No activity for this period.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No expenses for this period.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No budgets for this period.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No trend data for this period.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No savings goals yet.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No allocation data yet.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No large expenses in this period.' })).toBeInTheDocument();
    expect(container.querySelectorAll('[role="img"]')).toHaveLength(0);
  });
});
