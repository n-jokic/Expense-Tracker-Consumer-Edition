import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { InsightsPage } from './InsightsPage';
import type { ApiClient, InsightsResponse } from '../api/client';

afterEach(cleanup);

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
      description: 'Spotify Premium', category: 'Fun', amount_eur: 12.5,
      months_seen: 4, avg_gap_days: 30, cadence: 'monthly',
      amount_change_pct: 50,
      price_change_narrative: 'Spotify Premium appears to have increased from €10.00 to €15.00.',
      last_date: '2026-04-05',
    },
  ],
};

describe('InsightsPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { insights: vi.fn() } as unknown as ApiClient;
    render(<InsightsPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Insights' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Insights are ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the service-backed trend and forecast', async () => {
    const client = { insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Insights' })).toBeInTheDocument());
    expect(screen.getByText('Food')).toBeInTheDocument();
    expect(screen.getByText('€120.00')).toBeInTheDocument();
    expect(screen.getByText('150.0%')).toBeInTheDocument();
  });

  it('renders the salary-cycle forecast section with band and pacing', async () => {
    const client = { insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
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
      insights: vi.fn().mockResolvedValue({ ...data, forecast_depth: { ...data.forecast_depth!, ...change } }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
    expect(await screen.findByText(verdict)).toBeInTheDocument();
    expect(screen.getByText(amount)).toBeInTheDocument();
  });

  it('recomputes the savings scenario from the two sliders', async () => {
    const client = { insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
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
      insights: vi.fn().mockResolvedValue({ ...data, forecast_depth: { ...data.forecast_depth!, salary_eur: 0 } }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
    expect(await screen.findByRole('status', { name: 'Set your salary on the Income page to model savings.' })).toBeInTheDocument();
    expect(screen.queryByLabelText(/Monthly income/)).not.toBeInTheDocument();
  });

  it('shows the backtest, or why there is none, and the category forecast', async () => {
    const client = { insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
    expect(await screen.findByRole('table', { name: 'Model backtest' })).toHaveTextContent('mean 312.354.50-1.50');
    expect(screen.getByText(/3 rolling origins · validated/)).toBeInTheDocument();
    expect(screen.getByText('€64.20')).toBeInTheDocument();
    cleanup();
    const short = { ...data, forecast: { ...data.forecast, backtest_origins: 0, metrics: [], by_category: [] } };
    render(<InsightsPage client={{ insights: vi.fn().mockResolvedValue(short) } as unknown as ApiClient} live />);
    expect(await screen.findByRole('status', { name: 'No backtest yet. The model needs at least 3 rolling origins of history.' })).toBeInTheDocument();
  });

  it('loads another method and says when the model has no history', async () => {
    const cycleForecast = vi.fn().mockImplementation((method: string) => Promise.resolve(
      method === 'recent' ? { ...data.forecast_depth, method, projected_total_eur: 400 } : data.forecast_depth));
    const client = { insights: vi.fn().mockResolvedValue(data), cycleForecast } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
    fireEvent.change(await screen.findByLabelText('Forecast method'), { target: { value: 'recent' } });
    expect(await screen.findByText('€400.00')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Forecast method'), { target: { value: 'model' } });
    expect(await screen.findByText(/Not enough history for the model yet/)).toBeInTheDocument();
    expect(cycleForecast.mock.calls).toEqual([['recent'], ['model']]);
  });

  it('renders the read-only subscription watch without an add action', async () => {
    const client = { insights: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Subscriptions' })).toBeInTheDocument());
    expect(screen.getByText('Spotify Premium')).toBeInTheDocument();
    expect(screen.getByText(/monthly · 4 months · every ~30 days/)).toBeInTheDocument();
    expect(screen.getByText('€12.50')).toBeInTheDocument();
    expect(screen.getByText('Spotify Premium appears to have increased from €10.00 to €15.00.')).toBeInTheDocument();
    // Read-only slice: the legacy "Add"-to-recurring action is deferred.
    expect(screen.queryByRole('button', { name: /add/i })).not.toBeInTheDocument();
  });

  it('renders the empty states for the new insights sections', async () => {
    const client = {
      insights: vi.fn().mockResolvedValue({ ...data, forecast_depth: null, subscriptions: [] }),
    } as unknown as ApiClient;
    render(<InsightsPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Salary-cycle forecast' })).toBeInTheDocument());
    expect(screen.getByRole('status', { name: 'Log expenses to see a forecast.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No recurring subscriptions detected.' })).toBeInTheDocument();
  });
});
