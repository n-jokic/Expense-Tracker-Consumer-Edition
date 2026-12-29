import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { EmptyState, ErrorState } from '../components/States';
import { createOperationKeys, withOperationKey,
         type AiSettingsView, type ApiClient, type AskApplyInput, type AskChange,
         type AskMessage, type AskProposal, type AskResponse } from '../api/client';
import { ChartView } from './ChartView';
import { usePlanActions } from './planActions';

// Legacy chat-page parity (app_pages/ask.py), as desktop-web data. The WIRE
// contract follows the MOBILE surface (api.py /api/v2/ask + /ask/apply):
// deterministic-first, proposals NEVER auto-executed (the Apply button is
// the explicit, per-item confirmation), and an honest requires_local_model
// state instead of pretending to know. Provider status comes from
// GET /settings/ai (the Wave 8-B surface). The API disclosure differs from
// SettingsPage.tsx: that test sends fixed sample figures, but a question here
// can send transactions (the search_transactions tool).
const AI_DISCLOSURE_API =
  'Common questions are answered on this PC. For other questions, the external provider gets your question, the last messages of this chat and the results of the finance tools it asks for, which can include transaction descriptions, dates and amounts. Identifiers, emails, local file paths and anything credential-shaped are redacted first.';
const AI_DISCLOSURE_LOCAL =
  'Nothing leaves the device with the local model — generation runs entirely on this PC.';
const NO_PROVIDER_NOTE =
  'No AI provider is set up. Common questions still work. For other questions, set one up in Settings → AI assistant.';

// Legacy SUGGESTIONS + panel-recipe starters (app_pages/ask.py:80-95).
// Clicking fills the input (a prompt, not a free-form generator); the panel
// recipes remain gated server-side by the dashboard panel allowlist.
const SUGGESTIONS = [
  'How much did I spend this month?',
  'What was my biggest expense category?',
  'How does this month compare to last month?',
  'How much fun money do I have left?',
  'What did I spend at Lidl?',
];
const PANEL_STARTERS = [
  'Show my spending trend chart',
  'Show my category breakdown chart',
  'Show my top merchant breakdown chart',
];

const PAGE_CAPTION =
  'Ask about your own money. Open Sources under an answer to see how it was computed.';
const PROPOSAL_CAPTION =
  'Nothing is saved until you press Apply change.';

const CHANGE_CAPTION =
  'Nothing is saved until you press Confirm. The assistant offers one change at a time.';
const CHANGE_HINT =
  'You can also ask to add income, or to add, change or delete an expense or a recurring bill. Every change waits for your confirmation.';

// The same requests as the forms of the Activity, Income and Plan pages.
function sendChange(client: ApiClient, change: AskChange, csrfToken: string, key: string) {
  const id = change.id ?? '';
  const revision = change.revision ?? '';
  switch (change.action) {
    case 'add_expense': return client.createExpense(change.body, csrfToken, key);
    case 'update_expense': return client.updateExpense(id, change.body, csrfToken, revision, key);
    case 'delete_expense': return client.deleteExpense(id, csrfToken, revision, key);
    case 'add_income': return client.logIncome(change.body, csrfToken, key);
    case 'add_recurring_template': return client.createRecurring(change.body, csrfToken, key);
    case 'update_recurring_template': return client.updateRecurring(id, change.body, csrfToken, revision, key);
    case 'delete_recurring_template': return client.removeRecurring(id, csrfToken, revision, key);
  }
}

function ProviderBanner({ ai }: { ai: AiSettingsView | null }) {
  if (!ai) return null;
  if (ai.ai_provider === 'local') {
    const label = (ai.ai_local_model || 'local model').split(/[\\/]/).pop() || 'local model';
    return (
      <div>
        <p className="muted">{`Provider: local Gemma — ${ai.ai_local_runtime_ready ? 'ready' : 'not ready'} — ${label}`}</p>
        {!ai.ai_local_runtime_ready && ai.ai_local_runtime_diagnostic && (
          <p className="muted">{ai.ai_local_runtime_diagnostic}</p>
        )}
        <p className="muted">{AI_DISCLOSURE_LOCAL}</p>
        <p className="muted">{CHANGE_HINT}</p>
      </div>
    );
  }
  if (ai.ai_provider === 'api') {
    return (
      <div>
        <p className="muted">{`Provider: API — ${ai.api_key_set ? 'ready' : 'key missing'} — ${ai.ai_api_model || 'configured model'}`}</p>
        <p className="muted">{AI_DISCLOSURE_API}</p>
        <p className="muted">{CHANGE_HINT}</p>
      </div>
    );
  }
  return <p className="muted">{NO_PROVIDER_NOTE}</p>;
}

