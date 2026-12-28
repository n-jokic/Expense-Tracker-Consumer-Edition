import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { DonutChart } from '../components/charts';
import type { ApiClient, HomeHousehold, HomeLayout, HomeOverview, HomeResponse } from '../api/client';
import { ChartView } from './ChartView';
import { HomeCharts } from './HomeCharts';
import { OneTapSection } from './OneTapSection';
import { PeriodPicker } from './PeriodPicker';
import { usePlanActions } from './planActions';
import { fromEur } from './money';

const ASK_STARTERS = [
  'How much did I spend this month?',
  'Where does my money go?',
  'Can I afford a big purchase?',
];

function change(current: number, previous: number): string | null {
  if (previous <= 0) return null;
  const percent = Math.round((current - previous) / previous * 100);
  return `${percent >= 0 ? '+' : ''}${percent}% vs previous period`;
}

function Kpi({ label, value, note }: { label: string; value: string; note?: string | null }) {
  return (
    <section className="state-card">
      <p className="muted">{label}</p>
      <strong className="kpi-value">{value}</strong>
      {note && <small className="muted">{note}</small>}
    </section>
  );
}

function FoldablePart({ title, folded, disabled, onFold, card = false, children }: {
  title: string;
  folded: boolean;
  disabled: boolean;
  onFold: (folded: boolean) => void;
  card?: boolean;
  children: ReactNode;
}) {
  const Heading = card ? 'h3' : 'h2';
  return (
    <section aria-label={title} className={card ? 'state-card' : undefined}>
      <div className="foldable-title">
        <Heading>{title}</Heading>
        <button type="button" aria-expanded={!folded} aria-label={`${folded ? 'Show' : 'Fold'} ${title}`}
          disabled={disabled} onClick={() => onFold(!folded)}>{folded ? '▶' : '▼'}</button>
      </div>
      {!folded && children}
    </section>
  );
}

function HouseholdView({ data }: { data: HomeHousehold }) {
  return (
    <>
      <div className="kpi-grid">
        <Kpi label="Household spending" value={fromEur(data.spending_eur)} />
        <Kpi label="Members" value={String(data.member_count)} />
        <Kpi label="Top category" value={data.category_totals[0]?.category ?? '—'} />
      </div>
      <p className="muted">Income, savings, budgets, loans and fun money are personal. Switch to My data to see them.</p>
      {data.category_totals.length === 0 ? <EmptyState message="No household expenses in this period." /> : (
        <>
          <section>
            <h2>Spending by category</h2>
            <DonutChart
              ariaLabel={`Household spending by category: ${data.category_totals.map((row) => `${row.category} ${fromEur(row.amount_eur)}`).join('; ')}`}
              slices={data.category_totals.map((row) => ({ label: row.category, value: row.amount_eur }))} />
          </section>
          <section>
            <h2>Top 10 largest expenses</h2>
            {data.top_expenses.map((row, index) => (
              <p className="activity-row" key={index}><span>{row.description || row.category}<small className="muted">{` · ${row.date} · ${row.category}`}</small></span><strong>{fromEur(row.amount_eur)}</strong></p>
            ))}
          </section>
        </>
      )}
    </>
  );
}

