import { useEffect, useState, type FormEvent } from 'react';
import type { ApiClient, Bootstrap, RecurringResponse, RecurringTemplate } from '../api/client';
import { CategoryRows, type CategoryLayout } from './CategoryRows';
import { EmptyState, ErrorState } from '../components/States';
import { AVERAGE_NOTE, todayIso, usePlanActions, withCurrent } from './planActions';
import { fromRecord } from './money';

const STATE_LABELS: Record<RecurringTemplate['state'], string> = {
  due: 'Due', overdue: 'Overdue', logged: 'Logged this month',
  average: 'Monthly average, nothing to log',
  upcoming: 'Not started', inactive: 'Removed',
};

const EMPTY_FORM = {
  description: '', category: '', subcategory: '', amount: '', currency: 'EUR',
  dueDay: '', startMonth: '', notes: '', active: true,
};

export function RecurringSection({ client, csrfToken, bootstrap, onChanged }: {
  client: ApiClient;
  csrfToken: string | null;
  bootstrap: Bootstrap | null;
  onChanged: () => Promise<void>;
}) {
  const [data, setData] = useState<RecurringResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<RecurringTemplate | null>(null);
  const [logging, setLogging] = useState<RecurringTemplate | null>(null);
  const [logAmount, setLogAmount] = useState('');
  const [logDate, setLogDate] = useState(todayIso());

  async function reload() {
    try {
      setData(await client.recurring());
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load recurring templates');
    }
  }

  const { busy, error, message, run } = usePlanActions('recurring', async () => {
    await Promise.all([reload(), onChanged()]);
  });

  useEffect(() => { void reload(); }, [client]);

  const categories = bootstrap?.taxonomy.categories ?? [];
  const category = form.category || categories[0] || '';
  const subcategories = bootstrap?.taxonomy.subcategories[category] ?? [];
  const currencies = Object.keys(bootstrap?.rates ?? {}).sort();
  const listed = data?.items.filter((item) => item.active) ?? [];
  const removed = data?.items.filter((item) => !item.active) ?? [];

  function openNew() {
    setLogging(null);
    setEditing(null);
    setForm({ ...EMPTY_FORM, startMonth: todayIso().slice(0, 7) });
    setFormOpen(true);
  }

  function openEdit(item: RecurringTemplate) {
    setLogging(null);
    setEditing(item);
    setFormOpen(true);
    setForm({
      description: item.description, category: item.category, subcategory: item.subcategory,
      amount: String(item.amount), currency: item.currency,
      dueDay: item.due_day === null ? '' : String(item.due_day),
      startMonth: item.start_month ?? '', notes: item.notes, active: item.active,
    });
  }

  function openLog(item: RecurringTemplate) {
    setFormOpen(false);
    setLogging(item);
    setLogAmount(String(item.amount));
    setLogDate(todayIso());
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken) return;
    const body = {
      description: form.description.trim(), category, subcategory: form.subcategory,
      amount: Number(form.amount), currency: form.currency,
      due_day: form.dueDay === '' ? null : Number(form.dueDay),
      start_month: form.startMonth || null, notes: form.notes, active: form.active,
    };
    const result = await run(editing ? `edit:${editing.id}` : 'create', (key) => (editing
      ? client.updateRecurring(editing.id, body, csrfToken, editing.revision, key)
      : client.createRecurring(body, csrfToken, key)));
    if (result !== 'failed') setFormOpen(false);
  }

  async function log(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !logging) return;
    const item = logging;
    const result = await run(`log:${item.id}`, (key) => client.logRecurring(
      item.id, { amount: Number(logAmount), date: logDate }, csrfToken, item.revision, key));
    if (result !== 'failed') setLogging(null);
  }

  function remove(item: RecurringTemplate) {
    if (!csrfToken) return;
    void run(`remove:${item.id}`, (key) =>
      client.removeRecurring(item.id, csrfToken, item.revision, key));
  }

  // The scope holds the new state, so another change never reuses its key.
  function saveOrder(category: string, ids: string[]) {
    if (!csrfToken || !data) return;
    void run(`reorder:${category}:${ids.join()}`, (key) => client.reorderRecurring(
      { category, ids }, csrfToken, data.order_revision, key));
  }

  function saveLayout(layout: CategoryLayout) {
    if (!csrfToken || !data) return;
    void run(`layout:${JSON.stringify(layout)}`, (key) => client.savePlanLayout(
      'recurring', layout, csrfToken, data.layout_revision, key));
  }

  return (
    <section className="panel">
      <h2 id="recurring-heading">Recurring commitments</h2>
      {formOpen ? (
        <form className="state-card activity-form" onSubmit={save}
              aria-label={editing ? 'Edit recurring template' : 'New recurring template'}>
          <h3>{editing ? `Edit ${editing.description}` : 'New recurring template'}</h3>
          <label htmlFor="recurring-description">Description</label>
          <input id="recurring-description" value={form.description} maxLength={200} required
                 onChange={(event) => setForm({ ...form, description: event.target.value })} />
          <div className="inline-form">
            <div>
              <label htmlFor="recurring-category">Category</label>
              <select id="recurring-category" value={category}
                      onChange={(event) => setForm({ ...form, category: event.target.value, subcategory: '' })}>
                {withCurrent(categories, category).map((option) => <option key={option}>{option}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="recurring-subcategory">Subcategory</label>
              <select id="recurring-subcategory" value={form.subcategory}
                      onChange={(event) => setForm({ ...form, subcategory: event.target.value })}>
                <option value="">None</option>
                {withCurrent(subcategories, form.subcategory).map((option) => <option key={option}>{option}</option>)}
              </select>
            </div>
          </div>
          <div className="inline-form">
            <div>
              <label htmlFor="recurring-amount">Typical amount</label>
              <input id="recurring-amount" type="number" min="0.01" step="0.01" value={form.amount} required
                     onChange={(event) => setForm({ ...form, amount: event.target.value })} />
            </div>
            <div>
              <label htmlFor="recurring-currency">Currency</label>
              <select id="recurring-currency" value={form.currency}
                      onChange={(event) => setForm({ ...form, currency: event.target.value })}>
                {withCurrent(currencies, form.currency).map((option) => <option key={option}>{option}</option>)}
              </select>
            </div>
          </div>
          <div className="inline-form">
            <div>
              <label htmlFor="recurring-due-day">Due day (optional)</label>
              <input id="recurring-due-day" type="number" min="1" max="31" value={form.dueDay}
                     onChange={(event) => setForm({ ...form, dueDay: event.target.value })} />
            </div>
            <div>
              <label htmlFor="recurring-start">Starts in</label>
              <input id="recurring-start" type="month" value={form.startMonth}
                     onChange={(event) => setForm({ ...form, startMonth: event.target.value })} />
            </div>
          </div>
          <label htmlFor="recurring-notes">Notes</label>
          <input id="recurring-notes" value={form.notes} maxLength={500}
                 aria-describedby={AVERAGE_NOTE.test(form.notes) ? 'recurring-average' : undefined}
                 onChange={(event) => setForm({ ...form, notes: event.target.value })} />
          {AVERAGE_NOTE.test(form.notes) && (
            <p className="muted" id="recurring-average">
              The sentence “Average of …” marks the amount as an average, so there is nothing to log.
              Remove it for a normal monthly bill.
            </p>
          )}
          {editing && (
            <label>
              <input type="checkbox" checked={form.active}
                     onChange={(event) => setForm({ ...form, active: event.target.checked })} /> Active
            </label>
          )}
          <button type="submit" disabled={!csrfToken || busy || !category}>
            {editing ? 'Save changes' : 'Save template'}
          </button>
          <button type="button" onClick={() => setFormOpen(false)}>Cancel</button>
        </form>
      ) : (
        <button type="button" onClick={openNew}>New template</button>
      )}
      {logging && (
        <form className="state-card activity-form" aria-label={`Log ${logging.description}`} onSubmit={log}>
          <h3>Log {logging.description}</h3>
          <label htmlFor="recurring-log-amount">Actual amount ({logging.currency})</label>
          <input id="recurring-log-amount" type="number" min="0.01" step="0.01" value={logAmount} required
                 onChange={(event) => setLogAmount(event.target.value)} />
          <label htmlFor="recurring-log-date">Date</label>
          <input id="recurring-log-date" type="date" value={logDate} required
                 onChange={(event) => setLogDate(event.target.value)} />
          <button type="submit" disabled={!csrfToken || busy}>Log expense</button>
          <button type="button" onClick={() => setLogging(null)}>Cancel</button>
        </form>
      )}
      {(error ?? loadError) && <ErrorState message={(error ?? loadError) as string} />}
      {message && <p className="state-card" role="status">{message}</p>}
      {data && listed.length === 0 && <EmptyState message="No recurring commitments." />}
      {listed.length > 0 && (
        <div className="table-scroll">
          <table aria-label="Recurring templates" className="import-table">
            <thead>
              <tr>
                <th scope="col">Description</th>
                <th scope="col">Amount</th><th scope="col">Due</th>
                <th scope="col">State</th><th scope="col">Actions</th>
              </tr>
            </thead>
            <CategoryRows items={listed} nameOf={(item) => item.description} columns={5}
                          collapsed={data?.collapsed_groups ?? []} disabled={!csrfToken || busy}
                          onOrder={saveOrder} onLayout={saveLayout}>
              {(item, moveButtons) => (
                <>
                  <td>
                    {item.description}
                    {item.subcategory && <><br /><small className="muted">{item.subcategory}</small></>}
                  </td>
                  <td>{fromRecord(item.amount_eur, item.amount, item.currency)}</td>
                  <td>{item.state === 'upcoming' ? `from ${item.start_month}` : item.state === 'average' ? '—' : item.due_date ?? '—'}</td>
                  <td>{STATE_LABELS[item.state]}</td>
                  <td>
                    <div className="activity-actions">
                      {(item.state === 'due' || item.state === 'overdue') && (
                        <button type="button" disabled={busy} aria-label={`Log ${item.description}`}
                                onClick={() => openLog(item)}>Log now</button>
                      )}
                      <button type="button" disabled={busy} aria-label={`Edit ${item.description}`}
                              onClick={() => openEdit(item)}>Edit</button>
                      <button type="button" disabled={busy} aria-label={`Remove ${item.description}`}
                              onClick={() => remove(item)}>Remove</button>
                      {moveButtons}
                    </div>
                  </td>
                </>
              )}
            </CategoryRows>
          </table>
        </div>
      )}
      {removed.length > 0 && (
        <details>
          <summary>Removed templates ({removed.length})</summary>
          {removed.map((item) => (
            <article className="activity-row" key={item.id}>
              <span>{item.description}<small className="muted">{' · '}{item.category}</small></span>
              <button type="button" disabled={busy} aria-label={`Edit ${item.description}`}
                      onClick={() => openEdit(item)}>Edit</button>
            </article>
          ))}
        </details>
      )}
    </section>
  );
}
