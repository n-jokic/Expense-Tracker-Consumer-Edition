import { cleanup, fireEvent, render as renderBare, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { PlanPage } from './PlanPage';
import type {
  ApiClient, Bootstrap, PlanBudgetsResponse, PlanResponse,
  PlanSavingsGoalsResponse, PlanSavingsTermsResponse,
} from '../api/client';

afterEach(cleanup);

const render = (page: ReactElement) => renderBare(page, { wrapper: MemoryRouter });

const data: PlanResponse = {
  period: { start: '2026-08-01', end_exclusive: '2026-09-01' },
  unallocated_eur: 400, budget_total_eur: 100, budget_spent_eur: 25, budget_remaining_eur: 75,
  budgets: [{ category: 'Food', budgeted_eur: 100, actual_eur: 25, remaining_eur: 75, utilization: 0.25 }],
  savings_goals: [{ goal_name: 'Emergency', balance_eur: 150, target_eur: 500, progress: 0.3, interest_rate_pct: 2 }],
  recurring_monthly_total_eur: 30,
  recurring: [{ description: 'Internet', category: 'Bills', amount_eur: 30 }],
  debt: { total_debt_eur: 0, monthly_payments_eur: 0, debt_free_date: null, active_loan_count: 0 },
  big_purchases: [],
};

const bootstrap: Bootstrap = {
  user_id: 1, revision: 1,
  settings: {
    default_currency: 'EUR', monthly_budget: null, fun_money: null, travel_budget: null,
    salary_day: null, bill_reminder_days: null, agent_confirm_threshold_eur: null,
  },
  rates: { EUR: 1, USD: 1.08 },
  taxonomy: {
    categories: ['Groceries', 'Transport'],
    subcategories: { Groceries: ['Supermarket', 'Bakery'], Transport: [] },
  },
  server_time: '2026-09-06T00:00:00Z',
};

const budgetRow = {
  id: 7, year: 2026, month: 9, category: 'Housing & Utilities',
  subcategory: '', budgeted_eur: 1200, spent_eur: 300, revision: 'rev-b',
};

const savingsData: PlanSavingsGoalsResponse = {
  goals: [{
    goal_name: 'Emergency', balance_eur: 500, target_eur: 10000,
    interest_rate_pct: 1.5, progress: 0.05, currency: 'EUR', revision: 'rev-g',
  }],
  total_balance_eur: 500, interest_total_eur: 0, unallocated_eur: 1200,
};

const termsData: PlanSavingsTermsResponse = {
  terms: [{
    id: 'term-1', goal_name: 'Renovation', name: 'CD-12',
    amount_eur: 400, currency: 'EUR', annual_rate: 3,
    current_value_eur: 403.25, maturity_value_eur: 412.18,
    days_left: 334, matured: false, status: 'active',
    start_date: '2026-09-01', maturity_date: '2027-09-01',
    amount: 400, early_annual_rate: null, revision: 'rev-t',
  }],
  locked_eur: 402.5, count: 1,
};

const recurringTemplate = {
  id: 'r1', description: 'Internet', category: 'Bills', subcategory: '',
  amount: 30, currency: 'EUR', amount_eur: 30, due_day: null, due_date: null,
  start_month: null, notes: '', active: true, state: 'due', sort_order: 0, revision: 'rev-1',
};

function emptyBudgets(): PlanBudgetsResponse {
  return { rows: [], overall_budget_eur: 0, overall_budget_revision: 'rev-o', month_spent_eur: 0 };
}

function renderPlanPage(client: ApiClient) {
  return render(<PlanPage client={client} live csrfToken="csrf-token" />);
}

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  return {
    plan: vi.fn().mockResolvedValue(data),
    bootstrap: vi.fn().mockResolvedValue(bootstrap),
    planBudgets: vi.fn().mockResolvedValue(emptyBudgets()),
    savingsGoals: vi.fn().mockResolvedValue(savingsData),
    savingsTerms: vi.fn().mockResolvedValue(termsData),
    recurring: vi.fn().mockResolvedValue({ items: [], order_revision: 'o1', collapsed_groups: [], layout_revision: 'layout-1' }),
    loans: vi.fn().mockResolvedValue({ items: [] }),
    savingsRecords: vi.fn().mockResolvedValue({
      entries: [], trash: [], term_trash: [], goals: [], saved_this_year_eur: 0, interest_eur: 0,
    }),
    purchases: vi.fn().mockResolvedValue({
      items: [], goals: [], hourly_rate_eur: 0, hourly_rate_source: 'none',
      median_work_hours: 20, median_usage_hours: 10, order_revision: 'o1', collapsed_groups: [], layout_revision: 'layout-1',
    }),
    ...overrides,
  } as unknown as ApiClient;
}

async function openPlanPage(client: ApiClient) {
  renderPlanPage(client);
  await waitFor(() => expect(screen.getByRole('form', { name: 'Add or update budget' })).toBeInTheDocument());
  // The taxonomy select only fills once the bootstrap payload has landed.
  await waitFor(() => expect(screen.getByLabelText('Category')).toHaveValue('Groceries'));
}

