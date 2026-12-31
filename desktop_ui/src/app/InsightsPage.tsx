import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, InsightsResponse } from '../api/client';
import { ArrowUpRight, CalendarDays, ChartSpline, TrendingUpDown } from 'lucide-react';
import { Metric } from './Metric';
import { SpendingPace } from './SpendingPace';
import { InsightsForecast } from './InsightsForecast';
import { InsightsOverview } from './InsightsOverview';
import { AVERAGE_NOTE, usePlanActions } from './planActions';
import { fromEur, fromRecord } from './money';
import { coveredDates } from './period';
import { useSectionLinks } from './sectionLinks';

type Subscription = InsightsResponse['subscriptions'][number];

/** Name, price and what tells two bills of one payee apart. */
function billText(bill: Subscription['bills'][number]): string {
  return [bill.description, fromRecord(bill.amount_eur, bill.amount, bill.currency), bill.category,
    bill.due_day ? `due on day ${bill.due_day}` : '', bill.start_month ? `from ${bill.start_month}` : ''].filter(Boolean).join(', ');
}

/** How often a payment comes that is not monthly. A recurring bill counts every
 * month, so it gets the average per month of such a payment (NJO-172). */
const EVERY: Record<string, string | undefined> = { weekly: 'each week', quarterly: 'every 3 months', annual: 'each year' };

function monthlyText(item: Subscription): string {
  return fromRecord(item.monthly_eur, item.monthly_price, item.price_currency) + (EVERY[item.cadence] ? ' a month' : '');
}

/** The notes of a bill, with the sentence of AVERAGE_NOTE when its amount is an average. */
function billNotes(notes: string, item: Subscription): string {
  const own = notes.replace(new RegExp(` ?${AVERAGE_NOTE.source}`, 'g'), '');
  const every = EVERY[item.cadence];
  return every ? `${own} Average of ${item.price.toFixed(2)} ${item.price_currency} ${every}.`.trim() : own;
}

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

  // A failed reload keeps the list that is shown.
  const bills = usePlanActions('insights-subscription', () => client.insights().then(setInsights, () => {}));

  // Changes only the price of the bill and the sentence on an average in its
  // notes, and only when it is still as shown.
  async function updateBill(item: Subscription, bill: Subscription['bills'][number], key: string) {
    const { items } = await client.recurring();
    const now = items.find((template) => template.id === bill.id && template.active);
    const shown = ['description', 'category', 'due_day', 'start_month', 'amount', 'currency'] as const;
    if (!now || shown.some((field) => now[field] !== bill[field])) {
      throw new Error('This bill was changed or removed elsewhere. Look at it again.');
    }
    const notes = billNotes(now.notes, item);
    if ([...notes].length > 500) throw new Error('The notes of this bill are too long. Shorten them in Plan, then update it again.');
    return client.updateRecurring(now.id, {
      description: now.description, category: now.category, subcategory: now.subcategory,
      amount: item.monthly_price, currency: item.price_currency, due_day: now.due_day,
      start_month: now.start_month, notes, active: true,
    }, csrfToken!, now.revision, key);
  }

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
          {bills.error ? <ErrorState message={bills.error} /> : null}
          {bills.message ? <p role="status">{bills.message}</p> : null}
          {insights.subscriptions.length === 0 ? <EmptyState message="No recurring subscriptions detected." /> : insights.subscriptions.map((item) => (
            <p className="activity-row" key={item.description + '-' + item.last_date}>
              <span>
                {item.description}
                <small className="muted">{` · ${item.cadence} · ${item.months_seen} months · every ~${Math.round(item.avg_gap_days)} days`}</small>
                {item.price_change_narrative ? <small className="muted">{item.price_change_narrative}</small> : null}
                {EVERY[item.cadence] && item.monthly_price > 0 ? <small className="muted">
                  {`Paid ${EVERY[item.cadence]}. A recurring bill counts every month, so it gets the average: ${monthlyText(item)}.${item.bills.length > 0 ? '' : ' Plan does not ask you to log it.'}`}
                </small> : null}
                {item.bills.length > 0 ? <small className="muted">
                  {`In your recurring bills: ${item.bills.map(billText).join(' · ')}.${item.bills.length > 1 ? ' Each one counts.' : ''}`}
                </small> : null}
              </span>
              <strong>{fromEur(item.amount_eur)}</strong>
              {/* A second bill of the same subscription would count twice (NJO-169). */}
              {item.monthly_price <= 0 || item.bills.some((bill) => bill.same_price) ? null : <>
                {item.bills.map((bill) => (
                  <button type="button" key={bill.id} disabled={!csrfToken || bills.busy}
                    aria-label={`Update ${item.bills.length > 1 ? '' : 'bill '}${billText(bill)} to ${monthlyText(item)}`}
                    onClick={() => void bills.run(bill.id, (key) => updateBill(item, bill, key))}>
                    {item.bills.length > 1 ? `Update ${billText(bill)}` : 'Update bill'}
                  </button>
                ))}
                <button type="button" disabled={!csrfToken || bills.busy}
                  aria-label={(item.bills.length > 0 ? `Add another recurring bill for ${item.description}` : `Add ${item.description} to recurring bills`)
                    + (EVERY[item.cadence] ? ` as ${monthlyText(item)}` : '')}
                  onClick={() => void bills.run(item.description, (key) => client.createRecurring({
                    description: item.description, category: item.category, subcategory: '', amount: item.monthly_price,
                    currency: item.price_currency, due_day: null, start_month: null, active: true,
                    notes: billNotes(EVERY[item.cadence] ? 'Detected from your spending.' : 'Detected from your spending', item),
                  }, csrfToken!, key))}>{item.bills.length > 0 ? 'Add another' : 'Add'}</button>
              </>}
            </p>
          ))}
        </section>
      </div>
    </main>
  );
}
