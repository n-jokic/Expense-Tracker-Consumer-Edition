import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, InsightsResponse } from '../api/client';
import { InsightsForecast } from './InsightsForecast';
import { InsightsOverview } from './InsightsOverview';
import { usePlanActions } from './planActions';
import { fromEur } from './money';

export function InsightsPage({ client, live, csrfToken }: { client: ApiClient; live: boolean; csrfToken: string | null }) {
  const [insights, setInsights] = useState<InsightsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Adding a bill changes nothing in the subscription list, so nothing reloads.
  const adding = usePlanActions('insights-subscription', async () => {});

  useEffect(() => {
    if (!live) return;
    client.insights().then(setInsights).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Insights');
    });
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><h1>Insights</h1><EmptyState message="Insights are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!insights) return <main className="page" id="main-content"><LoadingState message="Loading insights…" /></main>;

  return (
    <main className="page" id="main-content">
      <h1>Insights</h1>
      <p className="muted">{insights.period.start} – {insights.period.end_exclusive} · {insights.trend.direction} versus the previous period</p>
      <div className="kpi-grid">
        <section className="state-card"><p className="muted">This period</p><strong className="kpi-value">{fromEur(insights.trend.current_eur)}</strong></section>
        <section className="state-card"><p className="muted">Previous period</p><strong className="kpi-value">{fromEur(insights.trend.previous_eur)}</strong></section>
        <section className="state-card"><p className="muted">Change</p><strong className="kpi-value">{insights.trend.previous_eur > 0 ? `${insights.trend.change_pct.toFixed(1)}%` : '—'}</strong></section>
        <section className="state-card"><p className="muted">Next period forecast</p><strong className="kpi-value">{insights.forecast.total_eur === null ? '—' : <>{fromEur(insights.forecast.total_eur)}</>}</strong></section>
      </div>
      <div className="masonry">
        <InsightsOverview client={client} csrfToken={csrfToken} />
        <section className="panel">
          <h2>Top categories</h2>
          {insights.top_categories.length === 0 ? <EmptyState message="No category data yet." /> : insights.top_categories.map((item) => <p className="activity-row" key={item.category}><span>{item.category}</span><strong>{fromEur(item.amount_eur)}</strong></p>)}
        </section>
        <section className="panel">
          <h2>Unusual expenses</h2>
          {insights.unusual_expenses.length === 0 ? <EmptyState message="No unusual expenses found." /> : insights.unusual_expenses.map((item) => <p className="activity-row" key={item.id}><span>{item.description || item.category}<small className="muted">{' · '}{item.date}</small></span><strong>{fromEur(item.amount_eur)}</strong></p>)}
        </section>
        <section className="panel">
          <h2>Anomalies</h2>
          {insights.anomalies.length === 0 ? <EmptyState message="No anomaly flags found." /> : insights.anomalies.map((item) => <p className="activity-row" key={item.date + '-' + item.description}><span>{item.description || item.category}<small className="muted">{` · ${item.date ?? ''} · ${item.severity} · ${item.reasons.join(' • ')}`}</small></span><strong>{fromEur(item.amount_eur)}</strong></p>)}
        </section>
        <InsightsForecast client={client} insights={insights} />
        <section className="panel">
          <h2>Subscriptions</h2>
          <p className="muted">Regular charges found in your expenses. Add one to your recurring bills to track its due date in Plan.</p>
          {adding.error ? <ErrorState message={adding.error} /> : null}
          {adding.message ? <p role="status">{adding.message}</p> : null}
          {insights.subscriptions.length === 0 ? <EmptyState message="No recurring subscriptions detected." /> : insights.subscriptions.map((item) => (
            <p className="activity-row" key={item.description + '-' + item.last_date}>
              <span>
                {item.description}
                <small className="muted">{` · ${item.cadence} · ${item.months_seen} months · every ~${Math.round(item.avg_gap_days)} days`}</small>
                {item.price_change_narrative ? <small className="muted">{item.price_change_narrative}</small> : null}
              </span>
              <strong>{fromEur(item.amount_eur)}</strong>
              <button type="button" aria-label={`Add ${item.description} to recurring bills`} disabled={!csrfToken || adding.busy}
                onClick={() => void adding.run(item.description, (key) => client.createRecurring({
                  description: item.description, category: item.category, subcategory: '', amount: item.amount_eur,
                  currency: 'EUR', due_day: null, start_month: null, notes: 'Detected from your spending', active: true,
                }, csrfToken!, key))}>Add</button>
            </p>
          ))}
        </section>
      </div>
    </main>
  );
}
