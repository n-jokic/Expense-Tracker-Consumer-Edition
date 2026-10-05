import { cleanup, render, screen, waitFor } from '@testing-library/react';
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
  },
  anomalies: [],
  forecast_depth: {
    cycle_start: '2026-03-10', cycle_end: '2026-04-09', cycle_anchored: true,
    days_in_period: 31, days_elapsed: 11, days_remaining: 20,
    spent_so_far_eur: 100, daily_avg_eur: 9.09,
    projected_total_eur: 281.8, lower_eur: 239.53, upper_eur: 324.07,
    band_basis: 'naive_15pct',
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
    expect(screen.getByText('€281.80')).toBeInTheDocument();
    expect(screen.getByText(/€239.53 – €324.07/)).toBeInTheDocument();
    expect(screen.getByText('€100.00')).toBeInTheDocument();
    expect(screen.getByText('€9.09')).toBeInTheDocument();
    expect(screen.getByText('€30.00 / €251.80')).toBeInTheDocument();
    expect(screen.getByText('On track')).toBeInTheDocument();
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
