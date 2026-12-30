import { cleanup, fireEvent, render as renderBare, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { SettingsPage } from './SettingsPage';
import type { AiSettingsView, ApiClient, Bootstrap, MlModelsResponse, SettingsUpdateInput, SettingsView } from '../api/client';

afterEach(cleanup);

const render = (page: ReactElement) => renderBare(page, { wrapper: MemoryRouter });

// Legacy disclosure copy (app_pages/settings_ai.py :119-144), verbatim — the
// parity bar, anchored from both sides (tests/test_desktop_settings_ai.py
// pins the same copy against the legacy source).
const AI_DISCLOSURE_API =
  'What this test sends to the external provider: your question plus sanitized aggregate figures (weekly totals, category names). Identifiers, emails, local file paths and anything credential-shaped are redacted first. Raw transactions never leave the device.';
const AI_DISCLOSURE_PLATFORM_KEY =
  'needs a platform API key with API billing — ChatGPT/Claude/Gemini app subscriptions do not include API access, and Claude does not allow OAuth logins in third-party apps.';
const AI_DISCLOSURE_LOCAL =
  'Nothing leaves the device with the local model — generation runs entirely on this PC.';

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
  rates_updated_at: null, default_rates: ['USD', 'RSD'], revision: 'rev-1',
};

