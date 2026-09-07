import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { LiveActivityPage } from './LiveActivityPage';
import type { ActivityExpenses, ApiClient, ReceiptAnalyzeResponse } from '../api/client';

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

describe('LiveActivityPage', () => {
  it('adds an expense through the CSRF-protected client', async () => {
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      createExpense: vi.fn().mockResolvedValue({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: 'undo-2', message: 'Expense added.',
      }),
    } as unknown as ApiClient;
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Lunch' } });
    fireEvent.change(screen.getByLabelText('Amount (€)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(client.createExpense).toHaveBeenCalledWith({
      description: 'Lunch', amount_eur: 12.5, category: 'Other',
    }, 'csrf-token', expect.any(String)));
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
  });

  it('renders edit and delete controls for existing activity', async () => {
    const client = { activityExpenses: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit Coffee' })).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Delete Coffee' })).toBeInTheDocument();
  });

  it('reuses the same idempotency key when an add is retried', async () => {
    const createExpense = vi.fn()
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: null, message: 'Expense added.',
      });
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      createExpense,
    } as unknown as ApiClient;
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Lunch' } });
    fireEvent.change(screen.getByLabelText('Amount (€)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(screen.getByText('network')).toBeInTheDocument());
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(createExpense).toHaveBeenCalledTimes(2));
    expect(createExpense.mock.calls[0][2]).toBe(createExpense.mock.calls[1][2]);
  });

  it('keeps the undo action visible and shows a returned undo failure', async () => {
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      createExpense: vi.fn().mockResolvedValue({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: 'undo-2', message: 'Expense added.',
      }),
      undoExpense: vi.fn().mockResolvedValue({
        changed: false, revision: null, affected_ids: [], undo_token: null,
        message: 'Undo rejected because the expense changed.',
      }),
    } as unknown as ApiClient;
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Lunch' } });
    fireEvent.change(screen.getByLabelText('Amount (€)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(screen.getByText('Undo rejected because the expense changed.')).toBeInTheDocument());
    expect(client.undoExpense).toHaveBeenCalledWith('undo-2', 'csrf-token', expect.any(String));
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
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
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      analyzeReceipt: vi.fn().mockResolvedValue(analyzed),
      saveReceiptItems: vi.fn().mockResolvedValue({
        changed: true, revision: 3, affected_ids: ['expense-3', 'expense-4'],
        message: 'Saved 2 items from this receipt.',
      }),
    } as unknown as ApiClient;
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
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      analyzeReceipt: vi.fn().mockResolvedValue(usdAnalyzed),
      saveReceiptItems: vi.fn().mockResolvedValue({
        changed: true, revision: 6, affected_ids: ['expense-6', 'expense-7'],
        message: 'Saved 2 items from this receipt.',
      }),
    } as unknown as ApiClient;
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
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      analyzeReceipt: vi.fn().mockResolvedValue(mismatched),
      saveReceiptItems,
    } as unknown as ApiClient;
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
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      analyzeReceipt: vi.fn().mockResolvedValue(mismatched),
      saveReceiptItems,
    } as unknown as ApiClient;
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
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      analyzeReceipt: vi.fn().mockRejectedValue(
        Object.assign(new Error('Receipt OCR is unavailable on this machine.'), { status: 503 })),
    } as unknown as ApiClient;
    await openAndAnalyze(client);

    expect(await screen.findByText('OCR unavailable: Receipt OCR is unavailable on this machine.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save receipt items' })).not.toBeInTheDocument();
  });

  it('fills category and subcategory from a confident suggestion', async () => {
    const client = {
      activityExpenses: vi.fn().mockResolvedValue(data),
      suggestCategory: vi.fn().mockResolvedValue({
        description: 'Coop', source: 'classifier', category: 'Groceries', subcategory: 'Supermarket',
        confidence: 0.92, subcategory_source: null, subcategory_confidence: null, model_version: null,
      }),
      createExpense: vi.fn().mockResolvedValue({
        changed: true, revision: 2, affected_ids: ['expense-2'],
        undo_token: null, message: 'Expense added.',
      }),
    } as unknown as ApiClient;
    render(<LiveActivityPage client={client} live csrfToken="csrf-token" />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity' })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Coop' } });
    fireEvent.click(screen.getByRole('button', { name: 'Suggest category' }));

    await waitFor(() => expect(screen.getByLabelText('Category')).toHaveValue('Groceries'));
    expect(screen.getByLabelText('Subcategory')).toHaveValue('Supermarket');
    expect(screen.getByText(/via classifier \(92% confidence\)/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Amount (€)'), { target: { value: '12.50' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Add expense' }));
    await waitFor(() => expect(client.createExpense).toHaveBeenCalledWith({
      description: 'Coop', amount_eur: 12.5, category: 'Groceries', subcategory: 'Supermarket',
    }, 'csrf-token', expect.any(String)));
  });
});
