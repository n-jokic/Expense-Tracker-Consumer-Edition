import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from './App';

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
  window.sessionStorage.clear();
  vi.unstubAllGlobals();
});

describe('App', () => {
  it('renders the accessible shell and home placeholder', () => {
    render(<App />);
    expect(screen.getByRole('navigation', { name: 'Primary navigation' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Home' })).toBeInTheDocument();
    expect(screen.getByText('No expenses yet')).toBeInTheDocument();
  });

  it('exposes the planned areas through keyboard-friendly navigation', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('link', { name: 'Insights' }));
    fireEvent.click(screen.getByRole('link', { name: 'Dashboards' }));
    expect(screen.getByRole('heading', { name: 'Dashboards' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Create dashboard' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No dashboards yet. Create one to get started.' })).toBeInTheDocument();
  });

  it('offers the Import area and renders its placeholder outside a live session', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('link', { name: 'Activity' }));
    fireEvent.click(screen.getByRole('link', { name: 'Import' }));
    expect(screen.getByRole('heading', { name: 'Import' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Import is ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the Activity placeholder without a request outside a live session', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    fireEvent.click(screen.getByRole('link', { name: 'Activity' }));
    expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Activity is ready for the next feature slice.' })).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('opens the live Activity page with its history in a live session', async () => {
    window.sessionStorage.setItem('expense-tracker-native-session', '1');
    const period = { start: '2026-09-01', end_exclusive: '2026-10-01' };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      const answers: Array<[string, unknown]> = [
        ['/session', { authenticated: true, user: { id: 1 }, csrf_token: 'csrf', setup_complete: true }],
        ['/activity/expenses', { count: 0, period, total_eur: 0, expenses: [] }],
        ['/activity/history', { items: [{
          id: 'expense-1', date: '2026-09-09', category: 'Other', subcategory: '', description: 'Groceries',
          amount: 12, currency: 'EUR', amount_eur: 12, notes: '', revision: 'rev-1',
        }], total: 1, offset: 0 }],
      ];
      const answer = answers.find(([part]) => url.includes(part));
      return Promise.resolve(answer
        ? new Response(JSON.stringify(answer[1]), { status: 200 })
        : new Response('{}', { status: 500 }));
    }));
    render(<App />);
    fireEvent.click(await screen.findByRole('link', { name: 'Activity' }));
    expect(await screen.findByLabelText('Expense list')).toHaveTextContent('Groceries');
    expect(screen.getByRole('form', { name: 'Add expense' })).toBeInTheDocument();
  });

  it('does not fetch protected dashboards in the non-live shell', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    fireEvent.click(screen.getByRole('link', { name: 'Insights' }));
    fireEvent.click(screen.getByRole('link', { name: 'Dashboards' }));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Create' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Preview draft' })).toBeDisabled();
  });

  it('adds a canonical panel and reloads its data in an authenticated session', async () => {
    window.location.hash = '#startup_secret=native-secret';
    const dashboard = {
      id: '11111111-1111-4111-8111-111111111111', user_id: 1, name: 'Monthly board',
      scope: 'PERSONAL', household_id: null, definition_json: { schema_version: 1, panels: [] },
      definition_version: 1, revision: 1, is_default: false,
      created_at: '2026-09-05T00:00:00Z', updated_at: '2026-09-05T00:00:00Z',
    };
    const updatedDashboard = {
      ...dashboard,
      revision: 2,
      definition_json: {
        schema_version: 1,
        panels: [{
          id: '22222222-2222-4222-8222-222222222222', title: 'Spending by month',
          visualization: 'Line', format: 'CURRENCY',
          query: {
            dataset: 'EXPENSES', metric: 'expense.total', dimensions: ['month'], filters: [],
            period: { mode: 'DASHBOARD' }, comparison: 'NONE', sort: [], limit: 100,
          },
        }],
      },
    };
    const period = { start: '2026-09-01', end_exclusive: '2026-10-01' };
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const path = String(url);
      const answers: Array<[string, unknown]> = [
        ['/session/exchange', { ready: true }],
        ['/login', { user: { id: 1 }, csrf_token: 'csrf' }],
        ['/session', { authenticated: false, user: null, csrf_token: null }],
        ['/home/charts', {
          period, savings_target_pct: 0, savings_goal_pct: 0,
          sparklines: { income: [], expenses: [] }, category_totals: [],
          budget_vs_actual: [], monthly_trend: [], savings_balance: [],
          allocation: [], top_expenses: [],
        }],
        ['/home/overview', {
          period, income_eur: 0, previous_income_eur: 0, expenses_eur: 0, previous_expenses_eur: 0,
          saved_eur: 0, after_funding_eur: 0, savings_rate_pct: 0, fixed_costs_eur: 0, bill_count: 0,
          debt_eur: 0, debt_free_date: null, net_worth_eur: 0, upcoming_bills: [],
          allocation: { unallocated_eur: 0, received_eur: 0, spent_eur: 0, allocated_eur: 0 },
          month_plan: { budgets_eur: 0, spent_eur: 0, reserve_eur: 0, unpaid_bills: 0 },
          fun_money: { spent_eur: 0, allowance_eur: 0, bonus_eur: 0 },
          panels: [], panels_revision: 'r', in_household: false,
        }],
        ['/home/presets', { presets: [], revision: 'r', categories: {}, currencies: [] }],
        ['/home?', { period, kpis: [], attention_items: [], recent_activity: [] }],
        [`/dashboards/${dashboard.id}/data`, {
          dashboard_id: dashboard.id,
          panels: [{ panel_id: updatedDashboard.definition_json.panels[0].id, title: 'Spending by month', query: updatedDashboard.definition_json.panels[0].query, rows: [{ month: '2026-09', 'expense.total': 12.5 }] }],
        }],
        ['/dashboards', init?.method === 'PATCH' ? updatedDashboard : [dashboard]],
      ];
      const answer = answers.find(([part]) => path.includes(part));
      if (!answer) throw new Error(`unexpected request ${path}`);
      return new Response(JSON.stringify(answer[1]), { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<App />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'user' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    fireEvent.click(await screen.findByRole('link', { name: 'Insights' }));
    fireEvent.click(screen.getByRole('link', { name: 'Dashboards' }));
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Monthly board' })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'Add spending panel' }));
    await waitFor(() => expect(screen.getByText('2026-09')).toBeInTheDocument());

    const patchBody = JSON.parse(String(fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH')?.[1]?.body));
    expect(patchBody.definition_json.panels[0]).toEqual({
      id: expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/),
      title: 'Spending by month', visualization: 'Line', format: 'CURRENCY',
      query: {
        dataset: 'EXPENSES', metric: 'expense.total', dimensions: ['month'], filters: [],
        period: { mode: 'DASHBOARD' }, comparison: 'NONE', sort: [], limit: 100,
      },
    });
  });

  it('shows the sign-in page when Sign out finds an ended session', async () => {
    window.sessionStorage.setItem('expense-tracker-native-session', '1');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => Promise.resolve(
      init?.method === 'DELETE'
        ? new Response(JSON.stringify({ error: { code: 'UNAUTHENTICATED', message: 'Authentication required' } }), { status: 401 })
        : url.endsWith('/session')
          ? new Response(JSON.stringify({ authenticated: true, user: { id: 1 }, csrf_token: 'csrf', setup_complete: true }), { status: 200 })
          : new Response('{}', { status: 500 }))));
    render(<App />);
    fireEvent.click(await screen.findByRole('link', { name: 'Settings' }));
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });

  it('exchanges the native startup fragment before showing login', async () => {
    window.location.hash = '#startup_secret=native-secret';
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ ready: true }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ authenticated: false, user: null, csrf_token: null }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument());
    expect(window.location.hash).toBe('');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'POST', credentials: 'include' });
  });
});
