import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState } from '../components/States';
import type { ApiClient, ForecastMethod, InsightsResponse } from '../api/client';
import { fromEur } from './money';

const METHODS: Array<[ForecastMethod, string]> = [
  ['average', 'Period average'], ['recent', '7-day average'], ['model', 'Model'],
];
const metric = (value: number | null) => (value === null ? '—' : value.toFixed(2));

/** The salary-cycle projection, the savings scenario and the model quality. */
export function InsightsForecast({ client, insights }: { client: ApiClient; insights: InsightsResponse }) {
  const [method, setMethod] = useState<ForecastMethod>('average');
  const [depth, setDepth] = useState(insights.forecast_depth);
  const [error, setError] = useState<string | null>(null);
  const [income, setIncome] = useState(insights.forecast_depth?.salary_eur ?? 0);
  const [billChange, setBillChange] = useState(0);
  const model = insights.forecast;

  useEffect(() => {
    setError(null);
    if (method === 'average') { setDepth(insights.forecast_depth); return; }
    let current = true;
    client.cycleForecast(method)
      .then((value) => { if (current) setDepth(value); })
      .catch((reason) => { if (current) setError(reason instanceof Error ? reason.message : 'Could not load the forecast'); });
    return () => { current = false; };
  }, [client, insights, method]);

  // Same rule as forecasting.savings_scenario: only the fixed bills change.
  const spend = depth ? depth.fixed_eur * (1 + billChange / 100) + depth.discretionary_eur : 0;
  const saved = income - spend;

  return (
    <>
      <section className="panel">
        <h2 id="forecast-heading">Salary-cycle forecast</h2>
        {depth === null ? <EmptyState message="Log expenses to see a forecast." /> : (
          <>
            <label htmlFor="forecast-method">Forecast method </label>
            <select id="forecast-method" value={method} onChange={(event) => setMethod(event.target.value as ForecastMethod)}>
              {METHODS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            {error ? <ErrorState message={error} /> : (
              <>
                {method === 'model' && depth.method === 'average' ? <p className="muted">Not enough history for the model yet (needs 6+ months). This is the period average.</p> : null}
                {depth.cycle_anchored ? null : <p className="muted">No salary entry found, so the cycle starts on the 10th.</p>}
                <p className="activity-row"><span>{depth.cycle_start} → {depth.cycle_end}<small className="muted">{` · ${depth.days_in_period} days · ${depth.days_elapsed} in · ${depth.days_remaining} left`}</small></span></p>
                <p className="activity-row"><span>Projected total<small className="muted">{` · ${fromEur(depth.lower_eur)} – ${fromEur(depth.upper_eur)}`}</small></span><strong>{fromEur(depth.projected_total_eur)}</strong></p>
                <p className="activity-row"><span>Spent so far</span><strong>{fromEur(depth.spent_so_far_eur)}</strong></p>
                <p className="activity-row"><span>Daily average</span><strong>{fromEur(depth.daily_avg_eur)}</strong></p>
                <p className="activity-row"><span>Fixed bills / discretionary</span><strong>{fromEur(depth.fixed_eur)} / {fromEur(depth.discretionary_eur)}</strong></p>
                {depth.under_fixed ? <p className="muted">The projection is below the total of your recurring bills.</p> : null}
                {depth.budget_total_eur === 0 ? <p className="muted">No budget set for this cycle.</p> : (
                  <p className="activity-row">
                    <span>{depth.on_track ? 'On track' : 'Overspend risk'}<small className="muted">{` · budget ${fromEur(depth.budget_total_eur)}`}{depth.on_track ? '' : ` · target ${fromEur(depth.target_per_day_eur)}/day`}</small></span>
                    <strong>{fromEur(Math.abs(depth.over_under_eur))} {depth.on_track ? 'under' : 'over'}</strong>
                  </p>
                )}
              </>
            )}
          </>
        )}
      </section>
      <section className="panel">
        <h2 id="scenario-heading">Savings scenario</h2>
        {depth === null || error ? <p className="muted">The scenario needs the forecast.</p> : depth.salary_eur <= 0 ? <p><Link to="/income#salary">Set your salary</Link> on the Income page to model savings.</p> : (
          <>
            <label htmlFor="scenario-income">Monthly income: {fromEur(income)}</label>
            <input id="scenario-income" type="range" min={0} max={Math.max(depth.salary_eur * 2, 1000)} step={50} value={income}
              aria-valuetext={fromEur(income)} onChange={(event) => setIncome(Number(event.target.value))} />
            <label htmlFor="scenario-bills">Change fixed bills: {billChange}%</label>
            <input id="scenario-bills" type="range" min={-50} max={100} step={5} value={billChange}
              aria-valuetext={`${billChange}%`} onChange={(event) => setBillChange(Number(event.target.value))} />
            <p className="activity-row"><span>Projected spend</span><strong>{fromEur(spend)}</strong></p>
            <p className="activity-row"><span>Saved per month</span><strong>{fromEur(saved)}</strong></p>
            <p className="activity-row"><span>Savings rate</span><strong>{income > 0 ? `${((saved / income) * 100).toFixed(0)}%` : '—'}</strong></p>
            {saved < 0 ? <p role="status">This scenario spends more than you earn.</p> : null}
          </>
        )}
      </section>
      <section className="panel">
        <h2 id="model-heading">Model quality</h2>
        <p className="muted">
          {model.selected_model.replaceAll('_', ' ')} · {model.history_months} months of history · {model.backtest_origins} rolling origins · {model.selection_reason.replaceAll('_', ' ')}
        </p>
        {model.metrics.length === 0 ? <EmptyState message="No backtest yet. The model needs at least 3 rolling origins of history." /> : (
          <div className="table-scroll">
            <table aria-label="Model backtest">
              <thead><tr><th>Model</th><th>MAE</th><th>sMAPE (%)</th><th>Bias</th></tr></thead>
              <tbody>
                {model.metrics.map((item) => (
                  <tr key={item.model}><td>{item.model.replaceAll('_', ' ')}</td><td>{metric(item.mae_eur)}</td><td>{metric(item.smape_pct)}</td><td>{metric(item.bias_eur)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="panel">
        <h2 id="next-month-heading">Predicted next month by category</h2>
        {model.by_category.length === 0 ? <EmptyState message="No category has enough history yet (needs 6+ months)." /> : model.by_category.map((item) => <p className="activity-row" key={item.category}><span>{item.category}</span><strong>{fromEur(item.amount_eur)}</strong></p>)}
      </section>
    </>
  );
}
