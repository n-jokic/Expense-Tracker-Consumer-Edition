import { cleanup, fireEvent, render as renderBare, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { InsightsPage } from './InsightsPage';
import type { ApiClient, InsightsOverview, InsightsResponse } from '../api/client';

afterEach(cleanup);

const render = (page: ReactElement) => renderBare(page, { wrapper: MemoryRouter });

const data: InsightsResponse = {
  period: { start: '2026-08-01', end_exclusive: '2026-09-01' },
  trend: { current_eur: 25, previous_eur: 10, change_pct: 150, direction: 'up' },
  top_categories: [{ category: 'Food', amount_eur: 25 }],
  unusual_expenses: [],
  forecast: {
    total_eur: 120, lower_eur: 100, upper_eur: 140, fallback: false,
    history_months: 6, selected_model: 'moving_average', selection_reason: 'validated',
    backtest_origins: 3,
    metrics: [{ model: 'mean_3', mae_eur: 12.345, smape_pct: 4.5, bias_eur: -1.5 }],
    by_category: [{ category: 'Travel', amount_eur: 64.2 }],
  },
  anomalies: [],
  forecast_depth: {
    cycle_start: '2026-03-10', cycle_end: '2026-04-09', cycle_anchored: true,
    days_in_period: 31, days_elapsed: 11, days_remaining: 20,
    spent_so_far_eur: 100, daily_avg_eur: 9.09,
    projected_total_eur: 281.8, lower_eur: 239.53, upper_eur: 324.07,
    band_basis: 'naive_15pct', method: 'average', salary_eur: 500,
    fixed_eur: 30, discretionary_eur: 251.8, under_fixed: false,
    budget_total_eur: 0, on_track: true,
    over_under_eur: 281.8, target_per_day_eur: 0,
  },
  subscriptions: [
    {
      description: 'Spotify Premium', category: 'Fun', amount_eur: 15, price: 16.5, price_currency: 'USD', monthly_price: 16.5, monthly_eur: 15,
      months_seen: 4, avg_gap_days: 30, cadence: 'monthly',
      amount_change_pct: 50,
      price_change_narrative: 'Spotify Premium appears to have increased from €10.00 to €15.00 on 2026-04-05.',
      last_date: '2026-04-05', bills: [],
    },
  ],
};

const overview: InsightsOverview = {
  cards: [
    { severity: 'error', text: "You've already exceeded your monthly budget of **€50.00**! Time to slow down spending." },
  ],
  categories: [{ category: 'Clothes', current_eur: 30, previous_eur: 40, change_pct: -25, direction: 'down' }],
};
const rest = {
  dailySpending: async () => ({
    through: '2026-08-02', previous_start: '2026-07-01',
    current_eur: [5, 20], previous_eur: [10, ...Array(30).fill(0)],
  }),
  insightsOverview: () => Promise.resolve(overview),
  aiSettings: () => Promise.resolve({ ai_provider: 'none' }),
};

describe('InsightsPage', () => {
  it('links to every section, also without a forecast', async () => {
    const client = { ...rest, insights: vi.fn().mockResolvedValue({ ...data, forecast_depth: null }) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    const index = await screen.findByRole('navigation', { name: 'Insights sections' });
    for (const link of within(index).getAllByRole('link')) {
      const heading = screen.getByRole('heading', { name: link.textContent!, level: 2 });
      expect(link).toHaveAttribute('href', `/#${heading.id.replace('-heading', '')}`);
    }
    expect(screen.getByText('The scenario needs the forecast.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'recurring bills' })).toHaveAttribute('href', '/plan#recurring');
  });

  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { ...rest, insights: vi.fn() } as unknown as ApiClient;
    render(<InsightsPage client={client} live={false} csrfToken={null} />);
    expect(screen.getByRole('heading', { name: 'Insights' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Insights are ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the service-backed trend and forecast', async () => {
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Insights' })).toBeInTheDocument());
    expect(screen.getByText('Food')).toBeInTheDocument();
    expect(screen.getByText(/^1 Aug 2026 – 31 Aug 2026 · /)).toBeInTheDocument();
    expect(screen.getByText('€120.00')).toBeInTheDocument();
    expect(screen.getByText('150.0%')).toBeInTheDocument();
  });

  it('compares matching days, inspects exact totals and switches to daily amounts', async () => {
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    const inspect = await screen.findByRole('slider', { name: 'Inspect spending by day' });
    expect(inspect).toHaveAttribute('aria-valuetext', 'Day 2 · Aug €25.00 · Jul €10.00');
    fireEvent.change(inspect, { target: { value: '1' } });
    expect(inspect).toHaveAttribute('aria-valuetext', 'Day 1 · Aug €5.00 · Jul €10.00');
    fireEvent.change(inspect, { target: { value: '3' } });
    expect(inspect).toHaveAttribute('aria-valuetext', 'Day 3 · Aug — · Jul €10.00');
    fireEvent.click(screen.getByRole('button', { name: 'Calendar' }));
    fireEvent.click(screen.getByRole('button', { name: 'Aug 2, €20.00' }));
    expect(screen.getByText('Aug 2 · €20.00')).toBeInTheDocument();
  });

  it('compares only shared dates when the previous month is shorter', async () => {
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data), dailySpending: async () => ({
      through: '2026-03-31', previous_start: '2026-02-01',
      current_eur: [10, ...Array(29).fill(0), 90], previous_eur: [10, ...Array(27).fill(0)],
    }) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText('Same spending as Feb through day 28')).toBeInTheDocument();
    const slider = screen.getByRole('slider', { name: 'Inspect spending by day' });
    fireEvent.change(slider, { target: { value: '31' } });
    expect(slider).toHaveAttribute('aria-valuetext', 'Day 31 · Mar €100.00 · Feb —');
  });

  it('keeps other insights available if the daily request fails', async () => {
    const client = { ...rest, dailySpending: vi.fn().mockRejectedValue(new Error('Daily data unavailable')),
      insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText('Daily data unavailable')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Category comparison' })).toBeInTheDocument();
  });

  it('renders the salary-cycle forecast section with band and pacing', async () => {
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Salary-cycle forecast' })).toBeInTheDocument());
    expect(screen.getByText('2026-03-10 → 2026-04-09')).toBeInTheDocument();
    expect(screen.getByText(/31 days · 11 in · 20 left/)).toBeInTheDocument();
    // The projection, and the spend of the unchanged savings scenario.
    expect(screen.getAllByText('€281.80')).toHaveLength(2);
    expect(screen.getByText(/€239.53 – €324.07/)).toBeInTheDocument();
    expect(screen.getByText('€100.00')).toBeInTheDocument();
    expect(screen.getByText('€9.09')).toBeInTheDocument();
    expect(screen.getByText('€30.00 / €251.80')).toBeInTheDocument();
    expect(screen.getByText('No budget set for this cycle.')).toBeInTheDocument();
  });

  it.each([
    [{ budget_total_eur: 300, over_under_eur: -18.2 }, 'On track', '€18.20 under'],
    [{ budget_total_eur: 200, over_under_eur: 81.8, on_track: false, target_per_day_eur: 5 }, 'Overspend risk', '€81.80 over'],
  ])('says how far the projection is from the budget', async (change, verdict, amount) => {
    const client = {
      ...rest, insights: vi.fn().mockResolvedValue({ ...data, forecast_depth: { ...data.forecast_depth!, ...change } }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText(verdict)).toBeInTheDocument();
    expect(screen.getByText(amount)).toBeInTheDocument();
  });

  it('recomputes the savings scenario from the two sliders', async () => {
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    // 500 - 281.80 = 218.20, which is 44% of 500.
    expect(await screen.findByText('€218.20')).toBeInTheDocument();
    expect(screen.getByText('44%')).toBeInTheDocument();
    // Bills 30 * 1.5 = 45, so the spend is 296.80 and 250 of income is not enough.
    fireEvent.change(screen.getByLabelText(/Change fixed bills/), { target: { value: '50' } });
    fireEvent.change(screen.getByLabelText(/Monthly income/), { target: { value: '250' } });
    expect(screen.getByText('€296.80')).toBeInTheDocument();
    expect(screen.getByText('-€46.80')).toBeInTheDocument();
    expect(screen.getByText('This scenario spends more than you earn.')).toBeInTheDocument();
  });

  it('asks for a salary when the scenario has none', async () => {
    const client = {
      ...rest, insights: vi.fn().mockResolvedValue({ ...data, forecast_depth: { ...data.forecast_depth!, salary_eur: 0 } }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByRole('link', { name: 'Set your salary' })).toHaveAttribute('href', '/income#salary');
    expect(screen.queryByLabelText(/Monthly income/)).not.toBeInTheDocument();
  });

  it('shows the backtest, or why there is none, and the category forecast', async () => {
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByRole('table', { name: 'Model backtest' })).toHaveTextContent('mean 312.354.50-1.50');
    expect(screen.getByText(/3 rolling origins · validated/)).toBeInTheDocument();
    expect(screen.getByText('€64.20')).toBeInTheDocument();
    cleanup();
    const short = { ...data, forecast: { ...data.forecast, backtest_origins: 0, metrics: [], by_category: [] } };
    render(<InsightsPage client={{ ...rest, insights: vi.fn().mockResolvedValue(short) } as unknown as ApiClient} live csrfToken="csrf" />);
    expect(await screen.findByRole('status', { name: 'No backtest yet. The model needs at least 3 rolling origins of history.' })).toBeInTheDocument();
  });

  it('loads another method and says when the model has no history', async () => {
    const cycleForecast = vi.fn().mockImplementation((method: string) => Promise.resolve(
      method === 'recent' ? { ...data.forecast_depth, method, projected_total_eur: 400 } : data.forecast_depth));
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data), cycleForecast } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    fireEvent.change(await screen.findByLabelText('Forecast method'), { target: { value: 'recent' } });
    expect(await screen.findByText('€400.00')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Forecast method'), { target: { value: 'model' } });
    expect(await screen.findByText(/Not enough history for the model yet/)).toBeInTheDocument();
    expect(cycleForecast.mock.calls).toEqual([['recent'], ['model']]);
  });

  it('adds a detected subscription to the recurring bills', async () => {
    const createRecurring = vi.fn().mockResolvedValue({ message: 'Template saved.' });
    const client = { ...rest, insights: vi.fn().mockResolvedValue(data), createRecurring } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText('Spotify Premium')).toBeInTheDocument();
    expect(screen.getByText(/monthly · 4 months · every ~30 days/)).toBeInTheDocument();
    expect(screen.getByText('Spotify Premium appears to have increased from €10.00 to €15.00 on 2026-04-05.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add Spotify Premium to recurring bills' }));
    expect(await screen.findByText('Template saved.')).toBeInTheDocument();
    expect(createRecurring).toHaveBeenCalledWith(expect.objectContaining({
      description: 'Spotify Premium', category: 'Fun', amount: 16.5, currency: 'USD', active: true,
    }), 'csrf', expect.any(String));
  });

  // NJO-169: a second bill of the same subscription would count twice.
  it('offers to update the bill with the old price instead of adding a second one', async () => {
    const [spotify] = data.subscriptions;
    const old = { id: 'b1', description: 'Spotify', category: 'Fun', due_day: 5, start_month: null, amount: 10, currency: 'EUR', amount_eur: 10, same_price: false };
    const template = {
      id: 'b1', description: 'Spotify', category: 'Fun', subcategory: 'Music', amount: 10, currency: 'EUR', amount_eur: 10,
      due_day: 5, due_date: null, start_month: null, notes: 'card', active: true, state: 'due', sort_order: 0, revision: 'r1',
    };
    const insights = vi.fn()
      .mockResolvedValueOnce({ ...data, subscriptions: [{ ...spotify, bills: [old] }] })
      .mockResolvedValue({ ...data, subscriptions: [{ ...spotify, bills: [{ ...old, amount: 16.5, currency: 'USD', amount_eur: 15, same_price: true }] }] });
    const updateRecurring = vi.fn().mockResolvedValue({ message: 'Template updated.' });
    const createRecurring = vi.fn();
    const client = {
      ...rest, insights, updateRecurring, createRecurring, recurring: () => Promise.resolve({ items: [template] }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText('In your recurring bills: Spotify, €10.00, Fun, due on day 5.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add Spotify Premium to recurring bills' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add another recurring bill for Spotify Premium' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Update bill Spotify, €10.00, Fun, due on day 5 to €15.00 (16.50 USD)' }));
    expect(await screen.findByText('Template updated.')).toBeInTheDocument();
    expect(updateRecurring).toHaveBeenCalledExactlyOnceWith('b1', {
      description: 'Spotify', category: 'Fun', subcategory: 'Music', amount: 16.5, currency: 'USD',
      due_day: 5, start_month: null, notes: 'card', active: true,
    }, 'csrf', 'r1', expect.any(String));
    expect(createRecurring).not.toHaveBeenCalled();
    // The bill has the price now, so nothing is left to do.
    expect(await screen.findByText('In your recurring bills: Spotify, €15.00 (16.50 USD), Fun, due on day 5.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Spotify/ })).not.toBeInTheDocument();
  });

  it('tells two bills of one payee apart', async () => {
    const [spotify] = data.subscriptions;
    const bill = { id: 'b1', description: 'Apple', category: 'Fun', due_day: 5, start_month: null, amount: 10, currency: 'EUR', amount_eur: 10, same_price: false };
    const bills = [bill, { ...bill, id: 'b2', category: 'Health', due_day: 20, start_month: '2030-01' }];
    render(<InsightsPage live csrfToken="csrf" client={{
      ...rest, insights: vi.fn().mockResolvedValue({ ...data, subscriptions: [{ ...spotify, bills }] }),
    } as unknown as ApiClient} />);
    expect(await screen.findByText(/^In your recurring bills:/)).toHaveTextContent(
      'Apple, €10.00, Fun, due on day 5 · Apple, €10.00, Health, due on day 20, from 2030-01. Each one counts.');
    expect(screen.getByRole('button', { name: /^Update Apple, €10.00, Fun, due on day 5 to/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Update Apple, €10.00, Health, due on day 20, from 2030-01 to/ })).toBeInTheDocument();
  });

  // NJO-172: a bill counts every month, so another cadence gives the average.
  it.each([
    ['weekly', 'each week', 71.5, 65], ['quarterly', 'every 3 months', 5.5, 5], ['annual', 'each year', 1.38, 1.25],
  ])('adds a %s payment as its average per month and shows it first', async (cadence, every, monthly_price, monthly_eur) => {
    const [spotify] = data.subscriptions;
    const createRecurring = vi.fn().mockResolvedValue({ message: 'Template saved.' });
    const client = {
      ...rest, createRecurring, insights: vi.fn().mockResolvedValue({ ...data, subscriptions: [{ ...spotify, cadence, monthly_price, monthly_eur }] }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    const average = `€${monthly_eur.toFixed(2)} (${monthly_price.toFixed(2)} USD)`;
    expect(await screen.findByText(`Paid ${every}. A recurring bill counts every month, so it gets the average: ${average} a month. Plan does not ask you to log it.`)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: `Add Spotify Premium to recurring bills as ${average} a month` }));
    expect(await screen.findByText('Template saved.')).toBeInTheDocument();
    expect(createRecurring).toHaveBeenCalledWith(expect.objectContaining({
      amount: monthly_price, currency: 'USD', notes: `Detected from your spending. Average of 16.50 USD ${every}.`,
    }), 'csrf', expect.any(String));
  });

  it.each([
    ['annual', 'mine', 'mine Average of 120.00 EUR each year.'],
    ['annual', '', 'Average of 120.00 EUR each year.'],
    ['annual', 'mine Average of 100.00 EUR each year. more', 'mine more Average of 120.00 EUR each year.'],
    ['monthly', 'mine Average of 40.00 EUR every 3 months.', 'mine'],
    ['monthly', 'Average of 1.00 EUR each week. Average of 40.00 EUR every 3 months.', ''],
    ['monthly', ' mine ', ' mine '],
  ])('updates a bill of a payment that is %s with the notes "%s"', async (cadence, notes, expected) => {
    const [spotify] = data.subscriptions;
    const bill = { id: 'b1', description: 'Domain', category: 'Fun', due_day: null, start_month: null, amount: 120, currency: 'EUR', amount_eur: 120, same_price: false };
    const updateRecurring = vi.fn().mockResolvedValue({ message: 'Template updated.' });
    const client = {
      ...rest, updateRecurring, insights: vi.fn().mockResolvedValue({ ...data, subscriptions: [
        { ...spotify, cadence, amount_eur: 120, price: 120, price_currency: 'EUR', monthly_price: 10, monthly_eur: 10, bills: [bill] }] }),
      recurring: () => Promise.resolve({ items: [{ ...bill, subcategory: '', notes, active: true, revision: 'r1' }] }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    fireEvent.click(await screen.findByRole('button', { name: /^Update bill Domain, €120.00, Fun to €10.00/ }));
    expect(await screen.findByText('Template updated.')).toBeInTheDocument();
    expect(updateRecurring).toHaveBeenCalledExactlyOnceWith('b1', expect.objectContaining({ amount: 10, currency: 'EUR', notes: expected }), 'csrf', 'r1', expect.any(String));
  });

  it('says so when the notes of the bill have no room for the average', async () => {
    const [spotify] = data.subscriptions;
    const bill = { id: 'b1', description: 'Domain', category: 'Fun', due_day: null, start_month: null, amount: 120, currency: 'EUR', amount_eur: 120, same_price: false };
    const updateRecurring = vi.fn();
    const client = {
      ...rest, updateRecurring, insights: vi.fn().mockResolvedValue({ ...data, subscriptions: [{ ...spotify, cadence: 'annual', bills: [bill] }] }),
      recurring: () => Promise.resolve({ items: [{ ...bill, subcategory: '', notes: 'x'.repeat(480), active: true, revision: 'r1' }] }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    fireEvent.click(await screen.findByRole('button', { name: /^Update bill Domain/ }));
    expect(await screen.findByText(/The notes of this bill are too long/)).toBeInTheDocument();
    expect(updateRecurring).not.toHaveBeenCalled();
  });

  it.each([{ amount: 11 }, { description: 'Gym' }, { due_day: 20 }])('does not update a bill that has %o now', async (change) => {
    const [spotify] = data.subscriptions;
    const bill = { id: 'b1', description: 'Spotify', category: 'Fun', due_day: null, start_month: null, amount: 10, currency: 'EUR', amount_eur: 10, same_price: false };
    const updateRecurring = vi.fn();
    const client = {
      ...rest, updateRecurring, insights: vi.fn().mockResolvedValue({ ...data, subscriptions: [{ ...spotify, bills: [bill] }] }),
      recurring: () => Promise.resolve({ items: [{ ...bill, ...change, active: true, revision: 'r2' }] }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    fireEvent.click(await screen.findByRole('button', { name: /^Update bill Spotify/ }));
    expect(await screen.findByText('This bill was changed or removed elsewhere. Look at it again.')).toBeInTheDocument();
    expect(updateRecurring).not.toHaveBeenCalled();
  });

  it('shows the cards with bold text and the category comparison', async () => {
    const anomalies = [{ date: '2026-08-04', description: 'Boots', category: 'Clothes', amount_eur: 90, anomaly_score: 1, severity: 'high', reasons: ['3× your normal Clothes transaction', 'New merchant'] }];
    const client = { ...rest, insights: vi.fn().mockResolvedValue({ ...data, anomalies }) } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText(/2026-08-04 · high · 3× your normal Clothes transaction • New merchant/)).toBeInTheDocument();
    expect((await screen.findByText('€50.00')).tagName).toBe('STRONG');
    expect(screen.getByRole('img', { name: 'error' })).toBeInTheDocument();
    fireEvent.click(screen.getByText(/View all 1 category/));
    expect(screen.getByRole('table', { name: 'Categories by month' })).toHaveTextContent('Clothes€30.00€40.00▼ 25.0%');
    // No provider, so there is no AI summary.
    expect(screen.queryByRole('button', { name: 'Write an AI summary' })).not.toBeInTheDocument();
  });

  it('shows no percentage when the last month has no spending', async () => {
    const trend = { current_eur: 25, previous_eur: 0, change_pct: 100, direction: 'up' };
    const categories = [{ category: 'Clothes', current_eur: 25, previous_eur: 0, change_pct: 100, direction: 'up' as const }];
    const client = {
      ...rest, insights: vi.fn().mockResolvedValue({ ...data, trend }), insightsOverview: () => Promise.resolve({ cards: [], categories }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect((await screen.findByText('Change', { selector: 'p' })).parentElement).toHaveTextContent('Change—');
    fireEvent.click(await screen.findByText(/View all 1 category/));
    expect((await screen.findByRole('table', { name: 'Categories by month' })).querySelector('tbody')).toHaveTextContent(/^Clothes€25.00€0.00No prior spend$/);
  });

  it('says what the API provider gets and sends it only on request', async () => {
    const insightsSummary = vi.fn().mockResolvedValue({ summary: 'You spent 25 EUR.', message: null });
    const client = {
      ...rest, insights: vi.fn().mockResolvedValue(data), insightsSummary,
      aiSettings: () => Promise.resolve({ ai_provider: 'api', api_key_set: true }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText(/the external provider gets these figures/)).toBeInTheDocument();
    expect(insightsSummary).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Write an AI summary' }));
    expect(await screen.findByText('You spent 25 EUR.')).toBeInTheDocument();
    expect(insightsSummary).toHaveBeenCalledWith('csrf');
  });

  it('renders the empty states for the new insights sections', async () => {
    const client = {
      ...rest, insights: vi.fn().mockResolvedValue({ ...data, forecast_depth: null, subscriptions: [] }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live csrfToken="csrf" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Salary-cycle forecast' })).toBeInTheDocument());
    expect(screen.getByRole('status', { name: 'Log expenses to see a forecast.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No recurring subscriptions detected.' })).toBeInTheDocument();
  });
});
