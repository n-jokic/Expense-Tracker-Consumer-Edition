import { useEffect, useRef, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import {
  createOperationKeys, withOperationKey,
  type ApiClient, type Bootstrap, type MutationResponse, type Session,
  type SettingsUpdateInput, type SettingsView, type MlModelsResponse,
} from '../api/client';

// Legacy parity (app_pages/settings.py Currency tab): the editor lists every
// supported currency with EUR first; rates are "1 EUR = ?" for the rest.
function currencyOptions(rates: Record<string, number>): string[] {
  return ['EUR', ...Object.keys(rates).filter((code) => code !== 'EUR').sort()];
}

// Legacy parity (app_pages/settings.py tab_ml _fmt_metrics): ratios in
// [0, 1] (except auto_threshold) render as percentages, other numbers with
// two decimals; no metrics reads "no metrics".
function formatMetrics(metrics: Record<string, number>): string {
  const parts = Object.entries(metrics ?? {}).map(([key, value]) => {
    if (typeof value !== 'number' || Number.isNaN(value)) return `${key} ${value}`;
    if (value >= 0 && value <= 1 && key !== 'auto_threshold') {
      return `${key} ${Math.round(value * 100)}%`;
    }
    return `${key} ${value.toFixed(2)}`;
  });
  return parts.length > 0 ? parts.join(' · ') : 'no metrics';
}

type MlAction = (modelId: number, csrfToken: string, idempotencyKey?: string) =>
  Promise<MutationResponse>;

export function SettingsPage({ client, live }: { client: ApiClient; live: boolean }) {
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
  const original = useRef<SettingsView | null>(null);
  const operationKeys = useRef(createOperationKeys('settings')).current;

  function applySettings(view: SettingsView) {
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

  // ML lifecycle actions (legacy tab_ml): only the states the legacy UI
  // offers are offered here — a CANDIDATE can Activate/Discard, an ACTIVE
  // model can Deactivate; server guard messages surface verbatim.
  async function runMlAction(scope: string, modelId: number, action: MlAction) {
    if (!csrfToken || busyScope !== null) return;
    setBusyScope(scope);
    setMlActionError(null);
    setMlMessage(null);
    try {
      await withOperationKey(operationKeys, scope, async () => {
        const result = await action(modelId, csrfToken, operationKeys.key(scope));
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
        body, csrfToken, operationKeys.key('update'));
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

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Settings</h1><EmptyState message="Settings are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!bootstrap || !settings) return <main className="page" id="main-content"><LoadingState message="Loading settings…" /></main>;

  const bootSettings = bootstrap.settings;
  const rows: Array<{ label: string; value: string }> = [
    { label: 'Default currency', value: bootSettings.default_currency ?? '—' },
    { label: 'Monthly budget', value: bootSettings.monthly_budget === null ? '—' : `€${bootSettings.monthly_budget.toFixed(2)}` },
    { label: 'Fun money', value: bootSettings.fun_money === null ? '—' : `€${bootSettings.fun_money.toFixed(2)}` },
    { label: 'Travel budget', value: bootSettings.travel_budget === null ? '—' : `€${bootSettings.travel_budget.toFixed(2)}` },
    { label: 'Salary day', value: bootSettings.salary_day === null ? '—' : String(bootSettings.salary_day) },
    { label: 'Bill reminder days', value: bootSettings.bill_reminder_days === null ? '—' : String(bootSettings.bill_reminder_days) },
    { label: 'Agent confirm threshold', value: bootSettings.agent_confirm_threshold_eur === null ? '—' : `€${bootSettings.agent_confirm_threshold_eur.toFixed(2)}` },
  ];
  const options = currencyOptions(settings.rates);
  const view = original.current;
  const dirty = (displayName.trim() !== '' && displayName.trim() !== (view?.display_name ?? ''))
    || currency !== (view?.default_currency ?? 'EUR')
    || Object.entries(ratesDraft).some(([code, value]) => value !== view?.rates[code]);

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Settings</h1>
      <p className="muted">Server time {bootstrap.server_time} · revision {bootstrap.revision}</p>
      <section>
        <h2>Preferences</h2>
        {rows.length === 0 ? <EmptyState message="No settings configured." /> : rows.map((row) => (
          <p className="activity-row" key={row.label}><span>{row.label}</span><strong>{row.value}</strong></p>
        ))}
      </section>
      <section aria-labelledby="settings-edit-heading">
        <h2 id="settings-edit-heading">Profile &amp; currency</h2>
        <p className="muted">Amounts are stored in EUR; the rates convert them for display. They refresh automatically on login when older than 3 days.</p>
        {formError && <p role="alert" aria-label={formError}>{formError}</p>}
        {savedMessage && <p role="status" aria-label={savedMessage}>{savedMessage}</p>}
        <p className="activity-row">
          <label htmlFor="settings-display-name">Display name</label>
          <input id="settings-display-name" value={displayName}
                 onChange={(event) => setDisplayName(event.target.value)} />
        </p>
        <p className="activity-row">
          <label htmlFor="settings-currency">Default display currency</label>
          <select id="settings-currency" value={currency}
                  onChange={(event) => setCurrency(event.target.value)}>
            {options.map((code) => <option key={code} value={code}>{code}</option>)}
          </select>
        </p>
        <fieldset>
          <legend>Rates (1 EUR = ?)</legend>
          {options.filter((code) => code !== 'EUR').map((code) => (
            <p className="activity-row" key={code}>
              <label htmlFor={`settings-rate-${code}`}>1 EUR = ? {code}</label>
              <input id={`settings-rate-${code}`} type="number" step="0.01" min="0.0001"
                     value={ratesDraft[code] ?? ''}
                     onChange={(event) => setRatesDraft((draft) => (
                       { ...draft, [code]: Number(event.target.value) }))} />
            </p>
          ))}
        </fieldset>
        <p className="muted">{settings.rates_updated_at
          ? `Rates last updated from the live API: ${settings.rates_updated_at}`
          : 'Rates never fetched from the live API — using built-in defaults.'}</p>
        <button type="button" onClick={() => void save()}
                disabled={!csrfToken || busyScope !== null || !dirty}>Save settings</button>
        <button type="button" onClick={() => void refreshRates()}
                disabled={!csrfToken || busyScope !== null}>Refresh rates now</button>
      </section>
      <section aria-labelledby="ml-heading">
        <h2 id="ml-heading">ML models</h2>
        <p className="muted">Training runs automatically on your labelled expenses and only ever registers a candidate — activation is always your explicit choice. Any category correction produces a new candidate; the previously active model keeps serving until you switch.</p>
        {mlError && <p className="muted">{`ML models unavailable: ${mlError}`}</p>}
        {ml && (
          <>
            <p className="muted">{ml.status_line}</p>
            {mlActionError && <p role="alert" aria-label={mlActionError}>{mlActionError}</p>}
            {mlMessage && <p role="status" aria-label={mlMessage}>{mlMessage}</p>}
            {ml.models.length === 0 && (
              <EmptyState message="No trained model yet. Once you have logged a handful of expenses, the app trains a candidate on your own categories automatically — it never goes live on its own. You review and activate it here." />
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
                              onClick={() => void runMlAction('ml-deactivate', active.id, (id, token, key) => client.deactivateMlModel(id, token, key))}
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
                      <button type="button" onClick={() => void runMlAction('ml-activate', candidate.id, (id, token, key) => client.activateMlModel(id, token, key))}
                              disabled={!csrfToken || busyScope !== null}>Activate</button>
                      <button type="button" title="Remove this candidate only. The active model and other versions are untouched."
                              onClick={() => void runMlAction('ml-discard', candidate.id, (id, token, key) => client.discardMlModel(id, token, key))}
                              disabled={!csrfToken || busyScope !== null}>Discard</button>
                    </>
                  )}
                  {(group.versions.length > 1 || !active) && (
                    <p className="muted">{`${group.name} version history: ${group.versions.map((v) => `v${v.version} — ${formatMetrics(v.metrics)} — ${v.trained_rows} rows${v.is_active ? ' · active' : ''}`).join(' | ')}`}</p>
                  )}
                </div>
              );
            })}
          </>
        )}
      </section>
    </main>
  );
}
