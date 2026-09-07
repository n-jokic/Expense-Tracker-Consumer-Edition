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
});
