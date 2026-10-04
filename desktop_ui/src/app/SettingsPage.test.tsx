import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SettingsPage } from './SettingsPage';
import type { ApiClient, Bootstrap, MlModelsResponse, SettingsUpdateInput, SettingsView } from '../api/client';

afterEach(cleanup);

const data: Bootstrap = {
  user_id: 1, revision: 4,
  settings: {
    default_currency: 'EUR', monthly_budget: 900, fun_money: 120,
    travel_budget: 300, salary_day: 27, bill_reminder_days: 3,
    agent_confirm_threshold_eur: 50,
  },
  rates: { EUR: 1, USD: 1.08 },
  taxonomy: { categories: ['Food'], subcategories: { Food: ['Groceries'] } },
  server_time: '2026-09-05T12:00:00Z',
};

// Pinned GET /settings shape (Wave 5G-G3): the strict allowlist — display
// name, display currency, the effective rate table and its live timestamp.
const settingsData: SettingsView = {
  display_name: 'Alex', default_currency: 'EUR',
  monthly_budget: 900, fun_money: 120, fun_categories: null,
  travel_budget: 300, travel_categories: null, salary_day: 27,
  bill_reminder_days: 3, agent_confirm_threshold_eur: 50,
  rates: { EUR: 1, USD: 1.08, RSD: 117 },
  rates_updated_at: null,
};

// Pinned GET /ml/models shape (Wave 8-A, legacy tab_ml as data): one group
// with the ACTIVE v1 and a NEWER candidate v2 awaiting review.
const mlData: MlModelsResponse = {
  models: [{
    name: 'expense_categorizer',
    active: {
      id: 11, name: 'expense_categorizer', version: 1, trained_rows: 42,
      trained_at: '2026-09-01T12:00:00Z', dataset_fingerprint: 'fp-1',
      metrics: { accuracy: 0.87, auto_threshold: 0.62 }, is_active: true,
    },
    active_stale: false,
    candidate: {
      id: 12, name: 'expense_categorizer', version: 2, trained_rows: 43,
      trained_at: '2026-09-02T12:00:00Z', dataset_fingerprint: 'fp-2',
      metrics: { accuracy: 0.91, auto_threshold: 0.5 }, is_active: false,
    },
    candidate_status: 'Candidate v2 — newer than the active v1',
    versions: [
      {
        id: 11, name: 'expense_categorizer', version: 1, trained_rows: 42,
        trained_at: '2026-09-01T12:00:00Z', dataset_fingerprint: 'fp-1',
        metrics: { accuracy: 0.87, auto_threshold: 0.62 }, is_active: true,
      },
      {
        id: 12, name: 'expense_categorizer', version: 2, trained_rows: 43,
        trained_at: '2026-09-02T12:00:00Z', dataset_fingerprint: 'fp-2',
        metrics: { accuracy: 0.91, auto_threshold: 0.5 }, is_active: false,
      },
    ],
  }],
  active_model_id: 11,
  status_line: 'ML model v1 active — suggestions come from your own history.',
  labelled_count: 42,
};

function mutationResult(message: string) {
  return { changed: true, revision: 5, affected_ids: ['1'], undo_token: null, message };
}

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  return {
    bootstrap: vi.fn().mockResolvedValue(data),
    settings: vi.fn().mockResolvedValue(settingsData),
    session: vi.fn().mockResolvedValue(
      { authenticated: true, user: { id: 7 }, csrf_token: 'csrf-token' }),
    updateSettings: vi.fn().mockResolvedValue(
      mutationResult('Saved — rates updated for every page.')),
    refreshRates: vi.fn().mockResolvedValue(mutationResult('Rates refreshed!')),
    mlModels: vi.fn().mockResolvedValue(mlData),
    activateMlModel: vi.fn().mockResolvedValue(
      mutationResult('expense_categorizer v2 activated.')),
    deactivateMlModel: vi.fn().mockResolvedValue(
      mutationResult('Model deactivated — nothing was deleted.')),
    discardMlModel: vi.fn().mockResolvedValue(mutationResult('Candidate discarded.')),
    ...overrides,
  } as unknown as ApiClient;
}

