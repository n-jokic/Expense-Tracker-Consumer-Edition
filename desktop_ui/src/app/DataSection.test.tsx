import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ApiClient } from '../api/client';
import { DataSection } from './DataSection';

afterEach(cleanup);

async function open(github = {}, last_backup_error: string | null = null) {
  const ok = { changed: true, revision: 2, affected_ids: [], message: 'Done.' };
  const client = {
    dataSettings: vi.fn().mockResolvedValue({
      exports: [{ name: 'term_deposits', rows: 2 }], last_backup: '2026-01-05', last_backup_error,
      github: { enabled: false, repo: 'me/backup', retention_days: 14, token_set: true, running: false,
        last_at: null, last_status: null, last_error: null, revision: 'g1', ...github },
      inbox: { host: 'imap.example.test', user: 'me', password_set: true, revision: 'i1' },
      email: { enabled: true, alert_email: 'me@example.test', host: 'smtp.example.test', port: 587, user: 'me',
        password_set: true, reminder_days: 2, weekly_summary: false, revision: 'e1' },
    }),
    downloadExport: vi.fn().mockResolvedValue(undefined), backupNow: vi.fn().mockResolvedValue(ok),
    saveGithubBackup: vi.fn().mockResolvedValue(ok), githubBackupNow: vi.fn().mockResolvedValue(ok),
    saveInbox: vi.fn().mockResolvedValue(ok),
    saveEmailAlerts: vi.fn().mockResolvedValue(ok), sendTestEmail: vi.fn().mockResolvedValue(ok),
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

it('saves the email alerts and keeps the form after a failure', async () => {
  const client = await open();
  client.saveEmailAlerts.mockRejectedValueOnce(Object.assign(new Error('Enter the password'), { status: 422 }));
  fireEvent.change(field('SMTP server'), { target: { value: 'smtp.other.test' } });
  fireEvent.change(field('Remind me before a bill is due (days)'), { target: { value: '0' } });
  click('Save email alerts');
  expect(await screen.findByText('Enter the password')).toBeTruthy();
  expect(field('SMTP server').value).toBe('smtp.other.test');
  fireEvent.change(field('SMTP password'), { target: { value: 'secret' } });
  click('Save email alerts');
  await waitFor(() => expect(client.saveEmailAlerts).toHaveBeenLastCalledWith({
    enabled: true, alert_email: 'me@example.test', host: 'smtp.other.test', port: 587, user: 'me',
    password: 'secret', reminder_days: 0, weekly_summary: false,
  }, 'csrf', 'e1', expect.any(String)));
  await waitFor(() => expect(field('SMTP password').value).toBe(''));
});

it('shows why the last backup on this PC failed', async () => {
  await open({}, '2026-01-06 09:00: No space left on device');
  expect(screen.getByText('The last backup failed (2026-01-06 09:00: No space left on device)')).toBeTruthy();
});
