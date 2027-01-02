import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { LiveActivityPage } from './LiveActivityPage';
import { todayIso } from './planActions';
import type { ActivityExpenses, ApiClient, Bootstrap, ExpenseHistory, ReceiptAnalyzeResponse } from '../api/client';

afterEach(cleanup);

const data: ActivityExpenses = {
  count: 1,
  total_eur: 4.5,
  period: { start: '2026-08-01', end_exclusive: '2026-09-01' },
  expenses: [{
    id: 'expense-1', date: '2026-08-30', category: 'Other',
    description: 'Coffee', amount_eur: 4.5, currency: 'EUR',
  }],
};

const bootstrap = {
  rates: { EUR: 1, USD: 1.1 },
  taxonomy: {
    categories: ['Groceries', 'Transport', 'Other'],
    subcategories: { Groceries: ['Supermarket'], Transport: ['Bus'], Other: [] },
  },
} as unknown as Bootstrap;

const history: ExpenseHistory = {
  total: 2, offset: 0,
  items: [{
    id: 'expense-1', date: '2026-08-30', category: 'Other', subcategory: '', description: 'Coffee',
    amount: 4.5, currency: 'EUR', amount_eur: 4.5, notes: '', revision: 'rev-1',
  }, {
    id: 'expense-2', date: '2026-08-29', category: 'Old category', subcategory: '', description: 'Museum',
    amount: 11, currency: 'USD', amount_eur: 10, notes: 'two tickets', revision: 'rev-2',
  }],
};
const deleted: ExpenseHistory = {
  total: 1, offset: 0,
  items: [{ ...history.items[0], id: 'expense-9', description: 'Old lunch', revision: 'rev-9' }],
};

const saved = { changed: true, revision: 2, affected_ids: ['expense-1'], undo_token: null, message: 'Done.' };

function pageClient(overrides: Record<string, unknown> = {}): ApiClient {
  return {
    activityExpenses: vi.fn().mockResolvedValue(data),
    bootstrap: vi.fn().mockResolvedValue(bootstrap),
    expenseHistory: vi.fn(async (query: { deleted?: boolean }) => (query.deleted ? deleted : history)),
    ...overrides,
  } as unknown as ApiClient;
}

