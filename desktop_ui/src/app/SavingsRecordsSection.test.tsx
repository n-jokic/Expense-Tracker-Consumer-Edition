import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, Bootstrap, SavingsEntry, SavingsRecords, SavingsTermRow } from '../api/client';
import { SavingsRecordsSection, TermEditForm } from './SavingsRecordsSection';

afterEach(cleanup);

const ok = { changed: true, revision: 2, affected_ids: ['x'], message: 'Done.' };
const bootstrap = { rates: { EUR: 1, USD: 1.08 } } as unknown as Bootstrap;
const goal = {
  goal_name: 'Trip', balance_eur: 200, target_eur: 1000, interest_rate_pct: 2, progress: 0.2,
  currency: 'EUR', revision: 'rev-g',
};
const term: SavingsTermRow = {
  id: 't1', goal_name: 'Trip', name: 'CD', amount: 400, amount_eur: 400, currency: 'EUR',
  annual_rate: 3, early_annual_rate: null, current_value_eur: 400, maturity_value_eur: 412,
  days_left: 300, matured: false, status: 'active', start_date: '2026-01-01',
  maturity_date: '2027-01-01', revision: 'rev-t',
};

function entry(overrides: Partial<SavingsEntry> = {}): SavingsEntry {
  return {
    id: 's1', date: '2026-01-01', goal_name: 'Trip', amount: 600, currency: 'EUR', amount_eur: 600,
    target_eur: 1000, interest_rate: 2, notes: '', balance_eur: 600, owner: null, revision: 'rev-s',
    ...overrides,
  };
}

const debit = entry({ id: 's2', date: '2026-02-01', amount: -400, amount_eur: -400, balance_eur: 200, owner: 'term deposit' });

async function open(overrides: Partial<SavingsRecords> = {}) {
  const client = {
    savingsRecords: vi.fn().mockResolvedValue({
      entries: [debit, entry()], trash: [], term_trash: [],
      goals: [{
        goal_name: 'Trip', interest_eur: 3.5, average_entry_eur: 100, target_eur: 1000,
        months_to_goal: 8, projected_date: '2027-08-01',
      }],
      saved_this_year_eur: 200, interest_eur: 3.5, ...overrides,
    }),
    editSavingsGoal: vi.fn().mockResolvedValue(ok), editSavingsEntry: vi.fn().mockResolvedValue(ok),
    trashSavingsEntry: vi.fn().mockResolvedValue(ok), restoreSavingsRow: vi.fn().mockResolvedValue(ok),
    restoreSavingsTerm: vi.fn().mockResolvedValue(ok),
  };
  const onChanged = vi.fn().mockResolvedValue(undefined);
  render(<SavingsRecordsSection client={client as unknown as ApiClient} csrfToken="csrf" bootstrap={bootstrap}
                                goals={[goal]} terms={[term]} onChanged={onChanged} />);
  await screen.findByRole('heading', { name: 'Savings progress' });
  return { client, onChanged };
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const key = expect.any(String);

describe('SavingsRecordsSection', () => {
  it('shows progress with locked money, interest and the projection', async () => {
    await open();
    const card = screen.getByRole('article', { name: 'Trip progress' });
    expect(card).toHaveTextContent('60% of €1,000.00');
    expect(card).toHaveTextContent('Balance €200.00 + €400.00 locked · Interest earned €3.50');
    expect(card).toHaveTextContent('Goal in about 8 months (2027-08)');
    expect(screen.getByRole('img', { name: 'Balance over time: Trip €200.00 on 2026-02-01' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Interest rate over time: Trip 2% on 2026-02-01' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Goal projections: Trip €1,000.00 on 2027-08-01' })).toBeInTheDocument();
  });

  it('edits the target and rate with the goal revision', async () => {
    const { client, onChanged } = await open();
    click('Edit target and rate of Trip');
    fill('Goal target (€, 0 = none)', '1500');
    fill('Goal rate (% per year)', '2.5');
    click('Save goal');
    await waitFor(() => expect(client.editSavingsGoal).toHaveBeenCalledWith(
      { goal_name: 'Trip', target_eur: 1500, interest_rate: 2.5 }, 'csrf', 'rev-g', key));
    await screen.findByText('Done.');
    expect(onChanged).toHaveBeenCalled();
  });

  it('edits an entry and moves it to the trash', async () => {
    const { client } = await open();
    click('Edit Trip entry of 2026-01-01, €600.00');
    fill('Entry amount (negative = withdrawal)', '-50');
    fill('Entry notes', 'fixed');
    click('Save entry');
    await waitFor(() => expect(client.editSavingsEntry).toHaveBeenCalledWith('s1', {
      date: '2026-01-01', amount: -50, currency: 'EUR', target_eur: 1000, interest_rate: 2, notes: 'fixed',
    }, 'csrf', 'rev-s', key, false));
    await screen.findByText('Done.');
    click('Move Trip entry of 2026-01-01, €600.00 to trash');
    await waitFor(() => expect(client.trashSavingsEntry).toHaveBeenCalledWith('s1', 'csrf', 'rev-s', key, false));
  });

  it('protects the money of an entry that a term deposit owns', async () => {
    await open();
    expect(screen.queryByRole('button', { name: /Move .*-€400.00 to trash/ })).toBeNull();
    click('Edit Trip entry of 2026-02-01, -€400.00');
    for (const label of ['Entry date', 'Entry amount (negative = withdrawal)', 'Entry currency', 'Entry rate (% per year)', 'Entry notes']) {
      expect(screen.getByLabelText(label)).toBeDisabled();
    }
    expect(screen.getByLabelText('Entry target (€)')).toBeEnabled();
  });

  it('restores entries and term deposits from the trash', async () => {
    const { client } = await open({
      trash: [entry({ id: 's9' }), entry({ id: 's8', date: '2026-03-03', owner: 'wishlist buy/refund' })],
      term_trash: [{ id: 't9', name: 'Old CD', goal_name: 'Trip', amount_eur: 100, revision: 'rev-9' }],
    });
    expect(screen.getByText('Savings trash (3)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Restore Trip entry of 2026-03-03' })).toBeNull();
    click('Restore Trip entry of 2026-01-01');
    await waitFor(() => expect(client.restoreSavingsRow).toHaveBeenCalledWith('s9', 'csrf', 'rev-s', key, false));
    await screen.findByText('Done.');
    click('Restore term deposit Old CD');
    await waitFor(() => expect(client.restoreSavingsTerm).toHaveBeenCalledWith('t9', 'csrf', 'rev-9', key));
  });
});

