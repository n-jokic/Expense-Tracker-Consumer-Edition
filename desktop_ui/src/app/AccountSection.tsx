import { useState, type FormEvent } from 'react';
import type { ApiClient } from '../api/client';
import { usePlanActions } from './planActions';

/** Legacy Account tab: password change and account deletion. */
export function AccountSection({ client, csrfToken, onDeleted }: {
  client: ApiClient;
  csrfToken: string | null;
  onDeleted: () => void;
}) {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [repeat, setRepeat] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const { busy, error, message, run } = usePlanActions('account', async () => {});
  const mismatch = repeat !== '' && repeat !== next;

  async function changePassword(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || next !== repeat) return;
    const result = await run('password', (key) => client.changePassword(
      { current_password: current, new_password: next }, csrfToken, key));
    if (result === 'saved') {
      setCurrent('');
      setNext('');
      setRepeat('');
    }
  }

  async function deleteAccount(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !password || confirm !== 'DELETE') return;
    setDeleteError(null);
    try {
      await client.deleteAccount(password, csrfToken);
      onDeleted();
    } catch (reason) {
      setDeleteError(reason instanceof Error ? reason.message : 'Could not delete the account.');
    }
  }

  return (
    <section className="panel" aria-labelledby="account-heading">
      <h2 id="account-heading">Account</h2>
      <details className="fold">
        <summary>Change password</summary>
        <form className="state-card activity-form" aria-label="Change password" onSubmit={changePassword}>
          <label htmlFor="account-current">Current password</label>
          <input id="account-current" type="password" autoComplete="current-password" required
                 value={current} onChange={(event) => setCurrent(event.target.value)} />
          <label htmlFor="account-new">New password</label>
          <input id="account-new" type="password" autoComplete="new-password" required
                 aria-describedby="account-new-help"
                 value={next} onChange={(event) => setNext(event.target.value)} />
          <small id="account-new-help" className="muted">At least 8 characters and one number.</small>
          <label htmlFor="account-repeat">Confirm new password</label>
          <input id="account-repeat" type="password" autoComplete="new-password" required
                 value={repeat} onChange={(event) => setRepeat(event.target.value)} />
          {mismatch && <p className="form-error" role="alert">New passwords don&apos;t match.</p>}
          {error && <p className="form-error" role="alert">{error}</p>}
          {message && <p role="status">{message}</p>}
          <button type="submit" disabled={!csrfToken || busy || !current || !next || next !== repeat}>Change password</button>
        </form>
      </details>
      <details>
        <summary>Delete my account</summary>
        <form className="state-card activity-form" aria-label="Delete account" onSubmit={deleteAccount}>
          <p className="form-error">This permanently deletes all your data. It cannot be undone.</p>
          <label htmlFor="account-delete-password">Your password</label>
          <input id="account-delete-password" type="password" autoComplete="current-password"
                 value={password} onChange={(event) => setPassword(event.target.value)} />
          <label htmlFor="account-delete">Type DELETE to confirm</label>
          <input id="account-delete" value={confirm} autoComplete="off"
                 onChange={(event) => setConfirm(event.target.value)} />
          {deleteError && <p className="form-error" role="alert">{deleteError}</p>}
          <button type="submit" disabled={!csrfToken || !password || confirm !== 'DELETE'}>Delete account permanently</button>
        </form>
      </details>
    </section>
  );
}
