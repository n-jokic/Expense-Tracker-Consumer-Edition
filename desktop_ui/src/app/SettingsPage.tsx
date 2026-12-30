import { useEffect, useRef, useState } from 'react';
import { BrainCircuit, Database, Fingerprint, SlidersHorizontal, Smartphone, Sparkles, Tags } from 'lucide-react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import {
  createOperationKeys, withOperationKey,
  type AiSettingsUpdateInput, type AiSettingsView, type ApiClient,
  type Bootstrap, type MutationResponse, type Session,
  type SettingsUpdateInput, type SettingsView, type MlModelsResponse, type MlModelVersion,
} from '../api/client';
import { AccountSection } from './AccountSection';
import { CategoriesSection } from './CategoriesSection';
import { DataSection } from './DataSection';
import { SyncSection } from './SyncSection';
import { fromEur, setDisplayCurrency } from './money';
import { useSectionLinks } from './sectionLinks';
import './settings.css';

const settingsSections = [
  ['profile', 'Profile & currency', SlidersHorizontal],
  ['account', 'Account', Fingerprint],
  ['categories', 'Categories', Tags],
  ['data', 'Your data', Database],
  ['sync', 'Phones and sync', Smartphone],
  ['ai', 'AI assistant', Sparkles],
  ['ml', 'ML models', BrainCircuit],
] as const;

function SettingsIndex() {
  const [current, setCurrent] = useState('profile');

  useEffect(() => {
    const sections = settingsSections.map(([id]) => document.getElementById(id));
    function trackSection() {
      const visible = sections.filter(section => section && section.getBoundingClientRect().top <= 64);
      setCurrent(visible.at(-1)?.id ?? 'profile');
    }
    trackSection();
    window.addEventListener('scroll', trackSection, { passive: true });
    return () => {
      window.removeEventListener('scroll', trackSection);
    };
  }, []);

  return (
    <nav className="settings-index" aria-label="Settings sections">
      {settingsSections.map(([id, label, Icon]) => (
        <Link key={id} to={`#${id}`} aria-current={current === id ? 'location' : undefined}>
          <Icon size={17} aria-hidden="true" />{label}
        </Link>
      ))}
    </nav>
  );
}

// Legacy parity (app_pages/settings.py Currency tab): the editor lists every
// supported currency with EUR first; rates are "1 EUR = ?" for the rest.
export function currencyOptions(rates: Record<string, number>): string[] {
  return ['EUR', ...Object.keys(rates).filter((code) => code !== 'EUR').sort()];
}

// Legacy parity (app_pages/settings_ai.py): the defaults the legacy form
// pre-fills (API_DEFAULTS in ai/providers/base.py) and the verbatim
// AI-04/#22 disclosure copy — the parity bar, pinned by tests on both sides.
const AI_API_DEFAULTS: Record<string, { base: string; model: string }> = {
  openai_compatible: { base: 'https://openrouter.ai/api/v1', model: 'google/gemma-3-12b-it' },
  anthropic: { base: 'https://api.anthropic.com', model: 'claude-haiku-5-5' },
  gemini: {
    base: 'https://generativelanguage.googleapis.com/v1beta', model: 'gemini-3.5-flash-lite',
  },
};

// A blank value or a default of another API family becomes this family's
// default; anything else was typed by the user and stays.
function aiApiValue(kind: string, field: 'base' | 'model', value: string): string {
  const isDefault = Object.values(AI_API_DEFAULTS).some((entry) => entry[field] === value.trim());
  return !value.trim() || isDefault ? AI_API_DEFAULTS[kind][field] : value;
}
const AI_SECTION_CAPTION =
  'A lightweight local Gemma model (< 4 GB VRAM, via llama.cpp) or an external API key writes the weekly summary paragraph and the Insights narrative. Without it, everything falls back to the built-in templates — see the README for model downloads and setup.';
const AI_DISCLOSURE_API =
  'What this test sends to the external provider: your question plus sanitized aggregate figures (weekly totals, category names). Identifiers, emails, local file paths and anything credential-shaped are redacted first. Raw transactions never leave the device.';
const AI_DISCLOSURE_LOCAL =
  'Nothing leaves the device with the local model — generation runs entirely on this PC.';
const AI_TIER_NOTE_GEMINI =
  "Gemini's free tier via Google AI Studio covers roughly 1,500 requests/day — plenty for personal use.";