describe('TermEditForm', () => {
  function renderForm(editSavingsTerm: ReturnType<typeof vi.fn>) {
    const onClose = vi.fn();
    render(<TermEditForm term={term} goals={['Trip', 'House']} currencies={['EUR', 'USD']}
                         client={{ editSavingsTerm } as unknown as ApiClient} csrfToken="csrf"
                         onChanged={vi.fn().mockResolvedValue(undefined)} onClose={onClose} />);
    return onClose;
  }

  it('sends all fields and the revision', async () => {
    const edit = vi.fn().mockResolvedValue({ ...ok, message: '100.00 € taken from House.' });
    const onClose = renderForm(edit);
    fill('Goal of the term', 'House');
    fill('Locked amount', '500');
    expect(within(screen.getByRole('form')).getByText(/back into, House/)).toBeInTheDocument();
    click('Save term');
    await waitFor(() => expect(onClose).toHaveBeenCalledWith('100.00 € taken from House.', false));
    expect(edit).toHaveBeenCalledWith('t1', {
      goal_name: 'House', name: 'CD', amount: 500, currency: 'EUR', annual_rate: 3,
      start_date: '2026-01-01', maturity_date: '2027-01-01',
    }, 'csrf', 'rev-t', key);
  });

  it('closes after a stale edit and stays open after a rejection', async () => {
    const stale = Object.assign(new Error('Changed elsewhere.'), { status: 409 });
    const poor = Object.assign(new Error('Goal holds 200.00 €.'), { status: 422 });
    const onClose = renderForm(vi.fn().mockRejectedValueOnce(poor).mockRejectedValueOnce(stale));
    click('Save term');
    expect(await screen.findByText('Goal holds 200.00 €.')).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    click('Save term');
    await waitFor(() => expect(onClose).toHaveBeenCalledWith('Changed elsewhere.', true));
  });
});
