import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, InsightsResponse } from '../api/client';
import { ArrowUpRight, CalendarDays, ChartSpline, TrendingUpDown } from 'lucide-react';
import { Metric } from './Metric';
import { SpendingPace } from './SpendingPace';
import { InsightsForecast } from './InsightsForecast';
import { InsightsOverview } from './InsightsOverview';
import { usePlanActions } from './planActions';
import { fromEur } from './money';
import { coveredDates } from './period';
import { useSectionLinks } from './sectionLinks';

// "/insights#forecast" opens the section with the heading id "forecast-heading".
// "Spending pace" is always first. "In short" is not always on the page.
const SECTIONS = [
  ['comparison', 'Category comparison'], ['highlights', 'What stands out this month'],
  ['top', 'Top categories'], ['unusual', 'Unusual expenses'],
  ['anomalies', 'Anomalies'], ['forecast', 'Salary-cycle forecast'], ['scenario', 'Savings scenario'],
  ['model', 'Model quality'], ['next-month', 'Predicted next month by category'], ['subscriptions', 'Subscriptions'],
];

export function InsightsPage({ client, live, csrfToken }: { client: ApiClient; live: boolean; csrfToken: string | null }) {
  const [insights, setInsights] = useState<InsightsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Adding a bill changes nothing in the subscription list, so nothing reloads.
  const adding = usePlanActions('insights-subscription', async () => {});

  useSectionLinks(insights !== null && error === null);

  useEffect(() => {
    if (!live) return;
    client.insights().then(setInsights).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Insights');
    });
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><h1>Insights</h1><EmptyState message="Insights are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!insights) return <main className="page" id="main-content"><LoadingState message="Loading insights…" /></main>;

  const { current_eur, previous_eur, change_pct } = insights.trend;
  const delta = current_eur - previous_eur;

  return (
    <main className="page insights-page" id="main-content">
      <header className="page-head">
        <h1>Insights</h1>
        <p className="insights-period"><CalendarDays size={16} aria-hidden="true" />
          {`${coveredDates(insights.period)} · ${insights.trend.direction} versus last month`}
        </p>
      </header>
      <nav className="section-links" aria-label="Insights sections">
        {SECTIONS.map(([name, label]) => <Link to={`#${name}`} key={name}>{label}</Link>)}
      </nav>
      <div className="kpi-grid metric-strip">
        <Metric label="This month" value={fromEur(current_eur)} icon={ArrowUpRight} note="Recorded spending" />
        <Metric label="Last month" value={fromEur(previous_eur)} icon={CalendarDays} note="Full month" />
        <Metric label="Change" value={previous_eur > 0 ? change_pct.toFixed(1) + '%' : '—'} icon={TrendingUpDown}
          note={delta === 0 ? 'No change' : fromEur(Math.abs(delta)) + (delta > 0 ? ' more' : ' less')} />
        <Metric label="Next month forecast" to="#next-month" value={insights.forecast.total_eur === null ? '—' : fromEur(insights.forecast.total_eur)} icon={ChartSpline} />
      </div>
      <div className="insight-panels">
        <SpendingPace client={client} />
        <InsightsOverview client={client} csrfToken={csrfToken} />
        <section className="panel">
          <h2 id="top-heading">Top categories</h2>
          {insights.top_categories.length === 0 ? <EmptyState message="No category data yet." /> : insights.top_categories.map((item) => <p className="activity-row" key={item.category}><span>{item.category}</span><strong>{fromEur(item.amount_eur)}</strong></p>)}
        </section>
        <section className="panel">
          <h2 id="unusual-heading">Unusual expenses</h2>
          {insights.unusual_expenses.length === 0 ? <EmptyState message="No unusual expenses found." /> : insights.unusual_expenses.map((item) => <p className="activity-row" key={item.id}><span>{item.description || item.category}<small className="muted">{' · '}{item.date}</small></span><strong>{fromEur(item.amount_eur)}</strong></p>)}
        </section>
        <section className="panel">
          <h2 id="anomalies-heading">Anomalies</h2>
          {insights.anomalies.length === 0 ? <EmptyState message="No anomaly flags found." /> : insights.anomalies.map((item) => <p className="activity-row" key={item.date + '-' + item.description}><span>{item.description || item.category}<small className="muted">{` · ${item.date ?? ''} · ${item.severity} · ${item.reasons.join(' • ')}`}</small></span><strong>{fromEur(item.amount_eur)}</strong></p>)}
        </section>
        <InsightsForecast client={client} insights={insights} />
        <section className="panel">
          <h2 id="subscriptions-heading">Subscriptions</h2>
          <p className="muted">Regular charges found in your expenses. Add one to your <Link to="/plan#recurring">recurring bills</Link> to track its due date in Plan.</p>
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
                  description: item.description, category: item.category, subcategory: '', amount: item.price,
                  currency: item.price_currency, due_day: null, start_month: null, notes: 'Detected from your spending', active: true,
                }, csrfToken!, key))}>Add</button>
            </p>
          ))}
        </section>
      </div>
    </main>
  );
}
