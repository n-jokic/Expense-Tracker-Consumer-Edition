import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SettingsPage } from './SettingsPage';
import type { ApiClient, Bootstrap } from '../api/client';

afterEach(cleanup);

const data: Bootstrap = {
  user_id: 1, revision: 4,
  settings: {
    default_currency: 'EUR', monthly_budget: 900, fun_money: 120,
    travel_budget: 300, salary_day: 27, bill_reminder_days: 3,
    agent_confirm_threshold_eur: 50,
  },
  rates: { EUR: 1, USD: 1.08 },
  taxonomy: { categories: ['Food'], subcategories: { Food: ['Groceries'] } },
  server_time: '2026-09-05T12:00:00Z',
};

describe('SettingsPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { bootstrap: vi.fn() } as unknown as ApiClient;
    render(<SettingsPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Settings are ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the bootstrap-backed preferences', async () => {
    const client = { bootstrap: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<SettingsPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument());
    expect(screen.getByText('Default currency')).toBeInTheDocument();
    expect(screen.getByText('EUR')).toBeInTheDocument();
    expect(screen.getByText('€900.00')).toBeInTheDocument();
    expect(screen.getByText('Salary day')).toBeInTheDocument();
  });
});
