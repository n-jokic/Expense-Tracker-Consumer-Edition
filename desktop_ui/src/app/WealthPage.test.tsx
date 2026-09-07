import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WealthPage } from './WealthPage';
import type { ApiClient, WealthResponse } from '../api/client';

afterEach(cleanup);

const data: WealthResponse = {
  as_of: '2026-09-05',
  net_worth_eur: 12500, savings_eur: 9000, locked_eur: 2000, portfolio_eur: 2500, debt_eur: 1000,
  holdings: [{
    id: 'h-1', symbol: 'VWCE', name: 'FTSE All-World', quantity: 10,
    currency: 'EUR', cost_eur: 1200, last_price: 130, last_price_date: '2026-09-04',
  }],
  term_accounts: [{
    id: 't-1', goal_name: 'Emergency', name: 'Festgeld 12m', amount_eur: 2000,
    currency: 'EUR', annual_rate: 3.1, start_date: '2026-01-01', maturity_date: '2027-01-01',
    status: 'ACTIVE',
  }],
};

describe('WealthPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { wealth: vi.fn() } as unknown as ApiClient;
    render(<WealthPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Wealth' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Wealth is ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the service-backed balance sheet', async () => {
    const client = { wealth: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<WealthPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Wealth' })).toBeInTheDocument());
    expect(screen.getByText('€12500.00')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Portfolio holdings' })).toBeInTheDocument();
    expect(screen.getByText('VWCE')).toBeInTheDocument();
    expect(screen.getByText('Festgeld 12m')).toBeInTheDocument();
  });
});
