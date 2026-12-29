import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react';
import { BrowserRouter, Link, NavLink, Route, Routes, useLocation, useNavigationType } from 'react-router-dom';
import { CalendarDays, ChartNoAxesCombined, Home, Plus, Settings, Sparkles, WalletCards } from 'lucide-react';
import { EmptyState } from '../components/States';
import { LoadingState, ErrorState } from '../components/States';
import { createApiClient, type ActivityExpenses, type AskMessage, type Dashboard, type DashboardDataResponse, type DashboardDraftResponse, type DashboardPanel, type Session } from '../api/client';
import '../styles.css';
import './overview.css';
import { TravelPage } from './TravelPage';
import { LiveActivityPage } from './LiveActivityPage';
import { ImportPage } from './ImportPage';
import { IncomePage } from './IncomePage';
import { PlanPage } from './PlanPage';
import { InsightsPage } from './InsightsPage';
import { AskPage } from './AskPage';
import { HomePage } from './HomePage';
import { WealthPage } from './WealthPage';
import { HouseholdPage } from './HouseholdPage';
import { SettingsPage } from './SettingsPage';
import { AuditLogPage } from './AuditLogPage';
import { RewardsPage } from './RewardsPage';
import { CreateAccountPage } from './CreateAccountPage';
import { SetupPage } from './SetupPage';
import { fromEur, setDisplayCurrency, useDisplayCurrency } from './money';
import { coveredDates } from './period';

function Brand() {
  return (
    <div className="brand">
      <svg aria-hidden="true" width="30" height="30" viewBox="0 0 32 32">
        <rect width="32" height="32" rx="9" fill="var(--brand)" />
        <path d="M8 22v-5m8 5V12m8 10V7" stroke="#27170d" strokeWidth="3.5" strokeLinecap="round" />
      </svg>
      Expense Tracker
    </div>
  );
}

// The menu: a section with several pages shows them in a second row. The last
// one, Settings, is at the right.
const sections = [
  { label: 'Home', icon: Home, pages: [{ path: '/', label: 'Home' }] },
  { label: 'Activity', icon: WalletCards, pages: [
    { path: '/activity', label: 'Expenses' }, { path: '/income', label: 'Income' }, { path: '/import', label: 'Import' }] },
  { label: 'Plan', icon: CalendarDays, pages: [{ path: '/plan', label: 'Overview' }, { path: '/travel', label: 'Travel' }] },
  { label: 'Wealth', icon: ChartNoAxesCombined, pages: [{ path: '/wealth', label: 'Wealth' }] },
  { label: 'Insights', icon: Sparkles, pages: [
    { path: '/insights', label: 'Overview' }, { path: '/ask', label: 'Ask' }, { path: '/dashboards', label: 'Dashboards' }] },
  { label: 'Settings', icon: Settings, pages: [
    { path: '/settings', label: 'General' }, { path: '/household', label: 'Household' },
    { path: '/rewards', label: 'Rewards' }, { path: '/audit-log', label: 'Audit log' }] },
];

function Navigation({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const current = sections.find((section) => section.pages.some((page) => page.path === pathname));
  const menuLink = ({ label, icon: Icon, pages }: typeof sections[number]) => (
    <Link className="nav-link" to={pages[0].path} key={label}
      aria-current={current?.label !== label ? undefined : pathname === pages[0].path ? 'page' : 'true'}>
      <Icon size={17} aria-hidden="true" />
      <span data-label={label}>{label}</span>
    </Link>
  );
  return (
    <nav className="navigation" aria-label="Primary navigation">
      <div className="topbar">
        <Brand />
        {sections.slice(0, -1).map(menuLink)}
        <div className="nav-end">
          {pathname !== '/activity' && <Link className="nav-add" to="/activity" state={{ addExpense: true }}><Plus size={17} aria-hidden="true" />Add expense</Link>}
          {menuLink(sections[sections.length - 1])}
        </div>
      </div>
      {current && current.pages.length > 1 && (
        <div className="subnav">
          {current.pages.map(({ path, label }) => <NavLink to={path} key={path}>{label}</NavLink>)}
          {current.label === 'Settings' && children}
        </div>
      )}
    </nav>
  );
}

function PlaceholderPage({ label }: { label: string }) {
  return (
    <main className="page" id="main-content">
      <h1>{label}</h1>
      <EmptyState message={`${label} is ready for the next feature slice.`} />
    </main>
  );
}

function LiveActivityRoute({ client, csrfToken }: { client: ReturnType<typeof createApiClient>; csrfToken: string | null }) {
  const { state } = useLocation();
  // The browser keeps the state of the link: a refresh, Back and Forward are 'POP'.
  const adding = useNavigationType() === 'PUSH' && Boolean(state?.addExpense);
  return <LiveActivityPage client={client} live csrfToken={csrfToken} focusEntry={adding} />;
}

function ActivityPage({ client, live }: { client: ReturnType<typeof createApiClient>; live: boolean }) {
  const [activity, setActivity] = useState<ActivityExpenses | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.activityExpenses().then(setActivity).catch((reason) => setError(reason instanceof Error ? reason.message : 'Could not load Activity'));
  }, [client, live]);

  if (!live) return <PlaceholderPage label="Activity" />;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!activity) return <main className="page" id="main-content"><LoadingState message="Loading activity…" /></main>;
  return (
    <main className="page" id="main-content">
      <h1>Activity</h1>
      <p className="muted">{coveredDates(activity.period)} · {fromEur(activity.total_eur)} spent</p>
      {activity.expenses.length === 0 ? <EmptyState message="No expenses in this period." /> : (
        <div aria-label="Expense list">
          {activity.expenses.map((expense) => (
            <p className="activity-row" key={expense.id}><span>{expense.description || expense.category}<small className="muted">{` · ${expense.date}`}</small></span><strong>{fromEur(expense.amount_eur)}</strong></p>
          ))}
        </div>
      )}
    </main>
  );
}