const AI_TIER_NOTE_DEFAULT =
  "Create the key in the provider's developer console.";
const AI_KIND_LABELS: Record<string, string> = {
  openai_compatible: 'OpenAI-compatible',
  anthropic: 'Anthropic Claude',
  gemini: 'Google Gemini',
};

// LOCAL_CONTEXT_SIZES in llm.py.
const AI_LOCAL_CONTEXT_SIZES = [2048, 4096, 8192, 16384, 32768];

// Legacy parity (app_pages/settings_ai.py): the provider select wording.
const AI_PROVIDER_LABELS: Record<string, string> = {
  none: 'Off',
  local: 'Local Gemma model (llama.cpp)',
  api: 'External API',
};

// Legacy parity (app_pages/settings.py tab_ml _fmt_metrics): ratios in
// [0, 1] (except auto_threshold) render as percentages, other numbers with
// two decimals; no metrics reads "no metrics".
function formatMetrics(metrics: Record<string, number>): string {
  const parts = Object.entries(metrics ?? {}).map(([key, value]) => {
    if (typeof value !== 'number' || Number.isNaN(value)) return `${key} ${value}`;
    if (key === 'test_rows') return value > 0 ? `tested on your newest ${value === 1 ? 'expense' : `${value} expenses`}` : 'not tested';
    if (value >= 0 && value <= 1 && key !== 'auto_threshold') {
      return `${key} ${Math.round(value * 100)}%`;
    }
    return `${key} ${value.toFixed(2)}`;
  });
  // Tested, but no confidence reached 95% correct (forecasting.categorizer_doubt).
  if (metrics?.test_rows > 0 && !('auto_threshold' in metrics)) parts.push('not good enough yet');
  return parts.length > 0 ? parts.join(' · ') : 'no metrics';
}

// Another window or the legacy page saved first: the server kept that value,
// so the form must show it before the user edits again.
function isRevisionConflict(reason: unknown): boolean {
  return (reason as { code?: string }).code === 'SETTINGS_REVISION_CONFLICT';
}

type MlAction = (modelId: number, revision: number, csrfToken: string, idempotencyKey?: string) =>
  Promise<MutationResponse>;

