import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, HouseholdResponse } from '../api/client';

export function HouseholdPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [data, setData] = useState<HouseholdResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.household().then(setData).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Household');
    });
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Household</h1><EmptyState message="Household is ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!data) return <main className="page" id="main-content"><LoadingState message="Loading household…" /></main>;
  if (!data.household) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Household</h1><EmptyState message="You are not part of a household yet." /></main>;

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>{data.household.name}</h1>
      <p className="muted">Household membership · revision {data.household.membership_revision}</p>
      <section>
        <h2>Members</h2>
        {data.household.members.map((member) => <p className="activity-row" key={member.id}><span>{member.display_name}</span><small className="muted">Member</small></p>)}
      </section>
    </main>
  );
}
