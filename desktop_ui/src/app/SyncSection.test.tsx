import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ApiClient } from '../api/client';
import { SyncSection } from './SyncSection';

afterEach(cleanup);

async function open(conflict = {}) {
  const ok = { changed: true, revision: 2, affected_ids: [], message: 'Done.' };
  const client = {
    syncOverview: vi.fn().mockResolvedValue({
      devices: [{ id: 'd1', name: 'My phone', last_sync_at: null, expires_at: null }],
      conflicts: [{
        id: 5, table_name: 'expenses', record_id: 'e1', title: 'Shop', created_at: '2026-01-05T10:00:00',
        record_exists: true, in_trash: false, fields: [{ name: 'amount', device: 7, server: null }], revision: 'rev-5', ...conflict,
      }],
      conflict_count: 1,
    }),
    createPairingCode: vi.fn().mockResolvedValue({ code: 'ABC123', payload: '{"code":"ABC123"}', qr: ['10', '01'] }),
    revokeDevice: vi.fn().mockResolvedValue(ok), resolveConflict: vi.fn().mockResolvedValue(ok),
  };
  render(<SyncSection client={client as unknown as ApiClient} csrfToken="csrf" />);
  await screen.findByText('My phone');
  return client;
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

it('shows a pairing code with its QR code until the user is done', async () => {
  await open();
  click('Pair a new phone');
  expect(await screen.findByText('ABC123')).toBeTruthy();
  expect(screen.getByRole('img', { name: 'Pairing QR code' }).querySelector('path')?.getAttribute('d'))
    .toBe('M0 0h1v1h-1zM1 1h1v1h-1z');
  click('Done');
  expect(screen.queryByText('ABC123')).toBeNull();
});

it('asks before it revokes a phone', async () => {
  const client = await open();
  click('Revoke My phone');
  expect(client.revokeDevice).not.toHaveBeenCalled();
  click('Yes, revoke My phone');
  await waitFor(() => expect(client.revokeDevice).toHaveBeenCalledWith('d1', 'csrf', expect.any(String)));
});

it('sends the revision of the conflict on screen', async () => {
  const client = await open();
  expect(screen.getByRole('row', { name: 'amount 7 —' })).toBeTruthy();
  click('Keep the phone version');
  await waitFor(() => expect(client.resolveConflict)
    .toHaveBeenCalledWith(5, 'device', 'csrf', 'rev-5', expect.any(String)));
});

it('says that a record is in the trash', async () => {
  await open({ in_trash: true });
  expect(screen.getByText('This record is in the trash on this PC. Neither choice restores it.')).toBeTruthy();
});

it('offers only the PC version when the record is gone', async () => {
  await open({ record_exists: false });
  expect((screen.getByRole('button', { name: 'Keep the phone version' }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('button', { name: 'Keep the PC version' }) as HTMLButtonElement).disabled).toBe(false);
});
