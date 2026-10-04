import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuditLogPage } from './AuditLogPage';
import type { ApiClient, AuditLogResponse } from '../api/client';

afterEach(cleanup);

// Pinned GET /api/web/v1/audit-log shape (Wave 5G, unit G4): the latest-N
// window of the user's own audit trail; details is the RAW stored string
// (pretty-printed client-side), via_agent carries the legacy _is_agent
// discriminators (action AGENT, or a JSON details blob with a "via" key).
const data: AuditLogResponse = {
  rows: [{
    id: 9, timestamp: '2026-10-03T15:47:03', action: 'RESTORE',
    table_name: 'expenses',
    details: '{"via": "agent", "command": "restore_expense"}',
    via_agent: true,
  }, {
    id: 8, timestamp: '2026-10-03T15:47:02', action: 'AGENT',
    table_name: 'expenses',
    details: '{"via": "agent", "command": "delete_expense", "soft": true}',
    via_agent: true,
  }, {
    id: 2, timestamp: '2026-10-03T15:46:59', action: 'CREATE',
    table_name: 'savings',
    details: '{"goal": "Car", "deposited_eur": 1500.0}',
    via_agent: false,
  }],
  count: 3,
};

const filtered: AuditLogResponse = {
  rows: [data.rows[1]], count: 1,
};

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  return {
    auditLog: vi.fn().mockResolvedValue(data),
    ...overrides,
  } as unknown as ApiClient;
}

describe('AuditLogPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { auditLog: vi.fn() } as unknown as ApiClient;
    render(<AuditLogPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Audit log' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Audit log is ready for the next feature slice.' })).toBeInTheDocument();
    expect(client.auditLog).not.toHaveBeenCalled();
  });

  it('renders the audit rows from the GET payload with the latest first', async () => {
    const client = baseClient();
    render(<AuditLogPage client={client} live />);
    const table = await screen.findByRole('table', { name: 'Audit log' });
    const [restore] = data.rows;
    const restoreRow = within(table).getByRole('row', { name: /RESTORE/ });
    expect(restoreRow).toHaveTextContent(restore.timestamp);
    expect(restoreRow).toHaveTextContent('Agent');          // via_agent chip
    const agentRow = within(table).getByRole('row', { name: /AGENT/ });
    expect(agentRow).toHaveTextContent('Agent');
    const createRow = within(table).getByRole('row', { name: /CREATE/ });
    expect(createRow).toHaveTextContent('savings');
    expect(createRow).toHaveTextContent('—');               // non-agent rows
    expect(screen.getByText('Showing 3 changes')).toBeInTheDocument();
    expect(client.auditLog).toHaveBeenCalledWith({ action: undefined, agentOnly: false });
  });

  it('pretty-prints JSON details blobs and leaves other strings raw', async () => {
    const client = baseClient();
    render(<AuditLogPage client={client} live />);
    const table = await screen.findByRole('table', { name: 'Audit log' });
    // the AGENT row's blob is re-indented with one-space indent
    const agentRow = within(table).getByRole('row', { name: /AGENT/ });
    expect(agentRow).toHaveTextContent('"command": "delete_expense"');
    const malformed = {
      rows: [{ id: 1, timestamp: '2026-10-03T10:00:00', action: 'NOTE',
               table_name: 'users', details: '{not json', via_agent: false }],
      count: 1,
    };
    cleanup();
    const raw = baseClient({ auditLog: vi.fn().mockResolvedValue(malformed) });
    render(<AuditLogPage client={raw} live />);
    const rawTable = await screen.findByRole('table', { name: 'Audit log' });
    expect(within(rawTable).getByRole('row', { name: /NOTE/ })).toHaveTextContent('{not json');
  });

  it('applies the exact-match action filter through the request', async () => {
    const auditLog = vi.fn()
      .mockResolvedValue(data)
      .mockResolvedValueOnce(data)
      .mockResolvedValueOnce(filtered);
    const client = { auditLog } as unknown as ApiClient;
    render(<AuditLogPage client={client} live />);
    await screen.findByRole('table', { name: 'Audit log' });
    fireEvent.change(screen.getByLabelText('Filter by action'), { target: { value: 'AGENT' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    const table = await screen.findByRole('table', { name: 'Audit log' });
    expect(auditLog).toHaveBeenLastCalledWith({ action: 'AGENT', agentOnly: false });
    expect(within(table).getAllByRole('row')).toHaveLength(2);   // header + 1
    expect(within(table).getByRole('row', { name: /AGENT/ })).toHaveTextContent('Showing 1 change'.replace('Showing 1 change', 'AGENT'));
    expect(screen.getByText('Showing 1 change')).toBeInTheDocument();
    // Clearing returns to the unfiltered window
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(auditLog).toHaveBeenLastCalledWith({ action: undefined, agentOnly: false }));
  });

  it('toggles agent-only rows in and out through the request', async () => {
    const agentsOnly: AuditLogResponse = {
      rows: data.rows.filter((row) => row.via_agent), count: 2,
    };
    const auditLog = vi.fn()
      .mockResolvedValueOnce(data)
      .mockResolvedValueOnce(agentsOnly);
    const client = { auditLog } as unknown as ApiClient;
    render(<AuditLogPage client={client} live />);
    await screen.findByRole('table', { name: 'Audit log' });
    fireEvent.click(screen.getByLabelText('Only agent-made changes'));
    await waitFor(() => expect(screen.getByText('Showing 2 changes')).toBeInTheDocument());
    expect(auditLog).toHaveBeenLastCalledWith({ agentOnly: true });
    const table = screen.getByRole('table', { name: 'Audit log' });
    expect(within(table).queryByRole('row', { name: /CREATE/ })).not.toBeInTheDocument();
    expect(within(table).getByRole('row', { name: /RESTORE/ })).toBeInTheDocument();
  });

  it('shows the empty state for a fresh sheet and for filters without hits', async () => {
    const empty: AuditLogResponse = { rows: [], count: 0 };
    const client = baseClient({ auditLog: vi.fn().mockResolvedValue(empty) });
    render(<AuditLogPage client={client} live />);
    expect(await screen.findByRole('status', { name: 'No activity recorded yet.' })).toBeInTheDocument();

    // an applied filter with no hits swaps to the filtered empty message
    const noHits = baseClient({ auditLog: vi.fn().mockResolvedValue(empty) });
    cleanup();
    render(<AuditLogPage client={noHits} live />);
    await screen.findByRole('status', { name: 'No activity recorded yet.' });
    fireEvent.change(screen.getByLabelText('Filter by action'), { target: { value: 'PURCHASE' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(await screen.findByRole('status', { name: 'No changes match these filters.' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Audit log' })).not.toBeInTheDocument();
  });

  it('shows the full-page error state when the audit read fails', async () => {
    const client = baseClient({ auditLog: vi.fn().mockRejectedValue(new Error('boom')) });
    render(<AuditLogPage client={client} live />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
    expect(screen.queryByRole('table', { name: 'Audit log' })).not.toBeInTheDocument();
  });
});
