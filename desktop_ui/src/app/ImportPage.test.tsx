import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ImportPage } from './ImportPage';
import { createApiClient, type ApiClient, type Bootstrap, type ImportParseResponse } from '../api/client';

function renderImportPage(client: ApiClient) {
  return render(<MemoryRouter><ImportPage client={client} live csrfToken="csrf-token" /></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const bootstrap: Bootstrap = {
  user_id: 1, revision: 1,
  settings: {
    default_currency: 'EUR', monthly_budget: null, fun_money: null, travel_budget: null,
    salary_day: null, bill_reminder_days: null, agent_confirm_threshold_eur: null,
  },
  rates: { EUR: 1, USD: 1.08, CHF: 0.99 },
  taxonomy: {
    categories: ['Groceries', 'Transport', 'Other'],
    subcategories: { Groceries: ['Supermarket', 'Bakery'], Transport: [], Other: [] },
  },
  server_time: '2026-09-06T00:00:00Z',
};

const suggestion = {
  source: 'keyword', confidence: 0.9,
  subcategory_source: null, subcategory_confidence: null, model_version: null,
};

const preview: ImportParseResponse = {
  format: 'csv', statement_currency: 'EUR', currency_source: 'column', invert_sign: false,
  unknown_currencies: ['XYZ'],
  rows: [
    {
      date: '2026-09-01', description: 'Coop', amount: -12.4, currency: 'EUR', amount_eur: 12.4,
      category: 'Groceries', subcategory: 'Supermarket',
      suggestion: { ...suggestion, category: 'Groceries', subcategory: 'Supermarket' },
      duplicate: false, issues: [], latest_rate: false,
    },
    {
      date: '2026-09-02', description: 'Migros', amount: -30, currency: 'XYZ', amount_eur: null,
      category: 'Groceries', subcategory: '',
      suggestion: { ...suggestion, category: 'Groceries', subcategory: '' },
      duplicate: true, issues: ['Looks like an expense that is already tracked.'], latest_rate: false,
    },
  ],
  counts: { total: 2, importable: 1, duplicate: 1, invalid: 0, unreadable: 0, incoming: 0 },
  incoming_totals: [],
};

function csvFile(): File {
  return new File(['date;description;amount'], 'statement.csv', { type: 'text/csv' });
}

async function parsePreview(client: ApiClient) {
  renderImportPage(client);
  fireEvent.change(await screen.findByLabelText(/Statement file/), { target: { files: [csvFile()] } });
  fireEvent.click(screen.getByRole('button', { name: 'Parse file' }));
  await waitFor(() => expect(screen.getByRole('table', { name: 'Import preview' })).toBeInTheDocument());
}

describe('ImportPage', () => {
  it('shows the review table with duplicates auto-excluded and an unknown-currency banner', async () => {
    const client = {
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(preview),
    } as unknown as ApiClient;
    await parsePreview(client);

    expect(client.parseImport).toHaveBeenCalledWith(expect.any(File), undefined, false, 'csrf-token');
    expect(screen.getByText('Duplicate')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Import row 1' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Import row 2' })).not.toBeChecked();
    expect(screen.getByRole('alert', { name: /XYZ/ })).toBeInTheDocument();
    expect(screen.getByText('Looks like an expense that is already tracked.')).toBeInTheDocument();
  });

  it.each([
    [0, null],
    [1, '1 row of the file is not in this list, because its date or amount could not be read. Check the file and add missing expenses by hand.'],
    [2, '2 rows of the file are not in this list, because their date or amount could not be read. Check the file and add missing expenses by hand.'],
  ])('says how many rows could not be read (%i)', async (unreadable, message) => {
    await parsePreview({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue({ ...preview, counts: { ...preview.counts, unreadable } }),
    } as unknown as ApiClient);
    if (message) expect(screen.getByRole('alert', { name: message })).toBeInTheDocument();
    else expect(screen.queryByText(/could not be read/)).not.toBeInTheDocument();
  });

  it.each([
    [0, [], null],
    [1, [{ currency: 'RSD', amount: 90000 }], '1 incoming payment (90,000 RSD) is not imported.'],
    [3, [{ currency: 'EUR', amount: 12.5 }, { currency: 'RSD', amount: 90000 }],
      '3 incoming payments (12.50 EUR and 90,000 RSD) are not imported.'],
  ])('says how many incoming payments are left out (%i)', async (incoming, incoming_totals, message) => {
    await parsePreview({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue({ ...preview, incoming_totals, counts: { ...preview.counts, incoming } }),
    } as unknown as ApiClient);
    if (message) expect(screen.getByText(message)).toBeInTheDocument();
    else expect(screen.queryByText(/incoming payment/)).not.toBeInTheDocument();
  });

  it.each([
    [1, '1 row was left out because the amount limit is 1,000,000 in the statement currency.'],
    [2, '2 rows were left out because the amount limit is 1,000,000 in the statement currency.'],
  ])('reports %i PDF rows over the native limit even if no rows remain', async (count, message) => {
    renderImportPage({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue({
        ...preview, format: 'pdf', statement_currency: 'RSD', rows: [],
        unknown_currencies: [],
        counts: { ...preview.counts, total: 0, importable: 0, above_amount_limit: count },
      }),
    } as unknown as ApiClient);
    const file = new File(['%PDF-1.4'], 'statement.pdf', { type: 'application/pdf' });
    fireEvent.change(await screen.findByLabelText(/Statement file/), { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Parse file' }));
    expect(await screen.findByRole('alert', { name: message })).toBeInTheDocument();
    expect(screen.getByText('This file has no expenses to import.')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByText(/change Invert amounts/)).not.toBeInTheDocument();
  });

  it('blocks edits above the original amount limit when reviewing a PDF', async () => {
    await parsePreview({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue({ ...preview, format: 'pdf' }),
    } as unknown as ApiClient);

    const amount = screen.getByLabelText('Amount for row 1');
    const button = screen.getByRole('button', { name: 'Import 1 selected row' });
    fireEvent.change(amount, { target: { value: '1000000.01' } });
    expect(button).toBeDisabled();
    expect(screen.getByText('Amount exceeds the 1,000,000 limit.')).toBeInTheDocument();

    fireEvent.change(amount, { target: { value: '1000000' } });
    expect(button).toBeEnabled();
    expect(screen.queryByText('Amount exceeds the 1,000,000 limit.')).not.toBeInTheDocument();
  });

  it('blocks the import until the user confirms an unknown currency', async () => {
    const parseImport = vi.fn()
      .mockResolvedValueOnce({ ...preview, currency_source: 'unknown', counts: { ...preview.counts, incoming: 1 },
        incoming_totals: [{ currency: 'EUR', amount: 90000 }] })
      .mockResolvedValueOnce({ ...preview, statement_currency: 'CHF', currency_source: 'user' });
    await parsePreview({ bootstrap: vi.fn().mockResolvedValue(bootstrap), parseImport } as unknown as ApiClient);

    expect(screen.getByLabelText('Currency of this file')).toHaveValue('EUR');
    expect(screen.getByRole('button', { name: 'Import 1 selected row' })).toBeDisabled();
    expect(screen.getByLabelText('Amount for row 1')).toBeDisabled();
    expect(screen.queryByText('€12.40')).not.toBeInTheDocument();
    expect(screen.getByText('1 incoming payment is not imported.')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Currency of this file'), { target: { value: 'CHF' } });
    fireEvent.click(screen.getByRole('button', { name: 'Use CHF' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Import 1 selected row' })).toBeEnabled());
    expect(parseImport).toHaveBeenLastCalledWith(expect.any(File), 'CHF', false, 'csrf-token');
    expect(screen.queryByLabelText('Currency of this file')).not.toBeInTheDocument();
  });

  it('shows no table and no import button for a file with only incoming payments', async () => {
    renderImportPage({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue({
        ...preview, rows: [], unknown_currencies: [], incoming_totals: [{ currency: 'RSD', amount: 90000 }],
        counts: { total: 0, importable: 0, duplicate: 0, invalid: 0, unreadable: 0, incoming: 1 },
      }),
    } as unknown as ApiClient);
    fireEvent.change(await screen.findByLabelText(/Statement file/), { target: { files: [csvFile()] } });
    fireEvent.click(screen.getByRole('button', { name: 'Parse file' }));
    expect(await screen.findByText('1 incoming payment (90,000 RSD) is not imported.')).toBeInTheDocument();
    expect(screen.getByText(/^This file has no expenses to import\./)).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Import/ })).not.toBeInTheDocument();
  });

  it('says which rows use the latest exchange rate, until the row is edited', async () => {
    await parsePreview({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue({ ...preview, rows: [{ ...preview.rows[0], currency: 'USD', latest_rate: true }] }),
    } as unknown as ApiClient);
    expect(screen.getByText(/^1 row has no exchange rate for the day/)).toBeInTheDocument();
    expect(screen.getByText('Latest exchange rate')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Date for row 1'), { target: { value: '2026-08-31' } });
    expect(screen.queryByText('Latest exchange rate')).not.toBeInTheDocument();
  });

  it('imports the edited date, amount and currency', async () => {
    const applyImport = vi.fn().mockResolvedValue({
      changed: true, revision: 9, affected_ids: [], message: null,
      summary: { imported: 1, skipped_duplicate: 0, skipped_invalid: 0, failed: 0 },
    });
    await parsePreview({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(preview), applyImport,
    } as unknown as ApiClient);
    fireEvent.change(screen.getByLabelText('Amount for row 1'), { target: { value: '' } });
    expect(screen.getByRole('button', { name: 'Import 1 selected row' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Amount for row 1'), { target: { value: '15.5' } });
    fireEvent.change(screen.getByLabelText('Date for row 1'), { target: { value: '1026-08-31' } });
    expect(screen.getByRole('button', { name: 'Import 1 selected row' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Date for row 1'), { target: { value: '2026-08-31' } });
    fireEvent.change(screen.getByLabelText('Currency for row 1'), { target: { value: 'USD' } });
    expect(screen.getByText('Checked again on import')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 selected row' }));
    await waitFor(() => expect(applyImport).toHaveBeenCalled());
    expect(applyImport.mock.calls[0][0].rows).toEqual([expect.objectContaining(
      { date: '2026-08-31', amount: 15.5, currency: 'USD', description: 'Coop' })]);
  });

  it('sends the duplicates that stay unticked, with the values from the file', async () => {
    const applyImport = vi.fn().mockResolvedValue({
      changed: true, revision: 9, affected_ids: [], message: null,
      summary: { imported: 1, skipped_duplicate: 0, skipped_invalid: 0, failed: 0 },
    });
    await parsePreview({
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(preview), applyImport,
    } as unknown as ApiClient);
    fireEvent.change(screen.getByLabelText('Date for row 2'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 selected row' }));
    await waitFor(() => expect(applyImport).toHaveBeenCalled());
    expect(applyImport.mock.calls[0][0].rows).toHaveLength(1);
    expect(applyImport.mock.calls[0][0].skipped_duplicates).toEqual(
      [{ date: '2026-09-02', description: 'Migros', amount: -30, currency: 'XYZ' }]);
  });

  it('keeps Apply disabled when no rows are included', async () => {
    const client = {
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(preview),
    } as unknown as ApiClient;
    await parsePreview(client);

    const apply = screen.getByRole('button', { name: /Import 1 selected row/ });
    expect(apply).toBeEnabled();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Import row 1' }));
    expect(screen.getByRole('button', { name: /Import 0 selected rows/ })).toBeDisabled();
  });

  it('edits category and include flags, then applies through the idempotency-keyed client', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(bootstrap), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(preview), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        changed: true, revision: 9, affected_ids: ['expense-9'],
        message: 'Imported 2 expenses.',
        summary: { imported: 2, skipped_duplicate: 0, skipped_invalid: 0, failed: 0 },
      }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await parsePreview(createApiClient('http://127.0.0.1:9000'));

    fireEvent.change(screen.getByLabelText('Category for row 1'), { target: { value: 'Other' } });
    expect(screen.getByLabelText('Subcategory for row 1')).toHaveValue('');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Import row 2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Import 2 selected rows' }));

    await waitFor(() => expect(screen.getByRole('status', { name: 'Import summary' })).toBeInTheDocument());
    const [url, init] = fetchMock.mock.calls[2];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/activity/import/apply');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ 'X-CSRF-Token': 'csrf-token' });
    expect((init.headers as Record<string, string>)['Idempotency-Key']).toBeTruthy();
    expect(JSON.parse(String(init.body))).toEqual({
      rows: [
        {
          date: '2026-09-01', description: 'Coop', amount: -12.4, currency: 'EUR',
          category: 'Other', subcategory: null,
        },
        {
          date: '2026-09-02', description: 'Migros', amount: -30, currency: 'XYZ',
          category: 'Groceries', subcategory: null,
        },
      ],
      statement_currency: 'EUR',
      skipped_duplicates: [],
    });
    expect(screen.getByText(/Imported 2 · Duplicates skipped 0 · Invalid skipped 0 · Failed 0/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to Activity' })).toBeInTheDocument();
  });

  it('surfaces a 409 apply rejection as a may-have-succeeded warning', async () => {
    const client = {
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(preview),
      applyImport: vi.fn().mockRejectedValue(Object.assign(new Error('Idempotency key reused'), { status: 409 })),
    } as unknown as ApiClient;
    await parsePreview(client);

    fireEvent.click(screen.getByRole('button', { name: 'Import 1 selected row' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: /Idempotency key reused/ })).toBeInTheDocument());
    expect(screen.getByText(/may have already succeeded/)).toBeInTheDocument();
  });

  it('retains the same idempotency key and body when a retry follows a fetch failure', async () => {
    const applyImport = vi.fn()
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce({
        changed: true, revision: 9, affected_ids: ['expense-9'], message: null,
        summary: { imported: 1, skipped_duplicate: 0, skipped_invalid: 0, failed: 0 },
      });
    const client = {
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(preview),
      applyImport,
    } as unknown as ApiClient;
    await parsePreview(client);

    fireEvent.click(screen.getByRole('button', { name: 'Import 1 selected row' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: 'network down' })).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 selected row' }));

    await waitFor(() => expect(applyImport).toHaveBeenCalledTimes(2));
    expect(applyImport.mock.calls[0][2]).toBeTruthy();
    expect(applyImport.mock.calls[0][2]).toBe(applyImport.mock.calls[1][2]);
    expect(applyImport.mock.calls[0][0]).toEqual(applyImport.mock.calls[1][0]);
    expect(await screen.findByRole('status', { name: 'Import summary' })).toBeInTheDocument();
  });

  it('keeps the retained key when the body changes after a fetch failure and shows the 409 hint', async () => {
    const applyImport = vi.fn()
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockRejectedValueOnce(Object.assign(new Error('Idempotency key reused with a different payload'), { status: 409 }));
    const client = {
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(preview),
      applyImport,
    } as unknown as ApiClient;
    await parsePreview(client);

    fireEvent.click(screen.getByRole('button', { name: 'Import 1 selected row' }));
    await waitFor(() => expect(screen.getByRole('alert', { name: 'network down' })).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText('Description for row 1'), { target: { value: 'Coop edited' } });
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 selected row' }));

    await waitFor(() => expect(screen.getByText(/may have already succeeded/)).toBeInTheDocument());
    expect(applyImport.mock.calls[0][2]).toBe(applyImport.mock.calls[1][2]);
    expect(applyImport.mock.calls[1][0].rows[0].description).toBe('Coop edited');
  });

  it('includes issue-flagged rows by default and renders a skipped-invalid summary', async () => {
    const withIssues: ImportParseResponse = {
      ...preview,
      unknown_currencies: [],
      rows: [
        preview.rows[0],
        {
          ...preview.rows[1],
          duplicate: false,
          issues: ['Amount is not a valid number.'],
        },
      ],
      counts: { total: 2, importable: 1, duplicate: 0, invalid: 1, unreadable: 0, incoming: 0 },
    };
    const applyImport = vi.fn().mockResolvedValue({
      changed: true, revision: 10, affected_ids: ['expense-10'], message: null,
      summary: { imported: 1, skipped_duplicate: 0, skipped_invalid: 1, failed: 0 },
    });
    const client = {
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockResolvedValue(withIssues),
      applyImport,
    } as unknown as ApiClient;
    await parsePreview(client);

    expect(screen.getByRole('checkbox', { name: 'Import row 2' })).toBeChecked();
    expect(screen.getByText('Amount is not a valid number.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Import 2 selected rows' }));

    await waitFor(() => expect(applyImport).toHaveBeenCalledTimes(1));
    expect(applyImport.mock.calls[0][0].rows).toHaveLength(2);
    expect(await screen.findByText(/Invalid skipped 1/)).toBeInTheDocument();
  });

  it('shows the envelope message when parsing fails', async () => {
    const client = {
      bootstrap: vi.fn().mockResolvedValue(bootstrap),
      parseImport: vi.fn().mockRejectedValue(Object.assign(new Error('Could not read the statement file.'), { status: 400 })),
    } as unknown as ApiClient;
    renderImportPage(client);
    fireEvent.change(await screen.findByLabelText(/Statement file/), { target: { files: [csvFile()] } });
    fireEvent.click(screen.getByRole('button', { name: 'Parse file' }));

    await waitFor(() => expect(screen.getByRole('alert', { name: 'Could not read the statement file.' })).toBeInTheDocument());
    expect(screen.queryByRole('table', { name: 'Import preview' })).not.toBeInTheDocument();
  });
});
