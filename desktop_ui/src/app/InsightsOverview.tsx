import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { AiSettingsView, ApiClient, InsightsOverview as Overview } from '../api/client';
import { fromEur } from './money';

const ICONS = { success: '✓', info: 'i', warning: '!', error: '✕' };
// The figures of finance_queries.build_narrative_stats.
const API_NOTICE =
  'If you press the button, the external provider gets these figures: your spending this month and last month, the change, your top category, up to three unusually large expenses with their descriptions and amounts, and what is left of your budget. Emails, local file paths and anything credential-shaped are redacted first.';
const LOCAL_NOTICE = 'The local model writes the summary on this PC. Nothing leaves the device.';

/** What stands out this month: cards, an AI summary on request, categories. */
export function InsightsOverview({ client, csrfToken }: { client: ApiClient; csrfToken: string | null }) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [ai, setAi] = useState<AiSettingsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [summary, setSummary] = useState<string | null>(null);
  const [writing, setWriting] = useState(false);

  useEffect(() => {
    client.insightsOverview().then(setOverview).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load the observations');
    });
    // Without the settings the page only hides the AI summary.
    client.aiSettings().then(setAi).catch(() => {});
  }, [client]);

  async function writeSummary() {
    if (!csrfToken) return;
    setWriting(true);
    try {
      const result = await client.insightsSummary(csrfToken);
      setSummary(result.summary ?? result.message);
    } catch (reason) {
      setSummary(reason instanceof Error ? reason.message : 'Could not write the summary.');
    } finally {
      setWriting(false);
    }
  }

  return (
    <>
      <section className="panel">
        <h2>What stands out this month</h2>
        {error ? <ErrorState message={error} /> : !overview ? <LoadingState message="Loading observations…" /> : overview.cards.length === 0 ? <EmptyState message="Log some expenses and income to see observations here." /> : (
          <ul className="insight-cards">
            {overview.cards.map((card, index) => (
              <li key={index} data-severity={card.severity}>
                <span role="img" aria-label={card.severity}>{ICONS[card.severity]}</span>
                {/* ** marks bold, so every second part is bold. */}
                <p>{card.text.split('**').map((part, position) => (position % 2 ? <strong key={position}>{part}</strong> : part))}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
      {ai?.ai_provider === 'local' || (ai?.ai_provider === 'api' && ai.api_key_set) ? (
        <section className="panel">
          <h2>In short</h2>
          <p className="muted">{ai.ai_provider === 'api' ? API_NOTICE : LOCAL_NOTICE}</p>
          <button type="button" onClick={() => void writeSummary()} disabled={!csrfToken || writing}>{writing ? 'Writing…' : 'Write an AI summary'}</button>
          {summary ? <p role="status">{summary}</p> : null}
        </section>
      ) : null}
      {overview && overview.categories.length > 0 ? (
        <section className="panel">
          <h2>This month against last month</h2>
          <div className="table-scroll">
            <table aria-label="Categories by month">
              <thead><tr><th>Category</th><th>This month</th><th>Last month</th><th>Change</th></tr></thead>
              <tbody>
                {overview.categories.map((item) => (
                  <tr key={item.category}>
                    <td>{item.category}</td><td>{fromEur(item.current_eur)}</td><td>{fromEur(item.previous_eur)}</td>
                    <td>{{ up: '▲', down: '▼', same: '—' }[item.direction]}{item.previous_eur > 0 ? ` ${Math.abs(item.change_pct).toFixed(1)}%` : ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </>
  );
}
