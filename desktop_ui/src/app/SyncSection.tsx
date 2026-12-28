import { useEffect, useState } from 'react';
import type { ApiClient, PairingCode, SyncConflict, SyncOverview } from '../api/client';
import { ErrorState } from '../components/States';
import { usePlanActions } from './planActions';

const TABLE_NAMES: Record<string, string> = {
  expenses: 'Expense', income: 'Income', savings: 'Savings entry', savings_accounts: 'Term deposit',
  loans: 'Loan', holdings: 'Holding', trips: 'Trip', recurring: 'Recurring template', dashboards: 'Dashboard',
};

const show = (value: unknown) =>
  value === null || value === undefined || value === '' ? '—'
    : typeof value === 'object' ? JSON.stringify(value) : String(value);

// The server stores times in UTC without a zone.
const time = (value: string | null) => value
  ? new Date(/Z|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`).toLocaleString() : 'never';

/** Legacy Sync tab: pair and revoke phones, resolve sync conflicts. */
export function SyncSection({ client, csrfToken }: { client: ApiClient; csrfToken: string | null }) {
  const [data, setData] = useState<SyncOverview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pairing, setPairing] = useState<PairingCode | null>(null);
  const [pairError, setPairError] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);

  async function reload() {
    try {
      setData(await client.syncOverview());
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load the paired phones');
    }
  }

  const { busy, error, message, run } = usePlanActions('sync', reload);

  useEffect(() => { void reload(); }, [client]);

  async function pair() {
    if (!csrfToken) return;
    setPairError(null);
    try {
      setPairing(await client.createPairingCode(csrfToken));
    } catch (reason) {
      setPairError(reason instanceof Error ? reason.message : 'Could not make a pairing code.');
    }
  }

  async function revoke(id: string) {
    if (!csrfToken) return;
    const result = await run(`revoke:${id}`, (key) => client.revokeDevice(id, csrfToken, key));
    if (result !== 'failed') setRevoking(null);
  }

  function resolve(conflict: SyncConflict, choice: 'device' | 'server') {
    if (!csrfToken) return;
    void run(`resolve:${conflict.id}:${choice}`,
      (key) => client.resolveConflict(conflict.id, choice, csrfToken, conflict.revision, key));
  }

  const loadOrRunError = error ?? loadError ?? pairError;

  return (
    <section className="panel" aria-labelledby="sync-heading">
      <h2 id="sync-heading">Phones and sync</h2>
      <p className="muted">Experimental. Pair the phone app with a one-time code. The phone must be on the same network as this PC.</p>
      {loadOrRunError && <ErrorState message={loadOrRunError} />}
      {message && <p className="state-card" role="status">{message}</p>}

      <h3>Paired phones</h3>
      {data && data.devices.length === 0 && <p className="muted">No phones are paired yet.</p>}
      <ul aria-label="Paired phones">
        {data?.devices.map((device) => (
          <li key={device.id}>
            <strong>{device.name}</strong> · last sync: {time(device.last_sync_at)}{' '}
            {revoking === device.id ? (
              <>
                <span>It must be paired again to sync. </span>
                <button type="button" disabled={!csrfToken || busy} onClick={() => void revoke(device.id)}>Yes, revoke {device.name}</button>{' '}
                <button type="button" onClick={() => setRevoking(null)}>Cancel</button>
              </>
            ) : <button type="button" disabled={busy} aria-label={`Revoke ${device.name}`} onClick={() => setRevoking(device.id)}>Revoke</button>}
          </li>
        ))}
      </ul>

      {pairing ? (
        <div className="state-card" role="group" aria-label="Pairing code">
          <p>Scan this with the phone app. The code <strong>{pairing.code}</strong> is valid for 10 minutes.
            The phone must be in the same network as this PC: use the same Wi-Fi, not mobile data.</p>
          <svg role="img" aria-label="Pairing QR code" width="220" height="220" shapeRendering="crispEdges"
               viewBox={`0 0 ${pairing.qr.length} ${pairing.qr.length}`}>
            <rect width="100%" height="100%" fill="#fff" />
            <path fill="#000" d={pairing.qr.map((row, y) => [...row].map((cell, x) =>
              (cell === '1' ? `M${x} ${y}h1v1h-1z` : '')).join('')).join('')} />
          </svg>
          <p>Content of the QR code: <code>{pairing.payload}</code></p>
          <button type="button" onClick={() => { setPairing(null); void reload(); }}>Done</button>
        </div>
      ) : <button type="button" disabled={!csrfToken} onClick={() => void pair()}>Pair a new phone</button>}

      <h3>Sync conflicts</h3>
      <p className="muted">A record lands here if you changed it on this PC and on the phone since the last sync.</p>
      {data && data.conflict_count === 0 && <p>No open conflicts.</p>}
      {data && data.conflict_count > data.conflicts.length && (
        <p>Showing the newest {data.conflicts.length} of {data.conflict_count} conflicts.</p>
      )}
      {data?.conflicts.map((conflict) => {
        const name = `${TABLE_NAMES[conflict.table_name] ?? conflict.table_name}${conflict.title && ` “${conflict.title}”`}`;
        return (
          <article key={conflict.id} className="state-card" aria-label={`Conflict: ${name}`}>
            <h4>{name} · {time(conflict.created_at)}</h4>
            {!conflict.record_exists && <p>This record no longer exists on this PC, so only the PC version can be kept.</p>}
            {conflict.in_trash && <p>This record is in the trash on this PC. Neither choice restores it.</p>}
            {conflict.record_exists && conflict.fields.length === 0 && <p>Both versions are now the same.</p>}
            {conflict.fields.length > 0 && (
              <div className="table-scroll">
                <table>
                  <thead><tr><th scope="col">Field</th><th scope="col">Phone</th><th scope="col">This PC</th></tr></thead>
                  <tbody>
                    {conflict.fields.map((field) => (
                      <tr key={field.name}><th scope="row">{field.name}</th><td>{show(field.device)}</td><td>{show(field.server)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="activity-actions">
              <button type="button" disabled={!csrfToken || busy || !conflict.record_exists} onClick={() => resolve(conflict, 'device')}>Keep the phone version</button>
              <button type="button" disabled={!csrfToken || busy} onClick={() => resolve(conflict, 'server')}>Keep the PC version</button>
            </div>
          </article>
        );
      })}
    </section>
  );
}
