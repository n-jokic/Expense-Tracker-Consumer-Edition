import { useEffect, useState, type FormEvent } from 'react';
import type { ApiClient, TravelBudgetSettings, TravelOverviewResponse } from '../api/client';
import { BarChart } from '../components/charts';
import { ErrorState, LoadingState } from '../components/States';
import { todayIso, usePlanActions } from './planActions';
import { fromEur } from './money';

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
  'August', 'September', 'October', 'November', 'December'];
const KINDS = ['Month', 'Quarter', 'Year', 'Custom'] as const;

function categoryLabel(value: string): string {
  return value.endsWith(' › ') ? `${value}(all)` : value;
}

/** First and last day of `count` months from `month` (1 to 12). */
function monthRange(year: number, month: number, count: number) {
  const last = month + count - 1;
  const pad = (value: number) => String(value).padStart(2, '0');
  const lastDay = new Date(Date.UTC(year, last, 0)).getUTCDate();
  return { start: `${year}-${pad(month)}-01`, through: `${year}-${pad(last)}-${lastDay}` };
}

export function TravelOverview({ client, csrfToken, onSaved }: {
  client: ApiClient;
  csrfToken: string | null;
  onSaved: () => Promise<void>;
}) {
  const today = todayIso();
  const thisMonth = Number(today.slice(5, 7));
  const [kind, setKind] = useState<typeof KINDS[number]>('Year');
  const [year, setYear] = useState(Number(today.slice(0, 4)));
  const [month, setMonth] = useState(thisMonth);
  const [quarter, setQuarter] = useState(Math.ceil(thisMonth / 3));
  const [from, setFrom] = useState(`${today.slice(0, 4)}-01-01`);
  const [to, setTo] = useState(today);
  const [overview, setOverview] = useState<TravelOverviewResponse | null>(null);
  const [settings, setSettings] = useState<TravelBudgetSettings | null>(null);
  const [budget, setBudget] = useState('0');
  const [selected, setSelected] = useState<string[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  let label = String(year);
  let range = monthRange(year, 1, 12);
  if (kind === 'Month') {
    label = `${MONTHS[month - 1]} ${year}`;
    range = monthRange(year, month, 1);
  } else if (kind === 'Quarter') {
    label = `Q${quarter} ${year}`;
    range = monthRange(year, quarter * 3 - 2, 3);
  } else if (kind === 'Custom') {
    label = `${from} – ${to}`;
    range = { start: from, through: to };
  }
  const { start, through } = range;
  // Until a new period is loaded, the old numbers keep their own dates.
  if (overview && (overview.start !== start || overview.through !== through)) {
    label = `${overview.start} – ${overview.through}`;
  }

  useEffect(() => {
    if (!start || !through) return undefined;
    let current = true;
    client.travelOverview(start, through).then((data) => {
      if (!current) return;
      setOverview(data);
      setLoadError(null);
    }).catch((reason) => {
      if (current) setLoadError(reason instanceof Error ? reason.message : 'Could not load the travel overview');
    });
    return () => { current = false; };
  }, [client, start, through, version]);

  async function loadSettings() {
    try {
      const data = await client.travelSettings();
      setSettings(data);
      setBudget(String(data.budget_eur));
      setSelected(data.categories);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load the travel budget');
    }
  }
  useEffect(() => { void loadSettings(); }, [client]);

  const { busy, error, message, run } = usePlanActions('travel-settings', async () => {
    setVersion((value) => value + 1);
    await onSaved();
  });

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !settings) return;
    const result = await run('save', (key) => client.saveTravelSettings(
      { budget_eur: Number(budget), categories: selected }, csrfToken, settings.revision, key));
    // After a failure the form keeps what was typed.
    if (result !== 'failed') await loadSettings();
  }

  const left = overview ? overview.budget_eur - overview.spent_eur : 0;
  const used = overview && overview.budget_eur > 0
    ? Math.round((overview.spent_eur / overview.budget_eur) * 100) : null;

  return (
    <section className="panel" aria-labelledby="travel-overview-heading">
      <h2 id="travel-overview-heading">All travel spending</h2>
      <p className="muted">Every expense in your travel categories, with or without a trip.</p>
      <div className="activity-edit-form income-edit-form">
        <label>Travel period
          <select value={kind} onChange={(event) => setKind(event.target.value as typeof kind)}>
            {KINDS.map((option) => <option key={option}>{option}</option>)}
          </select>
        </label>
        {kind !== 'Custom' && (
          <label>Year
            <select value={year} onChange={(event) => setYear(Number(event.target.value))}>
              {(overview?.years ?? [year]).map((option) => <option key={option}>{option}</option>)}
            </select>
          </label>
        )}
        {kind === 'Month' && (
          <label>Month
            <select value={month} onChange={(event) => setMonth(Number(event.target.value))}>
              {MONTHS.map((option, index) => <option key={option} value={index + 1}>{option}</option>)}
            </select>
          </label>
        )}
        {kind === 'Quarter' && (
          <label>Quarter
            <select value={quarter} onChange={(event) => setQuarter(Number(event.target.value))}>
              {[1, 2, 3, 4].map((option) => <option key={option} value={option}>Q{option}</option>)}
            </select>
          </label>
        )}
        {kind === 'Custom' && (
          <>
            <label>From
              <input type="date" value={from} onChange={(event) => setFrom(event.target.value)} />
            </label>
            <label>Through
              <input type="date" value={to} onChange={(event) => setTo(event.target.value)} />
            </label>
          </>
        )}
      </div>
      {loadError && <ErrorState message={loadError} />}
      {!overview && !loadError && <LoadingState message="Loading the travel overview…" />}
      {overview && !loadError && (
        <>
          <div className="kpi-grid charts-sparklines">
            <section className="state-card"><p className="muted">All travel spent · {label}</p><strong className="kpi-value">{fromEur(overview.spent_eur)}</strong></section>
            <section className="state-card"><p className="muted">Travel budget · {label}</p><strong className="kpi-value">{used === null ? 'Not set' : fromEur(overview.budget_eur)}</strong></section>
            <section className="state-card"><p className="muted">Balance vs budget</p><strong className="kpi-value">{used === null ? '—' : `${left < 0 ? '−' : ''}${fromEur(Math.abs(left))}`}</strong></section>
            <section className="state-card"><p className="muted">Saved towards vacation</p><strong className="kpi-value">{overview.vacation_saved_eur === null ? '—' : fromEur(overview.vacation_saved_eur)}</strong></section>
          </div>
          <p>
            {used === null ? 'Set a yearly travel budget in the settings below.'
              : left < 0 ? `${used}% used. The budget for this period is exceeded by ${fromEur(-left)}.`
                : `${used}% used. ${fromEur(left)} remains for this period.`}
          </p>
          {overview.vacation_saved_eur === null && (
            <p className="muted">Create a “Vacation / Travel” savings goal on the Plan page to save for trips.</p>
          )}
          {overview.months.length === 0
            ? <p className="muted">No travel spending logged for {label}.</p>
            : (
              <div className="travel-chart">
                <BarChart ariaLabel="Travel spending per month"
                          bars={overview.months.map((item) => ({ label: item.month, value: item.spent_eur }))} />
              </div>
            )}
        </>
      )}
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {settings && (
        <details className="state-card receipt-panel">
          <summary>Travel budget settings</summary>
          <form className="activity-form" onSubmit={save} aria-label="Travel budget settings">
            <label htmlFor="travel-budget">Yearly travel budget (EUR)</label>
            <input id="travel-budget" type="number" min="0" step="0.01" required value={budget}
                   onChange={(event) => setBudget(event.target.value)} />
            <fieldset className="option-list">
              <legend>Categories that count as travel</legend>
              {settings.options.map((option) => (
                <label key={option}>
                  <input type="checkbox" checked={selected.includes(option)}
                         onChange={(event) => setSelected(event.target.checked
                           ? [...selected, option] : selected.filter((value) => value !== option))} />
                  {categoryLabel(option)}
                </label>
              ))}
            </fieldset>
            <p className="muted">If nothing is selected, the Travel category counts.</p>
            <button type="submit" disabled={!csrfToken || busy}>Save travel budget</button>
          </form>
        </details>
      )}
    </section>
  );
}
