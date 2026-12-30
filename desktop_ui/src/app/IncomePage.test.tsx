import { cleanup, fireEvent, render as renderBare, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { IncomePage } from './IncomePage';
import type { ApiClient, IncomeEntry, IncomeResponse, IncomeSetup } from '../api/client';

afterEach(cleanup);

const render = (page: ReactElement) => renderBare(page, { wrapper: MemoryRouter });

const entry: IncomeEntry = {
  id: 'inc-1', date: '2026-10-05', source: 'Freelance', income_type: 'Freelance',
  hours: null, rate: null, budgeted: 0, actual: 125, currency: 'USD',
  budgeted_eur: 0, actual_eur: 100, notes: 'site', read_only: false, revision: 'rev-inc', allocations: [],
};
const income: IncomeResponse = {
  start: '2026-10-01', end_exclusive: '2026-11-01', total_eur: 105, unallocated_eur: 900,
  entries: [entry, { ...entry, id: 'inc-2', source: 'Term interest', actual_eur: 5, read_only: true }],
  deleted: [{ ...entry, id: 'inc-3', revision: 'rev-del' }],
};
const setup: IncomeSetup = {
  salary: { amount: 2000, currency: 'EUR', day: 15, active: true, revision: 'rev-sal' },
  raises: [], goals: ['Holiday'], loans: [{ id: 'loan-1', name: 'Car' }],
  cards: [{ id: 'card-1', description: 'Flat rent', income_type: 'Rental', amount: 450, currency: 'EUR', due_day: 3, logged_this_month: false, from_salary: false, revision: 'rev-card' }],
  allocation: { enabled: true, targets: [{ type: 'goal', ref: 'Holiday', pct: 20 }], revision: 'rev-rules' },
};
const saved = { changed: true, revision: 2, affected_ids: ['inc-9'], message: 'Income saved.', allocation: null };

async function open(overrides: Record<string, unknown> = {}) {
  const client = {
    income: vi.fn().mockResolvedValue(income), incomeSetup: vi.fn().mockResolvedValue(setup),
    bootstrap: vi.fn().mockResolvedValue({ rates: { EUR: 1, USD: 1.25 } }),
    logIncome: vi.fn().mockResolvedValue(saved), updateIncome: vi.fn().mockResolvedValue(saved),
    deleteIncome: vi.fn().mockResolvedValue(saved), restoreIncome: vi.fn().mockResolvedValue(saved),
    saveAllocation: vi.fn().mockResolvedValue(saved), ...overrides,
  };
  render(<IncomePage client={client as unknown as ApiClient} live csrfToken="csrf" />);
  await screen.findByRole('heading', { name: 'Income', level: 1 });
  await screen.findAllByRole('option', { name: 'USD' });
  return client;
}

describe('IncomePage', () => {
  it('links to every section, and to the savings goals on Plan if there is nothing to split into', async () => {
    await open({ incomeSetup: vi.fn().mockResolvedValue({ ...setup, goals: [], loans: [] }) });
    const index = screen.getByRole('navigation', { name: 'Income sections' });
    for (const link of within(index).getAllByRole('link')) {
      const heading = screen.getByRole('heading', { name: link.textContent!, level: 2 });
      expect(link).toHaveAttribute('href', `/#${heading.id.replace('-heading', '')}`);
    }
    expect(screen.getByRole('link', { name: 'Create a savings goal' })).toHaveAttribute('href', '/plan#savings');
  });

  it('logs the fixed salary without sending an amount', async () => {
    const client = await open();
    fireEvent.click(screen.getByRole('button', { name: 'Save income' }));
    await waitFor(() => expect(client.logIncome).toHaveBeenCalledWith(
      { income_type: 'Salary', notes: '', use_fixed_salary: true }, 'csrf', expect.any(String)));
  });

  it('filters the history by type and downloads all income', async () => {
    const downloadExport = vi.fn().mockResolvedValue(undefined);
    const client = await open({ downloadExport });
    const other = { ...income.entries[0], id: 'inc-7', source: 'Flat', income_type: 'Rental' };
    client.income.mockResolvedValue({ ...income, entries: [income.entries[0], other] });
    fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2026-09' } });
    const list = await screen.findByLabelText('Income list');
    await within(list).findByText('Flat');
    fireEvent.change(screen.getByLabelText('Type', { selector: '#income-type-filter' }), { target: { value: 'Rental' } });
    expect(list.querySelectorAll('article')).toHaveLength(1);
    expect(within(list).getByText('Flat')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Type', { selector: '#income-type-filter' }), { target: { value: 'Bonus / Raise' } });
    expect(screen.getByRole('status', { name: 'No income of this type in this month.' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Download all income (xlsx)' }));
    expect(downloadExport).toHaveBeenCalledWith('income');
  });

  it('logs hourly work and shows what auto-allocation moved', async () => {
    const target = { pct: 20, detail: null, error: null };
    const client = await open({
      logIncome: vi.fn().mockResolvedValue({
        ...saved,
        allocation: {
          enabled: true, scaled: true, skipped: [],
          applied: [{ ...target, type: 'loan', ref: 'loan-1', amount_eur: 40 }],
          errors: [{ ...target, type: 'goal', ref: 'Holiday', amount_eur: 40, error: 'no funds' }],
        },
      }),
    });
    fireEvent.change(screen.getByLabelText('Income type'), { target: { value: 'Hourly' } });
    fireEvent.change(screen.getByLabelText('Date'), { target: { value: '2026-10-06' } });
    fireEvent.change(screen.getByLabelText('Currency'), { target: { value: 'USD' } });
    fireEvent.change(screen.getByLabelText('Hours worked'), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText('Hourly rate'), { target: { value: '25' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save income' }));
    const status = await screen.findByRole('status', { name: 'Last change' });
    expect(client.logIncome.mock.calls[0][0]).toEqual({
      income_type: 'Hourly', notes: '', date: '2026-10-06', currency: 'USD', hours: 10, rate: 25,
    });
    expect(status).toHaveTextContent('Moved €40.00 to Car');
    expect(status).toHaveTextContent('Not moved to Holiday: no funds');
    expect(status).toHaveTextContent('all parts were reduced');
  });

  it('keeps the key after a lost response, so the retry cannot post twice', async () => {
    const client = await open({
      logIncome: vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue(saved),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save income' }));
    await screen.findByRole('alert', { name: 'Failed to fetch' });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save income' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Save income' }));
    await screen.findByRole('status', { name: 'Last change' });
    expect(client.logIncome.mock.calls[1][2]).toBe(client.logIncome.mock.calls[0][2]);
  });

  it('sends the revision with edits and reloads after a conflict', async () => {
    const conflict = Object.assign(new Error('This was changed elsewhere'), { status: 409 });
    const client = await open({ updateIncome: vi.fn().mockRejectedValue(conflict) });
    fireEvent.click(screen.getByRole('button', { name: 'Edit Freelance 2026-10-05' }));
    const form = screen.getByRole('form', { name: 'Edit Freelance' });
    fireEvent.change(within(form).getByLabelText('Amount'), { target: { value: '130' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await screen.findByRole('alert', { name: 'This was changed elsewhere' });
    expect(client.updateIncome).toHaveBeenCalledWith('inc-1', {
      date: '2026-10-05', income_type: 'Freelance', actual: 130, budgeted: 0, currency: 'USD', notes: 'site',
    }, 'csrf', 'rev-inc', expect.any(String));
    expect(client.income).toHaveBeenCalledTimes(2);
  });

  it('keeps an unknown currency of an old entry or card when another field is edited', async () => {
    const client = await open({
      income: vi.fn().mockResolvedValue({ ...income, entries: income.entries.map((entry) => ({ ...entry, currency: 'JPY' })) }),
      incomeSetup: vi.fn().mockResolvedValue({ ...setup, cards: [{ ...setup.cards[0], currency: 'JPY' }] }),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Edit Freelance 2026-10-05' }));
    const form = screen.getByRole('form', { name: 'Edit Freelance' });
    fireEvent.change(within(form).getByLabelText('Notes'), { target: { value: 'new' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(client.updateIncome).toHaveBeenCalledWith(
      'inc-1', expect.objectContaining({ currency: 'JPY', notes: 'new' }), 'csrf', 'rev-inc', expect.any(String)));
    fireEvent.click(await screen.findByRole('button', { name: 'Edit card Flat rent' }));
    expect(document.querySelector('#card-currency')).toHaveValue('JPY');
  });

  it('offers no change to entries of other flows, and deletes and restores its own', async () => {
    const client = await open();
    expect(screen.queryByRole('button', { name: 'Edit Term interest 2026-10-05' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Delete Freelance 2026-10-05' }));
    await waitFor(() => expect(client.deleteIncome).toHaveBeenCalledWith('inc-1', false, 'csrf', 'rev-inc', expect.any(String)));
    const restore = screen.getByRole('button', { name: 'Restore Freelance 2026-10-05', hidden: true });
    await waitFor(() => expect(restore).toBeEnabled());
    fireEvent.click(restore);
    await waitFor(() => expect(client.restoreIncome).toHaveBeenCalledWith('inc-3', 'csrf', 'rev-del', expect.any(String)));
  });

  it.each([
    ['Delete income, keep them', false], ['Delete income and undo them', true],
  ])('asks about automatic deposits before a delete: %s', async (choice, undo) => {
    const split = { ...entry, allocations: [{ type: 'goal' as const, name: 'Holiday', amount_eur: 20 }] };
    const client = await open({ income: vi.fn().mockResolvedValue({ ...income, entries: [split] }) });
    fireEvent.click(screen.getByRole('button', { name: 'Delete Freelance 2026-10-05' }));
    const question = screen.getByRole('group', { name: 'Delete Freelance 2026-10-05?' });
    expect(question.textContent).toContain('€20.00 · Holiday');
    expect(document.activeElement).toBe(within(question).getByRole('button', { name: 'Delete income, keep them' }));
    expect(client.deleteIncome).not.toHaveBeenCalled();
    fireEvent.click(within(question).getByRole('button', { name: choice }));
    await waitFor(() => expect(client.deleteIncome).toHaveBeenCalledWith('inc-1', undo, 'csrf', 'rev-inc', expect.any(String)));
  });

  it('loads the chosen month and logs a card', async () => {
    const client = await open();
    fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2026-09' } });
    await waitFor(() => expect(client.income).toHaveBeenLastCalledWith('2026-09'));
    fireEvent.click(screen.getByRole('button', { name: 'Log Flat rent' }));
    await waitFor(() => expect(client.logIncome).toHaveBeenCalledWith({ card_id: 'card-1' }, 'csrf', expect.any(String)));
  });

  it('saves allocation rules with their revision', async () => {
    const client = await open();
    fireEvent.click(screen.getByRole('button', { name: 'Add target' }));
    fireEvent.change(screen.getByLabelText('Target 2'), { target: { value: 'loan:loan-1' } });
    fireEvent.change(screen.getByLabelText('Percent 2'), { target: { value: '90' } });
    expect(screen.getByText(/110% is split automatically.*more than the income/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save rules' }));
    await waitFor(() => expect(client.saveAllocation).toHaveBeenCalledWith({
      enabled: true,
      targets: [{ type: 'goal', ref: 'Holiday', pct: 20 }, { type: 'loan', ref: 'loan-1', pct: 90 }],
    }, 'csrf', 'rev-rules', expect.any(String)));
  });

  it('renders a placeholder without a live session', () => {
    render(<IncomePage client={{} as ApiClient} live={false} csrfToken={null} />);
    expect(screen.getByRole('status', { name: 'Income is ready for the native session.' })).toBeInTheDocument();
  });
});
