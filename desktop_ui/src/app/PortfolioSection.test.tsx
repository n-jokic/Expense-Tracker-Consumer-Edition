import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, PortfolioHolding, PortfolioImportPreview, PortfolioResponse } from '../api/client';
import { PortfolioSection } from './PortfolioSection';
import { todayIso } from './planActions';

afterEach(cleanup);

const ok = { changed: true, revision: 2, affected_ids: ['x'], message: 'Done.' };
const key = expect.any(String);

function holding(overrides: Partial<PortfolioHolding> = {}): PortfolioHolding {
  return {
    id: 'h1', symbol: 'VWCE', name: 'All-World', quantity: 10, currency: 'EUR', cost_eur: 1200,
    last_price: 130, last_price_date: '2026-09-04', value_eur: 1300, no_rate: false, basis_rate: 1, revision: 'rev-1',
    lots: [{ date: '2026-01-02', quantity: 10, cost_eur: 1200, rate: 1 }], ...overrides,
  };
}
const apple = holding({
  id: 'h2', symbol: 'AAPL', name: 'Apple', quantity: 4, currency: 'USD', cost_eur: 400, last_price: 150,
  last_price_date: null, value_eur: 360, basis_rate: 1.2, revision: 'rev-2', lots: [],
});

async function open(overrides: Partial<PortfolioResponse> = {}, calls: Partial<Record<keyof ApiClient, unknown>> = {}) {
  const client = {
    portfolio: vi.fn().mockResolvedValue({
      holdings: [holding(), apple], trades: [], value_history: [{ date: '2026-09-04', value_eur: 1660 }],
      history_estimated: true, ...overrides,
    }),
    bootstrap: vi.fn().mockResolvedValue({ rates: { EUR: 1, USD: 1.08 } }),
    buyHolding: vi.fn().mockResolvedValue(ok), sellHolding: vi.fn().mockResolvedValue(ok),
    removeHolding: vi.fn().mockResolvedValue(ok), refreshPrices: vi.fn().mockResolvedValue(ok),
    previewPortfolioImport: vi.fn(), importPortfolio: vi.fn().mockResolvedValue(ok), ...calls,
  };
  const onChanged = vi.fn().mockResolvedValue(undefined);
  render(<PortfolioSection client={client as unknown as ApiClient} csrfToken="csrf" onChanged={onChanged} />);
  await screen.findByRole('heading', { name: 'Portfolio' });
  return { client, onChanged };
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('PortfolioSection', () => {
  it('shows totals, signed gains and both charts', async () => {
    await open();
    const table = screen.getByRole('table', { name: 'Portfolio holdings' });
    expect(within(table).getByRole('row', { name: /VWCE/ })).toHaveTextContent('+€100.00 8.3%');
    expect(within(table).getByRole('row', { name: /AAPL/ })).toHaveTextContent('-€40.00 -10.0%');
    expect(screen.getByText('Market value').parentElement).toHaveTextContent('€1,660.00');
    expect(screen.getByRole('img', { name: 'Allocation: VWCE 78.3%, AAPL 21.7%' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Value over time: Portfolio €1,660.00 on 2026-09-04' })).toBeInTheDocument();
    expect(screen.getByText('Some days are estimated with the exchange rate of today.')).toBeInTheDocument();
  });

  it('shows a zero gain without a sign', async () => {
    await open({ holdings: [holding({ cost_eur: 1300 })] });
    const row = within(screen.getByRole('table', { name: 'Portfolio holdings' })).getByRole('row', { name: /VWCE/ });
    expect(within(row).getByText('€0.00')).toBeInTheDocument();
  });

  it('says which price is missing and shows that holding at its cost', async () => {
    await open({ holdings: [holding(), { ...apple, last_price: 0, value_eur: 400 }] });
    const row = within(screen.getByRole('table', { name: 'Portfolio holdings' })).getByRole('row', { name: /AAPL/ });
    expect(row).toHaveTextContent('No price€400.00€400.00 at cost€0.00');
    expect(screen.getByText('Market value').parentElement).toHaveTextContent('€1,700.00');
    expect(screen.getByText(/^No price yet: AAPL\. The totals use the cost\./)).toBeInTheDocument();
  });

  it('marks a holding without an exchange rate and does not offer its sale', async () => {
    await open({ holdings: [holding(), { ...apple, currency: 'JPY', value_eur: 400, no_rate: true }] });
    const row = within(screen.getByRole('table', { name: 'Portfolio holdings' })).getByRole('row', { name: /AAPL/ });
    expect(row).toHaveTextContent('150 JPY€400.00€400.00 no rate, at cost€0.00');
    expect(screen.getByText('Market value').parentElement).toHaveTextContent('€1,700.00');
    expect(screen.getByText(/^No exchange rate: AAPL \(JPY\)\. The totals use the cost\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sell AAPL' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Sell VWCE' })).toBeEnabled();
  });

  it('keeps the value history after all holdings are sold', async () => {
    await open({ holdings: [], value_history: [{ date: '2026-09-04', value_eur: 1660 }, { date: '2026-09-05', value_eur: 0 }] });
    expect(screen.getByRole('img', { name: /^Value over time: / })).toBeInTheDocument();
  });

  it('records a buy and clears the form', async () => {
    const { client, onChanged } = await open({ holdings: [] });
    await screen.findByRole('option', { name: 'USD' });
    fill('Symbol', ' msft ');
    fill('Quantity bought', '2.5');
    fill('Total paid, with fees', '1000');
    fill('Buy currency', 'USD');
    click('Record buy');
    await waitFor(() => expect(client.buyHolding).toHaveBeenCalledWith({
      symbol: 'msft', name: '', quantity: 2.5, total: 1000, currency: 'USD', trade_date: todayIso(),
    }, 'csrf', key));
    await screen.findByText('Done.');
    expect(screen.getByLabelText('Symbol')).toHaveValue('');
    expect(onChanged).toHaveBeenCalled();
  });

  it('says which exchange rate a sale uses', async () => {
    await open({ holdings: [apple, { ...apple, id: 'h3', symbol: 'GIFT', cost_eur: 0, basis_rate: 1.08 }] });
    click('Sell AAPL');
    expect(screen.getByText(/Proceeds before tax/)).toHaveTextContent('This uses the average exchange rate of your buys.');
    click('Sell GIFT');
    expect(screen.getByText(/Proceeds before tax/)).toHaveTextContent('This uses the latest exchange rate.');
  });

  it('sells with the holding revision and shows the proceeds in EUR', async () => {
    const { client } = await open();
    click('Sell AAPL');
    expect(screen.getByLabelText('Price per unit (USD)')).toHaveValue(150);
    fill(/Quantity to sell/, '2');
    fill('Tax withheld by the broker (€)', '5');
    expect(screen.getByText(/about €250.00/)).toBeInTheDocument();
    click('Confirm sale');
    await waitFor(() => expect(client.sellHolding).toHaveBeenCalledWith('h2', {
      quantity: 2, price: 150, sell_date: todayIso(), withheld_tax_eur: 5,
    }, 'csrf', 'rev-2', key, false));
    await waitFor(() => expect(screen.queryByRole('form', { name: 'Sell AAPL' })).toBeNull());
  });

  it('keeps the sale form open after a rejection', async () => {
    const poor = Object.assign(new Error('stale price'), { status: 422 });
    await open({}, { sellHolding: vi.fn().mockRejectedValue(poor) });
    click('Sell VWCE');
    fill(/Quantity to sell/, '1');
    click('Confirm sale');
    expect(await screen.findByText('stale price')).toBeInTheDocument();
    expect(screen.getByRole('form', { name: 'Sell VWCE' })).toBeInTheDocument();
  });

  it('asks before a sale far from the last price', async () => {
    const far = Object.assign(new Error('The price is far away.'), { status: 422, code: 'CONFIRMATION_REQUIRED' });
    const sellHolding = vi.fn().mockRejectedValueOnce(far).mockRejectedValueOnce(far).mockResolvedValue(ok);
    await open({}, { sellHolding });
    click('Sell VWCE');
    fill(/Quantity to sell/, '1');
    click('Confirm sale');
    await screen.findByRole('alertdialog');
    click('Do not change it');
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(sellHolding).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('form', { name: 'Sell VWCE' })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Confirm sale' })).toBeEnabled());
    click('Confirm sale');
    await screen.findByRole('alertdialog');
    click('Continue anyway');
    await screen.findByText('Done.');
    expect(sellHolding).toHaveBeenLastCalledWith('h1', expect.anything(), 'csrf', 'rev-1', key, true);
  });

  it('removes a holding only after a confirmation, and shows its lots', async () => {
    const { client } = await open();
    click('Open lots of VWCE');
    expect(screen.getByRole('table', { name: 'Open lots of VWCE' })).toHaveTextContent('2026-01-02');
    click('Remove VWCE');
    expect(client.removeHolding).not.toHaveBeenCalled();
    click('Remove holding');
    await waitFor(() => expect(client.removeHolding).toHaveBeenCalledWith('h1', 'csrf', 'rev-1', key));
  });

  it('previews a broker file and imports exactly what was previewed', async () => {
    const preview: PortfolioImportPreview = {
      accepted: [{ row: 2, date: '2026-01-02', side: 'buy', symbol: 'MSFT', quantity: 1, price: 100, currency: 'EUR', fees: 1, tax: 0, fx_rate: 1 }],
      rejected: [], unsupported: [], duplicates: 1, cash_change_eur: -101,
    };
    const { client } = await open({}, {
      previewPortfolioImport: vi.fn().mockResolvedValueOnce({ ...preview, rejected: [{ row: 3, issue: 'invalid trade_date' }] })
        .mockResolvedValueOnce(preview),
    });
    const file = new File(['csv'], 'trades.csv');
    file.text = () => Promise.resolve('csv');
    fireEvent.change(screen.getByLabelText('Broker file (.csv)'), { target: { files: [file] } });
    click('Preview trades');
    expect(await screen.findByText('Row 3: invalid trade_date')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Import accepted trades' })).toBeDisabled();
    fill('File format', 'ibkr');
    expect(screen.queryByRole('group', { name: 'Import preview' })).toBeNull();
    click('Preview trades');
    expect(await screen.findByText('Expected change of unallocated cash: -€101.00')).toBeInTheDocument();
    click('Import accepted trades');
    await waitFor(() => expect(client.importPortfolio).toHaveBeenCalledWith(
      { content: 'csv', format: 'ibkr', account_ref: '' }, 'csrf', key));
  });

  it('refreshes prices and shows a failure', async () => {
    const down = Object.assign(new Error('Could not fetch prices.'), { status: 503 });
    const { client } = await open({}, { refreshPrices: vi.fn().mockRejectedValue(down) });
    click('Refresh prices');
    expect(await screen.findByText('Could not fetch prices.')).toBeInTheDocument();
    expect(client.refreshPrices).toHaveBeenCalledWith('csrf', key);
  });
});