function proposalPeriod({ year, month }: AskProposal): string {
  return new Date(year ?? 0, (month ?? 1) - 1)
    .toLocaleDateString('en', { month: 'long', year: 'numeric' });
}

// Plain names for the calculations of ai/tool_registry.py. A name that is not
// here is shown as it is.
const SOURCE_LABELS: Record<string, string> = {
  search_transactions: 'Matching transactions',
  aggregate_spending: 'Monthly spending',
  spending_series: 'Spending by month',
  compare_periods: 'Period comparison',
  category_breakdown: 'Spending by category',
  merchant_breakdown: 'Spending by merchant',
  budget_status: 'Budgets',
  budget_runway: 'Budget runway',
  cashflow_summary: 'Income and spending',
  fun_money_status: 'Fun money',
  savings_status: 'Savings',
  project_savings: 'Savings projection',
  debt_summary: 'Debt',
  loan_scenario: 'Loan scenario',
  recurring_costs: 'Recurring bills',
  subscription_changes: 'Subscription price changes',
  anomalies: 'Unusual expenses',
  forecast: 'Forecast',
  purchase_scenario: 'Purchase check',
};

// An answer cites a source as [calculation]. Only the citation of a tool that
// ran for this answer gets its plain name; all other text stays as it is.
function withSourceLabels(text: string, sources: string[]): string {
  return sources.reduce((shown, name) =>
    SOURCE_LABELS[name] ? shown.replaceAll(`[${name}]`, `[${SOURCE_LABELS[name]}]`) : shown, text);
}

function provenanceLine(result: Record<string, unknown>): string | null {
  const prov = result._provenance as Record<string, unknown> | undefined;
  if (!prov) return null;
  const parts: string[] = [];
  if (typeof prov.calculation === 'string') parts.push(`Calculation: ${prov.calculation}`);
  if (typeof prov.row_count === 'number') parts.push(`Rows: ${prov.row_count}`);
  if (typeof prov.period === 'string') parts.push(`Period: ${prov.period}`);
  if (typeof prov.currency_basis === 'string') parts.push(`Basis: ${prov.currency_basis}`);
  return parts.length > 0 ? parts.join(' · ') : null;
}

// The tools behind an answer stay on this page; only the message is sent.
type ChatEntry = AskMessage & { sources?: string[] };