// The legacy dashboard (app_pages/dashboard.py). The period applies to every
// number except the ones that describe today: bills, allocation, this month's
// plan, fun money, debt and net worth.
export function HomePage({ client, live, csrfToken }: { client: ApiClient; live: boolean; csrfToken: string | null }) {
  const [period, setPeriod] = useState('current');
  const [showHousehold, setShowHousehold] = useState(false);
  const [version, setVersion] = useState(0);
  const [home, setHome] = useState<HomeResponse | null>(null);
  const [overview, setOverview] = useState<HomeOverview | null>(null);
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [household, setHousehold] = useState<HomeHousehold | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { busy, error: panelError, run } = usePlanActions('home-panels',
    async () => setVersion((current) => current + 1));
  const fold = usePlanActions('home-fold', async () => {
    await client.homeLayout().then(setLayout).catch(() => undefined);
  });

  useEffect(() => {
    if (!live) return;
    let active = true; // a slow answer for an old period must not win
    const requests = showHousehold
      ? client.homeHousehold(period).then((data) => { if (active) setHousehold(data); })
      : Promise.all([client.home(period), client.homeOverview(period), client.homeLayout()]).then(([first, second, third]) => {
        if (!active) return;
        setHome(first);
        setOverview(second);
        setLayout(third);
      });
    requests.then(() => { if (active) setError(null); })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : 'Could not load Home'); });
    return () => { active = false; };
  }, [client, live, period, showHousehold, version]);

  if (!live) {
    return (
      <main className="page" id="main-content">
        <p className="eyebrow">Expense Tracker 2.0</p>
        <h1>Home</h1>
        <p className="muted">Your spending workspace is ready for the next slice.</p>
        <section>
          <h2>No expenses yet</h2>
          <EmptyState message="Connect the web API to load your account and recent activity." />
        </section>
      </main>
    );
  }

  const foldable = (part: string, title: string) => ({
    title,
    folded: layout?.folded.includes(part) ?? false,
    disabled: !csrfToken || fold.busy,
    onFold: (folded: boolean) => {
      if (csrfToken && layout) void fold.run(`${part}:${folded}`, (key) => client.foldHomePart(part, folded, csrfToken, layout.revision, key));
    },
  });

  const inHousehold = overview?.in_household ?? showHousehold;
  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Home</h1>
      <PeriodPicker onChange={setPeriod} />
      {inHousehold && (
        <div className="activity-actions" role="group" aria-label="View">
          <button type="button" aria-pressed={!showHousehold} onClick={() => setShowHousehold(false)}>My data</button>
          <button type="button" aria-pressed={showHousehold} onClick={() => setShowHousehold(true)}>Household</button>
        </div>
      )}
      {error && <ErrorState message={error} />}
      {fold.error && <ErrorState message={fold.error} />}
      {showHousehold
        ? (household ? <HouseholdView data={household} /> : !error && <LoadingState message="Loading household…" />)
        : (!home || !overview || !layout ? !error && <LoadingState message="Loading your overview…" /> : (
          <>
            <p className="muted">{home.period.start} – {home.period.end_exclusive} · your private overview</p>
            <div className="kpi-grid">
              {home.kpis.map((kpi) => (
                <Kpi key={kpi.key} label={kpi.key.replaceAll('_', ' ')}
                  value={kpi.key === 'plan_progress' ? `${Math.round(kpi.value * 100)}%` : fromEur(kpi.value)}
                  note={kpi.key === 'income' ? change(overview.income_eur, overview.previous_income_eur)
                    : kpi.key === 'expenditure' ? change(overview.expenses_eur, overview.previous_expenses_eur) : null} />
              ))}
              <Kpi label="Saved" value={fromEur(overview.saved_eur)} />
              <Kpi label="After goal funding" value={fromEur(overview.after_funding_eur)} />
              <Kpi label="Savings rate" value={`${overview.savings_rate_pct.toFixed(1)}%`} />
              {overview.fixed_costs_eur > 0 && <Kpi label="Fixed costs this year" value={fromEur(overview.fixed_costs_eur)} note={`${overview.bill_count} bills`} />}
              {overview.debt_eur > 0 && <Kpi label="Total debt" value={fromEur(overview.debt_eur)} note={overview.debt_free_date && `Debt-free by ${overview.debt_free_date.slice(0, 7)}`} />}
              {overview.net_worth_eur !== 0 && <Kpi label="Net worth" value={fromEur(overview.net_worth_eur)} />}
            </div>
            <FoldablePart {...foldable('dash_quick_actions', 'Quick actions')}>
              <div className="activity-actions">
                <Link to="/activity">Log expense</Link>
                <Link to="/income">Log income</Link>
                <Link to="/plan">Budgets</Link>
                <Link to="/settings">Open settings</Link>
              </div>
            </FoldablePart>
            <FoldablePart {...foldable('dash_one_tap', 'One-tap logging')}>
              <OneTapSection client={client} csrfToken={csrfToken} onLogged={() => setVersion((current) => current + 1)} />
            </FoldablePart>
            <section>
              <h2>Needs attention</h2>
              {home.attention_items.length === 0 ? <EmptyState message="Nothing needs your attention right now." /> : home.attention_items.map((item) => <p className="state-card" key={`${item.category}-${item.message}`}>{item.message}: {item.category} · {fromEur(item.amount_eur)}</p>)}
            </section>
            {overview.upcoming_bills.length > 0 && (
              <FoldablePart {...foldable('dash_upcoming_bills', 'Upcoming bills')}>
                {overview.upcoming_bills.map((bill) => (
                  <p className="activity-row" key={bill.id}><span>{bill.name}<small className="muted">{` · due ${bill.due}`}</small></span><strong>{fromEur(bill.amount_eur)}</strong></p>
                ))}
              </FoldablePart>
            )}
            <FoldablePart {...foldable('dash_allocation', 'Where your money goes')}>
              <p>{`Received ${fromEur(overview.allocation.received_eur)} − spent ${fromEur(overview.allocation.spent_eur)} − allocated ${fromEur(overview.allocation.allocated_eur)} = unallocated ${fromEur(overview.allocation.unallocated_eur)}`}</p>
              <p className="muted">All time. Received includes loan money. Allocated is savings, term deposits and holdings.</p>
              <h3>This month&apos;s plan</h3>
              <p>{`Budgets ${fromEur(overview.month_plan.budgets_eur)}, ${fromEur(overview.month_plan.spent_eur)} spent · bills still to pay ${fromEur(overview.month_plan.reserve_eur)} (${overview.month_plan.unpaid_bills})`}</p>
              {overview.fun_money.allowance_eur > 0 && (
                <p>{`Fun money ${fromEur(overview.fun_money.spent_eur)} of ${fromEur(overview.fun_money.allowance_eur)}`}
                  {overview.fun_money.bonus_eur > 0 && ` · incl. +${fromEur(overview.fun_money.bonus_eur)} milestone bonus`}</p>
              )}
              <p className="muted">Budgets, bills and fun money are plans. They do not change the unallocated balance.</p>
            </FoldablePart>
            <FoldablePart {...foldable('dash_recent', 'Recent activity')}>
              {home.recent_activity.length === 0 ? <EmptyState message="No expenses in this period." /> : home.recent_activity.map((item) => <p className="activity-row" key={item.id}><span>{item.description || item.category}</span><strong>{fromEur(item.amount_eur)}</strong></p>)}
            </FoldablePart>
            <section aria-label="Local intelligence">
              <h2>Local intelligence</h2>
              <p>{overview.intelligence}</p>
              <div className="activity-actions">
                <Link to="/insights">Forecast and insights</Link>
                <Link to="/settings">AI and model settings</Link>
              </div>
            </section>
            <section aria-label="Ask your data">
              <h2>Ask your data</h2>
              <div className="activity-actions">
                {ASK_STARTERS.map((question) => <Link key={question} to={`/ask?ask=${encodeURIComponent(question)}`}>{question}</Link>)}
              </div>
            </section>
            <section aria-label="Saved charts">
              <h2>Saved charts</h2>
              {panelError && <ErrorState message={panelError} />}
              {overview.panels.length === 0 && <p className="muted">No saved charts yet. <Link to="/ask">Ask for a chart</Link> and save it here.</p>}
              {overview.panels.map((panel, index) => {
                const act = (request: (token: string, key: string) => Promise<{ message: string | null }>) => {
                  if (csrfToken) void run(`panel:${panel.id}`, (key) => request(csrfToken, key));
                };
                const locked = !csrfToken || busy;
                return (
                  <FoldablePart key={panel.id} card {...foldable(`custom_${panel.id}`, panel.title)}>
                    <ChartView title={panel.title} type={panel.visualization} rows={panel.rows} />
                    <div className="activity-actions">
                      <button type="button" aria-label={`Move ${panel.title} up`} disabled={locked || index === 0}
                        onClick={() => act((token, key) => client.moveHomePanel(panel.id, 'up', token, overview.panels_revision, key))}>Up</button>
                      <button type="button" aria-label={`Move ${panel.title} down`} disabled={locked || index === overview.panels.length - 1}
                        onClick={() => act((token, key) => client.moveHomePanel(panel.id, 'down', token, overview.panels_revision, key))}>Down</button>
                      <button type="button" aria-label={`Remove ${panel.title}`} disabled={locked}
                        onClick={() => act((token, key) => client.deleteHomePanel(panel.id, token, overview.panels_revision, key))}>Remove</button>
                    </div>
                  </FoldablePart>
                );
              })}
            </section>
            <HomeCharts key={`${period}:${version}`} client={client} period={period} />
          </>
        ))}
    </main>
  );
}
