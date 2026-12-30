import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, Bootstrap, PurchaseItem } from '../api/client';
import { PurchasesSection } from './PurchasesSection';

afterEach(cleanup);

function item(overrides: Partial<PurchaseItem> = {}): PurchaseItem {
  return {
    id: 'p1', name: 'Laptop', category: 'Shopping', price: 1000, currency: 'EUR', price_eur: 1000,
    buy_price_eur: 1000, usage_hours: 40, importance: 4, status: 'wishlist', notes: '',
    funding_source: 'savings_goal', funding_goal_ref: 'g1',
    funding_summary: 'Funding: Tech — €200.00 of €1,000.00 saved',
    work_hours: 20, quadrant: 'Quick wins', revision: 'rev-1', ...overrides,
  };
}

const bootstrap = {
  rates: { EUR: 1, USD: 1.08 },
  taxonomy: { categories: ['Food', 'Shopping'], subcategories: {} },
} as unknown as Bootstrap;

async function open(items: PurchaseItem[], overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  const ok = { changed: true, revision: 2, affected_ids: ['p1'], message: 'Done.' };
  const client = {
    purchases: vi.fn().mockResolvedValue({
      items, goals: [{ ref: 'g1', name: 'Tech' }], hourly_rate_eur: 50, hourly_rate_source: 'income',
      median_work_hours: 20, median_usage_hours: 10, order_revision: 'o1', collapsed_groups: [], layout_revision: 'layout-1',
    }),
    createPurchase: vi.fn().mockResolvedValue(ok), updatePurchase: vi.fn().mockResolvedValue(ok),
    deletePurchase: vi.fn().mockResolvedValue(ok), buyPurchase: vi.fn().mockResolvedValue(ok),
    refundPurchase: vi.fn().mockResolvedValue(ok), savePlanLayout: vi.fn().mockResolvedValue(ok), reorderPurchases: vi.fn().mockResolvedValue(ok),
    ...overrides,
  };
  render(<PurchasesSection client={client as unknown as ApiClient} csrfToken="csrf" bootstrap={bootstrap}
                           onChanged={vi.fn().mockResolvedValue(undefined)} />);
  await screen.findByText(/One hour of work is €50.00/);
  return client;
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('PurchasesSection', () => {
  it('shows the work-hours, the funding and the priority matrix', async () => {
    await open([item()]);
    const row = screen.getByRole('row', { name: /Laptop/ });
    expect(row).toHaveTextContent('20 h of work');
    expect(row).toHaveTextContent('€200.00 of €1,000.00 saved');
    expect(screen.getByRole('img', { name: 'Priority matrix. Laptop: Quick wins' })).toBeInTheDocument();
  });

  it('creates an item with a new savings goal', async () => {
    const client = await open([]);
    click('New planned purchase');
    fill('Item name', 'Bike');
    fill('Item category', 'Shopping');
    fill('Price', '800');
    fill('Expected use (hours per month)', '12');
    fill('Pay from', 'new_goal');
    fill('New goal name', 'Bike fund');
    fill('Goal target (EUR)', '800');
    click('Save item');
    await waitFor(() => expect(client.createPurchase).toHaveBeenCalledWith({
      name: 'Bike', category: 'Shopping', price: 800, currency: 'EUR', usage_hours: 12, importance: 3,
      status: 'wishlist', notes: '', funding_source: 'new_goal', funding_goal_ref: null,
      new_goal_name: 'Bike fund', new_goal_target_eur: 800,
    }, 'csrf', expect.any(String)));
  });

  it('changes the status and keeps the other fields', async () => {
    const client = await open([item()]);
    fill('Status of Laptop', 'saving');
    await waitFor(() => expect(client.updatePurchase).toHaveBeenCalledWith('p1', {
      name: 'Laptop', category: 'Shopping', price: 1000, currency: 'EUR', usage_hours: 40, importance: 4,
      status: 'saving', notes: '', funding_source: 'savings_goal', funding_goal_ref: 'g1',
    }, 'csrf', 'rev-1', expect.any(String)));
  });

  it('keeps a savings goal that no longer exists until the user picks another', async () => {
    const client = await open([item({ funding_goal_ref: 'gone' })]);
    click('Edit Laptop');
    expect(screen.getByLabelText('Pay from')).toHaveDisplayValue('Savings goal that no longer exists');
    fill('Pay from', '');
    click('Save item');
    await waitFor(() => expect(client.updatePurchase).toHaveBeenCalledWith(
      'p1', expect.objectContaining({ funding_source: null, funding_goal_ref: null }),
      'csrf', 'rev-1', expect.any(String)));
  });

  it('buys only after a confirmation, and keeps it open when the money is missing', async () => {
    const buyPurchase = vi.fn().mockRejectedValue(
      Object.assign(new Error('Insufficient funds'), { status: 422 }));
    await open([item({ buy_price_eur: 950 })], { buyPurchase });
    click('Buy Laptop');
    expect(buyPurchase).not.toHaveBeenCalled();
    expect(screen.getByRole('form', { name: 'Buy Laptop' })).toHaveTextContent('expense of €950.00');
    click('Log expense');
    expect(await screen.findByRole('alert')).toHaveTextContent('Insufficient funds');
    expect(buyPurchase).toHaveBeenCalledWith('p1', 'csrf', 'rev-1', expect.any(String));
    expect(screen.getByRole('form', { name: 'Buy Laptop' })).toBeInTheDocument();
  });

  it('does not offer to buy an item whose currency has no rate', async () => {
    await open([item({ currency: 'JPY', buy_price_eur: null })]);
    click('Buy Laptop');
    expect(screen.getByRole('form', { name: 'Buy Laptop' })).toHaveTextContent('There is no exchange rate for JPY.');
    expect(screen.getByRole('button', { name: 'Log expense' })).toBeDisabled();
  });

  it('moves an item inside its category', async () => {
    const client = await open([item(), item({ id: 'p2', name: 'Phone' })]);
    expect(screen.getByRole('button', { name: 'Move Laptop up' })).toBeDisabled();
    click('Move Laptop down');
    await waitFor(() => expect(client.reorderPurchases).toHaveBeenCalledWith(
      { category: 'Shopping', ids: ['p2', 'p1'] }, 'csrf', 'o1', expect.any(String)));
  });

  it('refunds a bought item', async () => {
    const client = await open([item({ status: 'bought', work_hours: null, quadrant: null })]);
    expect(screen.queryByRole('img')).toBeNull();
    fireEvent.click(screen.getByText('Refund and restore'));
    await waitFor(() => expect(client.refundPurchase).toHaveBeenCalledWith(
      'p1', 'csrf', 'rev-1', expect.any(String)));
  });
});
