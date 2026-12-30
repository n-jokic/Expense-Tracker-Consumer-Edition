import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { ChevronDown, ChevronRight, ArrowDownLeft, ArrowUpRight, PiggyBank, Wallet } from 'lucide-react';
import { DonutChart } from '../components/charts';
import type { ApiClient, HomeHousehold, HomeLayout, HomeOverview, HomeResponse, PlanBudgetsResponse } from '../api/client';
import { CashFlowChart } from './CashFlowChart';
import { ChartView } from './ChartView';
import { HomeCharts } from './HomeCharts';
import { Metric } from './Metric';
import { OneTapSection } from './OneTapSection';
import { PeriodPicker } from './PeriodPicker';
import { todayIso, usePlanActions } from './planActions';
import { fromEur } from './money';
import { coveredDates } from './period';

const ASK_STARTERS = [
  'How much did I spend this month?',
  'Where does my money go?',
  'Can I afford a big purchase?',
];

function change(current: number, previous: number): string | null {
  if (previous <= 0) return null;
  const percent = Number(((current - previous) / previous * 100).toFixed(1));
  return `${percent >= 0 ? '+' : ''}${percent}% vs previous period`;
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
  const Icon = folded ? ChevronRight : ChevronDown;
  return (
    <section aria-label={title} className="panel">
      <div className="foldable-title">
        <Heading>{title}</Heading>
        <button type="button" className="icon-button" aria-expanded={!folded} aria-label={`${folded ? 'Show' : 'Fold'} ${title}`}
          disabled={disabled} onClick={() => onFold(!folded)}><Icon size={18} aria-hidden="true" /></button>
      </div>
      {!folded && children}
    </section>
  );
}

/** The budget of this month minus the spending that counts against it, the same
 * number as "Budget remaining" on Plan. Money without a goal is not "left to
 * spend", so it has its own number (Unallocated). `budgets` tells which budget
 * it is, and all spending of the month; null if it could not be loaded. */
function LeftToSpend({ plan, budgets }: { plan: HomeOverview['month_plan']; budgets: PlanBudgetsResponse | null }) {
  const today = todayIso();
  const [year, month, day] = today.split('-').map(Number);
  const lastDay = new Date(year, month, 0).getDate();
  const left = plan.budgets_eur - plan.spent_eur;
  const used = plan.budgets_eur > 0 ? Math.round(plan.spent_eur / plan.budgets_eur * 100) : 0;
  const spent = plan.budgets_eur > 0
    ? `${fromEur(plan.spent_eur)} of ${fromEur(plan.budgets_eur)} spent${budgets && budgets.overall_budget_eur <= 0 ? ' in budgeted categories' : ''}`
    : budgets && `${fromEur(budgets.month_spent_eur)} spent this month`;
  return (
    <section className="panel left-to-spend" aria-label="Left to spend this month">
      <div>
        <h2>{left < 0 && plan.budgets_eur > 0 ? 'Over budget this month' : 'Left to spend this month'}</h2>
        {plan.budgets_eur > 0 ? (
          <>
            <strong className="hero-value">{fromEur(Math.abs(left))}</strong>
            <p className="muted">{left > 0 ? `${fromEur(left / (lastDay - day + 1))} a day until day ${lastDay}` : 'Nothing is left of the budget'}</p>
          </>
        ) : <p className="muted">No budget for this month. <Link to="/plan#add-budget">Set a budget</Link> to see this number.</p>}
        <p className="muted">{spent && `${spent} · `}{`bills still to pay ${fromEur(plan.reserve_eur)} (${plan.unpaid_bills})`}</p>
      </div>
      {plan.budgets_eur > 0 && (
        <svg role="img" aria-label={`${used}% of the budget is spent`} viewBox="0 0 120 120" width="120" height="120">
          <circle className="ring-track" cx="60" cy="60" r="50" />
          <circle className={left < 0 ? 'ring-value ring-over' : 'ring-value'} cx="60" cy="60" r="50" pathLength={100}
            strokeDasharray={`${Math.max(0, Math.min(used, 100))} 100`} transform="rotate(-90 60 60)" />
          <text x="60" y="68" textAnchor="middle">{used}%</text>
        </svg>
      )}
    </section>
  );
}

