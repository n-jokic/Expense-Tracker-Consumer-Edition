import { useState, type FormEvent } from 'react';
import type { DataSettings, EmailSettingsInput } from '../api/client';

/** Legacy Notifications tab. The parent gives this form a new `key` after each
 * save or conflict, so it always starts from the stored values. */
export function EmailAlertsForm({ email, disabled, onSave, onTest }: {
  email: DataSettings['email'];
  disabled: boolean;
  onSave: (body: EmailSettingsInput) => void;
  onTest: () => void;
}) {
  const [form, setForm] = useState({
    enabled: email.enabled, alert_email: email.alert_email, host: email.host, port: String(email.port),
    user: email.user, password: '', reminder_days: String(email.reminder_days), weekly_summary: email.weekly_summary,
  });

  function save(event: FormEvent) {
    event.preventDefault();
    onSave({ ...form, port: Number(form.port), reminder_days: Number(form.reminder_days), password: form.password || null });
  }

  return (
    <details className="fold">
      <summary>Email alerts</summary>
      <form className="state-card activity-form" aria-label="Email alerts" onSubmit={save}>
        <p>Emails about budgets that are nearly full, bills and loan payments that you have not logged, and a weekly summary. The app checks once an hour while it is open.</p>
        <label><input type="checkbox" checked={form.enabled}
                      onChange={(event) => setForm({ ...form, enabled: event.target.checked })} /> Send email alerts</label>
        <label htmlFor="email-to">Send alerts to</label>
        <input id="email-to" type="email" value={form.alert_email} maxLength={320} required={form.enabled} placeholder="you@example.com"
               onChange={(event) => setForm({ ...form, alert_email: event.target.value })} />
        <label htmlFor="email-host">SMTP server</label>
        <input id="email-host" value={form.host} maxLength={255} required={form.enabled} placeholder="smtp.gmail.com"
               onChange={(event) => setForm({ ...form, host: event.target.value })} />
        <label htmlFor="email-port">Port</label>
        <input id="email-port" type="number" min={1} max={65535} required value={form.port}
               onChange={(event) => setForm({ ...form, port: event.target.value })} />
        <label htmlFor="email-user">SMTP account</label>
        <input id="email-user" value={form.user} maxLength={320} required={form.enabled} autoComplete="off"
               onChange={(event) => setForm({ ...form, user: event.target.value })} />
        <label htmlFor="email-password">SMTP password</label>
        <input id="email-password" type="password" autoComplete="off" value={form.password}
               placeholder={email.password_set ? 'Leave blank to keep the stored one' : 'Not set yet'}
               onChange={(event) => setForm({ ...form, password: event.target.value })} />
        <label htmlFor="email-days">Remind me before a bill is due (days)</label>
        <input id="email-days" type="number" min={0} max={14} required value={form.reminder_days}
               onChange={(event) => setForm({ ...form, reminder_days: event.target.value })} />
        <label><input type="checkbox" checked={form.weekly_summary}
                      onChange={(event) => setForm({ ...form, weekly_summary: event.target.checked })} /> Weekly summary on Mondays</label>
        <button type="submit" disabled={disabled}>Save email alerts</button>
        <button type="button" disabled={disabled || !email.password_set} onClick={onTest}>Send a test email with the saved settings</button>
      </form>
    </details>
  );
}
