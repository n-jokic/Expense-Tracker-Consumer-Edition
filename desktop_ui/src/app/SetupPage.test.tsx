import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient } from '../api/client';
import { SetupPage } from './SetupPage';

afterEach(cleanup);

const PREVIEW = {
  existing_unallocated_eur: 10, unallocated_cash_eur: 250, resulting_unallocated_eur: 260,
  opening_adjustment_eur: 750, liquid_savings_eur: 500, term_deposits_eur: 0,
  loan_principal_eur: 0, holding_cost_eur: 0,
};

function open(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  const client = {
    setupPreferences: vi.fn().mockResolvedValue({
      default_currency: 'EUR', monthly_budget: 0, rates: { EUR: 1, RSD: 117, USD: 1.08 }, revision: 'r1',
    }),
    saveSetupPreferences: vi.fn().mockResolvedValue({ message: 'Saved.' }),
    previewOpening: vi.fn().mockResolvedValue(PREVIEW),
    finishSetup: vi.fn().mockResolvedValue({ message: 'Setup finished.' }),
    session: vi.fn().mockResolvedValue({ setup_complete: true }),
    ...overrides,
  };
  const onFinished = vi.fn();
  const onLater = vi.fn();
  render(<SetupPage client={client as unknown as ApiClient} csrfToken="csrf" displayName="Ana"
                    onFinished={onFinished} onLater={onLater} />);
  return { client, onFinished, onLater };
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

async function toStepTwo() {
  fireEvent.click(await screen.findByRole('button', { name: 'Get started' }));
  click('Save and continue');
  await screen.findByRole('heading', { name: 'Step 2 of 2: your opening position' });
}

describe('SetupPage', () => {
  it('saves the currency with its rate and the budget', async () => {
    const { client } = open();
    expect(await screen.findByRole('heading', { name: 'Welcome, Ana!' })).toBeInTheDocument();
    click('Get started');
    expect(screen.queryByLabelText(/Exchange rate/)).toBeNull();
    fill('Display currency', 'RSD');
    expect(screen.getByLabelText('Exchange rate (1 EUR = ? RSD)')).toHaveValue(117);
    fill('Exchange rate (1 EUR = ? RSD)', '117.5');
    fill('Monthly budget (EUR)', '900');
    click('Save and continue');
    await screen.findByRole('heading', { name: 'Step 2 of 2: your opening position' });
    expect(client.saveSetupPreferences).toHaveBeenCalledWith(
      { default_currency: 'RSD', rate: 117.5, monthly_budget: 900 }, 'csrf', 'r1', expect.any(String));
  });

  it('confirms only what was previewed', async () => {
    const { client, onFinished } = open();
    await toStepTwo();
    fill('Unallocated cash (€)', '250');
    click('Add goal');
    click('Add goal'); // stays empty, so it is not sent
    click('Add loan');
    click('Remove loan 1');
    fill('Goal 1: Goal', 'Emergency');
    fill('Goal 1: Liquid balance (€)', '500');
    click('Preview opening position');
    const table = await screen.findByRole('table', { name: 'Opening position preview' });
    expect(within(table).getByText('€260.00')).toBeInTheDocument();

    fill('Unallocated cash (€)', '300');
    expect(screen.queryByRole('button', { name: 'Confirm and finish' })).toBeNull();
    fill('Unallocated cash (€)', '250');
    click('Preview opening position');
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm and finish' }));
    await waitFor(() => expect(onFinished).toHaveBeenCalled());
    expect(client.finishSetup).toHaveBeenCalledWith({
      as_of: expect.stringMatching(/^\d{4}-\d\d-\d\d$/), unallocated_cash_eur: 250,
      savings_goals: [{ name: 'Emergency', liquid_balance_eur: 500 }],
      term_deposits: [], loans: [], holdings: [],
    }, 'csrf', expect.any(String));
  });

  it('shows a rejected row and keeps the form', async () => {
    const { onFinished } = open({ previewOpening: vi.fn().mockRejectedValue(
      Object.assign(new Error('Car balance must be a number.'), { status: 422 })) });
    await toStepTwo();
    click('Add loan');
    fill('Loan 1: Loan', 'Car');
    click('Preview opening position');
    expect(await screen.findByRole('alert')).toHaveTextContent('Car balance must be a number.');
    expect(screen.getByLabelText('Loan 1: Loan')).toHaveValue('Car');
    expect(onFinished).not.toHaveBeenCalled();
  });

  it('can start with no opening balances', async () => {
    const { client, onFinished } = open();
    await toStepTwo();
    click('Start with no opening balances');
    await waitFor(() => expect(onFinished).toHaveBeenCalled());
    expect(client.finishSetup).toHaveBeenCalledWith(
      expect.objectContaining({ unallocated_cash_eur: 0, savings_goals: [] }), 'csrf', expect.any(String));
  });

  it('opens the app when the setup was finished elsewhere', async () => {
    const { onFinished } = open({ finishSetup: vi.fn().mockRejectedValue(
      Object.assign(new Error('The setup is already finished.'), { status: 409 })) });
    await toStepTwo();
    click('Start with no opening balances');
    await waitFor(() => expect(onFinished).toHaveBeenCalled());
  });

  it('can be left for later, also when it does not load', async () => {
    const { onLater } = open({ setupPreferences: vi.fn().mockRejectedValue(new Error('down')) });
    fireEvent.click(await screen.findByRole('button', { name: 'Finish later' }));
    expect(onLater).toHaveBeenCalled();
  });
});