function HouseholdView({ data }: { data: HomeHousehold }) {
  return (
    <>
      <div className="kpi-grid">
        <Metric label="Household spending" value={fromEur(data.spending_eur)} />
        <Metric label="Members" value={String(data.member_count)} />
        <Metric label="Top category" value={data.category_totals[0]?.category ?? '—'} />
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

// The period applies to every number except the ones that describe today:
// bills, allocation, this month's plan, the six months, fun money, debt and
// net worth. Those have a label with their own time.
export function HomePage({ client, live, csrfToken }: { client: ApiClient; live: boolean; csrfToken: string | null }) {
  const [period, setPeriod] = useState('current');
  const [showHousehold, setShowHousehold] = useState(false);
  const [version, setVersion] = useState(0);
  const [home, setHome] = useState<HomeResponse | null>(null);
  const [overview, setOverview] = useState<HomeOverview | null>(null);
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [household, setHousehold] = useState<HomeHousehold | null>(null);
  const [budgets, setBudgets] = useState<PlanBudgetsResponse | null>(null);
  // The period that the numbers on screen were loaded for, per view.
  const [loaded, setLoaded] = useState({ personal: '', household: '' });
  const [error, setError] = useState<string | null>(null);
  const { busy, error: panelError, run } = usePlanActions('home-panels',
    async () => setVersion((current) => current + 1));
  const fold = usePlanActions('home-fold', async () => {
    await client.homeLayout().then(setLayout).catch(() => undefined);
  });

  useEffect(() => {
    if (!live) return;
    let active = true; // a slow answer for an old period must not win
    setError(null);
    const requests = showHousehold
      ? client.homeHousehold(period).then((data) => {
        if (!active) return;
        setHousehold(data);
        setLoaded((current) => ({ ...current, household: period }));
      })
      : Promise.all([
        client.home(period), client.homeOverview(period), client.homeLayout(),
        client.planBudgets().catch(() => null), // it only makes the budget text more exact
      ]).then(([first, second, third, fourth]) => {
        if (!active) return;
        setHome(first);
        setOverview(second);
        setLayout(third);
        setBudgets(fourth);
        setLoaded((current) => ({ ...current, personal: period }));
      });
    requests.catch((reason) => {
      if (!active) return;
      setError(reason instanceof Error ? reason.message : 'Could not load Home');
      if (showHousehold) setHousehold(null); // the user may have left the household
    });
    return () => { active = false; };
  }, [client, live, period, showHousehold, version]);

  if (!live) {
    return (
      <main className="page" id="main-content">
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

  // Until a new period is loaded, the old numbers stay with their own dates.
  const covered = showHousehold ? household?.period : overview?.period;
  const waiting = loaded[showHousehold ? 'household' : 'personal'] !== period;
  const inHousehold = overview?.in_household ?? showHousehold;
  return (
    <main className="page home-page" id="main-content">
      <header className="page-head">
        <h1>Home</h1>
        {inHousehold && (
          <div className="segmented" role="group" aria-label="View">
            <button type="button" aria-pressed={!showHousehold} onClick={() => setShowHousehold(false)}>My data</button>
            <button type="button" aria-pressed={showHousehold} onClick={() => setShowHousehold(true)}>Household</button>
          </div>
        )}
        <PeriodPicker onChange={setPeriod} />
      </header>
      {error && <ErrorState message={error} />}
      {fold.error && <ErrorState message={fold.error} />}
      {covered && (
        <p className="muted period-dates" role="status">
          {coveredDates(covered)}{waiting && (error ? ' · The chosen period could not be loaded.' : ' · Loading the chosen period…')}
        </p>
      )}
      {showHousehold
        ? (household ? <HouseholdView data={household} /> : !error && <LoadingState message="Loading household…" />)
        : (!home || !overview || !layout ? !error && <LoadingState message="Loading your overview…" /> : (
          <>
            {home.attention_items.length > 0 && (
              <section className="notice" aria-label="Needs attention">
                {home.attention_items.map((item) => <p key={`${item.category}-${item.message}`}>{item.message}: {item.category} · {fromEur(item.amount_eur)}</p>)}
              </section>
            )}
            <div className="kpi-grid metric-strip">
              <Metric icon={ArrowDownLeft} label="Income" value={fromEur(overview.income_eur)} note={change(overview.income_eur, overview.previous_income_eur) ?? 'Selected period'} />
              <Metric icon={ArrowUpRight} label="Spending" value={fromEur(overview.expenses_eur)} note={change(overview.expenses_eur, overview.previous_expenses_eur)} />
              <Metric icon={PiggyBank} label="Saved" value={fromEur(overview.saved_eur)} note={overview.income_eur > 0 ? `${overview.savings_rate_pct.toFixed(1)}% of income` : 'No income recorded'} />
              <Metric icon={Wallet} label="Unallocated" value={fromEur(overview.allocation.unallocated_eur)} note="All time · no assigned goal" />
            </div>
            <HomeCharts key={`${loaded.personal}:${version}`} client={client} period={loaded.personal}
              cashFlow={<CashFlowChart client={client} version={version} />}
              monthPlan={<LeftToSpend plan={overview.month_plan} budgets={budgets} />} />
            {(overview.net_worth_eur !== 0 || overview.debt_eur > 0) && (
              <div className="kpi-grid">
                <Metric label="Net worth" value={fromEur(overview.net_worth_eur)} note={overview.allocation.unallocated_eur < 0 ? 'Today · lowered by negative unallocated cash' : 'Today'} />
                {overview.debt_eur > 0 && <Metric label="Total debt" value={fromEur(overview.debt_eur)} note={overview.debt_free_date ? `Today · debt-free by ${overview.debt_free_date.slice(0, 7)}` : 'Today'} />}
              </div>
            )}
            <div className="panel-grid">
              <div className="stack">
                <FoldablePart {...foldable('dash_recent', 'Recent activity')}>
                  {home.recent_activity.length === 0 ? <EmptyState message="No expenses in this period." /> : home.recent_activity.slice(0, 6).map((item) => (
                    <p className="activity-row" key={item.id}><span>{item.description || item.category}<small className="muted">{` · ${item.date}`}</small></span><strong>{fromEur(item.amount_eur)}</strong></p>
                  ))}
                  <Link to="/activity">See all expenses</Link>
                </FoldablePart>
                <FoldablePart {...foldable('dash_one_tap', 'One-tap logging')}>
                  <OneTapSection client={client} csrfToken={csrfToken} onLogged={() => setVersion((current) => current + 1)} />
                </FoldablePart>
                <section className="panel" aria-label="Local intelligence">
                  <h2>Local intelligence</h2>
                  <p>{overview.intelligence}</p>
                  <div className="link-list">
                    <Link to="/insights">Forecast and insights</Link>
                    <Link to="/settings#ai">AI and model settings</Link>
                  </div>
                </section>
              </div>
              <div className="stack">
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
                  <p className="activity-row"><span>Left after spending and saving<small className="muted">{` · ${coveredDates(overview.period)}`}</small></span><strong>{fromEur(overview.after_funding_eur)}</strong></p>
                  {overview.fixed_costs_eur > 0 && <p className="activity-row"><span>Fixed costs this year<small className="muted">{` · ${overview.bill_count} bills`}</small></span><strong>{fromEur(overview.fixed_costs_eur)}</strong></p>}
                  {overview.fun_money.allowance_eur > 0 && (
                    <p>{`Fun money this month ${fromEur(overview.fun_money.spent_eur)} of ${fromEur(overview.fun_money.allowance_eur)}`}
                      {overview.fun_money.bonus_eur > 0 && ` · incl. +${fromEur(overview.fun_money.bonus_eur)} milestone bonus`}</p>
                  )}
                </FoldablePart>
                <section className="panel" aria-label="Ask your data">
                  <h2>Ask your data</h2>
                  <div className="link-list">
                    {ASK_STARTERS.map((question) => <Link key={question} to={`/ask?ask=${encodeURIComponent(question)}`}>{question}</Link>)}
                  </div>
                </section>
              </div>
            </div>
            <section aria-label="Saved charts">
              <h2>Saved charts</h2>
              {overview.panels.length > 0 && <p className="muted">{coveredDates(overview.period)}</p>}
              {panelError && <ErrorState message={panelError} />}
              {overview.panels.length === 0 && <p className="muted">No saved charts yet. <Link to="/ask">Ask for a chart</Link> and save it here.</p>}
              <div className="panel-grid">{overview.panels.map((panel, index) => {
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
              })}</div>
            </section>
          </>
        ))}
    </main>
  );
}
