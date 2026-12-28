import { useState, type FormEvent } from 'react';
import type { ApiClient } from '../api/client';
import { usePlanActions } from './planActions';

/** Legacy "Create Account" tab. A new account is signed in at once. */
export function CreateAccountPage({ client, onLogin, onSignIn }: {
  client: ApiClient;
  onLogin: (username: string, password: string) => Promise<void>;
  onSignIn: () => void;
}) {
  const [displayName, setDisplayName] = useState('');
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [created, setCreated] = useState(false);
  const { busy, error, run } = usePlanActions('register', async () => {});
  const mismatch = repeat !== '' && repeat !== password;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (password !== repeat) return;
    const result = await run('register', async (key) => {
      await client.register({ username, email, password, display_name: displayName }, key);
      return { message: null };
    });
    if (result !== 'saved') return;
    try { await onLogin(username, password); }
    catch { setCreated(true); }
  }

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Create account</h1>
      <p className="muted">Your data is stored on the computer running this app.</p>
      {created ? <p className="state-card" role="status">Your account is ready. Sign in to continue.</p> : (
        <form className="state-card login-form" onSubmit={submit}>
          <label>Your name<input value={displayName} onChange={(event) => setDisplayName(event.target.value)} autoComplete="name" maxLength={160} /></label>
          <label>Username<input value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" maxLength={128} aria-describedby="create-username-help" required /></label>
          <small id="create-username-help" className="muted">At least 3 letters, numbers or underscores.</small>
          <label>Email address<input type="email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" maxLength={254} required /></label>
          <label>Password<input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="new-password" maxLength={256} aria-describedby="create-password-help" required /></label>
          <small id="create-password-help" className="muted">At least 8 characters and one number.</small>
          <label>Confirm password<input type="password" value={repeat} onChange={(event) => setRepeat(event.target.value)} autoComplete="new-password" maxLength={256} required /></label>
          {mismatch && <p className="form-error" role="alert">Passwords don&apos;t match.</p>}
          {error && <p className="form-error" role="alert">{error}</p>}
          <button type="submit" disabled={busy || !username || !email || !password || password !== repeat}>{busy ? 'Creating…' : 'Create account'}</button>
        </form>
      )}
      <p><button type="button" onClick={onSignIn}>Back to sign in</button></p>
    </main>
  );
}
