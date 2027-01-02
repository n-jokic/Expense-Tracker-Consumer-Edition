import { useEffect, useState, type FormEvent } from 'react';
import type { ApiClient, DataSettings } from '../api/client';
import { ErrorState } from '../components/States';
import { EmailAlertsForm } from './EmailAlertsForm';
import { usePlanActions } from './planActions';

/** Legacy Data and Notifications tabs: exports, backups, inbox and email alerts. */
export function DataSection({ client, csrfToken }: { client: ApiClient; csrfToken: string | null }) {
  const [data, setData] = useState<DataSettings | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [github, setGithub] = useState({ enabled: false, repo: '', retention_days: '14', token: '' });
  const [emailVersion, setEmailVersion] = useState(0);
  const [inbox, setInbox] = useState({ host: '', user: '', password: '' });

  async function load(): Promise<DataSettings | null> {
    try {
      const next = await client.dataSettings();
      setData(next);
      setLoadError(null);
      return next;
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load the data settings');
      return null;
    }
  }

  function fillForms(next: DataSettings | null) {
    if (!next) return;
    setGithub({ enabled: next.github.enabled, repo: next.github.repo,
      retention_days: String(next.github.retention_days), token: '' });
    setInbox({ host: next.inbox.host, user: next.inbox.user, password: '' });
  }

  const { busy, error, message, run } = usePlanActions('data', async () => { await load(); });

  useEffect(() => { void load().then(fillForms); }, [client]);

  // The upload runs in the background, so ask again until it is done.
  useEffect(() => {
    if (!data?.github.running) return undefined;
    const timer = window.setTimeout(() => void load(), 3000);
    return () => window.clearTimeout(timer);
  }, [data]);

  async function download(name: string | null) {
    setDownloadError(null);
    try {
      await client.downloadExport(name);
    } catch (reason) {
      setDownloadError(reason instanceof Error ? reason.message : 'Could not export the data.');
    }
  }

  async function saveGithub(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !data) return;
    const body = { enabled: github.enabled, repo: github.repo.trim(),
      retention_days: Number(github.retention_days), token: github.token || null };
    const result = await run('github', (key) => client.saveGithubBackup(body, csrfToken, data.github.revision, key));
    // After a conflict the form must show what is stored now.
    if (result === 'stale') fillForms(await load());
    if (result === 'saved') setGithub((form) => ({ ...form, token: '' }));
  }

  async function saveInbox(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !data) return;
    const body = { host: inbox.host.trim(), user: inbox.user.trim(), password: inbox.password || null };
    const result = await run('inbox', (key) => client.saveInbox(body, csrfToken, data.inbox.revision, key));
    if (result === 'stale') fillForms(await load());
    if (result === 'saved') setInbox((form) => ({ ...form, password: '' }));
  }

  const shownError = error ?? downloadError ?? loadError;
  const stored = (set: boolean | undefined) => (set ? 'Leave blank to keep the stored one' : 'Not set yet');

  return (
    <section className="panel" aria-labelledby="data-heading">
      <h2 id="data-heading">Your data</h2>
      {shownError && <ErrorState message={shownError} />}
      {message && <p className="state-card" role="status">{message}</p>}

      <h3>Export</h3>
      <p className="muted">Excel files with everything you recorded. Passwords, keys and account names of outside services are left out.</p>
      <div className="activity-actions">
        <button type="button" disabled={!data} onClick={() => void download(null)}>Export everything (zip)</button>
        {data?.exports.map((table) => (
          <button type="button" key={table.name} onClick={() => void download(table.name)}>
            {`${table.name.replaceAll('_', ' ')} (${table.rows})`}
          </button>
        ))}
      </div>

      <h3>Backup on this PC</h3>
      <p className="muted">The app saves one backup a day while it is open.{data?.last_backup ? ` Last backup: ${data.last_backup}.` : ''}</p>
      {data?.last_backup_error && <p className="form-error">The last backup failed ({data.last_backup_error})</p>}
      <button type="button" disabled={!csrfToken || busy}
              onClick={() => { if (csrfToken) void run('backup', (key) => client.backupNow(csrfToken, key)); }}>Back up now</button>

      <details className="fold">
        <summary>GitHub backup</summary>
        <form className="state-card activity-form" aria-label="GitHub backup" onSubmit={saveGithub}>
          <p>Uploads the encrypted database to a private GitHub repository. Keep a copy of your key: the upload does not contain it.</p>
          <label><input type="checkbox" checked={github.enabled}
                        onChange={(event) => setGithub({ ...github, enabled: event.target.checked })} /> Back up once a day</label>
          <label htmlFor="github-repo">Repository</label>
          <input id="github-repo" value={github.repo} maxLength={200} placeholder="owner/my-private-backup"
                 onChange={(event) => setGithub({ ...github, repo: event.target.value })} />
          <label htmlFor="github-token">GitHub token</label>
          <input id="github-token" type="password" autoComplete="off" value={github.token} placeholder={stored(data?.github.token_set)}
                 onChange={(event) => setGithub({ ...github, token: event.target.value })} />
          <label htmlFor="github-days">Keep backups for (days)</label>
          <input id="github-days" type="number" min={1} max={90} required value={github.retention_days}
                 onChange={(event) => setGithub({ ...github, retention_days: event.target.value })} />
          <button type="submit" disabled={!csrfToken || !data || busy}>Save GitHub backup</button>
          <button type="button" disabled={!csrfToken || busy || !data?.github.token_set || data.github.running}
                  onClick={() => { if (csrfToken) void run('github-run', (key) => client.githubBackupNow(csrfToken, key)); }}>
            {data?.github.running ? 'Uploading…' : 'Upload a backup now'}
          </button>
          {data?.github.last_at && !data.github.running && (data.github.last_status === 'ok'
            ? <p>Last upload: {new Date(data.github.last_at).toLocaleString()}</p>
            : <p className="form-error">Last upload failed ({new Date(data.github.last_at).toLocaleString()}): {data.github.last_error}</p>)}
        </form>
      </details>

      <details className="fold">
        <summary>Email inbox</summary>
        <form className="state-card activity-form" aria-label="Email inbox" onSubmit={saveInbox}>
          <p>The app can read unread order emails and suggest expenses. It reads them only when you ask, and it saves nothing by itself.</p>
          <label htmlFor="inbox-host">IMAP server</label>
          <input id="inbox-host" value={inbox.host} maxLength={255} placeholder="imap.gmail.com"
                 onChange={(event) => setInbox({ ...inbox, host: event.target.value })} />
          <label htmlFor="inbox-user">Account</label>
          <input id="inbox-user" value={inbox.user} maxLength={320} placeholder="you@example.com" autoComplete="off"
                 onChange={(event) => setInbox({ ...inbox, user: event.target.value })} />
          <label htmlFor="inbox-password">App password</label>
          <input id="inbox-password" type="password" autoComplete="off" value={inbox.password} placeholder={stored(data?.inbox.password_set)}
                 onChange={(event) => setInbox({ ...inbox, password: event.target.value })} />
          <button type="submit" disabled={!csrfToken || !data || busy}>Save inbox</button>
        </form>
      </details>

      {data && (
        <EmailAlertsForm key={`${data.email.revision}:${emailVersion}`} email={data.email} disabled={!csrfToken || busy}
          onSave={async (body) => {
            if (!csrfToken) return;
            const result = await run('email', (key) => client.saveEmailAlerts(body, csrfToken, data.email.revision, key));
            if (result !== 'failed') setEmailVersion((version) => version + 1);
          }}
          onTest={() => { if (csrfToken) void run('email-test', (key) => client.sendTestEmail(csrfToken, key)); }} />
      )}
    </section>
  );
}
