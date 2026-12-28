import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WealthPage } from './WealthPage';
import type { ApiClient, PlanSavingsTermsResponse, WealthResponse } from '../api/client';

afterEach(cleanup);

// Pinned GET /api/web/v1/wealth shape (Wave 5G): KPIs + holdings with the
// EUR value column — term_accounts is GONE; terms come from savingsTerms().
const data: WealthResponse = {
  as_of: '2026-09-05',
  net_worth_eur: 12500, savings_eur: 9000, locked_eur: 2000, portfolio_eur: 2500, debt_eur: 1000,
  holdings: [{
    id: 'h-1', symbol: 'VWCE', name: 'FTSE All-World', quantity: 10,
    currency: 'EUR', cost_eur: 1200, last_price: 130, last_price_date: '2026-09-04',
    value_eur: 1300,
  }, {
    id: 'h-2', symbol: 'AAPL', name: 'Apple Inc.', quantity: 4,
    currency: 'USD', cost_eur: 400, last_price: 150, last_price_date: null,
    value_eur: 360,
  }],
};

const termsData: PlanSavingsTermsResponse = {
  terms: [{
    id: 't-1', goal_name: 'Emergency', name: 'Festgeld 12m',
    amount_eur: 2000, currency: 'EUR', annual_rate: 3.1,
    current_value_eur: 2035.5, maturity_value_eur: 2063.21,
    days_left: 89, matured: false, status: 'active',
    start_date: '2026-01-01', maturity_date: '2027-01-01',
    amount: 2000, early_annual_rate: null, revision: 'rev-t',
  }, {
    id: 't-2', goal_name: 'Emergency', name: 'Altgeld',
    amount_eur: 500, currency: 'EUR', annual_rate: 2.0,
    current_value_eur: 508.3, maturity_value_eur: 510.0,
    days_left: -12, matured: true, status: 'active',
    start_date: '2025-01-01', maturity_date: '2026-01-01',
    amount: 500, early_annual_rate: null, revision: 'rev-t',
  }],
  locked_eur: 2543.8, count: 2,
};

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  return {
    wealth: vi.fn().mockResolvedValue(data),
    savingsTerms: vi.fn().mockResolvedValue(termsData),
    ...overrides,
  } as unknown as ApiClient;
}

describe('WealthPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { wealth: vi.fn() } as unknown as ApiClient;
    render(<WealthPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Wealth' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Wealth is ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the service-backed balance sheet', async () => {
    const client = baseClient();
    render(<WealthPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Wealth' })).toBeInTheDocument());
    expect(screen.getByText('€12500.00')).toBeInTheDocument();
    expect(screen.getByText('€9000.00')).toBeInTheDocument();
    expect(screen.getByText('€2500.00')).toBeInTheDocument();
    expect(screen.getByText('€1000.00')).toBeInTheDocument();
    expect(client.wealth).toHaveBeenCalledWith();
  });

  it('lists holdings with the Value and Gain columns (signed gain)', async () => {
    const client = baseClient();
    render(<WealthPage client={client} live />);
    const table = await screen.findByRole('table', { name: 'Portfolio holdings' });
    expect(client.savingsTerms).toHaveBeenCalledWith();
    const gain = within(table).getByRole('row', { name: /VWCE/ });
    expect(gain).toHaveTextContent('€1300.00');      // Value = quantity * price
    expect(gain).toHaveTextContent('+€100.00');      // Gain = value - cost
    const loss = within(table).getByRole('row', { name: /AAPL/ });
    expect(loss).toHaveTextContent('€360.00');
    expect(loss).toHaveTextContent('-€40.00');       // losses keep the minus
  });

  it('renders a zero gain unsigned, not as "-€0.00"', async () => {
    const client = baseClient({
      wealth: vi.fn().mockResolvedValue({
        ...data,
        holdings: [{ ...data.holdings[0], id: 'h-flat', cost_eur: 1300, value_eur: 1300 }],
      }),
    });
    render(<WealthPage client={client} live />);
    const table = await screen.findByRole('table', { name: 'Portfolio holdings' });
    const flat = within(table).getByRole('row', { name: /VWCE/ });
    expect(flat).toHaveTextContent('€1300.00');                    // Value = cost, gain is 0
    expect(within(flat).getByText('€0.00')).toBeInTheDocument();   // exact match: no sign, no negative zero
  });

  it('serves term deposits from the canonical terms read, not /wealth', async () => {
    const client = baseClient();
    render(<WealthPage client={client} live />);
    const table = await screen.findByRole('table', { name: 'Term deposits' });
    const live = within(table).getByRole('row', { name: /Festgeld 12m/ });
    expect(live).toHaveTextContent('€2035.50');      // current value
    expect(live).toHaveTextContent('€2063.21');      // maturity value
    expect(live).toHaveTextContent('89 days left');
    expect(live).toHaveTextContent('active');
    const ripe = within(table).getByRole('row', { name: /Altgeld/ });
    expect(ripe).toHaveTextContent('Matured');       // matured chip replaces days
  });

  it('preserves the holdings and term empty states', async () => {
    const client = baseClient({
      wealth: vi.fn().mockResolvedValue({ ...data, holdings: [] }),
      savingsTerms: vi.fn().mockResolvedValue({ terms: [], locked_eur: 0, count: 0 }),
    });
    render(<WealthPage client={client} live />);
    expect(await screen.findByRole('status', { name: 'No portfolio holdings yet.' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No term deposits yet.' })).toBeInTheDocument();
  });

  it('shows a section-local term error while the balance sheet still renders', async () => {
    const client = baseClient({
      savingsTerms: vi.fn().mockRejectedValue(new Error('terms offline')),
    });
    render(<WealthPage client={client} live />);
    expect(await screen.findByRole('alert')).toHaveTextContent('terms offline');
    expect(screen.getByRole('table', { name: 'Portfolio holdings' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Term deposits' })).not.toBeInTheDocument();
  });

  it('shows the full-page error state when the wealth read fails', async () => {
    const client = baseClient({
      wealth: vi.fn().mockRejectedValue(new Error('boom')),
    });
    render(<WealthPage client={client} live />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
    expect(screen.queryByRole('table', { name: 'Portfolio holdings' })).not.toBeInTheDocument();
  });
});
