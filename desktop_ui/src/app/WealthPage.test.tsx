import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WealthPage } from './WealthPage';
import { setDisplayCurrency } from './money';
import type { ApiClient, PlanSavingsTermsResponse, WealthResponse } from '../api/client';

afterEach(() => {
  cleanup();
  setDisplayCurrency('EUR', {});
});

// Pinned GET /api/web/v1/wealth shape (Wave 5G): KPIs and holdings. The page shows
// the holdings from /portfolio — term_accounts is GONE; terms come from savingsTerms().
const data: WealthResponse = {
  as_of: '2026-09-05',
  net_worth_eur: 11000, unallocated_eur: 500, savings_eur: 9000, locked_eur: 2000, portfolio_eur: 2500, debt_eur: 1000,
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
    portfolio: vi.fn().mockResolvedValue({ holdings: [], trades: [], value_history: [], history_estimated: false }),
    bootstrap: vi.fn().mockResolvedValue({ rates: { EUR: 1 } }),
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
    expect(screen.getByText('€11,000.00')).toBeInTheDocument();
    expect(screen.getByText('€9,000.00')).toBeInTheDocument();
    expect(screen.getByText('€2,500.00')).toBeInTheDocument();
    expect(screen.getByText('€1,000.00')).toBeInTheDocument();
    expect(client.wealth).toHaveBeenCalledWith();
  });

  it('counts locked savings once and excludes debt from the asset shares', async () => {
    render(<WealthPage client={baseClient()} live />);
    const worth = within(await screen.findByRole('region', { name: 'Net worth' }));
    expect(worth.getByText('€12,000.00')).toBeInTheDocument();
    const mix = within(screen.getByRole('region', { name: 'Asset mix' }));
    expect(mix.getByText('Unallocated cash').parentElement).toHaveTextContent('€500.004.2%');
    expect(mix.getByText('Liquid savings').parentElement).toHaveTextContent('€7,000.0058.3%');
    expect(mix.getByText('Locked').parentElement).toHaveTextContent('€2,000.0016.7%');
    expect(mix.getByText('Portfolio').parentElement).toHaveTextContent('€2,500.0020.8%');
  });

  it('displays a negative net worth in the chosen currency and still shows positive asset shares', async () => {
    setDisplayCurrency('USD', { USD: 1.2 });
    const client = baseClient({
      wealth: vi.fn().mockResolvedValue({ ...data, net_worth_eur: -500, debt_eur: 12500 }),
    });
    render(<WealthPage client={client} live />);
    const worth = within(await screen.findByRole('region', { name: 'Net worth' }));
    expect(worth.getByText('-$600.00')).toBeInTheDocument();
    expect(worth.getByText('$15,000.00')).toBeInTheDocument();
    const mix = within(screen.getByRole('region', { name: 'Asset mix' }));
    expect(mix.getByText('$8,400.00')).toBeInTheDocument();
    expect(mix.getByText('58.3%')).toBeInTheDocument();
  });

  it('shows signed asset balances without shares when a component is negative', async () => {
    const client = baseClient({
      wealth: vi.fn().mockResolvedValue({ ...data, savings_eur: 1500, net_worth_eur: 3500 }),
    });
    render(<WealthPage client={client} live />);
    const mix = within(await screen.findByRole('region', { name: 'Asset mix' }));
    expect(mix.getByText('-€500.00')).toBeInTheDocument();
    expect(mix.getByText('Asset shares are unavailable while a balance is negative.')).toBeInTheDocument();
    expect(mix.queryByText(/%/)).not.toBeInTheDocument();
  });

  it('explains a net worth that negative cash lowers', async () => {
    const client = baseClient({
      wealth: vi.fn().mockResolvedValue({
        ...data, net_worth_eur: -500, unallocated_eur: -500, savings_eur: 0, locked_eur: 0, portfolio_eur: 0, debt_eur: 0, holdings: [],
      }),
    });
    render(<WealthPage client={client} live />);
    const mix = within(await screen.findByRole('region', { name: 'Asset mix' }));
    expect(mix.getByText('Unallocated cash').parentElement).toHaveTextContent('-€500.00');
    expect(mix.getByText(/Unallocated cash is below zero and lowers your net worth/)).toBeInTheDocument();
  });

  it('leaves asset shares empty when every balance is zero', async () => {
    const client = baseClient({
      wealth: vi.fn().mockResolvedValue({
        ...data, net_worth_eur: 0, unallocated_eur: 0, savings_eur: 0, locked_eur: 0, portfolio_eur: 0, debt_eur: 0, holdings: [],
      }),
    });
    render(<WealthPage client={client} live />);
    const mix = within(await screen.findByRole('region', { name: 'Asset mix' }));
    expect(mix.getByText('No assets to break down yet.')).toBeInTheDocument();
    expect(mix.queryByText(/%/)).not.toBeInTheDocument();
  });

  it('serves term deposits from the canonical terms read, not /wealth', async () => {
    const client = baseClient();
    render(<WealthPage client={client} live />);
    const table = await screen.findByRole('table', { name: 'Term deposits' });
    const live = within(table).getByRole('row', { name: /Festgeld 12m/ });
    expect(live).toHaveTextContent('€2,035.50');      // current value
    expect(live).toHaveTextContent('€2,063.21');      // maturity value
    expect(live).toHaveTextContent('89 days left');
    expect(live).toHaveTextContent('active');
    const ripe = within(table).getByRole('row', { name: /Altgeld/ });
    expect(ripe).toHaveTextContent('Matured');       // matured chip replaces days
  });

  it('preserves the holdings and term empty states', async () => {
    const client = baseClient({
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
    expect(await screen.findByRole('heading', { name: 'Portfolio' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Term deposits' })).not.toBeInTheDocument();
  });

  it('shows the full-page error state when the wealth read fails', async () => {
    const client = baseClient({
      wealth: vi.fn().mockRejectedValue(new Error('boom')),
    });
    render(<WealthPage client={client} live />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
    expect(screen.queryByRole('heading', { name: 'Portfolio' })).not.toBeInTheDocument();
  });
});
