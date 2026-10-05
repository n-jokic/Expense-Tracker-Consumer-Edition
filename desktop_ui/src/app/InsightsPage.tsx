import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, InsightsResponse } from '../api/client';

export function InsightsPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [insights, setInsights] = useState<InsightsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.insights().then(setInsights).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Insights');
    });
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Insights</h1><EmptyState message="Insights are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!insights) return <main className="page" id="main-content"><LoadingState message="Loading insights…" /></main>;

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Insights</h1>
      <p className="muted">{insights.period.start} – {insights.period.end_exclusive} · {insights.trend.direction} versus the previous period</p>
      <div className="kpi-grid">
        <section className="state-card"><p className="muted">This period</p><strong className="kpi-value">€{insights.trend.current_eur.toFixed(2)}</strong></section>
        <section className="state-card"><p className="muted">Previous period</p><strong className="kpi-value">€{insights.trend.previous_eur.toFixed(2)}</strong></section>
        <section className="state-card"><p className="muted">Change</p><strong className="kpi-value">{insights.trend.change_pct.toFixed(1)}%</strong></section>
        <section className="state-card"><p className="muted">Next period forecast</p><strong className="kpi-value">{insights.forecast.total_eur === null ? '—' : <>€{insights.forecast.total_eur.toFixed(2)}</>}</strong></section>
      </div>
      <div className="plan-grid">
        <section>
          <h2>Top categories</h2>
          {insights.top_categories.length === 0 ? <EmptyState message="No category data yet." /> : insights.top_categories.map((item) => <p className="activity-row" key={item.category}><span>{item.category}</span><strong>€{item.amount_eur.toFixed(2)}</strong></p>)}
        </section>
        <section>
          <h2>Unusual expenses</h2>
          {insights.unusual_expenses.length === 0 ? <EmptyState message="No unusual expenses found." /> : insights.unusual_expenses.map((item) => <p className="activity-row" key={item.id}><span>{item.description || item.category}<small className="muted">{' · '}{item.date}</small></span><strong>€{item.amount_eur.toFixed(2)}</strong></p>)}
        </section>
        <section>
          <h2>Anomalies</h2>
          {insights.anomalies.length === 0 ? <EmptyState message="No anomaly flags found." /> : insights.anomalies.map((item) => <p className="activity-row" key={item.date + '-' + item.description}><span>{item.description || item.category}<small className="muted">{' · '}{item.severity}</small></span><strong>€{item.amount_eur.toFixed(2)}</strong></p>)}
        </section>
        <section>
          <h2>Salary-cycle forecast</h2>
          {insights.forecast_depth === null ? <EmptyState message="Log expenses to see a forecast." /> : (() => {
            const depth = insights.forecast_depth;
            return (
              <>
                <p className="activity-row"><span>{depth.cycle_start} → {depth.cycle_end}<small className="muted">{` · ${depth.days_in_period} days · ${depth.days_elapsed} in · ${depth.days_remaining} left`}</small></span></p>
                <p className="activity-row"><span>Projected total<small className="muted">{` · €${depth.lower_eur.toFixed(2)} – €${depth.upper_eur.toFixed(2)}`}</small></span><strong>€{depth.projected_total_eur.toFixed(2)}</strong></p>
                <p className="activity-row"><span>Spent so far</span><strong>€{depth.spent_so_far_eur.toFixed(2)}</strong></p>
                <p className="activity-row"><span>Daily average</span><strong>€{depth.daily_avg_eur.toFixed(2)}</strong></p>
                <p className="activity-row"><span>Fixed bills / discretionary</span><strong>€{depth.fixed_eur.toFixed(2)} / €{depth.discretionary_eur.toFixed(2)}</strong></p>
                <p className="activity-row"><span>{depth.on_track ? 'On track' : 'Overspend risk'}<small className="muted">{` · budget €${depth.budget_total_eur.toFixed(2)}`}</small></span><strong>{depth.on_track ? `€${depth.over_under_eur.toFixed(2)} projected` : `€${depth.over_under_eur.toFixed(2)} over`}</strong></p>
              </>
            );
          })()}
        </section>
        <section>
          <h2>Subscriptions</h2>
          {insights.subscriptions.length === 0 ? <EmptyState message="No recurring subscriptions detected." /> : insights.subscriptions.map((item) => (
            <p className="activity-row" key={item.description + '-' + item.last_date}>
              <span>
                {item.description}
                <small className="muted">{` · ${item.cadence} · ${item.months_seen} months · every ~${Math.round(item.avg_gap_days)} days`}</small>
                {item.price_change_narrative ? <small className="muted">{item.price_change_narrative}</small> : null}
              </span>
              <strong>€{item.amount_eur.toFixed(2)}</strong>
            </p>
          ))}
        </section>
      </div>
    </main>
  );
}