describe('PlanPage', () => {
  it('renders the empty plan state outside the native session', () => {
    const client = { plan: vi.fn() } as unknown as ApiClient;
    render(<PlanPage client={client} live={false} csrfToken={null} />);
    expect(screen.getByRole('heading', { name: 'Plan' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Plan is ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('links to every section, and the savings one also while the savings data cannot load', async () => {
    const client = baseClient({ savingsGoals: vi.fn().mockRejectedValue(new Error('Savings are offline')) });
    renderBare(<MemoryRouter initialEntries={['/plan#progress']}><PlanPage client={client} live csrfToken="csrf-token" /></MemoryRouter>);
    const tools = await screen.findByRole('navigation', { name: 'Planning tools' });
    for (const link of within(tools).getAllByRole('link')) {
      const name = link.textContent === 'Manage budgets' ? 'Add or update budget' : link.textContent!;
      const heading = screen.getByRole('heading', { name, level: 2 });
      expect(link).toHaveAttribute('href', `/plan#${heading.id.replace('-heading', '')}`);
    }
    // The focus moves in an effect, which can run just after the page is there.
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Savings progress' })).toHaveFocus());
    expect(await screen.findByText('Not available, because the savings data could not load.')).toBeInTheDocument();
  });

  it('renders service-backed budgets, goals, and commitments', async () => {
    const client = baseClient({
      recurring: vi.fn().mockResolvedValue({ items: [recurringTemplate], order_revision: 'o1', collapsed_groups: [], layout_revision: 'layout-1' }),
    });
    renderPlanPage(client);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Budgets' })).toBeInTheDocument());
    expect(screen.getByText('Food')).toBeInTheDocument();
    // Scoped to the goals table: the term open form's goal select also lists
    // the goal name as an <option>, so a page-wide text query is ambiguous.
    const savingsTable = screen.getByRole('table', { name: 'Savings goals' });
    expect(within(savingsTable).getByText('Emergency')).toBeInTheDocument();
    expect(await screen.findByText('Internet')).toBeInTheDocument();
    expect(client.planBudgets).toHaveBeenCalledWith();
    expect(screen.getByText('1 Aug 2026 – 31 Aug 2026 · planned money and commitments')).toBeInTheDocument();
  });

  it.each([
    [100, 0, 'This month, budgeted categories'],
    [100, 100, 'This month, overall budget'],
    [0, 0, 'No budget for this month'],
  ])('names the budget behind "Budget remaining" (%d, overall %d)', async (total, overall, note) => {
    renderPlanPage(baseClient({
      plan: vi.fn().mockResolvedValue({ ...data, budget_total_eur: total }),
      planBudgets: vi.fn().mockResolvedValue({ ...emptyBudgets(), overall_budget_eur: overall }),
    }));
    expect(await screen.findByText(note)).toBeInTheDocument();
  });

  it('shows the inclusive planning period and exact budget rates on both sides of zero', async () => {
    const client = baseClient({
      plan: vi.fn().mockResolvedValue({
        ...data,
        budgets: [
          { category: 'Transport', budgeted_eur: 100, actual_eur: 125, remaining_eur: -25, utilization: 1.25 },
          { category: 'Credit', budgeted_eur: 40, actual_eur: -40, remaining_eur: 80, utilization: -1 },
          { category: 'Housing', budgeted_eur: 100, actual_eur: 400, remaining_eur: -300, utilization: 4 },
          { category: 'Food', budgeted_eur: 100, actual_eur: 0, remaining_eur: 100, utilization: 0 },
          { category: 'Uncapped', budgeted_eur: 0, actual_eur: 10, remaining_eur: -10, utilization: 0 },
        ],
      }),
    });
    await openPlanPage(client);

    expect(screen.getByText(/1 Aug 2026 – 31 Aug 2026/)).toBeInTheDocument();
    const chart = within(screen.getByRole('region', { name: 'Budgets' }));
    const rows = within(chart.getAllByRole('list')[0]).getAllByRole('listitem');
    expect(rows).toHaveLength(4);
    expect(rows[0]).toHaveTextContent('Housing400% used');
    expect(rows[0]).toHaveTextContent('€300.00 over');
    expect(rows[1]).toHaveTextContent('Transport125% used');
    expect(rows[2]).toHaveTextContent('Food0% used');
    expect(rows[3]).toHaveTextContent('Credit100% net credit');
    expect(rows[3]).toHaveTextContent('-€40.00 net spent');
    expect(chart.getByText(/Bar lengths are capped at -50% to 200%/)).toBeInTheDocument();
    expect(chart.getByText('Uncapped')).not.toBeVisible();
    fireEvent.click(chart.getByText('Show 1 more category'));
    expect(chart.getByText('Uncapped')).toBeVisible();
    expect(chart.getByText('No positive limit')).toBeVisible();
  });

  it('links to existing tools when there are no budgets and explains negative available cash', async () => {
    const client = baseClient({
      plan: vi.fn().mockResolvedValue({
        ...data, budgets: [], budget_total_eur: 0, budget_remaining_eur: 0, unallocated_eur: -75,
      }),
    });
    await openPlanPage(client);

    const chart = within(screen.getByRole('region', { name: 'Budgets' }));
    expect(chart.getByRole('status', { name: 'No budgets for this period.' })).toBeInTheDocument();
    expect(chart.getByRole('link', { name: 'Set a category budget' })).toHaveAttribute('href', '/#add-budget');
    expect(screen.getByText('No budget for this month')).toBeInTheDocument();
    const allocation = within(screen.getByRole('region', { name: 'Savings allocation' }));
    expect(await allocation.findByText('€902.50')).toBeInTheDocument();
    expect(allocation.getByText('Recorded spending and allocations exceed available funds by €75.00.')).toBeInTheDocument();
    expect(allocation.getByRole('link', { name: 'Manage savings' })).toHaveAttribute('href', '/#savings');
  });

  it('lists every budget row with the whole-category marker', async () => {
    const client = baseClient({
      planBudgets: vi.fn().mockResolvedValue({ ...emptyBudgets(), rows: [budgetRow] }),
    });
    renderPlanPage(client);

    expect(await screen.findByRole('table', { name: 'Budget rows' })).toBeInTheDocument();
    const row = screen.getByRole('row', { name: /Housing & Utilities/ });
    expect(row).toHaveTextContent('Whole category');
    expect(row).toHaveTextContent('September');
    expect(row).toHaveTextContent('€1,200.00€300.00 (25%)');
    expect(screen.getByRole('button', { name: 'Delete Housing & Utilities budget for September 2026' })).toBeInTheDocument();
  });

  it('upserts a category budget with CSRF and an idempotency key, then refreshes', async () => {
    const client = baseClient({
      upsertBudget: vi.fn().mockResolvedValue({
        changed: true, revision: 3, affected_ids: ['2026-9:Groceries:Supermarket'],
        undo_token: null, message: 'Budget saved for Groceries.',
      }),
    });
    await openPlanPage(client);

    fireEvent.change(screen.getByLabelText('Budget amount'), { target: { value: '150' } });
    fireEvent.change(screen.getByLabelText('Subcategory'), { target: { value: 'Supermarket' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));

    await waitFor(() => expect(client.upsertBudget).toHaveBeenCalledWith({
      year: new Date().getFullYear(), month: new Date().getMonth() + 1,
      category: 'Groceries', subcategory: 'Supermarket', amount: 150, currency: 'EUR',
    }, 'csrf-token', 'new', expect.any(String)));
    expect(await screen.findByText('Budget saved for Groceries.')).toBeInTheDocument();
    await waitFor(() => expect(client.planBudgets).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.plan).toHaveBeenCalledTimes(2));
  });

  it('shows the current data after a change was refused as out of date, and then saves over it', async () => {
    const now = new Date();
    const shown = {
      ...budgetRow, year: now.getFullYear(), month: now.getMonth() + 1, category: 'Groceries',
    };
    const client = baseClient({
      planBudgets: vi.fn()
        .mockResolvedValueOnce({ ...emptyBudgets(), rows: [shown] })
        .mockResolvedValue({ ...emptyBudgets(), rows: [{ ...shown, budgeted_eur: 250, revision: 'rev-c' }] }),
      upsertBudget: vi.fn()
        .mockRejectedValueOnce(Object.assign(new Error('This was changed elsewhere.'), { status: 409, code: 'PLAN_REVISION_CONFLICT' }))
        .mockResolvedValueOnce({ changed: true, revision: 3, affected_ids: ['7'], undo_token: null, message: 'Budget saved.' }),
    });
    await openPlanPage(client);
    fireEvent.change(screen.getByLabelText('Budget amount'), { target: { value: '150' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));

    expect(await screen.findByRole('alert', { name: 'This was changed elsewhere.' })).toBeInTheDocument();
    expect(screen.queryByText(/may have already succeeded/)).toBeNull();
    expect(screen.getByRole('table', { name: 'Budget rows' })).toHaveTextContent('€250.00');
    expect(screen.getByLabelText('Budget amount')).toHaveValue(150);

    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    expect(await screen.findByText('Budget saved.')).toBeInTheDocument();
    expect(vi.mocked(client.upsertBudget).mock.calls.map((call) => call[2])).toEqual(['rev-b', 'rev-c']);
  });

  it('resets the subcategory when the category changes and offers its own subcategories', async () => {
    const client = baseClient();
    await openPlanPage(client);

    fireEvent.change(screen.getByLabelText('Subcategory'), { target: { value: 'Supermarket' } });
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'Transport' } });

    const subcategorySelect = screen.getByLabelText('Subcategory');
    expect(subcategorySelect).toHaveValue('');
    expect(within(subcategorySelect).getAllByRole('option').map((option) => option.textContent))
      .toEqual(['Whole category']);
  });

  it('surfaces envelope validation errors and appends the 409 conflict hint', async () => {
    const client = baseClient({
      upsertBudget: vi.fn()
        .mockRejectedValueOnce(Object.assign(new Error('Currency XYZ is not supported.'), { status: 422 }))
        .mockRejectedValueOnce(Object.assign(new Error('Idempotency key reused'), { status: 409 })),
    });
    await openPlanPage(client);

    fireEvent.change(screen.getByLabelText('Budget amount'), { target: { value: '150' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: 'Currency XYZ is not supported.' })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: /Idempotency key reused/ })).toBeInTheDocument());
    expect(screen.getByText(/may have already succeeded/)).toBeInTheDocument();
  });

  it('fills the form from a suggestion in EUR and saves nothing', async () => {
    const client = baseClient({
      upsertBudget: vi.fn(),
      budgetSuggestions: vi.fn().mockResolvedValue([
        { category: 'Old category', amount_eur: 12 }, { category: 'Transport', amount_eur: 85.5 },
      ]),
    });
    await openPlanPage(client);
    fireEvent.change(screen.getByLabelText('Subcategory'), { target: { value: 'Supermarket' } });
    fireEvent.click(screen.getByRole('button', { name: 'Suggest from my history' }));
    const list = await screen.findByRole('group', { name: 'Suggested monthly budgets' });
    expect(list).toHaveTextContent('Old category · €12.00');
    expect(within(list).queryByRole('button', { name: /Old category/ })).not.toBeInTheDocument();

    fireEvent.click(within(list).getByRole('button', { name: 'Use the suggestion for Transport' }));
    expect(screen.getByLabelText('Category')).toHaveValue('Transport');
    expect(screen.getByLabelText('Subcategory')).toHaveValue('');
    expect(screen.getByLabelText('Budget amount')).toHaveValue(85.5);
    expect(screen.getByLabelText('Budget currency')).toHaveValue('EUR');
    expect(client.upsertBudget).not.toHaveBeenCalled();
  });

  it('says when there is not enough history, and shows the overall budget', async () => {
    const client = baseClient({
      planBudgets: vi.fn().mockResolvedValue({ rows: [], overall_budget_eur: 1000, month_spent_eur: 1250 }),
      budgetSuggestions: vi.fn().mockResolvedValue([]),
    });
    await openPlanPage(client);
    expect(await screen.findByText('€1,250.00 of €1,000.00 spent (125%). €250.00 over this month.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Suggest from my history' }));
    expect(await screen.findByText(/Not enough history yet/)).toBeInTheDocument();
  });

  it('deletes a budget row, refreshes on a 404, and appends the already-deleted hint', async () => {
    const client = baseClient({
      planBudgets: vi.fn().mockResolvedValue({ ...emptyBudgets(), rows: [budgetRow] }),
      deleteBudget: vi.fn()
        .mockRejectedValueOnce(Object.assign(new Error('Budget row not found'), { status: 404 }))
        .mockResolvedValueOnce({
          changed: true, revision: 5, affected_ids: [], undo_token: null, message: 'Budget deleted.',
        }),
    });
    renderPlanPage(client);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Housing & Utilities budget for September 2026' }));
    expect(client.deleteBudget).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm: delete Housing & Utilities budget for September 2026' }));

    await waitFor(() => expect(client.deleteBudget).toHaveBeenCalledWith(7, 'csrf-token', 'rev-b', expect.any(String)));
    await waitFor(() => expect(screen.getByRole('alert', { name: /Budget row not found/ })).toBeInTheDocument());
    expect(screen.getByText(/possibly already deleted/)).toBeInTheDocument();
    await waitFor(() => expect(client.planBudgets).toHaveBeenCalledTimes(2));

    fireEvent.click(screen.getByRole('button', { name: 'Delete Housing & Utilities budget for September 2026' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm: delete Housing & Utilities budget for September 2026' }));
    expect(await screen.findByText('Budget deleted.')).toBeInTheDocument();
    await waitFor(() => expect(client.planBudgets).toHaveBeenCalledTimes(3));
  });

  it('saves the overall monthly budget with its own idempotency scope', async () => {
    const client = baseClient({
      upsertBudget: vi.fn(),
      setOverallBudget: vi.fn().mockResolvedValue({
        changed: true, revision: 6, affected_ids: [], undo_token: null, message: 'Overall monthly budget saved.',
      }),
    });
    await openPlanPage(client);

    fireEvent.change(screen.getByLabelText('Overall amount'), { target: { value: '2400' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save overall budget' }));

    await waitFor(() => expect(client.setOverallBudget).toHaveBeenCalledWith(
      { amount: 2400, currency: 'EUR' }, 'csrf-token', 'rev-o', expect.any(String),
    ));
    expect(await screen.findByText('Overall monthly budget saved.')).toBeInTheDocument();
    await waitFor(() => expect(client.plan).toHaveBeenCalledTimes(2));
    expect(client.upsertBudget).not.toHaveBeenCalled();
  });

  it('clears the overall monthly budget by saving amount 0', async () => {
    const client = baseClient({
      setOverallBudget: vi.fn().mockResolvedValue({
        changed: true, revision: 7, affected_ids: [], undo_token: null, message: 'Overall monthly budget cleared.',
      }),
    });
    await openPlanPage(client);

    expect(screen.getByText('0 clears the overall budget.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Overall amount'), { target: { value: '0' } });
    expect(screen.getByRole('button', { name: 'Save overall budget' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Save overall budget' }));

    await waitFor(() => expect(client.setOverallBudget).toHaveBeenCalledWith(
      { amount: 0, currency: 'EUR' }, 'csrf-token', 'rev-o', expect.any(String),
    ));
    expect(await screen.findByText('Overall monthly budget cleared.')).toBeInTheDocument();
  });

  it('keeps the category budget form strictly greater than zero', async () => {
    const client = baseClient({ upsertBudget: vi.fn() });
    await openPlanPage(client);

    fireEvent.change(screen.getByLabelText('Budget amount'), { target: { value: '0' } });
    expect(screen.getByRole('button', { name: 'Save budget' })).toBeDisabled();
    fireEvent.submit(screen.getByRole('form', { name: 'Add or update budget' }));
    await waitFor(() => expect(client.planBudgets).toHaveBeenCalledTimes(1));
    expect(client.upsertBudget).not.toHaveBeenCalled();
  });

  it('retries an upsert with a fresh key after a 422 and the same key after a network failure', async () => {
    const upsertBudget = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error('Amount must be greater than 0.'), { status: 422 }))
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce({
        changed: true, revision: 3, affected_ids: ['2026-9:Groceries:'],
        undo_token: null, message: 'Budget saved.',
      });
    const client = baseClient({ upsertBudget });
    await openPlanPage(client);

    fireEvent.change(screen.getByLabelText('Budget amount'), { target: { value: '150' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: 'Amount must be greater than 0.' })).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    await waitFor(() => expect(upsertBudget).toHaveBeenCalledTimes(2));
    expect(upsertBudget.mock.calls[0][3]).toBeTruthy();
    expect(upsertBudget.mock.calls[0][3]).not.toBe(upsertBudget.mock.calls[1][3]);

    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    await waitFor(() => expect(upsertBudget).toHaveBeenCalledTimes(3));
    expect(upsertBudget.mock.calls[1][3]).toBe(upsertBudget.mock.calls[2][3]);
    expect(await screen.findByText('Budget saved.')).toBeInTheDocument();
  });

  it('disables the row delete button while the delete request is in flight', async () => {
    let releaseDelete: (value: unknown) => void = () => {};
    const deleteBudget = vi.fn().mockImplementation(
      () => new Promise((resolve) => { releaseDelete = resolve; }),
    );
    const client = baseClient({
      planBudgets: vi.fn().mockResolvedValue({ ...emptyBudgets(), rows: [budgetRow] }),
      deleteBudget,
    });
    renderPlanPage(client);

    fireEvent.click(await screen.findByRole('button', { name: 'Delete Housing & Utilities budget for September 2026' }));
    expect(client.deleteBudget).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm: delete Housing & Utilities budget for September 2026' }));
    const inFlight = screen.getByRole('button', { name: 'Confirm: delete Housing & Utilities budget for September 2026' });
    expect(inFlight).toBeDisabled();
    expect(screen.getByText('Deleting…')).toBeInTheDocument();

    releaseDelete({
      changed: true, revision: 5, affected_ids: [], undo_token: null, message: 'Budget deleted.',
    });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Delete Housing & Utilities budget for September 2026' })).toBeEnabled());
    await waitFor(() => expect(deleteBudget).toHaveBeenCalledTimes(1));
  });
});

function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

function plusOneYearIso(): string {
  const now = new Date();
  const next = new Date(now.getFullYear() + 1, now.getMonth(), now.getDate());
  return `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}-${String(next.getDate()).padStart(2, '0')}`;
}

describe('PlanPage savings money-flow', () => {
  it('renders the goals table and totals from the savings GET endpoint', async () => {
    const client = baseClient();
    renderPlanPage(client);

    await screen.findByRole('table', { name: 'Savings goals' });
    expect(client.savingsGoals).toHaveBeenCalledWith();
    const row = screen.getByRole('row', { name: /Emergency/ });
    expect(row).toHaveTextContent('€500.00');
    expect(row).toHaveTextContent('€10,000.00');
    expect(row).toHaveTextContent('5%');
    expect(row).toHaveTextContent('1.5%');
    expect(row).toHaveTextContent('EUR');
    expect(screen.getByRole('button', { name: 'Deposit to Emergency' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Withdraw from Emergency' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Rename Emergency' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Archive Emergency' })).toBeInTheDocument();
    // Unallocated cash from the goals endpoint (distinct from the page KPI).
    expect(screen.getByText('€1,200.00')).toBeInTheDocument();
  });

  it('creates a goal with the pinned body shape, CSRF, and an idempotency key', async () => {
    const createSavingsGoal = vi.fn().mockResolvedValue({
      changed: true, revision: 8, affected_ids: ['savings-1'],
      undo_token: null, message: 'Savings goal created.',
    });
    const client = baseClient({ createSavingsGoal });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    fireEvent.change(screen.getByLabelText('Goal name'), { target: { value: 'House' } });
    fireEvent.change(screen.getByLabelText('Target amount'), { target: { value: '10000' } });
    fireEvent.change(screen.getByLabelText('Interest rate (% per year)'), { target: { value: '1.5' } });
    fireEvent.change(screen.getByLabelText('Initial deposit amount'), { target: { value: '500' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create goal' }));

    await waitFor(() => expect(createSavingsGoal).toHaveBeenCalledWith({
      goal_name: 'House', target_amount: 10000, currency: 'EUR', interest_rate_pct: 1.5,
      initial_deposit: { amount: 500, currency: 'EUR', date: todayIso() },
    }, 'csrf-token', expect.any(String)));
    expect(await screen.findByText('Savings goal created.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.plan).toHaveBeenCalledTimes(2));
  });

  it('requires a name and a positive initial deposit before creating', async () => {
    const createSavingsGoal = vi.fn();
    const client = baseClient({ createSavingsGoal });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    const createButton = screen.getByRole('button', { name: 'Create goal' });
    expect(createButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Goal name'), { target: { value: 'House' } });
    expect(createButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Initial deposit amount'), { target: { value: '0' } });
    expect(createButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Initial deposit amount'), { target: { value: '500' } });
    expect(createButton).toBeEnabled();

    fireEvent.click(createButton);
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
    expect(createSavingsGoal).toHaveBeenCalledTimes(1);
  });

  it('records a deposit with the goal currency default and its own scope', async () => {
    const depositToSavings = vi.fn().mockResolvedValue({
      changed: true, revision: 9, affected_ids: ['savings-2'],
      undo_token: null, message: 'Deposit recorded.',
    });
    const client = baseClient({ depositToSavings });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    fireEvent.click(screen.getByRole('button', { name: 'Deposit to Emergency' }));
    const depositForm = screen.getByRole('form', { name: 'Deposit to Emergency' });
    expect(within(depositForm).getByLabelText('Currency')).toHaveValue('EUR');
    expect(within(depositForm).getByLabelText('Date')).toHaveValue(todayIso());
    fireEvent.change(within(depositForm).getByLabelText('Amount'), { target: { value: '250' } });
    fireEvent.click(within(depositForm).getByRole('button', { name: 'Record deposit' }));

    await waitFor(() => expect(depositToSavings).toHaveBeenCalledWith({
      goal_name: 'Emergency', amount: 250, currency: 'EUR', date: todayIso(),
    }, 'csrf-token', expect.any(String)));
    expect(await screen.findByText('Deposit recorded.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.plan).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('form', { name: 'Deposit to Emergency' })).toBeNull();
  });

  it('surfaces INSUFFICIENT_FUNDS verbatim and keeps the form open', async () => {
    const fundsMessage = 'Insufficient funds: need 250.00 EUR, have 120.00 EUR.';
    const depositToSavings = vi.fn().mockRejectedValue(
      Object.assign(new Error(fundsMessage), { status: 422, code: 'INSUFFICIENT_FUNDS' }),
    );
    const client = baseClient({ depositToSavings });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    fireEvent.click(screen.getByRole('button', { name: 'Deposit to Emergency' }));
    const depositForm = screen.getByRole('form', { name: 'Deposit to Emergency' });
    fireEvent.change(within(depositForm).getByLabelText('Amount'), { target: { value: '250' } });
    fireEvent.click(within(depositForm).getByRole('button', { name: 'Record deposit' }));

    await waitFor(() => expect(screen.getByRole('alert', { name: fundsMessage })).toBeInTheDocument());
    expect(screen.queryByText(/may have already succeeded/)).toBeNull();
    expect(screen.getByRole('form', { name: 'Deposit to Emergency' })).toBeInTheDocument();
    expect(client.savingsGoals).toHaveBeenCalledTimes(1);
  });

  it('records a withdrawal against the goal', async () => {
    const withdrawFromSavings = vi.fn().mockResolvedValue({
      changed: true, revision: 10, affected_ids: ['savings-3'],
      undo_token: null, message: 'Withdrawal recorded.',
    });
    const client = baseClient({ withdrawFromSavings });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    fireEvent.click(screen.getByRole('button', { name: 'Withdraw from Emergency' }));
    const withdrawForm = screen.getByRole('form', { name: 'Withdraw from Emergency' });
    fireEvent.change(within(withdrawForm).getByLabelText('Amount'), { target: { value: '200' } });
    fireEvent.change(within(withdrawForm).getByLabelText('Notes'), { target: { value: 'plumber' } });
    fireEvent.click(within(withdrawForm).getByRole('button', { name: 'Record withdrawal' }));

    await waitFor(() => expect(withdrawFromSavings).toHaveBeenCalledWith({
      goal_name: 'Emergency', amount: 200, currency: 'EUR', date: todayIso(), notes: 'plumber',
    }, 'csrf-token', expect.any(String)));
    expect(await screen.findByText('Withdrawal recorded.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
  });

  it('renames a goal, surfaces GOAL_NAME_TAKEN without the replay hint, then succeeds', async () => {
    const renameSavingsGoal = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error('Goal name already taken'), { status: 409, code: 'GOAL_NAME_TAKEN' }))
      .mockResolvedValueOnce({
        changed: true, revision: 11, affected_ids: [], undo_token: null, message: 'Goal renamed.',
      });
    const client = baseClient({ renameSavingsGoal });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    fireEvent.click(screen.getByRole('button', { name: 'Rename Emergency' }));
    const renameForm = screen.getByRole('form', { name: 'Rename Emergency' });
    fireEvent.change(within(renameForm).getByLabelText('New name'), { target: { value: 'Buffer' } });
    fireEvent.click(within(renameForm).getByRole('button', { name: 'Save name' }));

    await waitFor(() => expect(renameSavingsGoal).toHaveBeenCalledWith(
      { old_name: 'Emergency', new_name: 'Buffer' }, 'csrf-token', 'rev-g', expect.any(String),
    ));
    await waitFor(() => expect(screen.getByRole('alert', { name: 'Goal name already taken' })).toBeInTheDocument());
    expect(screen.queryByText(/may have already succeeded/)).toBeNull();

    fireEvent.click(within(renameForm).getByRole('button', { name: 'Save name' }));
    expect(await screen.findByText('Goal renamed.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
  });

  it('archives a goal and surfaces the GOAL_NOT_EMPTY blocker message verbatim', async () => {
    const blocker = 'Goal Emergency cannot be archived: balance 500.00 EUR is still allocated.';
    const archiveSavingsGoal = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error(blocker), { status: 422, code: 'GOAL_NOT_EMPTY' }))
      .mockResolvedValueOnce({
        changed: true, revision: 12, affected_ids: [], undo_token: null, message: 'Goal archived.',
      });
    const client = baseClient({ archiveSavingsGoal });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    fireEvent.click(screen.getByRole('button', { name: 'Archive Emergency' }));
    await waitFor(() => expect(archiveSavingsGoal).toHaveBeenCalledWith(
      { goal_name: 'Emergency' }, 'csrf-token', 'rev-g', expect.any(String),
    ));
    await waitFor(() => expect(screen.getByRole('alert', { name: blocker })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'Archive Emergency' }));
    expect(await screen.findByText('Goal archived.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.plan).toHaveBeenCalledTimes(2));
  });

  it('shows an error state when the savings goals list fails to load', async () => {
    const client = baseClient({ savingsGoals: vi.fn().mockRejectedValue(new Error('Savings offline')) });
    renderPlanPage(client);
    expect(await screen.findByRole('alert', { name: 'Savings offline' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Savings goals' })).toBeNull();
  });
});

describe('PlanPage term deposits', () => {
  it('renders the term table and the locked KPI from the terms GET payload', async () => {
    const client = baseClient();
    renderPlanPage(client);

    await screen.findByRole('table', { name: 'Term deposits' });
    expect(client.savingsTerms).toHaveBeenCalledWith();
    const row = screen.getByRole('row', { name: /CD-12/ });
    expect(row).toHaveTextContent('Renovation');
    expect(row).toHaveTextContent('€400.00');
    expect(row).toHaveTextContent('€403.25');
    expect(row).toHaveTextContent('€412.18');
    expect(row).toHaveTextContent('3%');
    expect(row).toHaveTextContent('2027-09-01');
    expect(row).toHaveTextContent('active');
    expect(screen.getByRole('button', { name: 'Settle CD-12' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Archive CD-12' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit CD-12' })).toBeInTheDocument();
    // The locked KPI comes straight from the GET payload.
    const termPanel = within(screen.getByRole('region', { name: 'Term deposits' }));
    expect(termPanel.getByText('Locked (term)')).toBeInTheDocument();
    expect(termPanel.getByText('€402.50')).toBeInTheDocument();
  });

  it('offers the savings goals as the term funding source', async () => {
    const client = baseClient();
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Savings goals' });

    const goalSelect = screen.getByLabelText('Funded from goal');
    expect(within(goalSelect).getAllByRole('option').map((option) => option.textContent))
      .toEqual(['Select a goal', 'Emergency']);
  });

  it('opens a term with the pinned body, CSRF, an idempotency key, and the pinned defaults', async () => {
    const openSavingsTerm = vi.fn().mockResolvedValue({
      changed: true, revision: 17, affected_ids: ['term-2'],
      undo_token: null, message: 'Term deposit opened.',
    });
    const client = baseClient({ openSavingsTerm });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Term deposits' });

    expect(screen.getByLabelText('Annual rate (%)')).toHaveValue(3);
    expect(screen.getByLabelText('Start date')).toHaveValue(todayIso());
    expect(screen.getByLabelText('Maturity date')).toHaveValue(plusOneYearIso());

    fireEvent.change(screen.getByLabelText('Funded from goal'), { target: { value: 'Emergency' } });
    fireEvent.change(screen.getByLabelText('Term name'), { target: { value: 'CD-12' } });
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '400' } });
    fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'bank CD' } });
    fireEvent.click(screen.getByRole('button', { name: 'Open term' }));

    await waitFor(() => expect(openSavingsTerm).toHaveBeenCalledWith({
      goal_name: 'Emergency', name: 'CD-12', amount: 400, currency: 'EUR',
      annual_rate_pct: 3, start_date: todayIso(), maturity_date: plusOneYearIso(),
      notes: 'bank CD',
    }, 'csrf-token', expect.any(String)));
    expect(await screen.findByText('Term deposit opened.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsTerms).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.plan).toHaveBeenCalledTimes(2));
    // The form resets its identity fields but keeps the pinned defaults.
    expect((screen.getByLabelText('Term name') as HTMLInputElement).value).toBe('');
    expect((screen.getByLabelText('Amount') as HTMLInputElement).value).toBe('');
    expect(screen.getByLabelText('Maturity date')).toHaveValue(plusOneYearIso());
  });

  it('requires a goal, a name, and a positive amount before opening', async () => {
    const openSavingsTerm = vi.fn();
    const client = baseClient({ openSavingsTerm });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Term deposits' });

    const openButton = screen.getByRole('button', { name: 'Open term' });
    expect(openButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Funded from goal'), { target: { value: 'Emergency' } });
    expect(openButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Term name'), { target: { value: 'CD-12' } });
    expect(openButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '0' } });
    expect(openButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '400' } });
    expect(openButton).toBeEnabled();

    fireEvent.click(openButton);
    await waitFor(() => expect(client.savingsTerms).toHaveBeenCalledTimes(2));
    expect(openSavingsTerm).toHaveBeenCalledTimes(1);
  });

  it('surfaces INSUFFICIENT_FUNDS and GOAL_NOT_FOUND verbatim without the replay hint', async () => {
    const fundsMessage = "Goal 'Emergency' holds 200.00 € — cannot lock 400.00 € into a term deposit.";
    const notFoundMessage = "Unknown savings goal 'Renovation'.";
    const openSavingsTerm = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error(fundsMessage), { status: 422, code: 'INSUFFICIENT_FUNDS' }))
      .mockRejectedValueOnce(Object.assign(new Error(notFoundMessage), { status: 404, code: 'GOAL_NOT_FOUND' }));
    const client = baseClient({ openSavingsTerm });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Term deposits' });

    const fillForm = () => {
      fireEvent.change(screen.getByLabelText('Funded from goal'), { target: { value: 'Emergency' } });
      fireEvent.change(screen.getByLabelText('Term name'), { target: { value: 'CD-12' } });
      fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '400' } });
    };
    fillForm();
    fireEvent.click(screen.getByRole('button', { name: 'Open term' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: fundsMessage })).toBeInTheDocument());
    expect(screen.queryByText(/may have already succeeded/)).toBeNull();

    fillForm();
    fireEvent.click(screen.getByRole('button', { name: 'Open term' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: notFoundMessage })).toBeInTheDocument());
    expect(screen.queryByText(/may have already succeeded/)).toBeNull();
    expect(client.savingsTerms).toHaveBeenCalledTimes(1);
  });

  it('settles a term with its own scope, busy state, and a full refresh', async () => {
    let releaseSettle: (value: unknown) => void = () => {};
    const settleSavingsTerm = vi.fn().mockImplementation(
      () => new Promise((resolve) => { releaseSettle = resolve; }),
    );
    const client = baseClient({ settleSavingsTerm });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Term deposits' });

    fireEvent.click(screen.getByRole('button', { name: 'Settle CD-12' }));
    const inFlight = screen.getByRole('button', { name: 'Settle CD-12' });
    expect(inFlight).toBeDisabled();
    expect(screen.getByText('Settling…')).toBeInTheDocument();

    releaseSettle({
      changed: true, revision: 18, affected_ids: ['term-1'],
      undo_token: null, message: 'Term deposit settled.',
    });
    await waitFor(() => expect(settleSavingsTerm).toHaveBeenCalledWith('term-1', 'csrf-token', 'rev-t', expect.any(String)));
    expect(await screen.findByText('Term deposit settled.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsTerms).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.savingsGoals).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(client.plan).toHaveBeenCalledTimes(2));
  });

  it('archives a term and surfaces the active-term guard message verbatim', async () => {
    const blocker = "'CD-12' is an active term holding 400.00 €. Withdraw (settle) it first — deleting it would lose track of the money.";
    const archiveSavingsTerm = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error(blocker), { status: 422, code: 'MUTATION_REJECTED' }))
      .mockResolvedValueOnce({
        changed: true, revision: 19, affected_ids: ['term-1'],
        undo_token: null, message: 'Term deposit archived.',
      });
    const client = baseClient({ archiveSavingsTerm });
    await openPlanPage(client);
    await screen.findByRole('table', { name: 'Term deposits' });

    fireEvent.click(screen.getByRole('button', { name: 'Archive CD-12' }));
    await waitFor(() => expect(archiveSavingsTerm).toHaveBeenCalledWith('term-1', 'csrf-token', 'rev-t', expect.any(String)));
    await waitFor(() => expect(screen.getByRole('alert', { name: blocker })).toBeInTheDocument());
    expect(screen.queryByText(/may have already succeeded/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Archive CD-12' }));
    expect(await screen.findByText('Term deposit archived.')).toBeInTheDocument();
    await waitFor(() => expect(client.savingsTerms).toHaveBeenCalledTimes(2));
  });

  it('shows an error state when the terms list fails to load', async () => {
    const client = baseClient({ savingsTerms: vi.fn().mockRejectedValue(new Error('Terms offline')) });
    renderPlanPage(client);
    expect(await screen.findByRole('alert', { name: 'Terms offline' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Term deposits' })).toBeNull();
  });
});
