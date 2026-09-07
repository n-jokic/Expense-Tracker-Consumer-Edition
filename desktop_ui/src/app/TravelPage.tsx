import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, TravelResponse } from '../api/client';

export function TravelPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [travel, setTravel] = useState<TravelResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.travel().then(setTravel).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Travel');
    });
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Travel</h1><EmptyState message="Travel is ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!travel) return <main className="page" id="main-content"><LoadingState message="Loading travel envelopes…" /></main>;

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Travel</h1>
      <p className="muted">{travel.as_of} · €{travel.total_envelope_eur.toFixed(2)} envelope · €{travel.total_spent_eur.toFixed(2)} spent</p>
      <section>
        <h2>Trips</h2>
        {travel.trips.length === 0 ? <EmptyState message="No trips yet." /> : (
          <div className="table-scroll">
            <table aria-label="Travel trips" className="import-table">
              <thead>
                <tr>
                  <th scope="col">Trip</th>
                  <th scope="col">Destination</th>
                  <th scope="col">Dates</th>
                  <th scope="col">Envelope (EUR)</th>
                  <th scope="col">Spent (EUR)</th>
                  <th scope="col">Remaining (EUR)</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {travel.trips.map((trip) => (
                  <tr key={trip.id}>
                    <td>{trip.name}</td>
                    <td>{trip.destination}</td>
                    <td>{trip.start_date ?? '—'} – {trip.end_date ?? '—'}</td>
                    <td>€{trip.envelope_eur.toFixed(2)}</td>
                    <td>€{trip.spent_eur.toFixed(2)}</td>
                    <td>€{trip.remaining_eur.toFixed(2)}</td>
                    <td>{trip.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}
