import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, Bootstrap } from '../api/client';

export function SettingsPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.bootstrap().then(setBootstrap).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Settings');
    });
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Settings</h1><EmptyState message="Settings are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!bootstrap) return <main className="page" id="main-content"><LoadingState message="Loading settings…" /></main>;

  const settings = bootstrap.settings;
  const rows: Array<{ label: string; value: string }> = [
    { label: 'Default currency', value: settings.default_currency ?? '—' },
    { label: 'Monthly budget', value: settings.monthly_budget === null ? '—' : `€${settings.monthly_budget.toFixed(2)}` },
    { label: 'Fun money', value: settings.fun_money === null ? '—' : `€${settings.fun_money.toFixed(2)}` },
    { label: 'Travel budget', value: settings.travel_budget === null ? '—' : `€${settings.travel_budget.toFixed(2)}` },
    { label: 'Salary day', value: settings.salary_day === null ? '—' : String(settings.salary_day) },
    { label: 'Bill reminder days', value: settings.bill_reminder_days === null ? '—' : String(settings.bill_reminder_days) },
    { label: 'Agent confirm threshold', value: settings.agent_confirm_threshold_eur === null ? '—' : `€${settings.agent_confirm_threshold_eur.toFixed(2)}` },
  ];

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Settings</h1>
      <p className="muted">Server time {bootstrap.server_time} · revision {bootstrap.revision}</p>
      <section>
        <h2>Preferences</h2>
        {rows.length === 0 ? <EmptyState message="No settings configured." /> : rows.map((row) => (
          <p className="activity-row" key={row.label}><span>{row.label}</span><strong>{row.value}</strong></p>
        ))}
      </section>
    </main>
  );
}
