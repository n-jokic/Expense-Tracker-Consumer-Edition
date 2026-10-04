import { useEffect, useState, type FormEvent } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, AuditLogResponse } from '../api/client';

// Legacy audit-log page parity: the latest-200 window with an exact-match
// action filter and an agent-only toggle (rows written by AI-assistant
// mutations — action AGENT — plus MCP bookings whose details carry the
// "via" key). Details blobs are pretty-printed client-side; the server
// always ships the raw stored string.
export function AuditLogPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [audit, setAudit] = useState<AuditLogResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionInput, setActionInput] = useState('');
  const [actionFilter, setActionFilter] = useState('');
  const [agentOnly, setAgentOnly] = useState(false);

  useEffect(() => {
    if (!live) return;
    client.auditLog({ action: actionFilter || undefined, agentOnly })
      .then(setAudit)
      .catch((reason) => setError(reason instanceof Error ? reason.message : 'Could not load the audit log'));
  }, [client, live, actionFilter, agentOnly]);

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Audit log</h1><EmptyState message="Audit log is ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!audit) return <main className="page" id="main-content"><LoadingState message="Loading your audit log…" /></main>;

  const filtered = actionFilter !== '' || agentOnly;

  function applyFilter(event: FormEvent) {
    event.preventDefault();
    setActionFilter(actionInput.trim());
  }

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Audit log</h1>
      <p className="muted">Review every change made to your financial data, with filters for agent activity.</p>
      <form className="inline-form" aria-label="Filter audit log" onSubmit={applyFilter}>
        <label htmlFor="audit-action">Filter by action</label>
        <input id="audit-action" value={actionInput} onChange={(event) => setActionInput(event.target.value)} maxLength={160} placeholder="e.g. CREATE" />
        <button type="submit">Apply</button>
        {actionFilter && <button type="button" onClick={() => { setActionInput(''); setActionFilter(''); }}>Clear</button>}
      </form>
      <div className="state-card">
        <label htmlFor="audit-agent-only">
          <input id="audit-agent-only" type="checkbox" checked={agentOnly} onChange={(event) => setAgentOnly(event.target.checked)} />
          {' '}Only agent-made changes
        </label>
        <p className="muted">Shows rows written by AI-assistant mutations (action AGENT) and MCP bookings routed through the same audited commands.</p>
      </div>
      {audit.rows.length === 0 ? <EmptyState message={filtered ? 'No changes match these filters.' : 'No activity recorded yet.'} /> : (
        <>
          <p className="muted">{`Showing ${audit.count} change${audit.count === 1 ? '' : 's'}`}</p>
          <div className="table-scroll">
            <table aria-label="Audit log" className="import-table">
              <thead>
                <tr>
                  <th scope="col">Timestamp</th>
                  <th scope="col">Action</th>
                  <th scope="col">Area</th>
                  <th scope="col">Via</th>
                  <th scope="col">Details</th>
                </tr>
              </thead>
              <tbody>
                {audit.rows.map((row) => (
                  <tr key={row.id}>
                    <td>{row.timestamp}</td>
                    <td>{row.action}</td>
                    <td>{row.table_name}</td>
                    <td>{row.via_agent ? 'Agent' : '—'}</td>
                    <td style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{prettyDetails(row.details)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </main>
  );
}

// Legacy _pretty parity: indent JSON blobs that start with "{" and parse;
// serve anything else as the raw stored string.
function prettyDetails(details: string): string {
  if (details.trimStart().startsWith('{')) {
    try {
      return JSON.stringify(JSON.parse(details), null, 1);
    } catch {
      return details;
    }
  }
  return details;
}
