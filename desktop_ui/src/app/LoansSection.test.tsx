import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, Bootstrap, LoanItem } from '../api/client';
import { LoansSection } from './LoansSection';

afterEach(cleanup);

function loan(overrides: Partial<LoanItem> = {}): LoanItem {
  return {
    id: 'l1', name: 'Car', principal: 1200, currency: 'EUR', principal_eur: 1200,
    annual_rate: 0, start_date: '2026-01-01', term_months: 12, payment_day: 1, status: 'active',
    notes: '', early_repayment_surcharge_type: 'percent', early_repayment_surcharge_value: 2,
    monthly_payment_eur: 100, remaining_eur: 900, remaining: 900, payoff_amount: 900, expected_payment: 100,
    remaining_months: 9, payoff_date: '2026-12-01', interest_paid_eur: 0, next_interest_eur: 0,
    next_principal_eur: 100, total_cost_eur: 1200, repaid_ratio: 0.25, overdue: true,
    payments: [{ id: 'p1', date: '2026-02-01', amount_eur: 303, surcharge_eur: 3, type: 'early' }],
    revision: 'rev-1', ...overrides,
  };
}

const bootstrap = { rates: { EUR: 1, USD: 1.08 } } as unknown as Bootstrap;
const debt = { total_debt_eur: 900, monthly_payments_eur: 100, debt_free_date: '2026-12-01', active_loan_count: 1 };

async function open(items: LoanItem[], overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  const ok = { changed: true, revision: 2, affected_ids: ['l1'], message: 'Done.' };
  const client = {
    loans: vi.fn().mockResolvedValue({ items }),
    createLoan: vi.fn().mockResolvedValue(ok), updateLoan: vi.fn().mockResolvedValue(ok),
    deleteLoan: vi.fn().mockResolvedValue(ok), payLoan: vi.fn().mockResolvedValue(ok),
    repayLoanEarly: vi.fn().mockResolvedValue(ok), setLoanArchived: vi.fn().mockResolvedValue(ok),
    ...overrides,
  };
  render(<LoansSection client={client as unknown as ApiClient} csrfToken="csrf" bootstrap={bootstrap}
                       debt={debt} onChanged={vi.fn().mockResolvedValue(undefined)} />);
  if (items.length) await screen.findByRole('article', { name: items[0].name });
  return client;
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('LoansSection', () => {
  it('shows the schedule and the payment history', async () => {
    await open([loan()]);
    const card = screen.getByRole('article', { name: 'Car' });
    expect(card).toHaveTextContent('25% repaid · Payment overdue');
    expect(card).toHaveTextContent('Remaining €900.00');
    expect(within(card).getByText('Payments (1)')).toBeInTheDocument();
    expect(card).toHaveTextContent('€303.00 (fee €3.00)');
    expect(screen.getByText(/debt-free by 2026-12-01/)).toBeInTheDocument();
  });

  it('opens a loan whose currency has no rate, without an amount to pay', async () => {
    await open([loan({ currency: 'JPY', remaining: null, payoff_amount: null, expected_payment: null })]);
    expect(screen.getByRole('article', { name: 'Car' })).toHaveTextContent('Remaining €900.00 (no rate for JPY)');
    click('Log payment for Car');
    expect(screen.getByLabelText('Payment (JPY)')).toHaveValue(null);
  });

  it('creates a loan', async () => {
    const client = await open([]);
    click('New loan');
    fill('Loan name', 'Flat');
    fill('Principal', '50000');
    fill('Interest (% per year)', '3.5');
    fill('Loan start date', '2026-03-01');
    fill('Duration (months)', '240');
    click('Save loan');
    await waitFor(() => expect(client.createLoan).toHaveBeenCalledWith({
      name: 'Flat', principal: 50000, currency: 'EUR', annual_rate: 3.5, start_date: '2026-03-01',
      term_months: 240, payment_day: 1, early_repayment_surcharge_type: 'fixed',
      early_repayment_surcharge_value: 0, notes: '',
    }, 'csrf', expect.any(String)));
  });

  it('logs the expected payment with the revision on screen', async () => {
    const client = await open([loan()]);
    click('Log payment for Car');
    expect(screen.getByLabelText('Payment (EUR)')).toHaveValue(100);
    fill('Payment date', '2026-03-01');
    click('Log payment');
    await waitFor(() => expect(client.payLoan).toHaveBeenCalledWith(
      'l1', { amount: 100, date: '2026-03-01' }, 'csrf', 'rev-1', expect.any(String)));
  });

  it('starts an early repayment with the fee of the loan and shows the total', async () => {
    const client = await open([loan()]);
    click('Repay Car early');
    expect(screen.getByLabelText('Principal (EUR)')).toHaveValue(900);
    fill('Principal (EUR)', '200');
    expect(screen.getByText(/Total expense: 204.00 EUR, of which 4.00/)).toBeInTheDocument();
    fill('Fee value', '3');
    fireEvent.click(screen.getByLabelText('Save as the default fee of this loan'));
    fill('Payment date', '2026-03-01');
    click('Log payment');
    await waitFor(() => expect(client.repayLoanEarly).toHaveBeenCalledWith('l1', {
      principal: 200, fee_type: 'percent', fee_value: 3, date: '2026-03-01', save_fee_as_default: true,
    }, 'csrf', 'rev-1', expect.any(String)));
  });

  it('fills in the amount that closes the loan, with the interest of this month', async () => {
    await open([loan({ payoff_amount: 903.75 })]);
    click('Repay Car early');
    expect(screen.getByLabelText('Principal (EUR)')).toHaveValue(903.75);
    expect(screen.getByText(/To close the loan today, repay 903.75 EUR/)).toBeInTheDocument();
  });

  it('asks before it deletes, and closes after a conflict', async () => {
    const deleteLoan = vi.fn().mockRejectedValue(
      Object.assign(new Error('This was changed elsewhere'), { status: 409 }));
    const client = await open([loan()], { deleteLoan });
    click('Delete Car');
    expect(deleteLoan).not.toHaveBeenCalled();
    click('Delete loan');
    expect(await screen.findByRole('alert')).toHaveTextContent('changed elsewhere');
    await waitFor(() => expect(screen.queryByRole('form')).toBeNull());
    expect(client.loans).toHaveBeenCalledTimes(2);
  });

  it('reopens a paid-off loan and offers no payment for it', async () => {
    const client = await open([loan({ status: 'paid_off', remaining_eur: 0 })]);
    expect(screen.getByText('Paid-off loans (1)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Log payment for Car' })).toBeNull();
    fireEvent.click(screen.getByText('Reopen'));
    await waitFor(() => expect(client.setLoanArchived).toHaveBeenCalledWith(
      'l1', false, 'csrf', 'rev-1', expect.any(String)));
  });
});
