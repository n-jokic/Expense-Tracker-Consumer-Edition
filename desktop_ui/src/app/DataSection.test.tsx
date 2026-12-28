import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ApiClient } from '../api/client';
import { DataSection } from './DataSection';

afterEach(cleanup);

async function open(github = {}) {
  const ok = { changed: true, revision: 2, affected_ids: [], message: 'Done.' };
  const client = {
    dataSettings: vi.fn().mockResolvedValue({
      exports: [{ name: 'term_deposits', rows: 2 }], last_backup: '2026-01-05',
      github: { enabled: false, repo: 'me/backup', retention_days: 14, token_set: true, running: false,
        last_at: null, last_status: null, last_error: null, revision: 'g1', ...github },
      inbox: { host: 'imap.example.test', user: 'me', password_set: true, revision: 'i1' },
    }),
    downloadExport: vi.fn().mockResolvedValue(undefined), backupNow: vi.fn().mockResolvedValue(ok),
    saveGithubBackup: vi.fn().mockResolvedValue(ok), githubBackupNow: vi.fn().mockResolvedValue(ok),
    saveInbox: vi.fn().mockResolvedValue(ok),
  };
  render(<DataSection client={client as unknown as ApiClient} csrfToken="csrf" />);
  await screen.findByRole('button', { name: 'term deposits (2)' });
  return client;
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;

it('downloads one table or everything, and shows a failed export', async () => {
  const client = await open();
  click('term deposits (2)');
  expect(client.downloadExport).toHaveBeenLastCalledWith('term_deposits');
  client.downloadExport.mockRejectedValueOnce(new Error('No disk space'));
  click('Export everything (zip)');
  expect(client.downloadExport).toHaveBeenLastCalledWith(null);
  expect(await screen.findByText('No disk space')).toBeTruthy();
});

it('sends a new token once and then clears the field', async () => {
  const client = await open();
  expect(field('Repository').value).toBe('me/backup');
  fireEvent.change(field('GitHub token'), { target: { value: 'secret' } });
  click('Save GitHub backup');
  await waitFor(() => expect(client.saveGithubBackup).toHaveBeenCalledWith(
    { enabled: false, repo: 'me/backup', retention_days: 14, token: 'secret' }, 'csrf', 'g1', expect.any(String)));
  await waitFor(() => expect(field('GitHub token').value).toBe(''));
});

it('sends null for a blank password and refills the form after a conflict', async () => {
  const client = await open();
  client.saveInbox.mockRejectedValueOnce(Object.assign(new Error('Changed elsewhere'), { status: 409 }));
  fireEvent.change(field('Account'), { target: { value: 'mine' } });
  click('Save inbox');
  await waitFor(() => expect(client.saveInbox).toHaveBeenCalledWith(
    { host: 'imap.example.test', user: 'mine', password: null }, 'csrf', 'i1', expect.any(String)));
  await waitFor(() => expect(field('Account').value).toBe('me'));
  expect(screen.getByText('Changed elsewhere')).toBeTruthy();
});

it('shows why the last upload failed', async () => {
  await open({ last_at: '2026-01-05T10:00:00', last_status: 'error', last_error: 'GitHub API 401' });
  expect(screen.getByText(/Last upload failed .*GitHub API 401/)).toBeTruthy();
});