function LoginPage({ onLogin, onCreateAccount }: { onLogin: (username: string, password: string) => Promise<void>; onCreateAccount: (() => void) | null }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try { await onLogin(username, password); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not sign in'); }
    finally { setBusy(false); }
  }

  return (
    <main className="page sign-in" id="main-content">
      <Brand />
      <h1>Sign in</h1>
      <p className="muted">Use your local profile on this computer.</p>
      <form className="state-card login-form" onSubmit={submit}>
        <label>Username<input value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" /></label>
        <label>Password<input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" /></label>
        {error && <p className="form-error" role="alert">{error}</p>}
        <button type="submit" disabled={busy || !username || !password}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
      {onCreateAccount && <p><button type="button" onClick={onCreateAccount}>Create account</button></p>}
    </main>
  );
}

function DashboardsPage({ client, csrfToken, live }: { client: ReturnType<typeof createApiClient>; csrfToken: string | null; live: boolean }) {
  const [dashboards, setDashboards] = useState<Dashboard[]>([]);
  const [panelData, setPanelData] = useState<Record<string, DashboardDataResponse>>({});
  const [name, setName] = useState('');
  const [instruction, setInstruction] = useState('');
  const [draft, setDraft] = useState<DashboardDraftResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.dashboards().then(setDashboards).catch((reason) => setError(reason instanceof Error ? reason.message : 'Could not load dashboards'));
  }, [client, live]);

  async function loadDashboardData(dashboard: Dashboard) {
    if (!live) return;
    try {
      const data = await client.dashboardData(dashboard.id);
      setPanelData((current) => ({ ...current, [dashboard.id]: data }));
      setError(null);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not load dashboard data'); }
  }

  async function previewDraft() {
    if (!live || !csrfToken || !instruction.trim()) return;
    try {
      const current = dashboards[0]?.definition_json ?? { schema_version: 1, panels: [] };
      setDraft(await client.dashboardDraft(instruction.trim(), current, csrfToken));
      setError(null);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not prepare dashboard draft'); }
  }

  async function applyDraft(dashboard: Dashboard) {
    if (!live || !csrfToken || !draft?.definition_json) return;
    try {
      const updated = await client.updateDashboard(dashboard.id, {
        definition_json: draft.definition_json,
      }, csrfToken, dashboard.revision);
      setDashboards((current) => current.map((item) => item.id === updated.id ? updated : item));
      setDraft(null);
      setInstruction('');
      setError(null);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not apply dashboard draft'); }
  }

  async function createDashboard() {
    if (!live || !csrfToken || !name.trim()) return;
    try {
      const dashboard = await client.createDashboard({
        name: name.trim(), scope: 'PERSONAL', definition_json: { schema_version: 1, panels: [] },
        definition_version: 1, is_default: false,
      }, csrfToken);
      setDashboards((current) => [...current, dashboard]);
      setName('');
      setError(null);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not create dashboard'); }
  }

  async function addSpendingPanel(dashboard: Dashboard) {
    if (!live || !csrfToken) return;
    const panel: DashboardPanel = {
      id: crypto.randomUUID(),
      title: 'Spending by month', visualization: 'Line', format: 'CURRENCY',
      query: {
        dataset: 'EXPENSES', metric: 'expense.total', dimensions: ['month'], filters: [],
        period: { mode: 'DASHBOARD' }, comparison: 'NONE', sort: [], limit: 100,
      },
    };
    try {
      const updated = await client.updateDashboard(dashboard.id, {
        definition_json: { ...dashboard.definition_json, panels: [...dashboard.definition_json.panels, panel] },
      }, csrfToken, dashboard.revision);
      setDashboards((current) => current.map((item) => item.id === updated.id ? updated : item));
      await loadDashboardData(updated);
      setError(null);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not update dashboard'); }
  }

  return (
    <main className="page" id="main-content">
      <h1>Dashboards</h1>
      <p className="muted">Build boards manually; every panel definition stays semantic and non-SQL.</p>
      <section className="dashboard-create" aria-label="Create dashboard">
        <label htmlFor="dashboard-name">Dashboard name</label>
        <div className="inline-form">
          <input id="dashboard-name" value={name} onChange={(event) => setName(event.target.value)} maxLength={120} />
          <button type="button" onClick={() => void createDashboard()} disabled={!live || !csrfToken || !name.trim()}>Create</button>
        </div>
      </section>
      <section className="dashboard-create" aria-label="Draft a dashboard">
        <label htmlFor="dashboard-instruction">Describe a dashboard</label>
        <div className="inline-form">
          <input id="dashboard-instruction" value={instruction} onChange={(event) => setInstruction(event.target.value)} maxLength={4000} placeholder="Show my spending by month" />
          <button type="button" onClick={() => void previewDraft()} disabled={!live || !csrfToken || !instruction.trim()}>Preview draft</button>
        </div>
        {draft && <div className="state-card draft-preview">
          <strong>{draft.status === 'READY' ? 'Draft ready for review' : 'Clarification needed'}</strong>
          <p>{draft.explanation}</p>
          {draft.question && <p className="muted">{draft.question}</p>}
          {draft.warnings.map((warning) => <p className="muted" key={warning}>{warning}</p>)}
          {draft.status === 'READY' && dashboards[0] && <button type="button" onClick={() => void applyDraft(dashboards[0])} disabled={!live || !csrfToken}>Apply to {dashboards[0].name}</button>}
        </div>}
      </section>
      {error && <ErrorState message={error} />}
      {dashboards.length === 0 && !error ? <EmptyState message="No dashboards yet. Create one to get started." /> : (
        <div className="dashboard-list">
          {dashboards.map((dashboard) => (
            <article className="state-card" key={dashboard.id}>
              <h2>{dashboard.name}</h2>
              <p className="muted">{dashboard.scope === 'HOUSEHOLD' ? 'Household' : 'Personal'} · Revision {dashboard.revision}</p>
              <p className="muted">{dashboard.definition_json.panels.length} panel(s)</p>
              <button type="button" onClick={() => void addSpendingPanel(dashboard)} disabled={!live || !csrfToken}>Add spending panel</button>
              <button type="button" onClick={() => void loadDashboardData(dashboard)} disabled={!live}>Load data</button>
              {panelData[dashboard.id]?.panels.map((panel) => (
                <section key={panel.panel_id} className="dashboard-panel">
                  <h3>{panel.title}</h3>
                  {panel.rows.length === 0 ? <EmptyState message="No rows for this panel." /> : (
                    <div className="table-scroll">
                      <table>
                        <thead><tr>{Object.keys(panel.rows[0]).map((key) => <th scope="col" key={key}>{key}</th>)}</tr></thead>
                        <tbody>{panel.rows.map((row, index) => <tr key={index}>{Object.entries(row).map(([key, value]) => <td key={key}>{typeof value === 'number' ? value.toFixed(2) : String(value ?? '—')}</td>)}</tr>)}</tbody>
                      </table>
                    </div>
                  )}
                </section>
              ))}
            </article>
          ))}
        </div>
      )}
    </main>
  );
}

function DesktopShell({ client, csrfToken, live, onSignedOut = () => {} }: { client: ReturnType<typeof createApiClient>; csrfToken: string | null; live: boolean; onSignedOut?: () => void }) {
  const [signOutError, setSignOutError] = useState<string | null>(null);
  const [chat, setChat] = useState<AskMessage[]>([]);
  // The pages wait for the display currency, so no amount changes on screen.
  // If it cannot be read, amounts are shown in EUR, as they are stored.
  const [currencyReady, setCurrencyReady] = useState(!live);
  // A save in Settings can end after the user has opened another page.
  useDisplayCurrency();

  useEffect(() => {
    if (!live) return;
    client.bootstrap()
      .then(({ settings, rates }) => setDisplayCurrency(settings.default_currency, rates))
      .catch(() => setDisplayCurrency('EUR', {}))
      .finally(() => setCurrencyReady(true));
  }, [client, live]);

  async function signOut() {
    if (!csrfToken) return;
    try {
      await client.logout(csrfToken);
      onSignedOut();
    } catch (reason) {
      // The session has already ended, for example by its time limit.
      if ((reason as { status?: number }).status === 401) onSignedOut();
      else setSignOutError(reason instanceof Error ? reason.message : 'Could not sign out');
    }
  }

  return (
    <BrowserRouter>
      <div className="app-shell">
        <a className="skip-link" href="#main-content">Skip to main content</a>
        <Navigation>
          {live && <button type="button" onClick={() => void signOut()} disabled={!csrfToken}>Sign out</button>}
          {signOutError && <p className="form-error" role="alert">{signOutError}</p>}
        </Navigation>
        {!currencyReady ? <main className="page" id="main-content"><LoadingState message="Loading your display currency…" /></main> : <Routes>
          <Route path="/" element={<HomePage client={client} live={live} csrfToken={csrfToken} />} />
          {sections.slice(1).flatMap((section) => section.pages).map(({ path, label }) => (
            <Route key={path} path={path} element={path === '/dashboards' ? <DashboardsPage client={client} csrfToken={csrfToken} live={live} /> : path === '/activity' ? (live ? <LiveActivityRoute client={client} csrfToken={csrfToken} /> : <ActivityPage client={client} live={live} />) : path === '/income' ? <IncomePage client={client} live={live} csrfToken={csrfToken} /> : path === '/import' ? (live ? <ImportPage client={client} csrfToken={csrfToken} live /> : <PlaceholderPage label="Import" />) : path === '/travel' ? <TravelPage client={client} live={live} csrfToken={csrfToken} /> : path === '/plan' ? <PlanPage client={client} live={live} csrfToken={csrfToken} /> : path === '/insights' ? <InsightsPage client={client} live={live} csrfToken={csrfToken} /> : path === '/ask' ? <AskPage client={client} csrfToken={csrfToken} live={live} chat={chat} onChat={setChat} /> : path === '/wealth' ? <WealthPage client={client} live={live} csrfToken={csrfToken} /> : path === '/household' ? <HouseholdPage client={client} live={live} csrfToken={csrfToken} /> : path === '/settings' ? <SettingsPage client={client} live={live} onAccountDeleted={onSignedOut} /> : path === '/audit-log' ? <AuditLogPage client={client} live={live} /> : path === '/rewards' ? <RewardsPage client={client} live={live} csrfToken={csrfToken} /> : <PlaceholderPage label={label} />} />
          ))}
          <Route path="*" element={<PlaceholderPage label="Page not found" />} />
        </Routes>}
      </div>
    </BrowserRouter>
  );
}

function AuthenticatedApp() {
  const client = useMemo(() => createApiClient(), []);
  const [session, setSession] = useState<Session | null>(null);
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [setupLater, setSetupLater] = useState(false);

  useEffect(() => {
    let active = true;
    const startupSecret = new URLSearchParams(window.location.hash.slice(1)).get('startup_secret');
    (async () => {
      if (startupSecret) {
        await client.exchangeStartupSecret(startupSecret);
        window.sessionStorage.setItem('expense-tracker-native-session', '1');
        window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
      }
      const current = await client.session();
      if (active) { setSession(current); setCsrfToken(current.csrf_token ?? null); }
    })().catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : 'Could not open desktop session'); });
    return () => { active = false; };
  }, [client]);

  if (error) return <ErrorState message={error} />;
  if (!session) return <LoadingState message="Opening desktop session…" />;
  if (!session.authenticated) {
    const login = async (username: string, password: string) => {
      const result = await client.login(username, password);
      setSession({ ...session, authenticated: true, user: result.user, csrf_token: result.csrf_token, setup_complete: result.setup_complete });
      setCsrfToken(result.csrf_token);
      setCreating(false);
      setSetupLater(false);
    };
    return creating
      ? <CreateAccountPage client={client} onLogin={login} onSignIn={() => setCreating(false)} />
      : <LoginPage onLogin={login} onCreateAccount={session.registration_enabled ? () => setCreating(true) : null} />;
  }
  // Only offered: the app also works while the setup is unfinished.
  if (session.setup_complete === false && csrfToken && !setupLater) {
    return <SetupPage client={client} csrfToken={csrfToken} displayName={String(session.user?.display_name ?? '')}
                      onFinished={() => setSession({ ...session, setup_complete: true })} onLater={() => setSetupLater(true)} />;
  }
  return <DesktopShell client={client} csrfToken={csrfToken} live onSignedOut={() => {
    setSession({ ...session, authenticated: false, user: null, csrf_token: null });
    setCsrfToken(null);
  }} />;
}

function App() {
  const nativeStartup = window.location.hash.includes('startup_secret=')
    || window.sessionStorage.getItem('expense-tracker-native-session') === '1';
  return nativeStartup ? <AuthenticatedApp /> : <DesktopShell client={createApiClient()} csrfToken={null} live={false} />;
}

export default App;