// Answer and provenance strings render as TEXT (React escapes) — the same
// guarantee the legacy page gets from Streamlit's default escaping; the
// server-side ai.safety pass already collapsed newlines and redacted
// credential-shaped strings before anything reached this component.
export function AskPage({ client, csrfToken, live, chat, onChat }: {
  client: ApiClient; csrfToken: string | null; live: boolean;
  // Kept by the app shell, so the chat survives a visit to another page and
  // ends at sign-out. It is never stored.
  chat: ChatEntry[]; onChat: (chat: ChatEntry[]) => void;
}) {
  const [ai, setAi] = useState<AiSettingsView | null>(null);
  const [aiError, setAiError] = useState<string | null>(null);
  // Dashboard handoff (?ask=...): consume the param ONCE, then strip it so a
  // reload does not re-ask (legacy _consume_dashboard_prompt parity).
  const [question, setQuestion] = useState(() =>
    new URLSearchParams(window.location.search).get('ask')?.trim() ?? '');
  const [answer, setAnswer] = useState<AskResponse | null>(null);
  const [busy, setBusy] = useState<'ask' | 'apply' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const [asked, setAsked] = useState('');
  const [savedFrom, setSavedFrom] = useState<AskResponse | null>(null);
  const { busy: saving, error: saveError, message: saved, run } = usePlanActions('ask-chart', async () => {});
  const changes = usePlanActions('ask-change', async () => {});
  // The offer on screen: open, or saved with a possible undo.
  const [offer, setOffer] = useState<{ change: AskChange; state: 'open' | 'saved' | 'closed'; undo: string | null; tried: boolean } | null>(null);
  const applyKeys = useMemo(() => createOperationKeys('ask-apply'), []);

  useEffect(() => {
    if (!live) return;
    const params = new URLSearchParams(window.location.search);
    if (params.has('ask')) {
      params.delete('ask');
      const rest = params.toString();
      window.history.replaceState(null, '', `${window.location.pathname}${rest ? `?${rest}` : ''}`);
    }
    client.aiSettings()
      .then(setAi)
      .catch((reason) => setAiError(reason instanceof Error ? reason.message : 'AI status unavailable'));
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><h1>Ask</h1><EmptyState message="Ask is ready for the next feature slice." /></main>;

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!csrfToken || busy || changes.busy || !question.trim()) return;
    setBusy('ask');
    setError(null);
    setAnswer(null);
    setOffer(null);
    setApplied(null);
    try {
      const text = question.trim();
      const result = await client.ask(text, csrfToken, chat.slice(-4).map(
        ({ role, content }) => ({ role, content: content.slice(0, 2000) })));
      setAnswer(result);
      if (result.change) setOffer({ change: result.change, state: 'open', undo: null, tried: false });
      setAsked(text);
      if (result.answer) onChat([...chat, { role: 'user', content: text }, { role: 'assistant', content: result.answer, sources: result.tool_calls.map((call) => call.tool) }]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The assistant could not answer this time.');
    } finally {
      setBusy(null);
    }
  }

  async function applyProposal() {
    const proposal = answer?.proposal;
    if (!csrfToken || busy || !proposal?.revision) return;
    const revision = proposal.revision;
    const body: AskApplyInput = {
      type: proposal.type, category: proposal.category,
      amount_eur: proposal.amount_eur, year: proposal.year,
      month: proposal.month, confirmed: true,
    };
    // One key per displayed proposal: a retry after a lost response replays
    // the first result, and another proposal never reuses the key.
    const scope = JSON.stringify([body, revision]);
    setBusy('apply');
    setError(null);
    try {
      const result = await withOperationKey(applyKeys, scope, () =>
        client.applyAskProposal(body, csrfToken, revision, applyKeys.key(scope)));
      setApplied(result.applied
        ? `Budget updated — revision ${result.revision ?? '?'}.`
        : `Not applied — confirm above your €${(result.threshold_eur ?? 0).toFixed(2)} threshold first.`);
    } catch (reason) {
      const { status, code } = reason as { status?: number; code?: string };
      if (code === 'PROPOSAL_REVISION_CONFLICT') setAnswer(null);
      setError(status === undefined
        ? 'No answer from the server, so the change may or may not be saved. Click Apply change again: it is never applied twice.'
        : reason instanceof Error ? reason.message : 'The proposal was rejected.');
    } finally {
      setBusy(null);
    }
  }

  async function confirmChange() {
    if (!csrfToken || offer?.state !== 'open') return;
    const { change } = offer;
    let undo: string | null = null;
    setOffer({ ...offer, tried: true });
    const outcome = await changes.run(JSON.stringify(change), async (key) => {
      const result = await sendChange(client, change, csrfToken, key);
      undo = 'undo_token' in result ? result.undo_token : null;
      return { message: result.message ?? 'Nothing had to change.' };
    });
    // After a conflict the values on the card are out of date.
    if (outcome !== 'failed') setOffer({ change, state: outcome === 'saved' ? 'saved' : 'closed', undo, tried: true });
  }

  async function undoChange() {
    const token = offer?.undo;
    if (!csrfToken || !offer || !token) return;
    const outcome = await changes.run(`undo:${token}`, async (key) => ({
      message: (await client.undoExpense(token, csrfToken, key)).message ?? 'Change undone.' }));
    if (outcome !== 'failed') setOffer({ ...offer, undo: null });
  }

  function saveChart(chart: AskResponse['tool_calls'][number]['chart']) {
    if (!csrfToken || !chart?.recipe || !chart.limit) return;
    const panel = { title: chart.title, recipe: chart.recipe, visualization: chart.type, limit: chart.limit };
    setSavedFrom(answer);
    void run(`save:${JSON.stringify(panel)}`, (key) => client.addHomePanel(panel, csrfToken, key));
  }

  // The newest exchange is shown in full below, with its charts and sources.
  const earlier = answer?.answer ? chat.slice(0, -2) : chat;
  const reply = answer?.requires_local_model ? answer.message ?? 'This question needs an AI model.'
    : answer?.answer ? withSourceLabels(answer.answer, answer.tool_calls.map((call) => call.tool)) : null;

  return (
    <main className="page" id="main-content">
      <h1>Ask</h1>
      <p className="muted">{PAGE_CAPTION}</p>
      {aiError && <p className="muted">{`AI assistant unavailable: ${aiError}`}</p>}
      <form className="inline-form" aria-label="Ask your data" onSubmit={(event) => void submit(event)}>
        <label htmlFor="ask-question">Your question</label>
        <input id="ask-question" value={question} maxLength={2000}
               placeholder="Ask about your finances…"
               onChange={(event) => setQuestion(event.target.value)} />
        <button type="submit" disabled={!csrfToken || busy !== null || changes.busy || !question.trim()}>
          {busy === 'ask' ? 'Thinking…' : 'Ask'}
        </button>
      </form>
      {/* The result comes right after the question, so it is on screen without
          a scroll or a focus change that could disturb the next question. */}
      {error && <ErrorState message={error} />}
      <section aria-label={answer ? 'Assistant answer' : undefined}>
        {answer && <p><strong>You:</strong> {asked}</p>}
        {/* Always on the page, so a screen reader reads each new text once. */}
        <div role="status">
          {busy === 'ask' ? <p className="state-card">Thinking…</p> : reply && <p className="state-card">{reply}</p>}
        </div>
        {answer && !answer.requires_local_model && (
          <>
            {answer.error && <ErrorState message={answer.error} />}
            {answer.tool_calls.map((call, index) => call.chart && (
              <article className="state-card" key={index}>
                <h3>{call.chart.title}</h3>
                <ChartView title={call.chart.title} type={call.chart.type} rows={call.chart.rows} />
                {call.chart.recipe && call.chart.limit && (
                  <button type="button" disabled={!csrfToken || saving} onClick={() => saveChart(call.chart)}>Save chart to Home</button>
                )}
              </article>
            ))}
            {savedFrom === answer && saveError && <ErrorState message={saveError} />}
            {savedFrom === answer && saved && <p role="status">{saved}</p>}
            {offer && (
              <div className="state-card" role="group" aria-label="Offered change">
                <strong>{offer.change.title}</strong>
                <ul>
                  {offer.change.fields.map(({ label, value, was }) => (
                    <li key={label}>{label}: {was !== null && <><del>{was}</del>{' → '}</>}{was === null ? value : <strong>{value}</strong>}</li>
                  ))}
                </ul>
                {offer.change.note && <p className="muted">{offer.change.note}</p>}
                {offer.state === 'open' && (
                  <>
                    <p className="muted">{CHANGE_CAPTION}</p>
                    <button type="button" disabled={!csrfToken || changes.busy} onClick={() => void confirmChange()}>{changes.busy ? 'Saving…' : 'Confirm'}</button>
                    <button type="button" disabled={changes.busy} onClick={() => setOffer({ ...offer, state: 'closed' })}>Dismiss</button>
                  </>
                )}
                {offer.undo && <button type="button" disabled={!csrfToken || changes.busy} onClick={() => void undoChange()}>Undo</button>}
                {offer.state === 'closed' && <p className="muted">This card is closed. Ask again if you still want the change.</p>}
                {offer.state === 'saved' && changes.message && <p role="status">{changes.message}</p>}
                {offer.tried && changes.error && <ErrorState message={changes.error} />}
              </div>
            )}
            {answer.proposal && (
              <div className="state-card" aria-label="Proposed change">
                <strong>{answer.proposal.message || 'Proposed change requires confirmation.'}</strong>
                {answer.proposal.revision ? (
                  <>
                    <p>{`Category: ${answer.proposal.category} · New budget: €${(answer.proposal.amount_eur ?? 0).toFixed(2)} · Period: ${proposalPeriod(answer.proposal)}`}</p>
                    <p className="muted">{answer.proposal.current_eur == null
                      ? 'No budget is set for this category and period yet.'
                      : `Replaces the current budget of €${answer.proposal.current_eur.toFixed(2)}.`}</p>
                    <p className="muted">{PROPOSAL_CAPTION}</p>
                    {!applied && <button type="button" onClick={() => void applyProposal()} disabled={!csrfToken || busy !== null}>{busy === 'apply' ? 'Applying…' : 'Apply change'}</button>}
                  </>
                ) : <p className="muted">No budget category was found in your question, so there is nothing to apply. Name the category and ask again.</p>}
                {applied && <p role="status" aria-label={applied}>{applied}</p>}
              </div>
            )}
            {answer.tool_calls.length > 0 && (
              <details className="state-card" aria-label="Sources — how this answer was computed">
                <summary>Sources — how this answer was computed</summary>
                {answer.tool_calls.map((call, index) => {
                  const line = provenanceLine(call.result);
                  const rows = (Array.isArray(call.result.expenses) ? call.result.expenses : []) as Array<Record<string, unknown>>;
                  return (
                    <div key={index}><p>
                      <strong>{SOURCE_LABELS[call.tool] ?? call.tool}</strong>
                      {line && <span className="muted">{` · ${line}`}</span>}
                      {call.error && <span className="muted">{` · error: ${call.error}`}</span>}
                    </p>
                    {rows.length > 0 && (
                      <details>
                        <summary>Source transactions</summary>
                        <div className="table-scroll"><table>
                          <thead><tr>{Object.keys(rows[0]).map((name) => <th scope="col" key={name}>{name}</th>)}</tr></thead>
                          <tbody>{rows.map((row, position) => <tr key={position}>{Object.keys(rows[0]).map((name) => <td key={name}>{String(row[name] ?? '')}</td>)}</tr>)}</tbody>
                        </table></div>
                      </details>
                    )}
                    <p><code>{JSON.stringify(call.result).slice(0, 900)}</code></p></div>
                  );
                })}
              </details>
            )}
          </>
        )}
      </section>
      {earlier.length > 0 && (
        <section aria-label="Earlier in this chat">
          <details className="fold">
            <summary>Earlier in this chat</summary>
            {earlier.map((message, index) => (
              <p key={index} className={message.role === 'user' ? undefined : 'state-card'}><strong>{message.role === 'user' ? 'You' : 'Assistant'}:</strong> {withSourceLabels(message.content, message.sources ?? [])}</p>
            ))}
          </details>
        </section>
      )}
      {chat.length > 0 && <button type="button" disabled={busy !== null || changes.busy} onClick={() => { onChat([]); setAnswer(null); setOffer(null); setApplied(null); }}>Clear chat</button>}
      <ProviderBanner ai={ai} />
      <details className="fold" open={chat.length === 0 && !answer}>
        <summary>Suggestions</summary>
        <section className="panel" aria-label="Try asking">
          <h2>Try asking</h2>
          <div className="link-row">
            {SUGGESTIONS.map((suggestion) => (
              <button type="button" key={suggestion} onClick={() => setQuestion(suggestion)}>{suggestion}</button>
            ))}
          </div>
        </section>
        <section className="panel" aria-label="Build a dashboard panel">
          <h2>Build a dashboard panel</h2>
          <p className="muted">Pick a chart to see it here, then save it to Home.</p>
          <div className="link-row">
            {PANEL_STARTERS.map((starter) => (
              <button type="button" key={starter} onClick={() => setQuestion(starter)}>{starter}</button>
            ))}
          </div>
        </section>
      </details>
    </main>
  );
}