describe('SettingsPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { bootstrap: vi.fn() } as unknown as ApiClient;
    render(<SettingsPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Settings are ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the bootstrap-backed preferences and the editable view', async () => {
    const client = baseClient();
    render(<SettingsPage client={client} live />);
    expect(await screen.findByText('Default currency')).toBeInTheDocument();
    expect(screen.getByText('€900.00')).toBeInTheDocument();
    expect(screen.getByText('Salary day')).toBeInTheDocument();
    // the settings-view-driven editor seeds from the effective rates
    expect(screen.getByLabelText('Display name')).toHaveValue('Alex');
    expect(screen.getByLabelText('Default display currency')).toHaveValue('EUR');
    expect(screen.getByLabelText('1 EUR = ? USD')).toHaveValue(1.08);
    expect(screen.getByLabelText('1 EUR = ? RSD')).toHaveValue(117);
    expect(screen.getByRole('button', { name: 'Save settings' })).toBeDisabled();
  });

  it('saves ONLY the changed fields through the pinned PATCH body', async () => {
    const updateSettings = vi.fn().mockResolvedValue(
      mutationResult('Saved — rates updated for every page.'));
    const client = baseClient({ updateSettings });
    render(<SettingsPage client={client} live />);
    await screen.findByLabelText('Display name');
    fireEvent.change(screen.getByLabelText('Display name'),
                     { target: { value: '  Prim Person  ' } });
    fireEvent.change(screen.getByLabelText('Default display currency'),
                     { target: { value: 'USD' } });
    fireEvent.change(screen.getByLabelText('1 EUR = ? USD'),
                     { target: { value: '1.10' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    await waitFor(() => expect(updateSettings).toHaveBeenCalledExactlyOnceWith(
      {
        display_name: 'Prim Person', currency: 'USD',
        rates: { USD: 1.1, RSD: 117 },
      },
      'csrf-token', expect.any(String)));
    // EUR never travels: the server rejects any EUR key in the PATCH rates
    // map ("'EUR' is not an editable rate currency") — 1 EUR = 1 is pinned
    // domain-side, so the draft's EUR row is display-only.
    const sent = updateSettings.mock.calls[0][0] as SettingsUpdateInput;
    expect(sent.rates).not.toHaveProperty('EUR');
    expect(await screen.findByRole('status', {
      name: 'Saved — rates updated for every page.',
    })).toBeInTheDocument();
  });

  it('keeps Save disabled until something changed (no accidental no-op PATCHes)', async () => {
    const updateSettings = vi.fn();
    const client = baseClient({ updateSettings });
    render(<SettingsPage client={client} live />);
    const save = await screen.findByRole('button', { name: 'Save settings' });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText('1 EUR = ? RSD'),
                     { target: { value: '117.5' } });
    expect(save).toBeEnabled();
    expect(updateSettings).not.toHaveBeenCalled();
  });

  it('surfaces the exact rate-service failure message from the refresh outcome', async () => {
    const refreshRates = vi.fn().mockResolvedValue({
      changed: false, revision: null, affected_ids: [], undo_token: null,
      message: 'Couldn\'t reach the rate service — keeping your last known rates.',
    });
    const client = baseClient({ refreshRates });
    render(<SettingsPage client={client} live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh rates now' }));
    expect(refreshRates).toHaveBeenCalledExactlyOnceWith(
      'csrf-token', expect.any(String));
    expect(await screen.findByRole('status', {
      name: 'Couldn\'t reach the rate service — keeping your last known rates.',
    })).toBeInTheDocument();
  });

  it('surfaces exact server guard messages on a rejected save', async () => {
    const updateSettings = vi.fn().mockRejectedValue(
      Object.assign(new Error('Unsupported currency XYZ.'), { status: 422 }));
    const client = baseClient({ updateSettings });
    render(<SettingsPage client={client} live />);
    await screen.findByLabelText('Display name');
    fireEvent.change(screen.getByLabelText('Default display currency'),
                     { target: { value: 'USD' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Unsupported currency XYZ.');
  });

  it('shows the full-page error state when the settings read fails', async () => {
    const client = baseClient({ settings: vi.fn().mockRejectedValue(new Error('boom')) });
    render(<SettingsPage client={client} live />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
  });

  // ── Wave 8-A: the ML models section (legacy tab_ml parity) ────────────────

  it('renders the ML status line, active row and candidate card (legacy wording)', async () => {
    const client = baseClient();
    render(<SettingsPage client={client} live />);
    // status line verbatim; the section exists with its legacy heading
    expect(await screen.findByRole('heading', { name: 'ML models' })).toBeInTheDocument();
    expect(screen.getByText('ML model v1 active — suggestions come from your own history.'))
      .toBeInTheDocument();
    // ACTIVE row: legacy badge + metrics formatting (87%) + trained rows
    expect(screen.getByText('expense_categorizer v1')).toBeInTheDocument();
    expect(screen.getByText('Active')).toBeInTheDocument();
    expect(screen.getByText('accuracy 87% · auto_threshold 0.62 · trained on 42 rows'))
      .toBeInTheDocument();
    // CANDIDATE card: the verbatim candidate-status string from the server
    expect(screen.getByText('Candidate expense_categorizer v2')).toBeInTheDocument();
    expect(screen.getByText('Candidate v2 — newer than the active v1')).toBeInTheDocument();
    expect(screen.getByText('accuracy 91% · auto_threshold 0.50 · trained on 43 rows'))
      .toBeInTheDocument();
    // version history marks the active version (legacy "· active" marker)
    expect(screen.getByText(/v1 — accuracy 87% · auto_threshold 0.62 — 42 rows · active/))
      .toBeInTheDocument();
  });

  it('offers only the legacy actions per state and pins their call shapes', async () => {
    const activateMlModel = vi.fn().mockResolvedValue(
      mutationResult('expense_categorizer v2 activated.'));
    const deactivateMlModel = vi.fn().mockResolvedValue(
      mutationResult('Model deactivated — nothing was deleted.'));
    const discardMlModel = vi.fn().mockResolvedValue(mutationResult('Candidate discarded.'));
    const client = baseClient({ activateMlModel, deactivateMlModel, discardMlModel });
    render(<SettingsPage client={client} live />);
    await screen.findByRole('heading', { name: 'ML models' });
    // one button per legacy action — Activate/Discard belong to the
    // candidate, Deactivate to the active row
    expect(screen.getByRole('button', { name: 'Activate' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Discard' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Deactivate' })).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: 'Activate' }));
    await waitFor(() => expect(activateMlModel).toHaveBeenCalledExactlyOnceWith(
      12, 'csrf-token', expect.any(String)));
    expect(await screen.findByRole('status', {
      name: 'expense_categorizer v2 activated.',
    })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Deactivate' }));
    await waitFor(() => expect(deactivateMlModel).toHaveBeenCalledExactlyOnceWith(
      11, 'csrf-token', expect.any(String)));

    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(discardMlModel).toHaveBeenCalledExactlyOnceWith(
      12, 'csrf-token', expect.any(String)));
    expect(await screen.findByRole('status', { name: 'Candidate discarded.' }))
      .toBeInTheDocument();
  });

  it('hides Deactivate when nothing is active and shows the EMPTY state copy', async () => {
    const client = baseClient({
      mlModels: vi.fn().mockResolvedValue({
        models: [], active_model_id: null,
        status_line: 'Keyword rules only — 10 more labelled expenses until a candidate can train (then activate it above).',
        labelled_count: 0,
      }),
    });
    render(<SettingsPage client={client} live />);
    expect(await screen.findByText('Keyword rules only — 10 more labelled expenses until a candidate can train (then activate it above).'))
      .toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Deactivate' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Activate' })).not.toBeInTheDocument();
    expect(screen.getByText(/No trained model yet/)).toBeInTheDocument();
  });

  it('surfaces the exact discard guard message when the server rejects', async () => {
    const discardMlModel = vi.fn().mockRejectedValue(Object.assign(
      new Error('cannot discard the active model — deactivate it first'),
      { status: 409 }));
    const client = baseClient({ discardMlModel });
    render(<SettingsPage client={client} live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'cannot discard the active model — deactivate it first');
  });
});