describe('LiveActivityPage', () => {
  it('shows inclusive spending dates alongside history from earlier months', async () => {
    const older = { ...history, items: [{ ...history.items[0], date: '2025-02-03' }] };
    const client = pageClient({ expenseHistory: vi.fn().mockResolvedValue(older) });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    expect(await screen.findByText(/1 Aug 2026 – 31 Aug 2026/)).toBeInTheDocument();
    expect(screen.getByText('€4.50 spent')).toBeInTheDocument();
    const region = within(screen.getByRole('region', { name: 'Expense history' }));
    expect(region.getByText('All months · newest first')).toBeInTheDocument();
    const list = within(await region.findByLabelText('Expense list'));
    expect(list.getByText('2025-02-03')).toHaveAttribute('datetime', '2025-02-03');
  });

  it('focuses the entry on request once it is ready', async () => {
    const client = pageClient();
    const { rerender } = render(<LiveActivityPage client={client} live csrfToken="csrf-token" focusEntry />);
    const description = await screen.findByLabelText('Description');
    await waitFor(() => expect(description).toHaveFocus());

    const search = screen.getByLabelText('Search descriptions');
    search.focus();
    rerender(<LiveActivityPage client={client} live csrfToken="csrf-token" focusEntry={false} />);
    expect(search).toHaveFocus();
    rerender(<LiveActivityPage client={client} live csrfToken="csrf-token" focusEntry />);
    expect(search).toHaveFocus();
  });

  it('adds an expense through the CSRF-protected client', async () => {
    const client = pageClient({
      createExpense: vi.fn().mockResolvedValue({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: 'undo-2', message: 'Expense added.',
      }),
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Lunch' } });
    fireEvent.change(screen.getByLabelText('Amount (EUR)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(client.createExpense).toHaveBeenCalledWith({
      description: 'Lunch', amount: 12.5, currency: 'EUR', category: 'Other', subcategory: '',
      date: todayIso(), notes: '', recurring: false, reject_duplicate: true,
    }, 'csrf-token', expect.any(String)));
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
  });

  it('renders edit and delete controls for existing activity', async () => {
    const client = pageClient();
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit Coffee, 2026-08-30, €4.50' })).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Delete Coffee, 2026-08-30, €4.50' })).toBeInTheDocument();
  });

  it('reuses the same idempotency key when an add is retried', async () => {
    const createExpense = vi.fn()
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: null, message: 'Expense added.',
      });
    const client = pageClient({
      createExpense,
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Lunch' } });
    fireEvent.change(screen.getByLabelText('Amount (EUR)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(screen.getByText('network')).toBeInTheDocument());
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(createExpense).toHaveBeenCalledTimes(2));
    expect(createExpense.mock.calls[0][2]).toBe(createExpense.mock.calls[1][2]);
  });

  it('keeps the text of the next entry that is typed during the save and the reload', async () => {
    let finishSave = (_value: unknown) => {};
    let finishReload = (_value: unknown) => {};
    const activityExpenses = vi.fn()
      .mockResolvedValueOnce(data)
      .mockReturnValueOnce(new Promise((resolve) => { finishReload = resolve; }));
    const client = pageClient({
      activityExpenses, createExpense: vi.fn(() => new Promise((resolve) => { finishSave = resolve; })),
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    const description = await screen.findByLabelText('Description');
    const amount = screen.getByLabelText('Amount (EUR)');
    fireEvent.change(description, { target: { value: 'Lunch' } });
    fireEvent.change(amount, { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    fireEvent.change(description, { target: { value: 'Bus' } });
    finishSave(saved);
    await waitFor(() => expect(amount).toHaveValue(null));
    fireEvent.change(amount, { target: { value: '2' } });
    finishReload(data);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Add expense' })).toBeEnabled());
    expect(description).toHaveValue('Bus');
    expect(amount).toHaveValue(2);
  });

  it('keeps the undo action visible and shows a returned undo failure', async () => {
    const client = pageClient({
      createExpense: vi.fn().mockResolvedValue({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: 'undo-2', message: 'Expense added.',
      }),
      undoExpense: vi.fn().mockResolvedValue({
        changed: false, revision: null, affected_ids: [], undo_token: null,
        message: 'Undo rejected because the expense changed.',
      }),
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Lunch' } });
    fireEvent.change(screen.getByLabelText('Amount (EUR)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(screen.getByText('Undo rejected because the expense changed.')).toBeInTheDocument());
    expect(client.undoExpense).toHaveBeenCalledWith('undo-2', 'csrf-token', expect.any(String));
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
  });
});

describe('LiveActivityPage feedback', () => {
  it('keeps Save, its error and Undo in the form, and the Undo of a list change at the list', async () => {
    const client = pageClient({
      createExpense: vi.fn()
        .mockResolvedValueOnce({ ...saved, undo_token: 'undo-2', message: 'Expense added.' })
        .mockRejectedValueOnce(new Error('network')),
      undoExpense: vi.fn().mockResolvedValue({ ...saved, message: 'Undone.' }),
      deleteExpense: vi.fn().mockResolvedValue({ ...saved, undo_token: 'undo-3' }),
    });
    const { container } = render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    const element = await screen.findByRole('form', { name: 'Add expense' });
    const form = within(element);
    const add = () => {
      fireEvent.change(form.getByLabelText('Description'), { target: { value: 'Lunch' } });
      fireEvent.change(form.getByLabelText('Amount (EUR)'), { target: { value: '4.25' } });
      fireEvent.submit(element);
    };
    add();
    await waitFor(() => expect(form.getByRole('button', { name: 'Undo' })).toBeEnabled());
    expect(form.getByLabelText('Save result')).toHaveTextContent('Expense added.');

    // After a failure, Undo must not look like the Undo of the failed entry.
    add();
    expect(await form.findByText('network')).toBeInTheDocument();
    expect(form.getByLabelText('Save result')).toBeEmptyDOMElement();
    fireEvent.click(form.getByRole('button', { name: 'Undo previous change' }));
    await waitFor(() => expect(form.getByLabelText('Save result')).toHaveTextContent('Undone.'));
    expect(form.getByLabelText('Description')).toHaveValue('Lunch');

    fireEvent.click(await screen.findByRole('button', { name: 'Delete Coffee, 2026-08-30, €4.50' }));
    await waitFor(() => expect(container.querySelector('.split-main .undo-bar')).not.toBeNull());
    expect(form.queryByRole('button', { name: /^Undo/ })).toBeNull();
  });
});

describe('LiveActivityPage full log form and history', () => {
  async function open(client: ApiClient) {
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await screen.findByText('Museum', { exact: false });
    await screen.findByRole('option', { name: 'Transport' });
  }

  it('sends the date, currency, notes and recurring choice, and asks before a duplicate', async () => {
    const createExpense = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error('Taxi is already booked.'),
        { status: 409, code: 'DUPLICATE_EXPENSE' }))
      .mockResolvedValueOnce(saved);
    const client = pageClient({ createExpense });
    await open(client);
    const form = within(screen.getByRole('form', { name: 'Add expense' }));
    fireEvent.change(form.getByLabelText('Description'), { target: { value: 'Taxi' } });
    fireEvent.change(form.getByLabelText('Date'), { target: { value: '2026-08-02' } });
    fireEvent.change(form.getByLabelText('Currency'), { target: { value: 'USD' } });
    fireEvent.change(form.getByLabelText('Amount (USD)'), { target: { value: '22' } });
    fireEvent.change(form.getByLabelText('Category'), { target: { value: 'Transport' } });
    fireEvent.change(form.getByLabelText('Subcategory'), { target: { value: 'Bus' } });
    fireEvent.change(form.getByLabelText('Notes (optional)'), { target: { value: 'airport' } });
    fireEvent.click(form.getByLabelText('Also save as recurring template'));
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    fireEvent.click(await form.findByRole('button', { name: 'Add it anyway' }));
    await waitFor(() => expect(createExpense).toHaveBeenCalledTimes(2));
    const body = {
      description: 'Taxi', amount: 22, currency: 'USD', category: 'Transport', subcategory: 'Bus',
      date: '2026-08-02', notes: 'airport', recurring: true,
    };
    expect(createExpense.mock.calls[0][0]).toEqual({ ...body, reject_duplicate: true });
    expect(createExpense.mock.calls[1][0]).toEqual({ ...body, reject_duplicate: false });
    expect(createExpense.mock.calls[1][2]).not.toBe(createExpense.mock.calls[0][2]);
  });

  it('edits only the changed fields, with the revision', async () => {
    const updateExpense = vi.fn().mockResolvedValue({ ...saved, undo_token: 'undo-7' });
    const client = pageClient({ updateExpense });
    await open(client);
    fireEvent.click(screen.getByRole('button', { name: 'Edit Museum, 2026-08-29, €10.00 (11.00 USD)' }));
    const form = within(screen.getByRole('form', { name: 'Edit Museum, 2026-08-29, €10.00 (11.00 USD)' }));
    expect(form.getByLabelText('Category')).toHaveValue('Old category');
    fireEvent.change(form.getByLabelText('Notes'), { target: { value: 'three tickets' } });
    fireEvent.click(form.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateExpense).toHaveBeenCalledWith(
      'expense-2', { notes: 'three tickets' }, 'csrf-token', 'rev-2', expect.any(String)));
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument();
  });

  it('protects the active edit and returns focus to its row on Escape', async () => {
    const updateExpense = vi.fn();
    await open(pageClient({ updateExpense }));
    fireEvent.click(screen.getByRole('button', { name: 'Edit Coffee, 2026-08-30, €4.50' }));
    const edit = within(screen.getByRole('form', { name: 'Edit Coffee, 2026-08-30, €4.50' }));
    const description = edit.getByLabelText('Description');
    expect(description).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Edit Museum, 2026-08-29, €10.00 (11.00 USD)' })).toBeDisabled();
    expect(screen.getByLabelText('Search descriptions')).toBeDisabled();
    fireEvent.change(description, { target: { value: 'Unsaved draft' } });

    fireEvent.keyDown(description, { key: 'Escape' });
    expect(screen.queryByRole('form', { name: 'Edit Coffee, 2026-08-30, €4.50' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit Coffee, 2026-08-30, €4.50' })).toHaveFocus();
    expect(screen.getByLabelText('Search descriptions')).toBeEnabled();
    expect(updateExpense).not.toHaveBeenCalled();
  });

  it('closes a stale edit, shows the reason and loads the list again', async () => {
    const client = pageClient({
      updateExpense: vi.fn().mockRejectedValue(Object.assign(new Error('This was changed elsewhere.'), { status: 409 })),
    });
    await open(client);
    fireEvent.click(screen.getByRole('button', { name: 'Edit Coffee, 2026-08-30, €4.50' }));
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '5' } });
    const before = vi.mocked(client.expenseHistory).mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Edit failed: This was changed elsewhere.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('form', { name: 'Edit Coffee, 2026-08-30, €4.50' })).toBeNull());
    // The reason stays after the form closed.
    expect(screen.getByText('Edit failed: This was changed elsewhere.')).toBeInTheDocument();
    await waitFor(() => expect(vi.mocked(client.expenseHistory).mock.calls.length).toBeGreaterThan(before));
  });

  it('focuses Description once after the load, and only for the Add expense link', async () => {
    const client = pageClient({ deleteExpense: vi.fn().mockResolvedValue(saved) });
    const { rerender } = render(<LiveActivityPage client={client} live csrfToken="csrf-token" focusEntry />);
    const description = await screen.findByLabelText('Description');
    // The focus moves in an effect, which can run after the form is found.
    await waitFor(() => expect(description).toHaveFocus());
    const search = screen.getByLabelText('Search descriptions');
    search.focus();
    fireEvent.click(await screen.findByRole('button', { name: /^Delete Coffee/ }));
    await waitFor(() => expect(client.activityExpenses).toHaveBeenCalledTimes(2));
    rerender(<LiveActivityPage client={client} live csrfToken="csrf-token" focusEntry />);
    expect(search).toHaveFocus();
    cleanup();

    render(<LiveActivityPage client={pageClient()} live csrfToken="csrf-token" />);
    await screen.findByLabelText('Description');
    expect(document.body).toHaveFocus();
  });

  it('gives equal rows different names, and Cancel returns to the row that was edited', async () => {
    const [coffee] = history.items;
    const client = pageClient({
      expenseHistory: vi.fn(async (query: { deleted?: boolean }) => (query.deleted ? { total: 0, offset: 0, items: [] }
        : { total: 3, offset: 0, items: [coffee, { ...coffee, id: 'twin' }, { ...coffee, id: 'older', date: '2026-08-01' }] })),
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    const buttons = await screen.findAllByRole('button', { name: /^Edit Coffee/ });
    expect(buttons.map((button) => button.getAttribute('aria-label'))).toEqual([
      'Edit Coffee, 2026-08-30, €4.50', 'Edit Coffee, 2026-08-30, €4.50, number 2', 'Edit Coffee, 2026-08-01, €4.50']);
    fireEvent.click(buttons[1]);
    const form = within(screen.getByRole('form', { name: 'Edit Coffee, 2026-08-30, €4.50, number 2' }));
    expect(form.getByLabelText('Description')).toHaveFocus();
    const cancel = form.getByRole('button', { name: 'Cancel' });
    cancel.focus();
    fireEvent.click(cancel);
    expect(screen.getByRole('button', { name: 'Edit Coffee, 2026-08-30, €4.50, number 2' })).toHaveFocus();
  });

  it('moves the focus to the next row when the edited row was deleted elsewhere', async () => {
    let rows = history.items;
    const client = pageClient({
      expenseHistory: vi.fn(async (query: { deleted?: boolean }) => (query.deleted ? deleted : { total: rows.length, offset: 0, items: rows })),
      updateExpense: vi.fn(async () => {
        rows = rows.slice(1);
        throw Object.assign(new Error('This expense no longer exists.'), { status: 404 });
      }),
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    fireEvent.click(await screen.findByRole('button', { name: /^Edit Coffee/ }));
    const form = screen.getByRole('form', { name: /^Edit Coffee/ });
    fireEvent.change(within(form).getByLabelText('Notes'), { target: { value: 'x' } });
    fireEvent.submit(form);
    await waitFor(() => expect(screen.getByRole('button', { name: /^Edit Museum/ })).toHaveFocus());
    expect(screen.queryByRole('button', { name: /^Edit Coffee/ })).toBeNull();
    expect(screen.getByText('Edit failed: This expense no longer exists.')).toBeInTheDocument();
  });

  it('moves the focus to the row from the next page after a delete, also when an older load ends first', async () => {
    const [coffee, museum] = history.items;
    const before = { total: 3, offset: 0, items: [coffee, museum] };
    let answerOld = (_: ExpenseHistory) => {};
    let answerTotals = (_: ActivityExpenses) => {};
    const expenseHistory = vi.fn(async (query: { deleted?: boolean }) => (query.deleted ? deleted : before));
    const client = pageClient({ expenseHistory, deleteExpense: vi.fn().mockResolvedValue(saved) });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    const remove = await screen.findByRole('button', { name: /^Delete Museum/ });

    // This load starts before the delete, and its answer still has the row.
    expenseHistory.mockImplementationOnce(() => new Promise((resolve) => { answerOld = resolve; }));
    fireEvent.change(screen.getByLabelText('Search descriptions'), { target: { value: 'e' } });
    fireEvent.submit(screen.getByLabelText('Search descriptions').closest('form')!);
    vi.mocked(client.activityExpenses).mockImplementationOnce(() => new Promise((resolve) => { answerTotals = resolve; }));
    fireEvent.click(remove);
    await waitFor(() => expect(client.activityExpenses).toHaveBeenCalledTimes(2));
    await act(async () => answerOld({ ...before }));
    expect(document.body).toHaveFocus();

    expenseHistory.mockImplementation(async (query) => (query.deleted ? deleted
      : { total: 2, offset: 0, items: [coffee, { ...museum, id: 'expense-3', description: 'Train' }] }));
    await act(async () => answerTotals(data));
    await waitFor(() => expect(screen.getByRole('button', { name: /^Edit Train/ })).toHaveFocus());
  });

  it('filters, pages and goes back to the first page when a filter changes', async () => {
    const expenseHistory = vi.fn(async (query: { deleted?: boolean; offset?: number }) => (
      query.deleted ? deleted : { ...history, total: 120, offset: query.offset ?? 0 }));
    await open(pageClient({ expenseHistory }));
    fireEvent.click(screen.getByRole('button', { name: 'Older' }));
    await screen.findByText('51–52 of 120');
    fireEvent.click(within(screen.getByRole('group', { name: 'Filter categories', hidden: true })).getByLabelText('Transport'));
    fireEvent.change(screen.getByLabelText('Search descriptions'), { target: { value: ' muse ' } });
    fireEvent.submit(screen.getByRole('search'));
    await waitFor(() => expect(expenseHistory).toHaveBeenLastCalledWith(
      { search: 'muse', categories: ['Transport'], currencies: [], limit: 50, offset: 0 }));
  });

  /** Active and trashed rows, paged as in the service: an offset past the end gives the last page. */
  function ledger(activeCount: number, trashedCount: number) {
    const rows = (name: string, count: number) => Array.from({ length: count }, (_, index) => ({
      ...history.items[0], id: `${name}-${index + 1}`, description: `${name} ${index + 1}`,
    }));
    const lists = { active: rows('Active', activeCount), trashed: rows('Trashed', trashedCount) };
    const move = (from: 'active' | 'trashed', to: 'active' | 'trashed', id: string) => {
      const row = lists[from].find((item) => item.id === id)!;
      lists[from] = lists[from].filter((item) => item !== row);
      lists[to] = [row, ...lists[to]];
      return saved;
    };
    const client = pageClient({
      expenseHistory: vi.fn(async ({ search = '', deleted: trash = false, limit = 50, offset = 0 }:
        { search?: string; deleted?: boolean; limit?: number; offset?: number }) => {
        const found = lists[trash ? 'trashed' : 'active'].filter((item) => item.description.includes(search));
        const start = Math.min(offset, Math.floor(Math.max(found.length - 1, 0) / limit) * limit);
        return { total: found.length, offset: start, items: found.slice(start, start + limit) };
      }),
      deleteExpense: vi.fn(async (id: string) => move('active', 'trashed', id)),
      restoreExpense: vi.fn(async (id: string) => move('trashed', 'active', id)),
      createExpense: vi.fn(async () => {
        lists.active = [{ ...history.items[0], id: 'new', description: 'New' }, ...lists.active];
        return saved;
      }),
    });
    return client;
  }
  const pager = (name: string) => within(screen.getByRole('navigation', { name, hidden: true }));

  it('stays on the first page after the last row of page two is deleted and a row is added', async () => {
    render(<LiveActivityPage client={ledger(51, 26)} live csrfToken="csrf-token" />);
    await screen.findByText('1–50 of 51');
    fireEvent.click(pager('Trash pages').getByText('Older'));
    await screen.findByText('26–26 of 26');
    fireEvent.click(pager('History pages').getByText('Older'));
    await screen.findByText('51–51 of 51');
    fireEvent.click(screen.getByLabelText(/^Select Active 51,/));
    fireEvent.click(screen.getByRole('button', { name: /^Delete Active 51,/ }));
    await screen.findByText('1–50 of 50');
    expect(screen.queryByRole('button', { name: /selected to trash/ })).toBeNull();
    // The trash has its own page.
    await screen.findByText('26–27 of 27');

    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'New' } });
    fireEvent.change(screen.getByLabelText(/^Amount/), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add expense' }));
    await screen.findByText(/ of 51$/);
    expect(screen.getByText('1–50 of 51')).toBeInTheDocument();
    expect(screen.getByText('26–27 of 27')).toBeInTheDocument();
  });

  it('stays on the first trash page after the last row of page two is restored and a row is deleted', async () => {
    render(<LiveActivityPage client={ledger(120, 26)} live csrfToken="csrf-token" />);
    await screen.findByText('1–50 of 120');
    fireEvent.click(pager('History pages').getByText('Older'));
    await screen.findByText('51–100 of 120');
    fireEvent.click(pager('Trash pages').getByText('Older'));
    await screen.findByText('26–26 of 26');
    fireEvent.click(screen.getByLabelText(/^Restore Trashed 26,/));
    await screen.findByText('Recently deleted (25)');
    // The history has its own page.
    await screen.findByText('51–100 of 121');

    fireEvent.click(screen.getByRole('button', { name: /^Delete Active 60,/ }));
    await screen.findByText('Recently deleted (26)');
    expect(screen.getByText('1–25 of 26')).toBeInTheDocument();
    expect(screen.getByText('51–100 of 120')).toBeInTheDocument();
  });

  it('ignores a late page of the old filter', async () => {
    const client = ledger(120, 0);
    const load = vi.mocked(client.expenseHistory).getMockImplementation()!;
    let release = () => {};
    vi.mocked(client.expenseHistory).mockImplementation(async (query = {}) => {
      if (query.offset === 100) await new Promise<void>((resolve) => { release = resolve; });
      return load(query);
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await screen.findByText('1–50 of 120');
    fireEvent.click(pager('History pages').getByText('Older'));
    await screen.findByText('51–100 of 120');
    fireEvent.click(pager('History pages').getByText('Older'));
    fireEvent.change(screen.getByLabelText('Search descriptions'), { target: { value: 'Active 1' } });
    fireEvent.submit(screen.getByRole('search'));
    await screen.findByText('1–32 of 32');
    await act(async () => release());
    expect(screen.getByText('1–32 of 32')).toBeInTheDocument();
    expect(client.expenseHistory).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'Active 1', offset: 0 }));
  });

  it('moves the selected rows to the trash together and restores a deleted row', async () => {
    const trashExpenses = vi.fn().mockResolvedValue(saved);
    const restoreExpense = vi.fn().mockResolvedValue(saved);
    await open(pageClient({ trashExpenses, restoreExpense }));
    fireEvent.click(screen.getByLabelText('Select Coffee, 2026-08-30, €4.50'));
    fireEvent.click(screen.getByLabelText('Select Museum, 2026-08-29, €10.00 (11.00 USD)'));
    fireEvent.click(screen.getByRole('button', { name: 'Move 2 selected to trash' }));
    await waitFor(() => expect(trashExpenses).toHaveBeenCalledWith(
      [{ id: 'expense-1', revision: 'rev-1' }, { id: 'expense-2', revision: 'rev-2' }],
      'csrf-token', expect.any(String)));
    await waitFor(() => expect(screen.queryByRole('button', { name: /selected to trash/ })).toBeNull());
    fireEvent.click(screen.getByText('Recently deleted (1)'));
    fireEvent.click(screen.getByRole('button', { name: 'Restore Old lunch, 2026-08-30, €4.50' }));
    await waitFor(() => expect(restoreExpense).toHaveBeenCalledWith(
      'expense-9', 'csrf-token', 'rev-9', expect.any(String)));
  });

  it('downloads all expenses and shows a failed download', async () => {
    const downloadExport = vi.fn().mockRejectedValue(new Error('No disk space'));
    await open(pageClient({ downloadExport }));
    fireEvent.click(screen.getByRole('button', { name: 'Download all expenses (Excel)' }));
    expect(await screen.findByText('No disk space')).toBeInTheDocument();
    expect(downloadExport).toHaveBeenCalledWith('expenses');
  });
});

const analyzed: ReceiptAnalyzeResponse = {
  ok: true, engine: 'tesseract', fallback_code: null,
  fields: {
    date: { value: '2026-09-05', confidence: 0.9, alternatives: [], missing: false },
    amount: { value: 10, confidence: 0.9, alternatives: [], missing: false },
    description: { value: 'Coop', confidence: 0.8, alternatives: [], missing: false },
    category: { value: 'Groceries', confidence: 0.6, alternatives: [], missing: false },
    subcategory: { value: 'Supermarket', confidence: 0.6, alternatives: [], missing: false },
    currency: { value: 'EUR', confidence: 0.9, alternatives: [], missing: false },
    notes: { value: '', confidence: 0, alternatives: [], missing: true },
  },
  line_items: [
    { description: 'Milk', qty: 1, unit_price: 6, line_total: 6 },
    { description: 'Bread', qty: 1, unit_price: 4, line_total: 4 },
  ],
  total_stated: 10, reconcile_delta: 0, raw_text: '', warnings: [],
};

const mismatched: ReceiptAnalyzeResponse = {
  ...analyzed,
  line_items: [
    { description: 'Milk', qty: 1, unit_price: 3.5, line_total: 3.5 },
    { description: 'Bread', qty: 1, unit_price: 2.5, line_total: 2.5 },
  ],
};

function pngFile(): File {
  return new File(['bytes'], 'receipt.png', { type: 'image/png' });
}

async function openAndAnalyze(client: ApiClient) {
  render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
  await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
  fireEvent.click(screen.getByText('Scan receipt'));
  fireEvent.change(screen.getByLabelText('Receipt image (PNG or JPEG)'), { target: { files: [pngFile()] } });
  fireEvent.click(screen.getByRole('button', { name: 'Analyze receipt' }));
}

describe('LiveActivityPage receipt review', () => {
  it('analyzes a receipt and saves the kept items with an idempotency key', async () => {
    const client = pageClient({
      analyzeReceipt: vi.fn().mockResolvedValue(analyzed),
      saveReceiptItems: vi.fn().mockResolvedValue({
        changed: true, revision: 3, affected_ids: ['expense-3', 'expense-4'],
        message: 'Saved 2 items from this receipt.',
      }),
    });
    await openAndAnalyze(client);

    expect(client.analyzeReceipt).toHaveBeenCalledWith(expect.any(File), 'csrf-token');
    await waitFor(() => expect(screen.getByLabelText('Item description row 1')).toHaveValue('Milk'));
    expect(screen.getByLabelText('Item amount row 2')).toHaveValue(4);
    expect(screen.getByText('Total: 10 · 90%')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Keep item 1' })).toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: 'Save receipt items' }));
    await waitFor(() => expect(client.saveReceiptItems).toHaveBeenCalledWith({
      items: [
        { description: 'Milk', amount: 6, currency: 'EUR', date: '2026-09-05', category: 'Groceries', subcategory: 'Supermarket', notes: '' },
        { description: 'Bread', amount: 4, currency: 'EUR', date: '2026-09-05', category: 'Groceries', subcategory: 'Supermarket', notes: '' },
      ],
      source_total: 10,
      override_total_mismatch: false,
    }, 'csrf-token', expect.any(String)));
    expect(await screen.findByText('Saved 2 items from this receipt.')).toBeInTheDocument();
    await waitFor(() => expect(client.activityExpenses).toHaveBeenCalledTimes(2));
  });

  it('sends a non-EUR receipt total in its own currency without the override flag', async () => {
    const usdAnalyzed: ReceiptAnalyzeResponse = {
      ...analyzed,
      fields: {
        ...analyzed.fields,
        currency: { value: 'USD', confidence: 0.9, alternatives: [], missing: false },
      },
      line_items: [
        { description: 'Coffee', qty: 1, unit_price: 12, line_total: 12 },
        { description: 'Mug', qty: 1, unit_price: 8, line_total: 8 },
      ],
      total_stated: 20,
    };
    const client = pageClient({
      analyzeReceipt: vi.fn().mockResolvedValue(usdAnalyzed),
      saveReceiptItems: vi.fn().mockResolvedValue({
        changed: true, revision: 6, affected_ids: ['expense-6', 'expense-7'],
        message: 'Saved 2 items from this receipt.',
      }),
    });
    await openAndAnalyze(client);

    await waitFor(() => expect(screen.getByLabelText('Item description row 1')).toHaveValue('Coffee'));
    expect(screen.getByText('Kept items total: 20.00 · Receipt total: 20.00')).toBeInTheDocument();
    expect(screen.queryByRole('alert', { name: /receipt says/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Save receipt items' }));
    await waitFor(() => expect(client.saveReceiptItems).toHaveBeenCalledWith({
      items: [
        { description: 'Coffee', amount: 12, currency: 'USD', date: '2026-09-05', category: 'Groceries', subcategory: 'Supermarket', notes: '' },
        { description: 'Mug', amount: 8, currency: 'USD', date: '2026-09-05', category: 'Groceries', subcategory: 'Supermarket', notes: '' },
      ],
      source_total: 20,
      override_total_mismatch: false,
    }, 'csrf-token', expect.any(String)));
  });

  it('flags a total mismatch and retries with the override checkbox', async () => {
    const saveReceiptItems = vi.fn()
      .mockRejectedValueOnce(new Error('The item rows sum to 6.00 but the receipt says 10.00.'))
      .mockResolvedValueOnce({
        changed: true, revision: 4, affected_ids: ['expense-5'],
        message: 'Saved 2 items from this receipt.',
      });
    const client = pageClient({
      analyzeReceipt: vi.fn().mockResolvedValue(mismatched),
      saveReceiptItems,
    });
    await openAndAnalyze(client);

    await waitFor(() => expect(screen.getByRole('alert', { name: /sum to 6.00 but the receipt says 10.00/ })).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Save receipt items' }));
    await waitFor(() => expect(screen.getByText('The item rows sum to 6.00 but the receipt says 10.00.')).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText('Import anyway even if the totals do not match'));
    fireEvent.click(screen.getByRole('button', { name: 'Save receipt items' }));
    await waitFor(() => expect(saveReceiptItems).toHaveBeenCalledTimes(2));
    expect(saveReceiptItems.mock.calls[1][0]).toMatchObject({ override_total_mismatch: true, source_total: 10 });
  });

  it('starts a fresh idempotency key after a 422 rejection so a corrected retry succeeds', async () => {
    const saveReceiptItems = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error('The item rows sum to 6.00 but the receipt says 10.00.'), { status: 422 }))
      .mockResolvedValueOnce({
        changed: true, revision: 5, affected_ids: ['expense-6'],
        message: 'Saved 2 items from this receipt.',
      });
    const client = pageClient({
      analyzeReceipt: vi.fn().mockResolvedValue(mismatched),
      saveReceiptItems,
    });
    await openAndAnalyze(client);

    await waitFor(() => expect(screen.getByLabelText('Item description row 1')).toHaveValue('Milk'));
    fireEvent.click(screen.getByRole('button', { name: 'Save receipt items' }));
    await waitFor(() => expect(screen.getByText('The item rows sum to 6.00 but the receipt says 10.00.')).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText('Import anyway even if the totals do not match'));
    fireEvent.click(screen.getByRole('button', { name: 'Save receipt items' }));
    await waitFor(() => expect(saveReceiptItems).toHaveBeenCalledTimes(2));
    expect(saveReceiptItems.mock.calls[0][2]).toBeTruthy();
    expect(saveReceiptItems.mock.calls[0][2]).not.toBe(saveReceiptItems.mock.calls[1][2]);
    expect(await screen.findByText('Saved 2 items from this receipt.')).toBeInTheDocument();
  });

  it('shows an OCR-unavailable state when analyze returns 503', async () => {
    const client = pageClient({
      analyzeReceipt: vi.fn().mockRejectedValue(
        Object.assign(new Error('Receipt OCR is unavailable on this machine.'), { status: 503 })),
    });
    await openAndAnalyze(client);

    expect(await screen.findByText('OCR unavailable: Receipt OCR is unavailable on this machine.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save receipt items' })).not.toBeInTheDocument();
  });

  it('fills category and subcategory from a confident suggestion', async () => {
    const client = pageClient({
      suggestCategory: vi.fn().mockResolvedValue({
        description: 'Coop', source: 'classifier', category: 'Groceries', subcategory: 'Supermarket',
        confidence: 0.92, subcategory_source: null, subcategory_confidence: null, model_version: null,
      }),
      createExpense: vi.fn().mockResolvedValue({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: null, message: 'Expense added.',
      }),
    });
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Coop' } });
    fireEvent.click(screen.getByRole('button', { name: 'Suggest category' }));

    await waitFor(() => expect(screen.getByLabelText('Category')).toHaveValue('Groceries'));
    expect(screen.getByLabelText('Subcategory')).toHaveValue('Supermarket');
    expect(screen.getByText(/via classifier \(92% confidence\)/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Amount (EUR)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(client.createExpense).toHaveBeenCalledWith({
      description: 'Coop', amount: 12.5, currency: 'EUR', category: 'Groceries', subcategory: 'Supermarket',
      date: todayIso(), notes: '', recurring: false, reject_duplicate: true,
      suggestion: { source: 'classifier', category: 'Groceries', confidence: 0.92 },
    }, 'csrf-token', expect.any(String)));
  });
});