// Pinned GET /ml/models shape (Wave 8-A, legacy tab_ml as data): one group
// with the ACTIVE v1 and a NEWER candidate v2 awaiting review.
const mlData: MlModelsResponse = {
  models: [{
    name: 'expense_categorizer',
    active: {
      id: 11, name: 'expense_categorizer', version: 1, trained_rows: 42,
      trained_at: '2026-09-01T12:00:00Z', dataset_fingerprint: 'fp-1',
      metrics: { accuracy: 0.87, auto_threshold: 0.62 }, is_active: true, revision: 1,
    },
    active_stale: false,
    candidate: {
      id: 12, name: 'expense_categorizer', version: 2, trained_rows: 43,
      trained_at: '2026-09-02T12:00:00Z', dataset_fingerprint: 'fp-2',
      metrics: { accuracy: 0.91, auto_threshold: 0.5 }, is_active: false, revision: 1,
    },
    candidate_status: 'Candidate v2 — newer than the active v1',
    versions: [
      {
        id: 11, name: 'expense_categorizer', version: 1, trained_rows: 42,
        trained_at: '2026-09-01T12:00:00Z', dataset_fingerprint: 'fp-1',
        metrics: { accuracy: 0.87, auto_threshold: 0.62 }, is_active: true, revision: 1,
      },
      {
        id: 12, name: 'expense_categorizer', version: 2, trained_rows: 43,
        trained_at: '2026-09-02T12:00:00Z', dataset_fingerprint: 'fp-2',
        metrics: { accuracy: 0.91, auto_threshold: 0.5 }, is_active: false, revision: 1,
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

// Pinned GET /settings/ai shape (Wave 8-B): the strict NON-SECRET projection
// — the stored key only ever appears as the api_key_set boolean.
const aiData: AiSettingsView = {
  ai_provider: 'none', ai_api_kind: null, ai_api_base: null, ai_api_model: null,
  ai_local_model: null, ai_local_gpu_layers: -1, ai_local_context: 4096,
  api_key_set: false, ai_local_runtime_ready: null, ai_local_runtime_diagnostic: null,
  revision: 'ai-rev-1',
};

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
    aiSettings: vi.fn().mockResolvedValue(aiData),
    categories: vi.fn().mockResolvedValue({ categories: [], revision: 'c1' }),
    dataSettings: vi.fn().mockResolvedValue(null),
    syncOverview: vi.fn().mockResolvedValue({ devices: [], conflicts: [], conflict_count: 0 }),
    updateAiSettings: vi.fn().mockResolvedValue(mutationResult('AI settings saved.')),
    testAiSummary: vi.fn().mockResolvedValue(
      { ok: true, summary: 'You spent 123 EUR.', message: null }),
    ...overrides,
  } as unknown as ApiClient;
}

describe('SettingsPage', () => {
  it('opens the section in the address once, also if that section cannot load', async () => {
    const client = baseClient({ aiSettings: vi.fn().mockRejectedValue(new Error('AI is offline')) });
    renderBare(<MemoryRouter initialEntries={['/settings#ai']}><SettingsPage client={client} live /></MemoryRouter>);
    const heading = await screen.findByRole('heading', { name: 'AI assistant' });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(await screen.findByText('AI assistant unavailable: AI is offline')).toBeInTheDocument();
    // A save loads the page data again. This must not move the focus back.
    const name = screen.getByLabelText('Display name');
    name.focus();
    fireEvent.change(name, { target: { value: 'Sam' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    await screen.findByText('Saved — rates updated for every page.');
    await waitFor(() => expect(client.settings).toHaveBeenCalledTimes(2));
    expect(name).toHaveFocus();
  });

  it('does not take the focus for an unknown section or for the page itself', async () => {
    for (const address of ['/settings', '/settings#nothing']) {
      renderBare(<MemoryRouter initialEntries={[address]}><SettingsPage client={baseClient()} live /></MemoryRouter>);
      await screen.findByRole('heading', { name: 'AI assistant' });
      expect(document.body).toHaveFocus();
      cleanup();
    }
  });

  it('shows only the error if the settings cannot load', async () => {
    const client = baseClient({ settings: vi.fn().mockRejectedValue(new Error('Settings are offline')) });
    renderBare(<MemoryRouter initialEntries={['/settings#ai']}><SettingsPage client={client} live /></MemoryRouter>);
    expect(await screen.findByRole('alert', { name: 'Settings are offline' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Settings sections' })).not.toBeInTheDocument();
  });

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

  it.each([
    [null, ['USD', 'RSD'], 'Rates never fetched from the live API — using built-in defaults.'],
    [null, ['USD'], 'Rates never fetched from the live API. Built-in default rates are in use for USD.'],
    ['2026-09-05T12:00:00', ['RSD'],
      'Rates last updated from the live API: 2026-09-05T12:00:00. Built-in default rates are in use for RSD.'],
    ['2026-09-05T12:00:00', [], 'Rates last updated from the live API: 2026-09-05T12:00:00'],
  ])('says how old the rates are (%s) and which are built in (%s)', async (updated, defaults, text) => {
    render(<SettingsPage client={baseClient({
      settings: vi.fn().mockResolvedValue({ ...settingsData, rates_updated_at: updated, default_rates: defaults }),
    })} live />);
    expect(await screen.findByText(text)).toBeInTheDocument();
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
      'csrf-token', 'rev-1', expect.any(String)));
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

  it('shows how a version was tested', async () => {
    const [group] = mlData.models;
    const candidate = (metrics: Record<string, number>) => baseClient({
      mlModels: vi.fn().mockResolvedValue({
        ...mlData, models: [{ ...group, candidate: { ...group.candidate!, metrics } }],
      }),
    });
    const { unmount } = render(<SettingsPage client={candidate({ accuracy: 0.5, test_rows: 1 })} live />);
    expect(await screen.findByText('accuracy 50% · tested on your newest expense · not good enough yet · trained on 43 rows'))
      .toBeInTheDocument();
    unmount();
    render(<SettingsPage client={candidate({ test_rows: 0 })} live />);
    expect(await screen.findByText('not tested · trained on 43 rows')).toBeInTheDocument();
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
      12, 1, 'csrf-token', expect.any(String)));
    expect(await screen.findByRole('status', {
      name: 'expense_categorizer v2 activated.',
    })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Deactivate' }));
    await waitFor(() => expect(deactivateMlModel).toHaveBeenCalledExactlyOnceWith(
      11, 1, 'csrf-token', expect.any(String)));

    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(discardMlModel).toHaveBeenCalledExactlyOnceWith(
      12, 1, 'csrf-token', expect.any(String)));
    expect(await screen.findByRole('status', { name: 'Candidate discarded.' }))
      .toBeInTheDocument();
  });

  it('activates or discards an older version from the history', async () => {
    const base = await baseClient().mlModels();
    const [group] = base.models;
    const older = { ...group.versions[0], id: 10, version: 0, revision: 4, is_active: false };
    const activateMlModel = vi.fn().mockResolvedValue(mutationResult('activated'));
    const discardMlModel = vi.fn().mockResolvedValue(mutationResult('discarded'));
    const client = baseClient({
      activateMlModel, discardMlModel,
      mlModels: vi.fn().mockResolvedValue({
        ...base, models: [{ ...group, versions: [older, ...group.versions] }],
      }),
    });
    render(<SettingsPage client={client} live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Activate expense_categorizer v0' }));
    await waitFor(() => expect(activateMlModel).toHaveBeenCalledExactlyOnceWith(
      10, 4, 'csrf-token', expect.any(String)));
    const discard = screen.getByRole('button', { name: 'Discard expense_categorizer v0' });
    await waitFor(() => expect(discard).toBeEnabled());
    fireEvent.click(discard);
    await waitFor(() => expect(discardMlModel).toHaveBeenCalledExactlyOnceWith(
      10, 4, 'csrf-token', expect.any(String)));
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

  it('shows a stale-revision conflict and reloads the models', async () => {
    const message = 'ML models were changed elsewhere — review the current models and try again';
    const deactivateMlModel = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error(message), { status: 409 }))
      .mockResolvedValue(mutationResult('Model deactivated — nothing was deleted.'));
    const v2 = { ...mlData.models[0].versions[1], is_active: true, revision: 2 };
    const mlModels = vi.fn().mockResolvedValueOnce(mlData).mockResolvedValue({
      ...mlData, active_model_id: 12,
      models: [{ ...mlData.models[0], active: v2, candidate: null, candidate_status: null, versions: [v2] }],
    });
    render(<SettingsPage client={baseClient({ deactivateMlModel, mlModels })} live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deactivate' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(await screen.findByText('expense_categorizer v2')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate' }));
    await waitFor(() => expect(deactivateMlModel).toHaveBeenLastCalledWith(
      12, 2, 'csrf-token', expect.any(String)));
  });

  // ── Wave 8-B: the AI assistant section (legacy settings_ai parity) ────────

  it('renders the AI provider select with the legacy wording and the Off default', async () => {
    const client = baseClient();
    render(<SettingsPage client={client} live />);
    expect(await screen.findByRole('heading', { name: 'AI assistant' })).toBeInTheDocument();
    const provider = screen.getByLabelText('AI provider');
    expect(provider).toHaveValue('none');
    // the legacy format_func labels, verbatim
    for (const label of ['Off', 'Local Gemma model (llama.cpp)', 'External API']) {
      expect(screen.getByRole('option', { name: label })).toBeInTheDocument();
    }
    // provider-specific fields stay hidden until the provider is selected
    expect(screen.queryByLabelText('API family')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Platform API key')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('GGUF model file path')).not.toBeInTheDocument();
    // and the verbatim disclosure copy travels with the api provider only
    expect(screen.queryByText(AI_DISCLOSURE_LOCAL)).not.toBeInTheDocument();
    fireEvent.change(provider, { target: { value: 'api' } });
    expect(screen.getByText(AI_DISCLOSURE_API)).toBeInTheDocument();
    expect(screen.getByText((_, element) =>
      element?.textContent === `OpenAI-compatible ${AI_DISCLOSURE_PLATFORM_KEY} Create the key in the provider's developer console.`))
      .toBeInTheDocument();
    fireEvent.change(provider, { target: { value: 'local' } });
    expect(screen.getByText(AI_DISCLOSURE_LOCAL)).toBeInTheDocument();
  });

  it('renders the key input as a password that never shows the value (set/not set only)', async () => {
    const client = baseClient({
      aiSettings: vi.fn().mockResolvedValue({
        ...aiData, ai_provider: 'api', api_key_set: true,
      }),
    });
    render(<SettingsPage client={client} live />);
    const key = await screen.findByLabelText('Platform API key');
    expect(key).toHaveAttribute('type', 'password');
    expect(key).toHaveAttribute('placeholder', 'Leave blank to keep the existing key');
    expect(key).toHaveValue('');                       // NEVER the stored value
    expect(screen.getByText('API key: set')).toBeInTheDocument();
    // and the boolean flips with the view — never a hint of the key itself
    fireEvent.change(screen.getByLabelText('AI provider'), { target: { value: 'none' } });
    fireEvent.change(screen.getByLabelText('AI provider'), { target: { value: 'api' } });
    expect(screen.getByText('API key: set')).toBeInTheDocument();
  });

  it('shows the saved runtime diagnostic, GPU layers and context size for the local provider', async () => {
    const client = baseClient({
      aiSettings: vi.fn().mockResolvedValue({
        ...aiData, ai_provider: 'local', ai_local_model: 'Z:\\nope.gguf',
        ai_local_gpu_layers: 27, ai_local_context: 8192,
        ai_local_runtime_ready: false,
        ai_local_runtime_diagnostic: 'GGUF model file does not exist: Z:\\nope.gguf',
      }),
    });
    render(<SettingsPage client={client} live />);
    fireEvent.change(await screen.findByLabelText('AI provider'),
                     { target: { value: 'local' } });
    expect(screen.getByLabelText('GGUF model file path')).toHaveValue('Z:\\nope.gguf');
    expect(screen.getByLabelText('GPU layers (-1 = all to GPU, 0 = CPU)')).toHaveValue(27);
    expect(screen.getByLabelText('Context size (tokens)')).toHaveValue('8192');
    expect(screen.getByText(
      'Runtime missing — GGUF model file does not exist: Z:\\nope.gguf')).toBeInTheDocument();
    // the key line belongs to the api branch only
    expect(screen.queryByText('API key: not set')).not.toBeInTheDocument();
  });

  it('shows the address and model of the selected API family and keeps typed values', async () => {
    const client = baseClient({
      aiSettings: vi.fn().mockResolvedValue({ ...aiData, ai_provider: 'api' }),
    });
    render(<SettingsPage client={client} live />);
    const family = await screen.findByLabelText('API family');
    const base = screen.getByLabelText('API base URL');
    const model = screen.getByLabelText('Model name');
    expect(base).toHaveValue('https://openrouter.ai/api/v1');
    fireEvent.change(family, { target: { value: 'anthropic' } });
    expect(base).toHaveValue('https://api.anthropic.com');
    expect(model).toHaveValue('claude-haiku-5-5');
    fireEvent.change(model, { target: { value: 'my-model' } });
    fireEvent.change(family, { target: { value: 'gemini' } });
    expect(base).toHaveValue('https://generativelanguage.googleapis.com/v1beta');
    expect(model).toHaveValue('my-model');
  });

  it('replaces OpenRouter values that were saved for another API family', async () => {
    const client = baseClient({
      aiSettings: vi.fn().mockResolvedValue({
        ...aiData, ai_provider: 'api', ai_api_kind: 'anthropic',
        ai_api_base: 'https://openrouter.ai/api/v1', ai_api_model: 'google/gemma-3-12b-it',
      }),
    });
    render(<SettingsPage client={client} live />);
    expect(await screen.findByLabelText('API base URL')).toHaveValue('https://api.anthropic.com');
    expect(screen.getByLabelText('Model name')).toHaveValue('claude-haiku-5-5');
  });

  it('pins the api-provider save call shape: key travels ONLY when typed', async () => {
    const updateAiSettings = vi.fn().mockResolvedValue(mutationResult('AI settings saved.'));
    const client = baseClient({
      aiSettings: vi.fn().mockResolvedValue({ ...aiData, ai_provider: 'api' }),
      updateAiSettings,
    });
    render(<SettingsPage client={client} live />);
    // the saved view pre-seeds the api branch (the legacy form render parity)
    await screen.findByLabelText('Platform API key');
    fireEvent.change(screen.getByLabelText('AI provider'),
                     { target: { value: 'api' } });
    fireEvent.change(screen.getByLabelText('API family'),
                     { target: { value: 'gemini' } });
    fireEvent.change(screen.getByLabelText('API base URL'),
                     { target: { value: 'https://generativelanguage.googleapis.com/v1beta ' } });
    fireEvent.change(screen.getByLabelText('Model name'),
                     { target: { value: 'gemini-2.0-flash' } });
    // receipts are never uploaded, so no control may suggest it
    expect(screen.queryByLabelText(/cloud OCR/i)).not.toBeInTheDocument();
    // save WITHOUT typing a key: ai_api_key is absent (blank = keep, legacy)
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    await waitFor(() => expect(updateAiSettings).toHaveBeenCalledExactlyOnceWith({
      ai_provider: 'api', ai_api_kind: 'gemini',
      ai_api_base: 'https://generativelanguage.googleapis.com/v1beta',
      ai_api_model: 'gemini-2.0-flash',
    }, 'csrf-token', 'ai-rev-1', expect.any(String)));
    // now type a key: it travels in the body once (write-only, never back)
    fireEvent.change(screen.getByLabelText('Platform API key'),
                     { target: { value: '  sk-live-123  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    await waitFor(() => expect(updateAiSettings).toHaveBeenCalledTimes(2));
    const second = updateAiSettings.mock.calls[1][0] as Record<string, unknown>;
    expect(second.ai_api_key).toBe('sk-live-123');
    expect(await screen.findByRole('status', { name: 'AI settings saved.' }))
      .toBeInTheDocument();
  });

  it('pins the local-provider save call shape (path, GPU layers and context size only)', async () => {
    const updateAiSettings = vi.fn().mockResolvedValue(mutationResult('AI settings saved.'));
    const client = baseClient({ updateAiSettings });
    render(<SettingsPage client={client} live />);
    fireEvent.change(await screen.findByLabelText('AI provider'),
                     { target: { value: 'local' } });
    fireEvent.change(screen.getByLabelText('GGUF model file path'),
                     { target: { value: 'C:\\models\\gemma.gguf' } });
    fireEvent.change(screen.getByLabelText('GPU layers (-1 = all to GPU, 0 = CPU)'),
                     { target: { value: '0' } });
    expect(screen.getByLabelText('Context size (tokens)')).toHaveValue('4096');
    fireEvent.change(screen.getByLabelText('Context size (tokens)'), { target: { value: '16384' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    await waitFor(() => expect(updateAiSettings).toHaveBeenCalledExactlyOnceWith({
      ai_provider: 'local', ai_local_model: 'C:\\models\\gemma.gguf',
      ai_local_gpu_layers: 0, ai_local_context: 16384,
    }, 'csrf-token', 'ai-rev-1', expect.any(String)));
    // the api branch fields never travel for the local provider
    const sent = updateAiSettings.mock.calls[0][0] as Record<string, unknown>;
    expect(sent).not.toHaveProperty('ai_api_key');
  });

  it('renders the Test summary success summary', async () => {
    const testAiSummary = vi.fn().mockResolvedValueOnce(
      { ok: true, summary: 'You spent a bit more than last week.', message: null });
    const client = baseClient({ testAiSummary });
    render(<SettingsPage client={client} live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Test summary' }));
    expect(testAiSummary).toHaveBeenCalledExactlyOnceWith(
      'csrf-token', expect.any(String));
    expect(await screen.findByRole('status', {
      name: 'You spent a bit more than last week.',
    })).toBeInTheDocument();
  });

  it('surfaces the exact legacy "no summary" warning when the test fails', async () => {
    const testAiSummary = vi.fn().mockResolvedValue({
      ok: false, summary: null,
      message: 'No summary generated — check the provider, the model path, or the API key, then try again.',
    });
    const client = baseClient({ testAiSummary });
    render(<SettingsPage client={client} live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Test summary' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No summary generated — check the provider, the model path, or the API key, then try again.');
  });

  it('shows the current AI settings after a conflicting save', async () => {
    const conflict = Object.assign(new Error('Settings were changed elsewhere.'),
      { status: 409, code: 'SETTINGS_REVISION_CONFLICT' });
    const updateAiSettings = vi.fn().mockRejectedValueOnce(conflict)
      .mockResolvedValue(mutationResult('AI settings saved.'));
    const saved = { ...aiData, ai_provider: 'api', ai_api_model: 'old-model' };
    const client = baseClient({
      aiSettings: vi.fn().mockResolvedValueOnce(saved).mockResolvedValue(
        { ...saved, ai_api_model: 'their-model', revision: 'ai-rev-2' }),
      updateAiSettings,
    });
    render(<SettingsPage client={client} live />);
    fireEvent.change(await screen.findByLabelText('Model name'),
                     { target: { value: 'my-model' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Settings were changed elsewhere.');
    await waitFor(() => expect(screen.getByLabelText('Model name'))
      .toHaveValue('their-model'));
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    await waitFor(() => expect(updateAiSettings).toHaveBeenCalledTimes(2));
    expect(updateAiSettings.mock.calls[1][2]).toBe('ai-rev-2');
  });

  it('shows the current profile after a conflicting save', async () => {
    const client = baseClient({
      settings: vi.fn().mockResolvedValueOnce(settingsData).mockResolvedValue(
        { ...settingsData, display_name: 'Their name', revision: 'rev-2' }),
      updateSettings: vi.fn().mockRejectedValue(Object.assign(
        new Error('Settings were changed elsewhere.'),
        { status: 409, code: 'SETTINGS_REVISION_CONFLICT' })),
    });
    render(<SettingsPage client={client} live />);
    fireEvent.change(await screen.findByLabelText('Display name'),
                     { target: { value: 'My name' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Settings were changed elsewhere.');
    await waitFor(() => expect(screen.getByLabelText('Display name'))
      .toHaveValue('Their name'));
  });

  it('repeats a save whose response was lost with the same key and revision', async () => {
    const updateAiSettings = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue(mutationResult('AI settings saved.'));
    const client = baseClient({ updateAiSettings });
    render(<SettingsPage client={client} live />);
    fireEvent.change(await screen.findByLabelText('AI provider'),
                     { target: { value: 'api' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    await waitFor(() => expect(updateAiSettings).toHaveBeenCalledTimes(2));
    expect(updateAiSettings.mock.calls[1]).toEqual(updateAiSettings.mock.calls[0]);
  });

  it('surfaces the exact server guard message on a rejected AI save', async () => {
    const updateAiSettings = vi.fn().mockRejectedValue(Object.assign(
      new Error('The API key is too long.'), { status: 422 }));
    const client = baseClient({ updateAiSettings });
    render(<SettingsPage client={client} live />);
    fireEvent.change(await screen.findByLabelText('AI provider'),
                     { target: { value: 'api' } });
    fireEvent.change(screen.getByLabelText('Platform API key'),
                     { target: { value: 'sk-too-long' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save AI settings' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The API key is too long.');
  });
});
