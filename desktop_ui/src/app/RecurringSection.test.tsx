import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, Bootstrap, RecurringTemplate } from '../api/client';
import { RecurringSection } from './RecurringSection';

afterEach(cleanup);

function template(overrides: Partial<RecurringTemplate> = {}): RecurringTemplate {
  return {
    id: 'r1', description: 'Gym', category: 'Health', subcategory: '', amount: 30,
    currency: 'EUR', amount_eur: 30, due_day: 5, due_date: '2026-09-05', start_month: null,
    notes: '', active: true, state: 'due', sort_order: 0, revision: 'rev-1', ...overrides,
  };
}

const bootstrap = {
  rates: { EUR: 1, USD: 1.08 },
  taxonomy: { categories: ['Health', 'Bills'], subcategories: { Health: ['Sport'], Bills: [] } },
} as unknown as Bootstrap;

async function open(items: RecurringTemplate[], overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  const ok = { changed: true, revision: 2, affected_ids: ['r1'], message: 'Done.' };
  const client = {
    recurring: vi.fn().mockResolvedValue({ items, order_revision: 'order-1', collapsed_groups: [], layout_revision: 'layout-1' }),
    createRecurring: vi.fn().mockResolvedValue(ok),
    updateRecurring: vi.fn().mockResolvedValue(ok),
    removeRecurring: vi.fn().mockResolvedValue(ok),
    logRecurring: vi.fn().mockResolvedValue(ok),
    savePlanLayout: vi.fn().mockResolvedValue(ok),
    reorderRecurring: vi.fn().mockResolvedValue(ok),
    ...overrides,
  };
  const onChanged = vi.fn().mockResolvedValue(undefined);
  render(<RecurringSection client={client as unknown as ApiClient} csrfToken="csrf"
                           bootstrap={bootstrap} onChanged={onChanged} />);
  await waitFor(() => expect(client.recurring).toHaveBeenCalled());
  return { client, onChanged };
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('RecurringSection', () => {
  it('creates a template from the form and reloads', async () => {
    const { client, onChanged } = await open([]);
    expect(await screen.findByRole('status', { name: 'No recurring commitments.' })).toBeInTheDocument();
    click('New template');
    fill('Description', 'Rent');
    fill('Category', 'Bills');
    fill('Typical amount', '700');
    fill('Due day (optional)', '3');
    fill('Starts in', '2026-10');
    click('Save template');
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(client.createRecurring).toHaveBeenCalledWith({
      description: 'Rent', category: 'Bills', subcategory: '', amount: 700, currency: 'EUR',
      due_day: 3, start_month: '2026-10', notes: '', active: true,
    }, 'csrf', expect.any(String));
    expect(client.recurring).toHaveBeenCalledTimes(2);
    expect(await screen.findByText('Done.')).toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'New recurring template' })).toBeNull();
  });

  it('logs the actual amount with the revision on screen', async () => {
    const { client } = await open([template()]);
    fireEvent.click(await screen.findByRole('button', { name: 'Log Gym' }));
    fill('Actual amount (EUR)', '34.5');
    fill('Date', '2026-09-06');
    click('Log expense');
    await waitFor(() => expect(client.logRecurring).toHaveBeenCalledWith(
      'r1', { amount: 34.5, date: '2026-09-06' }, 'csrf', 'rev-1', expect.any(String)));
  });

  it('has nothing to log for a bill with a monthly average', async () => {
    await open([template({ state: 'average', notes: 'Average of 120.00 EUR each year.' })]);
    const row = (await screen.findByText('Monthly average, nothing to log')).closest('tr')!;
    expect(within(row).queryByText('2026-09-05')).not.toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: 'Log Gym' })).not.toBeInTheDocument();
    click('Edit Gym');
    expect(screen.getByLabelText('Notes')).toHaveAccessibleDescription(/there is nothing to log. Remove it for a normal monthly bill./);
    fill('Notes', '');
    expect(screen.queryByText(/Remove it for a normal monthly bill/)).not.toBeInTheDocument();
  });

  it('offers no log button for a bill that is logged or not started', async () => {
    await open([template({ state: 'logged' }),
      template({ id: 'r2', description: 'Later', state: 'upcoming', start_month: '2030-01' })]);
    expect(await screen.findByText('Logged this month')).toBeInTheDocument();
    expect(screen.getByText('from 2030-01')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Log / })).toBeNull();
  });

  it('closes a stale edit, but keeps the form after another failure', async () => {
    const failure = (status?: number) => Object.assign(new Error(`failed ${status}`), { status });
    const updateRecurring = vi.fn()
      .mockRejectedValueOnce(failure(undefined))
      .mockRejectedValueOnce(failure(409));
    const { client } = await open([template()], { updateRecurring });
    fireEvent.click(await screen.findByRole('button', { name: 'Edit Gym' }));
    fill('Typical amount', '45');
    click('Save changes');
    expect(await screen.findByRole('alert')).toHaveTextContent('failed undefined');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled());
    expect(screen.getByLabelText('Typical amount')).toHaveValue(45);
    click('Save changes');
    await waitFor(() => expect(screen.queryByRole('form', { name: 'Edit recurring template' })).toBeNull());
    expect(screen.getByRole('alert')).toHaveTextContent('failed 409');
    // No response arrived the first time, so the retry reuses the same key.
    expect(updateRecurring.mock.calls[0][4]).toBe(updateRecurring.mock.calls[1][4]);
    expect(client.recurring).toHaveBeenCalledTimes(3);
  });

  it('removes a template and lets the user open a removed one', async () => {
    const { client } = await open([template(),
      template({ id: 'r2', description: 'Old', active: false, state: 'inactive' })]);
    const table = await screen.findByRole('table', { name: 'Recurring templates' });
    expect(within(table).queryByText('Old')).toBeNull();
    click('Remove Gym');
    await waitFor(() => expect(client.removeRecurring).toHaveBeenCalledWith(
      'r1', 'csrf', 'rev-1', expect.any(String)));
    fireEvent.click(screen.getByText('Removed templates (1)'));
    fireEvent.click(await screen.findByRole('button', { name: 'Edit Old' }));
    expect(screen.getByLabelText('Active')).not.toBeChecked();
  });

  it('moves a template within its category only', async () => {
    const { client } = await open([template(), template({ id: 'r2', description: 'Pool' }),
      template({ id: 'r3', description: 'Rent', category: 'Bills' })]);
    expect(await screen.findByRole('button', { name: 'Move Gym up' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Move Pool down' })).toBeDisabled();
    click('Move Gym down');
    await waitFor(() => expect(client.reorderRecurring).toHaveBeenCalledWith(
      { category: 'Health', ids: ['r2', 'r1'] }, 'csrf', 'order-1', expect.any(String)));
  });
});
