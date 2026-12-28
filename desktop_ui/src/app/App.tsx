import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom';
import {
  Banknote, CalendarDays, ChartNoAxesCombined, CircleDollarSign, FileUp, History, Home,
  LayoutDashboard, MessageCircle, Settings, Sparkles, Trophy, Users, WalletCards,
} from 'lucide-react';
import { EmptyState } from '../components/States';
import { LoadingState, ErrorState } from '../components/States';
import { createApiClient, type ActivityExpenses, type Dashboard, type DashboardDataResponse, type DashboardDraftResponse, type DashboardPanel, type HomeResponse, type Session } from '../api/client';
import { TravelPage } from './TravelPage';
import { LiveActivityPage } from './LiveActivityPage';
import { ImportPage } from './ImportPage';
import { IncomePage } from './IncomePage';
import { PlanPage } from './PlanPage';
import { InsightsPage } from './InsightsPage';
import { AskPage } from './AskPage';
import { HomeCharts } from './HomeCharts';
import { WealthPage } from './WealthPage';
import { HouseholdPage } from './HouseholdPage';
import { SettingsPage } from './SettingsPage';
import { AuditLogPage } from './AuditLogPage';
import { RewardsPage } from './RewardsPage';
import { CreateAccountPage } from './CreateAccountPage';
import { SetupPage } from './SetupPage';
import '../styles.css';

const navItems = [
  { path: '/', label: 'Home', icon: Home },
  { path: '/activity', label: 'Activity', icon: WalletCards },
  { path: '/income', label: 'Income', icon: Banknote },
  { path: '/import', label: 'Import', icon: FileUp },
  { path: '/plan', label: 'Plan', icon: CalendarDays },
  { path: '/travel', label: 'Travel', icon: CircleDollarSign },
  { path: '/wealth', label: 'Wealth', icon: ChartNoAxesCombined },
  { path: '/insights', label: 'Insights', icon: Sparkles },
  { path: '/ask', label: 'Ask', icon: MessageCircle },
  { path: '/rewards', label: 'Rewards', icon: Trophy },
  { path: '/dashboards', label: 'Dashboards', icon: LayoutDashboard },
  { path: '/household', label: 'Household', icon: Users },
  { path: '/settings', label: 'Settings', icon: Settings },
  { path: '/audit-log', label: 'Audit log', icon: History },
] as const;

function HomePage({ client, live }: { client: ReturnType<typeof createApiClient>; live: boolean }) {
  const [home, setHome] = useState<HomeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.home().then(setHome).catch((reason) => setError(reason instanceof Error ? reason.message : 'Could not load Home'));
  }, [client, live]);

  if (live && error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (live && !home) return <main className="page" id="main-content"><LoadingState message="Loading your overview…" /></main>;
  if (live && home) {
    return (
      <main className="page" id="main-content">
        <p className="eyebrow">Expense Tracker 2.0</p>
        <h1>Home</h1>
        <p className="muted">{home.period.start} – {home.period.end_exclusive} · your private overview</p>
        <div className="kpi-grid">
          {home.kpis.map((kpi) => (
            <section className="state-card" key={kpi.key}>
              <p className="muted">{kpi.key.replaceAll('_', ' ')}</p>
              <strong className="kpi-value">{kpi.key === 'plan_progress' ? `${Math.round(kpi.value * 100)}%` : `€${kpi.value.toFixed(2)}`}</strong>
            </section>
          ))}
        </div>
        <section>
          <h2>Needs attention</h2>
          {home.attention_items.length === 0 ? <EmptyState message="Nothing needs your attention right now." /> : home.attention_items.map((item) => <p className="state-card" key={`${item.category}-${item.message}`}>{item.message}: {item.category} · €{item.amount_eur.toFixed(2)}</p>)}
        </section>
        <section>
          <h2>Recent activity</h2>
          {home.recent_activity.length === 0 ? <EmptyState message="No expenses in this period." /> : home.recent_activity.map((item) => <p className="activity-row" key={item.id}><span>{item.description || item.category}</span><strong>€{item.amount_eur.toFixed(2)}</strong></p>)}
        </section>
        <HomeCharts client={client} />
      </main>
    );
  }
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

function PlaceholderPage({ label }: { label: string }) {
  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>{label}</h1>
      <EmptyState message={`${label} is ready for the next feature slice.`} />
    </main>
  );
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
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Activity</h1>
      <p className="muted">{activity.period.start} – {activity.period.end_exclusive} · €{activity.total_eur.toFixed(2)} spent</p>
      {activity.expenses.length === 0 ? <EmptyState message="No expenses in this period." /> : (
        <div aria-label="Expense list">
          {activity.expenses.map((expense) => (
            <p className="activity-row" key={expense.id}><span>{expense.description || expense.category}<small className="muted">{` · ${expense.date}`}</small></span><strong>€{expense.amount_eur.toFixed(2)}</strong></p>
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
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Sign in</h1>
      <p className="muted">Your local desktop session protects the financial workspace.</p>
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
      <p className="eyebrow">Expense Tracker 2.0</p>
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
        <nav className="sidebar" aria-label="Primary navigation">
          <div className="brand">Expense Tracker</div>
          {navItems.map(({ path, label, icon: Icon }) => (
            <NavLink className="nav-link" to={path} end={path === '/'} key={path}>
              <Icon size={17} aria-hidden="true" />
              <span>{label}</span>
            </NavLink>
          ))}
          {live && <button type="button" onClick={() => void signOut()} disabled={!csrfToken}>Sign out</button>}
          {signOutError && <p className="form-error" role="alert">{signOutError}</p>}
        </nav>
        <Routes>
          <Route path="/" element={<HomePage client={client} live={live} />} />
          {navItems.slice(1).map(({ path, label }) => (
            <Route key={path} path={path} element={path === '/dashboards' ? <DashboardsPage client={client} csrfToken={csrfToken} live={live} /> : path === '/activity' ? (live ? <LiveActivityPage client={client} live csrfToken={csrfToken} /> : <ActivityPage client={client} live={live} />) : path === '/income' ? <IncomePage client={client} live={live} csrfToken={csrfToken} /> : path === '/import' ? (live ? <ImportPage client={client} csrfToken={csrfToken} live /> : <PlaceholderPage label="Import" />) : path === '/travel' ? <TravelPage client={client} live={live} csrfToken={csrfToken} /> : path === '/plan' ? <PlanPage client={client} live={live} csrfToken={csrfToken} /> : path === '/insights' ? <InsightsPage client={client} live={live} csrfToken={csrfToken} /> : path === '/ask' ? <AskPage client={client} csrfToken={csrfToken} live={live} /> : path === '/wealth' ? <WealthPage client={client} live={live} csrfToken={csrfToken} /> : path === '/household' ? <HouseholdPage client={client} live={live} csrfToken={csrfToken} /> : path === '/settings' ? <SettingsPage client={client} live={live} onAccountDeleted={onSignedOut} /> : path === '/audit-log' ? <AuditLogPage client={client} live={live} /> : path === '/rewards' ? <RewardsPage client={client} live={live} csrfToken={csrfToken} /> : <PlaceholderPage label={label} />} />
          ))}
          <Route path="*" element={<PlaceholderPage label="Page not found" />} />
        </Routes>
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
