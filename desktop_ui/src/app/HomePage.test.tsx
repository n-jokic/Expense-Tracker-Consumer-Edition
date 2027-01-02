import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, HomeOverview, HomePresets, PlanBudgetsResponse } from '../api/client';
import { HomePage } from './HomePage';
import { todayIso } from './planActions';

afterEach(cleanup);

const period = { start: '2026-09-01', end_exclusive: '2026-10-01' };
const overview: HomeOverview = {
  period, income_eur: 200, previous_income_eur: 100, expenses_eur: 40, previous_expenses_eur: 80,
  saved_eur: 50, after_funding_eur: 110, savings_rate_pct: 25, fixed_costs_eur: 1200, bill_count: 2,
  debt_eur: 900, debt_free_date: '2028-03-10', net_worth_eur: -300,
  upcoming_bills: [{ id: 'b1', due: '2026-09-28', name: 'Rent', amount_eur: 100 }],
  allocation: { unallocated_eur: 10, received_eur: 100, spent_eur: 60, allocated_eur: 30 },
  month_plan: { budgets_eur: 80, spent_eur: 40, reserve_eur: 100, unpaid_bills: 1 },
  fun_money: { spent_eur: 5, allowance_eur: 25, bonus_eur: 5 },
  panels: [
    { id: 'c1', title: 'By category', visualization: 'pie', rows: [{ label: 'Food', amount_eur: 40 }] },
    { id: 'c2', title: 'By month', visualization: 'line', rows: [] },
  ],
  panels_revision: 'pr', in_household: true, intelligence: 'Local Gemma ready · forecast ready',
};
const presets: HomePresets = {
  presets: [{ id: 'coffee', label: 'Coffee', amount: 2.5, currency: 'EUR', category: 'Dining Out', subcategory: '', description: 'Coffee' }],
  revision: 'r1', categories: { 'Dining Out': ['Work Lunch'], Travel: [] }, currencies: ['EUR', 'RSD'],
};
const budgets: PlanBudgetsResponse = {
  rows: [], overall_budget_eur: 0, overall_budget_revision: 'o1', month_spent_eur: 280,
};
const ok = { changed: true, revision: 1, affected_ids: [], undo_token: null, message: 'Done.' };

function setup(overrides: Partial<Record<keyof ApiClient, ReturnType<typeof vi.fn>>> = {}) {
  const client = {
    home: vi.fn().mockResolvedValue({
      period, kpis: [{ key: 'income', value: 200 }, { key: 'expenditure', value: 40 }],
      attention_items: [], recent_activity: [],
    }),
    homeOverview: vi.fn().mockResolvedValue(overview),
    homeLayout: vi.fn().mockResolvedValue({ folded: [], revision: 'l1' }),
    planBudgets: vi.fn().mockResolvedValue(budgets),
    homePresets: vi.fn().mockResolvedValue(presets),
    homeCharts: vi.fn().mockRejectedValue(new Error('no charts in this test')),
    logPreset: vi.fn().mockResolvedValue({ ...ok, message: 'Coffee logged.' }),
    savePresets: vi.fn().mockResolvedValue(ok),
    ...overrides,
  };
  render(<MemoryRouter><HomePage client={client as unknown as ApiClient} live csrfToken="csrf" /></MemoryRouter>);
  return client;
}