export function SettingsPage({ client, live, onAccountDeleted = () => {} }: { client: ApiClient; live: boolean; onAccountDeleted?: () => void }) {
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [busyScope, setBusyScope] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState('');
  const [currency, setCurrency] = useState('EUR');
  const [ratesDraft, setRatesDraft] = useState<Record<string, number>>({});
  // ML models (Wave 8-A, legacy tab_ml parity). The ML load is its own
  // refresher that never rejects: a failed read must not blank the whole
  // settings page (PlanPage convention).
  const [ml, setMl] = useState<MlModelsResponse | null>(null);
  const [mlError, setMlError] = useState<string | null>(null);
  const [mlMessage, setMlMessage] = useState<string | null>(null);
  const [mlActionError, setMlActionError] = useState<string | null>(null);
  // AI assistant (Wave 8-B, legacy settings_ai parity). Same refresher
  // pattern: its own state, its own error slot, never blanks the page.
  const [ai, setAi] = useState<AiSettingsView | null>(null);
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiMessage, setAiMessage] = useState<string | null>(null);
  const [aiActionError, setAiActionError] = useState<string | null>(null);
  const [aiTestSummary, setAiTestSummary] = useState<string | null>(null);
  const [aiProvider, setAiProvider] = useState<'none' | 'local' | 'api'>('none');
  const [aiApiKind, setAiApiKind] = useState('openai_compatible');
  const [aiApiBase, setAiApiBase] = useState(AI_API_DEFAULTS.openai_compatible.base);
  const [aiApiModel, setAiApiModel] = useState(AI_API_DEFAULTS.openai_compatible.model);
  const [aiLocalModel, setAiLocalModel] = useState('');
  const [aiLocalGpu, setAiLocalGpu] = useState('-1');
  const [aiLocalContext, setAiLocalContext] = useState('4096');
  const [aiKey, setAiKey] = useState('');
  const original = useRef<SettingsView | null>(null);
  const operationKeys = useRef(createOperationKeys('settings')).current;

  useSectionLinks(bootstrap !== null && settings !== null && error === null);

  function applySettings(view: SettingsView) {
    setDisplayCurrency(view.default_currency, view.rates);
    setSettings(view);
    original.current = view;
    setDisplayName(view.display_name ?? '');
    setCurrency(view.default_currency ?? 'EUR');
    setRatesDraft({ ...view.rates });
  }

  useEffect(() => {
    if (!live) return;
    Promise.all([client.bootstrap(), client.settings(), client.session()])
      .then(([boot, view, session]: [Bootstrap, SettingsView, Session]) => {
        setBootstrap(boot);
        applySettings(view);
        setCsrfToken(session.csrf_token ?? null);
        setError(null);
      })
      .catch((reason) => {
        setError(reason instanceof Error ? reason.message : 'Could not load Settings');
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, live]);

  // Refreshers never reject: a failed reload after a successful mutation
  // must not surface as "could not save" (PlanPage convention).
  async function reload() {
    try {
      const [boot, view] = await Promise.all([client.bootstrap(), client.settings()]);
      setBootstrap(boot);
      applySettings(view);
    } catch { /* keep the last rendered state */ }
  }

  async function reloadMl() {
    try {
      setMl(await client.mlModels());
      setMlError(null);
    } catch (reason) {
      setMlError(reason instanceof Error ? reason.message : 'Could not load ML models.');
    }
  }

  useEffect(() => {
    if (!live) return;
    void reloadMl();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, live]);

  // AI assistant read: seeds the legacy form drafts from the saved view.
  // The stored key only ever surfaces as api_key_set ("set"/"not set") —
  // the value is never sent to the client.
  function applyAi(view: AiSettingsView) {
    setAi(view);
    setAiProvider((view.ai_provider === 'local' || view.ai_provider === 'api')
      ? view.ai_provider : 'none');
    const kind = view.ai_api_kind || 'openai_compatible';
    setAiApiKind(kind);
    setAiApiBase(aiApiValue(kind, 'base', view.ai_api_base ?? ''));
    setAiApiModel(aiApiValue(kind, 'model', view.ai_api_model ?? ''));
    setAiLocalModel(view.ai_local_model ?? '');
    setAiLocalGpu(String(view.ai_local_gpu_layers ?? -1));
    setAiLocalContext(String(view.ai_local_context ?? 4096));
    setAiKey('');
  }

  async function reloadAi() {
    try {
      applyAi(await client.aiSettings());
      setAiError(null);
    } catch (reason) {
      setAiError(reason instanceof Error ? reason.message : 'Could not load AI settings.');
    }
  }

  useEffect(() => {
    if (!live) return;
    void reloadAi();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, live]);

  // AI actions (legacy settings_ai): the save mirrors the legacy branch —
  // only the fields the selected provider renders travel; the key is sent
  // ONLY when typed (blank = keep the stored key, the legacy placeholder
  // contract). The test-summary action runs against the SAVED settings.
  async function runAiAction(scope: 'ai-update' | 'ai-test',
                             action: () => Promise<void>) {
    if (!csrfToken || busyScope !== null) return;
    setBusyScope(scope);
    setAiActionError(null);
    setAiMessage(null);
    setAiTestSummary(null);
    try {
      await withOperationKey(operationKeys, scope, action);
      operationKeys.release(scope);
    } catch (reason) {
      setAiActionError(reason instanceof Error ? reason.message : 'The operation failed.');
      if (isRevisionConflict(reason)) await reloadAi();
    } finally {
      setBusyScope(null);
    }
  }

  async function saveAi() {
    if (!csrfToken || !ai) return;
    const body: AiSettingsUpdateInput = { ai_provider: aiProvider };
    if (aiProvider === 'local') {
      body.ai_local_model = aiLocalModel.trim();
      body.ai_local_gpu_layers = Number(aiLocalGpu);
      body.ai_local_context = Number(aiLocalContext);
    } else if (aiProvider === 'api') {
      body.ai_api_kind = (aiApiKind === 'anthropic' || aiApiKind === 'gemini')
        ? aiApiKind : 'openai_compatible';
      body.ai_api_base = aiApiBase.trim();
      body.ai_api_model = aiApiModel.trim();
      const key = aiKey.trim();
      if (key) body.ai_api_key = key;
    }
    await runAiAction('ai-update', async () => {
      const result: MutationResponse = await client.updateAiSettings(
        body, csrfToken, ai.revision, operationKeys.key('ai-update'));
      setAiMessage(result.message || 'AI settings saved.');
      await reloadAi();
    });
  }

  async function testAi() {
    if (!csrfToken) return;
    await runAiAction('ai-test', async () => {
      const result = await client.testAiSummary(
        csrfToken, operationKeys.key('ai-test'));
      if (result.ok && result.summary) {
        setAiTestSummary(result.summary);
      } else {
        // The exact legacy failure composition (diagnostic or the fallback
        // warning) surfaces verbatim.
        setAiActionError(result.message || 'No summary generated.');
      }
    });
  }

  // ML lifecycle actions (legacy tab_ml): only the states the legacy UI
  // offers are offered here — a CANDIDATE or an older version can
  // Activate/Discard, an ACTIVE model can Deactivate; server guard messages surface verbatim.
  async function runMlAction(name: string, model: MlModelVersion, action: MlAction) {
    if (!csrfToken || busyScope !== null) return;
    // A key kept after a lost response must not be reused for another
    // model or revision.
    const scope = `${name}:${model.id}:${model.revision}`;
    setBusyScope(scope);
    setMlActionError(null);
    setMlMessage(null);
    try {
      await withOperationKey(operationKeys, scope, async () => {
        const result = await action(model.id, model.revision, csrfToken, operationKeys.key(scope));
        setMlMessage(result.message || 'Done.');
      });
      operationKeys.release(scope);
    } catch (reason) {
      setMlActionError(reason instanceof Error ? reason.message : 'The operation failed.');
    } finally {
      setBusyScope(null);
      await reloadMl();
    }
  }

  async function runMutation(scope: string, action: () => Promise<void>) {
    if (!csrfToken) return;
    setBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    try {
      await withOperationKey(operationKeys, scope, action);
      operationKeys.release(scope);
    } catch (reason) {
      // Server guard messages surface verbatim (exact legacy wording).
      setFormError(reason instanceof Error ? reason.message : 'The operation failed.');
      if (isRevisionConflict(reason)) await reload();
    } finally {
      setBusyScope(null);
    }
  }

  async function save() {
    if (!csrfToken || busyScope !== null || !settings) return;
    const view = original.current;
    // Only CHANGED fields travel (server no-ops stay no-ops otherwise).
    const body: SettingsUpdateInput = {};
    const name = displayName.trim();
    if (name && name !== (view?.display_name ?? '')) body.display_name = name;
    if (currency !== (view?.default_currency ?? 'EUR')) body.currency = currency;
    const ratesChanged = Object.entries(ratesDraft).some(
      ([code, value]) => value !== view?.rates[code]);
    // EUR never travels: the server rejects any EUR key in the PATCH rates
    // map ("'EUR' is not an editable rate currency") because 1 EUR = 1 is
    // pinned domain-side; the draft only carries it for display parity.
    if (ratesChanged) {
      body.rates = Object.fromEntries(Object.entries(ratesDraft)
        .filter(([code]) => code !== 'EUR'));
    }
    await runMutation('update', async () => {
      const result = await client.updateSettings(
        body, csrfToken, settings.revision, operationKeys.key('update'));
      setSavedMessage(result.message || 'Settings unchanged.');
      await reload();
    });
  }

  async function refreshRates() {
    if (!csrfToken || busyScope !== null) return;
    await runMutation('rates-refresh', async () => {
      const result = await client.refreshRates(
        csrfToken, operationKeys.key('rates-refresh'));
      // A failed live fetch is 200 + changed=false; the server message
      // ("Couldn't reach the rate service — keeping your last known rates.")
      // surfaces verbatim and the stored rates stay untouched.
      setSavedMessage(result.message || 'Rates refreshed.');
      await reload();
    });
  }

  if (!live) return <main className="page" id="main-content"><h1>Settings</h1><EmptyState message="Settings are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!bootstrap || !settings) return <main className="page" id="main-content"><LoadingState message="Loading settings…" /></main>;

  const bootSettings = bootstrap.settings;
  const rows: Array<{ label: string; value: string }> = [
    { label: 'Default currency', value: bootSettings.default_currency ?? '—' },
    { label: 'Monthly budget', value: bootSettings.monthly_budget === null ? '—' : fromEur(bootSettings.monthly_budget) },
    { label: 'Fun money', value: bootSettings.fun_money === null ? '—' : fromEur(bootSettings.fun_money) },
    { label: 'Travel budget', value: bootSettings.travel_budget === null ? '—' : fromEur(bootSettings.travel_budget) },
    { label: 'Salary day', value: bootSettings.salary_day === null ? '—' : String(bootSettings.salary_day) },
    { label: 'Bill reminder days', value: bootSettings.bill_reminder_days === null ? '—' : String(bootSettings.bill_reminder_days) },
    { label: 'Agent confirm threshold', value: bootSettings.agent_confirm_threshold_eur === null ? '—' : fromEur(bootSettings.agent_confirm_threshold_eur) },
  ];
  const options = currencyOptions(settings.rates);
  const view = original.current;
  const dirty = (displayName.trim() !== '' && displayName.trim() !== (view?.display_name ?? ''))
    || currency !== (view?.default_currency ?? 'EUR')
    || Object.entries(ratesDraft).some(([code, value]) => value !== view?.rates[code]);

  return (
    <main className="page settings-page" id="main-content">
      <header className="page-head"><h1>Settings</h1></header>
      <div className="settings-layout">
      <SettingsIndex />
      <div className="settings-content">
      <section id="profile" tabIndex={-1} className="panel" aria-labelledby="profile-heading">
        <h2 id="profile-heading">Profile &amp; currency</h2>
        <div className="settings-fields">
        <p>
          <label htmlFor="settings-display-name">Display name</label>
          <input id="settings-display-name" value={displayName}
                 onChange={(event) => setDisplayName(event.target.value)} />
        </p>
        <p>
          <label htmlFor="settings-currency">Default display currency</label>
          <select id="settings-currency" value={currency}
                  onChange={(event) => setCurrency(event.target.value)}>
            {options.map((code) => <option key={code} value={code}>{code}</option>)}
          </select>
        </p>
        </div>
        <div className="settings-rates">
        <details className="fold">
          <summary>Rates (1 EUR = ?)</summary>
          <p className="muted">Amounts are stored in EUR. Rates convert them for display and refresh on login after three days.</p>
          <div className="settings-fields">
          {options.filter((code) => code !== 'EUR').map((code) => (
            <p key={code}>
              <label htmlFor={`settings-rate-${code}`}>1 EUR = ? {code}</label>
              <input id={`settings-rate-${code}`} type="number" step="0.01" min="0.0001"
                     value={ratesDraft[code] ?? ''}
                     onChange={(event) => setRatesDraft((draft) => (
                       { ...draft, [code]: Number(event.target.value) }))} />
            </p>
          ))}
          </div>
        </details>
        <p className="muted">{settings.rates_updated_at
          ? `Rates last updated from the live API: ${settings.rates_updated_at}`
          : 'Rates never fetched from the live API'}
          {settings.default_rates.length === options.length - 1 ? ' — using built-in defaults.'
            : settings.default_rates.length > 0 && `. Built-in default rates are in use for ${settings.default_rates.join(', ')}.`}</p>
        </div>
        {formError && <p role="alert" aria-label={formError}>{formError}</p>}
        {savedMessage && <p role="status" aria-label={savedMessage}>{savedMessage}</p>}
        <div className="settings-actions">
        <button type="button" className="settings-save" onClick={() => void save()}
                disabled={!csrfToken || busyScope !== null || !dirty}>Save settings</button>
        <button type="button" onClick={() => void refreshRates()}
                disabled={!csrfToken || busyScope !== null}>Refresh rates now</button>
        </div>
        <h3>Preferences</h3>
        <dl className="settings-values">
          {rows.map(row => <div key={row.label}><dt>{row.label}</dt><dd>{row.value}</dd></div>)}
        </dl>
      </section>
      <div id="account" tabIndex={-1}><AccountSection client={client} csrfToken={csrfToken} onDeleted={onAccountDeleted} /></div>
      <div id="categories" tabIndex={-1}><CategoriesSection client={client} csrfToken={csrfToken} /></div>
      <div id="data" tabIndex={-1}><DataSection client={client} csrfToken={csrfToken} /></div>
      <div id="sync" tabIndex={-1}><SyncSection client={client} csrfToken={csrfToken} /></div>
      <section id="ai" tabIndex={-1} className="panel" aria-labelledby="ai-heading">
        <h2 id="ai-heading">AI assistant</h2>
        <p className="muted">{AI_SECTION_CAPTION}</p>
        {aiError && <p className="muted">{`AI assistant unavailable: ${aiError}`}</p>}
        {ai && (
          <>
            {aiActionError && <p role="alert" aria-label={aiActionError}>{aiActionError}</p>}
            {aiMessage && <p role="status" aria-label={aiMessage}>{aiMessage}</p>}
            {aiTestSummary && (
              <p role="status" aria-label={aiTestSummary}>{aiTestSummary}</p>
            )}
            <p className="activity-row">
              <label htmlFor="ai-provider">AI provider</label>
              <select id="ai-provider" value={aiProvider}
                      onChange={(event) => setAiProvider(
                        event.target.value as 'none' | 'local' | 'api')}>
                {Object.entries(AI_PROVIDER_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </p>
            {aiProvider === 'api' && (
              <p className="activity-row">
                <label htmlFor="ai-api-kind">API family</label>
                <select id="ai-api-kind" value={aiApiKind}
                        onChange={(event) => {
                          const kind = event.target.value;
                          setAiApiKind(kind);
                          setAiApiBase(aiApiValue(kind, 'base', aiApiBase));
                          setAiApiModel(aiApiValue(kind, 'model', aiApiModel));
                        }}>
                  <option value="openai_compatible">OpenAI-compatible (OpenRouter, OpenAI, …)</option>
                  <option value="anthropic">Anthropic Claude (native)</option>
                  <option value="gemini">Google Gemini (AI Studio key)</option>
                </select>
              </p>
            )}
            {aiProvider === 'local' && (
              <>
                <p className="activity-row">
                  <label htmlFor="ai-local-model">GGUF model file path</label>
                  <input id="ai-local-model" value={aiLocalModel}
                         placeholder="C:\models\gemma-3-1b-it-Q4_K_M.gguf"
                         onChange={(event) => setAiLocalModel(event.target.value)} />
                </p>
                <p className="muted">
                  {ai.ai_local_runtime_ready === true
                    ? 'Runtime ready — the llama.cpp runtime and the model file were found.'
                    : ai.ai_local_runtime_diagnostic
                      ? `Runtime missing — ${ai.ai_local_runtime_diagnostic}`
                      : null}
                </p>
                <p className="activity-row">
                  <label htmlFor="ai-local-gpu">GPU layers (-1 = all to GPU, 0 = CPU)</label>
                  <input id="ai-local-gpu" type="number" min="-1" max="999" step="1"
                         value={aiLocalGpu}
                         onChange={(event) => setAiLocalGpu(event.target.value)} />
                </p>
                <p className="activity-row">
                  <label htmlFor="ai-local-context">Context size (tokens)</label>
                  <select id="ai-local-context" value={aiLocalContext}
                          onChange={(event) => setAiLocalContext(event.target.value)}>
                    {AI_LOCAL_CONTEXT_SIZES.map((size) => (
                      <option key={size} value={size}>{size}</option>
                    ))}
                  </select>
                </p>
                <p className="muted">A larger context lets the model read longer questions and more results, but needs more memory.</p>
              </>
            )}
            {aiProvider === 'api' && (
              <>
                <p className="activity-row">
                  <label htmlFor="ai-api-base">API base URL</label>
                  <input id="ai-api-base" value={aiApiBase}
                         onChange={(event) => setAiApiBase(event.target.value)} />
                </p>
                <p className="activity-row">
                  <label htmlFor="ai-api-model">Model name</label>
                  <input id="ai-api-model" value={aiApiModel}
                         onChange={(event) => setAiApiModel(event.target.value)} />
                </p>
                <p className="activity-row">
                  <label htmlFor="ai-api-key">Platform API key</label>
                  {/* Legacy key semantics: the value is never rendered back —
                  only the set/not-set state. Blank = keep the stored key. */}
                  <input id="ai-api-key" type="password" value={aiKey}
                         placeholder="Leave blank to keep the existing key"
                         onChange={(event) => setAiKey(event.target.value)} />
                  <span className="muted">{`API key: ${ai.api_key_set ? 'set' : 'not set'}`}</span>
                </p>
              </>
            )}
            {aiProvider === 'api' && (
              <>
                <p className="muted">{AI_DISCLOSURE_API}</p>
                <p className="muted">
                  {`${AI_KIND_LABELS[aiApiKind] ?? 'OpenAI-compatible'} needs a platform API key with API billing — ChatGPT/Claude/Gemini app subscriptions do not include API access, and Claude does not allow OAuth logins in third-party apps. ${aiApiKind === 'gemini' ? AI_TIER_NOTE_GEMINI : AI_TIER_NOTE_DEFAULT}`}
                </p>
              </>
            )}
            {aiProvider === 'local' && (
              <p className="muted">{AI_DISCLOSURE_LOCAL}</p>
            )}
            <button type="button" onClick={() => void saveAi()}
                    disabled={!csrfToken || busyScope !== null}>Save AI settings</button>
            <button type="button" onClick={() => void testAi()}
                    disabled={!csrfToken || busyScope !== null}>Test summary</button>
          </>
        )}
      </section>
      <section id="ml" tabIndex={-1} className="panel" aria-labelledby="ml-heading">
        <h2 id="ml-heading">ML models</h2>
        <p className="muted">Training runs in the background, soon after the app starts and then every hour, when no version has your current expenses yet. It only ever registers a candidate — activation is always your explicit choice. A discarded version does not come back until you add or delete an expense or change a description or category. Any category correction produces a new candidate; the previously active model keeps serving until you switch.</p>
        {mlError && <p className="muted">{`ML models unavailable: ${mlError}`}</p>}
        {ml && (
          <>
            <p className="muted">{ml.status_line}</p>
            {mlActionError && <p role="alert" aria-label={mlActionError}>{mlActionError}</p>}
            {mlMessage && <p role="status" aria-label={mlMessage}>{mlMessage}</p>}
            {ml.models.length === 0 && (
              <EmptyState message="No trained model. The line above says when the app trains one on your own categories. It never goes live on its own: you review and activate it here." />
            )}
            {ml.models.map((group) => {
              const active = group.active;
              const candidate = group.candidate;
              // Legacy ACTIVE-badge wording (tab_ml): stale means the data
              // changed since the active model was trained.
              const activeLabel = group.active_stale
                ? 'Active — your data changed since training'
                : 'Active';
              return (
                <div key={group.name}>
                  {active && (
                    <>
                      <p className="activity-row">
                        <span>{`${group.name} v${active.version}`}</span>
                        <strong>{activeLabel}</strong>
                      </p>
                      <p className="muted">{`${formatMetrics(active.metrics)} · trained on ${active.trained_rows} rows`}</p>
                      <button type="button" title="Turn suggestions off. Artifacts and history are kept."
                              onClick={() => void runMlAction('ml-deactivate', active, client.deactivateMlModel)}
                              disabled={!csrfToken || busyScope !== null}>Deactivate</button>
                    </>
                  )}
                  {candidate && (
                    <>
                      <p className="activity-row">
                        <span>{`Candidate ${group.name} v${candidate.version}`}</span>
                        <strong>{group.candidate_status}</strong>
                      </p>
                      <p className="muted">{`${formatMetrics(candidate.metrics)} · trained on ${candidate.trained_rows} rows`}</p>
                      <button type="button" onClick={() => void runMlAction('ml-activate', candidate, client.activateMlModel)}
                              disabled={!csrfToken || busyScope !== null}>Activate</button>
                      <button type="button" title="Remove this candidate only. It does not come back until your expenses change. The active model and other versions are untouched."
                              onClick={() => void runMlAction('ml-discard', candidate, client.discardMlModel)}
                              disabled={!csrfToken || busyScope !== null}>Discard</button>
                    </>
                  )}
                  {(group.versions.length > 1 || !active) && (
                    <p className="muted">{`${group.name} version history: ${group.versions.map((v) => `v${v.version} — ${formatMetrics(v.metrics)} — ${v.trained_rows} rows${v.is_active ? ' · active' : ''}`).join(' | ')}`}</p>
                  )}
                  {group.versions
                    .filter((v) => !v.is_active && v.id !== candidate?.id)
                    .map((v) => (
                      <p className="activity-row" key={v.id}>
                        <span>{`Older version v${v.version}`}</span>
                        <span>
                          <button type="button" aria-label={`Activate ${group.name} v${v.version}`}
                                  onClick={() => void runMlAction('ml-activate', v, client.activateMlModel)}
                                  disabled={!csrfToken || busyScope !== null}>Activate</button>
                          <button type="button" aria-label={`Discard ${group.name} v${v.version}`}
                                  title="Delete this non-active version. It does not come back until your expenses change."
                                  onClick={() => void runMlAction('ml-discard', v, client.discardMlModel)}
                                  disabled={!csrfToken || busyScope !== null}>Discard</button>
                        </span>
                      </p>
                    ))}
                </div>
              );
            })}
          </>
        )}
      </section>
      </div>
      </div>
    </main>
  );
}
