import { useEffect, useState, type FormEvent } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { createOperationKeys, withOperationKey,
         type AiSettingsView, type ApiClient, type AskApplyInput,
         type AskResponse } from '../api/client';

// Legacy chat-page parity (app_pages/ask.py), as desktop-web data. The WIRE
// contract follows the MOBILE surface (api.py /api/v2/ask + /ask/apply):
// deterministic-first, proposals NEVER auto-executed (the Apply button is
// the explicit, per-item confirmation), and an honest requires_local_model
// state instead of pretending to know. Provider status comes from
// GET /settings/ai (the Wave 8-B surface); the two disclosure strings below
// are the Wave 8-B copy pinned VERBATIM (SettingsPage.tsx pins the same).
const AI_DISCLOSURE_API =
  'What this test sends to the external provider: your question plus sanitized aggregate figures (weekly totals, category names). Identifiers, emails, local file paths and anything credential-shaped are redacted first. Raw transactions never leave the device.';
const AI_DISCLOSURE_LOCAL =
  'Nothing leaves the device with the local model — generation runs entirely on this PC.';
const NO_PROVIDER_NOTE =
  'No AI provider is configured. Common questions still work using deterministic finance services; configure an AI provider in Settings → AI assistant for complex questions.';

// Legacy SUGGESTIONS + panel-recipe starters (app_pages/ask.py:80-95).
// Clicking fills the input (a prompt, not a free-form generator); the panel
// recipes remain gated server-side by the dashboard panel allowlist.
const SUGGESTIONS = [
  'How much did I spend this month?',
  'What was my biggest expense category?',
  'How does this month compare to last month?',
  'How much fun money do I have left?',
  'What did I spend at the grocery store?',
];
const PANEL_STARTERS = [
  'Show my spending trend chart',
  'Show my category breakdown chart',
  'Show my top merchant breakdown chart',
];

// Legacy caption (app_pages/ask.py:22-26) + the proposal caption (:251-252).
const PAGE_CAPTION =
  'Chat with your own financial data. Answers are computed by canonical finance services (desktop web, MCP and AI share the same code) and every number carries provenance — nothing is guessed.';
const PROPOSAL_CAPTION =
  'Proposals are never auto-executed — Apply calls one audited command (single transaction, single audit record).';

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
      </div>
    );
  }
  if (ai.ai_provider === 'api') {
    return (
      <div>
        <p className="muted">{`Provider: API — ${ai.api_key_set ? 'ready' : 'key missing'} — ${ai.ai_api_model || 'configured model'}`}</p>
        <p className="muted">{AI_DISCLOSURE_API}</p>
      </div>
    );
  }
  return <p className="muted">{NO_PROVIDER_NOTE}</p>;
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

// Answer and provenance strings render as TEXT (React escapes) — the same
// guarantee the legacy page gets from Streamlit's default escaping; the
// server-side ai.safety pass already collapsed newlines and redacted
// credential-shaped strings before anything reached this component.
export function AskPage({ client, csrfToken, live }: {
  client: ApiClient; csrfToken: string | null; live: boolean;
}) {
  const [ai, setAi] = useState<AiSettingsView | null>(null);
  const [aiError, setAiError] = useState<string | null>(null);
  // Dashboard handoff (?ask=...): consume the param ONCE, then strip it so a
  // reload does not re-ask (legacy _consume_dashboard_prompt parity).
  const [question, setQuestion] = useState(() =>
    new URLSearchParams(window.location.search).get('ask')?.trim() ?? '');
  const [answer, setAnswer] = useState<AskResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const applyKeys = createOperationKeys('ask-apply');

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

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Ask</h1><EmptyState message="Ask is ready for the next feature slice." /></main>;

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!csrfToken || !question.trim()) return;
    setBusy(true);
    setError(null);
    setApplied(null);
    try {
      setAnswer(await client.ask(question.trim(), csrfToken));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The assistant could not answer this time.');
    } finally {
      setBusy(false);
    }
  }

  async function applyProposal() {
    const proposal = answer?.proposal;
    if (!csrfToken || !proposal) return;
    const body: AskApplyInput = {
      type: proposal.type, category: proposal.category,
      amount_eur: proposal.amount_eur, year: proposal.year,
      month: proposal.month, confirmed: true,
    };
    setError(null);
    try {
      const result = await withOperationKey(applyKeys, 'proposal', () =>
        client.applyAskProposal(body, csrfToken, applyKeys.key('proposal')));
      setApplied(result.applied
        ? `Budget updated — revision ${result.revision ?? '?'}.`
        : `Not applied — confirm above your €${(result.threshold_eur ?? 0).toFixed(2)} threshold first.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The proposal was rejected.');
    }
  }

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Ask</h1>
      <p className="muted">{PAGE_CAPTION}</p>
      {aiError && <p className="muted">{`AI assistant unavailable: ${aiError}`}</p>}
      <ProviderBanner ai={ai} />
      <form className="inline-form" aria-label="Ask your data" onSubmit={(event) => void submit(event)}>
        <label htmlFor="ask-question">Your question</label>
        <input id="ask-question" value={question} maxLength={2000}
               placeholder="Ask about your finances…"
               onChange={(event) => setQuestion(event.target.value)} />
        <button type="submit" disabled={!csrfToken || busy || !question.trim()}>
          {busy ? 'Thinking…' : 'Ask'}
        </button>
      </form>
      {busy && <LoadingState message="Thinking…" />}
      <section aria-label="Try asking">
        <h2>Try asking</h2>
        {SUGGESTIONS.map((suggestion) => (
          <button type="button" key={suggestion} onClick={() => setQuestion(suggestion)}>{suggestion}</button>
        ))}
      </section>
      <section aria-label="Build a dashboard panel">
        <h2>Build a dashboard panel</h2>
        <p className="muted">Pick a validated recipe to preview it here, then save it from Dashboards if it fits.</p>
        {PANEL_STARTERS.map((starter) => (
          <button type="button" key={starter} onClick={() => setQuestion(starter)}>{starter}</button>
        ))}
      </section>
      {error && <ErrorState message={error} />}
      {answer && (
        <section aria-label="Assistant answer">
          {answer.requires_local_model ? (
            <p role="status" aria-label={answer.message ?? 'This question needs an AI model.'}>
              {answer.message ?? 'This question needs an AI model.'}
            </p>
          ) : (
            <>
              {answer.error && <ErrorState message={answer.error} />}
              {answer.answer && <p className="state-card">{answer.answer}</p>}
              {answer.proposal && (
                <div className="state-card" aria-label="Proposed change">
                  <strong>{answer.proposal.message || 'Proposed change requires confirmation.'}</strong>
                  <p className="muted">{PROPOSAL_CAPTION}</p>
                  <button type="button" onClick={() => void applyProposal()} disabled={!csrfToken}>Apply change</button>
                  {applied && <p role="status" aria-label={applied}>{applied}</p>}
                </div>
              )}
              {answer.tool_calls.length > 0 && (
                <details className="state-card" aria-label="Sources — how this answer was computed">
                  <summary>Sources — how this answer was computed</summary>
                  {answer.tool_calls.map((call) => {
                    const line = provenanceLine(call.result);
                    return (
                      <p key={call.tool}>
                        <strong>{call.tool}</strong>
                        {line && <span className="muted">{` · ${line}`}</span>}
                        {call.error && <span className="muted">{` · error: ${call.error}`}</span>}
                      </p>
                    );
                  })}
                </details>
              )}
            </>
          )}
        </section>
      )}
    </main>
  );
}