/** An answer that the test gives later. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
function pickYear(year: string) {
  fireEvent.change(screen.getByLabelText('Period type'), { target: { value: 'year' } });
  fireEvent.change(screen.getByLabelText('Year'), { target: { value: year } });
}
const yearOverview = (year: number, expenses_eur: number): HomeOverview => ({
  ...overview, expenses_eur, period: { start: `${year}-01-01`, end_exclusive: `${year + 1}-01-01` },
});
const household = (year: number, spending_eur: number) => ({
  period: { start: `${year}-01-01`, end_exclusive: `${year + 1}-01-01` },
  spending_eur, member_count: 2, category_totals: [], top_expenses: [],
});

describe('HomePage', () => {
  it('without a budget, shows the setup link, the real spending and the bills', async () => {
    setup({ homeOverview: vi.fn().mockResolvedValue({ ...overview, month_plan: { budgets_eur: 0, spent_eur: 0, reserve_eur: 100, unpaid_bills: 1 } }) });
    expect(await screen.findByText('€280.00 spent this month · bills still to pay €100.00 (1)')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Set a budget' })).toHaveAttribute('href', '/plan#add-budget');
    expect(screen.queryByText(/€0.00 of €0.00/)).not.toBeInTheDocument();
  });

  it('names no categories for an overall budget, or if the budget is unknown', async () => {
    setup({ planBudgets: vi.fn().mockResolvedValue({ ...budgets, overall_budget_eur: 80 }) });
    const text = '€40.00 of €80.00 spent · bills still to pay €100.00 (1)';
    expect(await screen.findByText(text)).toBeInTheDocument();
    cleanup();
    setup({ planBudgets: vi.fn().mockRejectedValue(new Error('offline')) });
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByText('offline')).not.toBeInTheDocument();
  });

  it('keeps the old numbers with their own dates until the new period is loaded', async () => {
    const slow = deferred<HomeOverview>();
    const homeOverview = vi.fn().mockImplementation((asked: string) => ({
      2024: slow.promise, 2025: Promise.resolve(yearOverview(2025, 25)),
    })[asked] ?? Promise.resolve(overview));
    setup({ homeOverview });
    expect(await screen.findByText('1 Sep 2026 – 30 Sep 2026', { selector: '[role=status]' })).toBeInTheDocument();
    pickYear('2024');
    expect(await screen.findByText('1 Sep 2026 – 30 Sep 2026 · Loading the chosen period…')).toBeInTheDocument();
    pickYear('2025');
    expect(await screen.findByText('1 Jan 2025 – 31 Dec 2025', { selector: '[role=status]' })).toBeInTheDocument();
    slow.resolve(yearOverview(2024, 24)); // the older request answers last
    await slow.promise;
    await new Promise((done) => { setTimeout(done); });
    expect(screen.getByText('1 Jan 2025 – 31 Dec 2025', { selector: '[role=status]' })).toBeInTheDocument();
    expect(screen.getByText('€25.00')).toBeInTheDocument();
    expect(screen.queryByText('€24.00')).not.toBeInTheDocument();
  });

  it('says that a period failed, and clears the error with the next one', async () => {
    const homeOverview = vi.fn().mockImplementation((asked: string) => (asked === '2024'
      ? Promise.reject(new Error('no answer')) : Promise.resolve(asked === '2025' ? yearOverview(2025, 25) : overview)));
    setup({ homeOverview });
    await screen.findByText('Upcoming bills');
    pickYear('2024');
    expect(await screen.findByText('1 Sep 2026 – 30 Sep 2026 · The chosen period could not be loaded.')).toBeInTheDocument();
    expect(screen.getByRole('alert', { name: 'no answer' })).toBeInTheDocument();
    pickYear('2025');
    expect(await screen.findByText('1 Jan 2025 – 31 Dec 2025', { selector: '[role=status]' })).toBeInTheDocument();
    expect(screen.queryByRole('alert', { name: 'no answer' })).not.toBeInTheDocument();
  });

  it('never mixes personal and household answers, and hides the household after a failure', async () => {
    const personal = deferred<HomeOverview>();
    const homeOverview = vi.fn().mockImplementation((asked: string) => (asked === '2025' ? personal.promise : Promise.resolve(overview)));
    const homeHousehold = vi.fn().mockImplementation((asked: string) => (asked === '2025'
      ? Promise.resolve(household(2025, 75)) : Promise.reject(new Error('You are not in a household.'))));
    setup({ homeOverview, homeHousehold });
    await screen.findByText('Upcoming bills');
    pickYear('2025');
    fireEvent.click(screen.getByRole('button', { name: 'Household' }));
    expect(await screen.findByText('€75.00')).toBeInTheDocument();
    personal.resolve(yearOverview(2025, 25)); // a personal answer after the switch
    await personal.promise;
    await new Promise((done) => { setTimeout(done); });
    expect(screen.getByText('1 Jan 2025 – 31 Dec 2025', { selector: '[role=status]' })).toBeInTheDocument();
    expect(screen.queryByText('Net worth')).not.toBeInTheDocument();
    expect(screen.queryByText('€25.00')).not.toBeInTheDocument();
    pickYear('2024');
    expect(await screen.findByRole('alert', { name: 'You are not in a household.' })).toBeInTheDocument();
    expect(screen.queryByText('€75.00')).not.toBeInTheDocument();
  });

  it('shows the numbers of the legacy dashboard', async () => {
    setup();
    expect(await screen.findByText('+100% vs previous period')).toBeInTheDocument();
    expect(screen.getByText('-50% vs previous period')).toBeInTheDocument();
    for (const text of ['25.0% of income', '€1,200.00', 'Today · debt-free by 2028-03', '-€300.00', 'Rent',
      'Received €100.00 − spent €60.00 − allocated €30.00 = unallocated €10.00',
      '€40.00 of €80.00 spent in budgeted categories · bills still to pay €100.00 (1)',
      'Fun money this month €5.00 of €25.00 · incl. +€5.00 milestone bonus']) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(screen.getByRole('link', { name: 'Where does my money go?' }))
      .toHaveAttribute('href', '/ask?ask=Where%20does%20my%20money%20go%3F');
  });

  it('says that negative cash lowers the net worth, and shows a net worth of 0 next to a debt', async () => {
    const homeOverview = vi.fn().mockResolvedValue({
      ...overview, net_worth_eur: 0, allocation: { ...overview.allocation, unallocated_eur: -20 },
    });
    setup({ homeOverview });
    const tile = (await screen.findByText('Net worth')).closest('section');
    expect(tile).toHaveTextContent('€0.00Today · lowered by negative unallocated cash');
  });

  it('loads every number and chart for the chosen period', async () => {
    const client = setup();
    await screen.findByText('Upcoming bills');
    fireEvent.change(screen.getByLabelText('Period type'), { target: { value: 'quarter' } });
    fireEvent.change(screen.getByLabelText('Year'), { target: { value: '2025' } });
    fireEvent.change(screen.getByLabelText('Quarter'), { target: { value: '4' } });
    await waitFor(() => expect(client.homeCharts).toHaveBeenLastCalledWith('2025-Q4'));
    expect(client.home).toHaveBeenLastCalledWith('2025-Q4');
    expect(client.homeOverview).toHaveBeenLastCalledWith('2025-Q4');
    fireEvent.change(screen.getByLabelText('Period type'), { target: { value: 'custom' } });
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2020-01-05' } });
    await waitFor(() => expect(client.home).toHaveBeenLastCalledWith(`2020-01-05..${todayIso()}`));
    const calls = client.home.mock.calls.length;
    fireEvent.change(screen.getByLabelText('Through'), { target: { value: '2019-01-01' } });
    expect(screen.getByRole('alert', { name: '' })).toBeInTheDocument();
    expect(client.home.mock.calls.length).toBe(calls);
  });

  it('sends no custom period while a year is typed, or over 50 years', async () => {
    const client = setup();
    await screen.findByText('Upcoming bills');
    fireEvent.change(screen.getByLabelText('Period type'), { target: { value: 'custom' } });
    const calls = client.home.mock.calls.length;
    for (const typed of ['0002-01-05', '0020-01-05', '0202-01-05']) {
      fireEvent.change(screen.getByLabelText('From'), { target: { value: typed } });
      expect(screen.queryByText(/A period/)).not.toBeInTheDocument();
    }
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '1950-01-05' } });
    expect(screen.getByText('A period can last at most 50 years.')).toBeInTheDocument();
    expect(client.home.mock.calls.length).toBe(calls);
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2025-01-05' } });
    await waitFor(() => expect(client.home).toHaveBeenLastCalledWith(`2025-01-05..${todayIso()}`));
  });

  it('folds a part without loading the numbers again', async () => {
    const homeLayout = vi.fn().mockResolvedValueOnce({ folded: ['custom_c1'], revision: 'l1' })
      .mockResolvedValue({ folded: ['custom_c1', 'dash_recent'], revision: 'l2' });
    const foldHomePart = vi.fn().mockResolvedValue(ok);
    const client = setup({ homeLayout, foldHomePart });
    expect(await screen.findByText('Local Gemma ready · forecast ready')).toBeInTheDocument();
    const chart = screen.getByRole('region', { name: 'By category' });
    expect(within(chart).queryByRole('img')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show By category' })).toHaveAttribute('aria-expanded', 'false');

    expect(screen.getByText('No expenses in this period.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Fold Recent activity' }));
    await waitFor(() => expect(screen.queryByText('No expenses in this period.')).not.toBeInTheDocument());
    expect(foldHomePart).toHaveBeenCalledWith('dash_recent', true, 'csrf', 'l1', expect.any(String));
    expect(client.homeOverview).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Show Recent activity' }));
    await waitFor(() => expect(foldHomePart).toHaveBeenLastCalledWith('dash_recent', false, 'csrf', 'l2', expect.any(String)));
  });

  it('never shows a zero budget as spending and keeps the dated totals when a new period fails', async () => {
    const homeOverview = vi.fn().mockResolvedValueOnce({
      ...overview, month_plan: { budgets_eur: 0, spent_eur: 0, reserve_eur: 12, unpaid_bills: 1 },
    }).mockRejectedValueOnce(new Error('Could not load the selected month'));
    setup({ homeOverview });
    expect(await screen.findByRole('link', { name: 'Set a budget' })).toBeInTheDocument();
    expect(screen.queryByText(/€0.00 of €0.00/)).not.toBeInTheDocument();
    expect(screen.getByText('€280.00 spent this month · bills still to pay €12.00 (1)')).toBeInTheDocument();
    expect(screen.getByText('-50% vs previous period')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2024-02' } });
    expect(screen.getByText('1 Sep 2026 – 30 Sep 2026 · Loading the chosen period…')).toBeInTheDocument();
    expect(await screen.findByText('Could not load the selected month')).toBeInTheDocument();
    expect(screen.getByText('1 Sep 2026 – 30 Sep 2026 · The chosen period could not be loaded.')).toBeInTheDocument();
    expect(screen.getByText('-50% vs previous period')).toBeInTheDocument();
  });

  it('switches to the household and back', async () => {
    const homeHousehold = vi.fn().mockResolvedValue({
      period, spending_eur: 75, member_count: 2,
      category_totals: [{ category: 'Travel', amount_eur: 75 }], top_expenses: [],
    });
    setup({ homeHousehold });
    fireEvent.click(await screen.findByRole('button', { name: 'Household' }));
    expect(await screen.findByText('Household spending')).toBeInTheDocument();
    expect(screen.queryByText('Net worth')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'My data' }));
    expect(await screen.findByText('Net worth')).toBeInTheDocument();
  });

  it('logs with one tap, or once with another amount', async () => {
    const client = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Coffee · 2.50 EUR' }));
    await waitFor(() => expect(client.logPreset).toHaveBeenCalledWith('coffee', undefined, 'csrf', expect.any(String)));
    expect(await screen.findByText('Coffee logged.')).toBeInTheDocument();
    await waitFor(() => expect(client.home).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole('button', { name: 'Change the amount of Coffee once' }));
    fireEvent.change(screen.getByLabelText('Coffee (EUR)'), { target: { value: '4.2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Log it' }));
    await waitFor(() => expect(client.logPreset).toHaveBeenLastCalledWith('coffee', 4.2, 'csrf', expect.any(String)));
    expect(client.savePresets).not.toHaveBeenCalled();
  });

  it('edits the buttons', async () => {
    const client = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit buttons' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add button' }));
    const added = within(screen.getByRole('group', { name: 'Button 2' }));
    fireEvent.change(added.getByLabelText('Label'), { target: { value: 'Bus' } });
    fireEvent.change(added.getByLabelText('Category'), { target: { value: 'Travel' } });
    fireEvent.click(screen.getByRole('button', { name: 'Remove button 1' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save buttons' }));
    await waitFor(() => expect(client.savePresets).toHaveBeenCalledWith(
      [expect.objectContaining({ label: 'Bus', category: 'Travel', description: 'Bus' })], 'csrf', 'r1', expect.any(String)));
  });

  it('moves and removes saved charts', async () => {
    const moveHomePanel = vi.fn().mockResolvedValue(ok);
    const deleteHomePanel = vi.fn().mockResolvedValue(ok);
    setup({ moveHomePanel, deleteHomePanel });
    expect(await screen.findByRole('img', { name: 'By category: Food €40.00' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Move By category up' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Move By month up' }));
    await waitFor(() => expect(moveHomePanel).toHaveBeenCalledWith('c2', 'up', 'csrf', 'pr', expect.any(String)));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Remove By category' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Remove By category' }));
    await waitFor(() => expect(deleteHomePanel).toHaveBeenCalledWith('c1', 'csrf', 'pr', expect.any(String)));
  });
});
