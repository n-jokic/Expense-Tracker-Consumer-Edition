import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import {
  createOperationKeys, withOperationKey,
  type AllocationTarget, type ApiClient, type IncomeCard, type IncomeCreateInput,
  type IncomeEntry, type IncomeMutationResponse, type IncomeResponse, type IncomeSetup,
} from '../api/client';
import { fromEur, fromRecord } from './money';
import { withCurrent } from './planActions';
import { useSectionLinks } from './sectionLinks';

// "/income#history" opens the section with the heading id "history-heading".
const SECTIONS = [
  ['log', 'Log income'], ['salary', 'My fixed salary'], ['history', 'Income history'],
  ['cards', 'Recurring income cards'], ['allocation', 'Auto-allocation of income'],
];

// Same lists as domain/taxonomy.py INCOME_TYPES and services/income_commands.py BUDGETED_TYPES.
const INCOME_TYPES = ['Salary', 'Hourly', 'Bonus / Raise', 'Freelance', 'Investment', 'Rental', 'Other'];
const BUDGETED_TYPES = ['Freelance', 'Investment', 'Rental', 'Other'];

function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

function money(amount: number, currency: string): string {
  return currency === 'EUR' ? fromEur(amount) : `${amount.toFixed(2)} ${currency}`;
}

function options(values: string[]) {
  return values.map((value) => <option key={value} value={value}>{value}</option>);
}

export function IncomePage({ client, live, csrfToken }: {
  client: ApiClient;
  live: boolean;
  csrfToken: string | null;
}) {
  const [month, setMonth] = useState(todayIso().slice(0, 7));
  const [income, setIncome] = useState<IncomeResponse | null>(null);
  const [setup, setSetup] = useState<IncomeSetup | null>(null);
  const [currencies, setCurrencies] = useState(['EUR']);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<IncomeMutationResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [type, setType] = useState('Salary');
  const [useFixed, setUseFixed] = useState(true);
  const [typeFilter, setTypeFilter] = useState('');
  const [editing, setEditing] = useState<IncomeEntry | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [editingCard, setEditingCard] = useState<IncomeCard | null>(null);
  const [rulesOn, setRulesOn] = useState(false);
  const [targets, setTargets] = useState<AllocationTarget[]>([]);
  const operationKeys = useMemo(() => createOperationKeys('income'), []);
  const latestLoad = useRef(0);

  useSectionLinks(income !== null && setup !== null);

  async function load() {
    const load = ++latestLoad.current;
    const [nextIncome, nextSetup] = await Promise.all([client.income(month), client.incomeSetup()]);
    if (load !== latestLoad.current) return; // a newer month was chosen meanwhile
    setIncome(nextIncome);
    setSetup(nextSetup);
    // Keep unsaved rule edits, unless the stored rules changed.
    if (nextSetup.allocation.revision !== setup?.allocation.revision) {
      setRulesOn(nextSetup.allocation.enabled);
      setTargets(nextSetup.allocation.targets);
    }
  }

  function showError(reason: unknown) {
    setError(reason instanceof Error ? reason.message : 'Could not load income');
  }

  useEffect(() => {
    if (!live) return;
    load().catch(showError);
  }, [client, live, month]);

  useEffect(() => {
    if (!live) return;
    client.bootstrap().then((data) => setCurrencies(['EUR', ...Object.keys(data.rates).filter((code) => code !== 'EUR').sort()])).catch(showError);
  }, [client, live]);

  // Runs one change and reloads the page data, also after a rejection, so a
  // stale edit immediately shows the current values.
  async function change(scope: string, request: (key: string) => Promise<IncomeMutationResponse>): Promise<boolean> {
    setBusy(true);
    setError(null);
    setResult(null);
    let saved = false;
    try {
      setResult(await withOperationKey(operationKeys, scope, () => request(operationKeys.key(scope))));
      saved = true;
    } catch (reason) {
      showError(reason);
    }
    await load().catch(showError);
    setBusy(false);
    return saved;
  }

  if (!live) {
    return (
      <main className="page" id="main-content">
        <h1>Income</h1>
        <EmptyState message="Income is ready for the native session." />
      </main>
    );
  }
  if (!income || !setup) {
    return <main className="page" id="main-content">{error ? <ErrorState message={error} /> : <LoadingState message="Loading income…" />}</main>;
  }

  const token = csrfToken ?? '';
  const disabled = busy || !csrfToken;
  const shown = income.entries.filter((entry) => !typeFilter || entry.income_type === typeFilter);
  const { salary, allocation } = setup;
  const hasSalary = salary.active && salary.amount > 0;
  const logsFixedSalary = type === 'Salary' && hasSalary && useFixed;
  const totalPct = targets.reduce((sum, target) => sum + (target.pct || 0), 0);
  const targetName = (target: AllocationTarget) => (target.type === 'loan'
    ? setup.loans.find((loan) => loan.id === target.ref)?.name ?? 'Unknown loan' : target.ref);

  async function logIncome(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const body: IncomeCreateInput = { income_type: type, notes: String(data.get('notes') ?? '') };
    if (logsFixedSalary) {
      body.use_fixed_salary = true;
    } else {
      body.date = String(data.get('date'));
      body.currency = String(data.get('currency'));
      if (type === 'Hourly') {
        body.hours = Number(data.get('hours'));
        body.rate = Number(data.get('rate'));
      } else {
        body.amount = Number(data.get('amount'));
      }
      if (BUDGETED_TYPES.includes(type)) body.budgeted = Number(data.get('budgeted') || 0);
      if (data.get('raise')) body.record_raise = true;
    }
    if (await change('log', (key) => client.logIncome(body, token, key))) form.reset();
  }

  async function saveEdit(event: FormEvent<HTMLFormElement>, entry: IncomeEntry) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const body = {
      date: String(data.get('date')), income_type: String(data.get('type')),
      actual: Number(data.get('actual')), budgeted: Number(data.get('budgeted') || 0),
      currency: String(data.get('currency')), notes: String(data.get('notes')),
    };
    await change(`edit:${entry.id}`, (key) => client.updateIncome(entry.id, body, token, entry.revision, key));
    setEditing(null);
  }

  async function deleteEntry(entry: IncomeEntry, undo: boolean) {
    setDeleting(null);
    await change(`delete:${entry.id}:${undo}`, (key) => client.deleteIncome(entry.id, undo, token, entry.revision, key));
  }

  async function saveCard(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const body = {
      description: String(data.get('description')), income_type: String(data.get('type')),
      amount: Number(data.get('amount')), currency: String(data.get('currency')),
      due_day: data.get('due_day') ? Number(data.get('due_day')) : null,
    };
    const saved = await change('card', (key) => (editingCard
      ? client.updateIncomeCard(editingCard.id, body, token, editingCard.revision, key)
      : client.addIncomeCard(body, token, key)));
    if (saved) form.reset();
    setEditingCard(null);
  }

  function saveSalary(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void change('salary', (key) => client.saveSalary({
      amount: Number(data.get('amount')), currency: String(data.get('currency')),
      day: Number(data.get('day')), active: data.get('active') !== null,
    }, token, salary.revision, key));
  }

  function recordRaise(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void change('raise', (key) => client.recordRaise({
      amount: Number(data.get('amount')), currency: String(data.get('currency')),
      effective_date: String(data.get('date')), note: String(data.get('note') ?? ''),
    }, token, salary.revision, key));
  }

  function setTarget(index: number, patch: Partial<AllocationTarget>) {
    setTargets((current) => current.map((target, position) => (position === index ? { ...target, ...patch } : target)));
  }

  return (
    <main className="page" id="main-content">
      <h1>Income</h1>
      <nav className="section-links" aria-label="Income sections">
        {SECTIONS.map(([name, label]) => <Link to={`#${name}`} key={name}>{label}</Link>)}
      </nav>
      <div className="kpi-grid">
        <section className="state-card"><p className="muted"><Link to="#history">Income in this month</Link></p><strong className="kpi-value">{fromEur(income.total_eur)}</strong></section>
        <section className="state-card"><p className="muted">Entries</p><strong className="kpi-value">{income.entries.length}</strong></section>
        <section className="state-card"><p className="muted">Unallocated cash</p><strong className="kpi-value">{fromEur(income.unallocated_eur)}</strong></section>
        <section className="state-card"><p className="muted"><Link to="#salary">Fixed salary</Link></p><strong className="kpi-value">{hasSalary ? money(salary.amount, salary.currency) : 'Off'}</strong></section>
      </div>

      {error && <ErrorState message={error} />}
      {result && (
        <div className="state-card" role="status" aria-label="Last change">
          {result.message}
          {result.allocation && (
            <ul className="import-issues">
              {result.allocation.applied.map((target, index) => <li key={`applied-${index}`}>{`Moved ${fromEur(target.amount_eur)} to ${targetName(target)}`}</li>)}
              {result.allocation.skipped.map((target, index) => <li key={`skipped-${index}`}>{`Nothing to move to ${targetName(target)}`}</li>)}
              {result.allocation.errors.map((target, index) => <li className="form-error" key={`error-${index}`}>{`Not moved to ${targetName(target)}: ${target.error}`}</li>)}
              {result.allocation.scaled && <li>There was not enough unallocated cash, so all parts were reduced.</li>}
            </ul>
          )}
        </div>
      )}

      <div className="split">
      <div className="split-side">
      <form className="state-card activity-form" aria-label="Log income" onSubmit={(event) => void logIncome(event)}>
        <h2 id="log-heading">Log income</h2>
        <label htmlFor="income-type">Income type</label>
        <select id="income-type" value={type} onChange={(event) => setType(event.target.value)}>{options(INCOME_TYPES)}</select>
        {type === 'Salary' && hasSalary && (
          <label><input type="checkbox" checked={useFixed} onChange={(event) => setUseFixed(event.target.checked)} />{` Use my fixed salary (${money(salary.amount, salary.currency)}, dated on this month's payday)`}</label>
        )}
        {!logsFixedSalary && (
          <>
            <label htmlFor="income-date">Date</label>
            <input id="income-date" name="date" type="date" defaultValue={todayIso()} required />
            <label htmlFor="income-currency">Currency</label>
            <select id="income-currency" name="currency">{options(currencies)}</select>
            {type === 'Hourly' ? (
              <>
                <label htmlFor="income-hours">Hours worked</label>
                <input id="income-hours" name="hours" type="number" min="0.01" max="744" step="0.01" required />
                <label htmlFor="income-rate">Hourly rate</label>
                <input id="income-rate" name="rate" type="number" min="0.01" max="1000000" step="0.01" required />
              </>
            ) : (
              <>
                <label htmlFor="income-amount">Amount</label>
                <input id="income-amount" name="amount" type="number" min="0.01" max="1000000" step="0.01" required />
              </>
            )}
            {BUDGETED_TYPES.includes(type) && (
              <>
                <label htmlFor="income-budgeted">Budgeted amount (optional)</label>
                <input id="income-budgeted" name="budgeted" type="number" min="0" max="1000000" step="0.01" />
              </>
            )}
            {type === 'Salary' && hasSalary && (
              <label><input name="raise" type="checkbox" defaultChecked /> If the amount is higher than my fixed salary, record it as a raise</label>
            )}
          </>
        )}
        <label htmlFor="income-notes">Notes</label>
        <input id="income-notes" name="notes" maxLength={500} />
        <p className="muted">{allocation.enabled && allocation.targets.length > 0
          ? 'Auto-allocation is on, so part of this income moves to your goals and loans.'
          : 'Auto-allocation is off, so all of this income stays unallocated.'}</p>
        <button type="submit" disabled={disabled}>{busy ? 'Saving…' : 'Save income'}</button>
      </form>
      <form className="state-card activity-form" key={`salary-${salary.revision}`} aria-label="Fixed salary" onSubmit={saveSalary}>
        <h2 id="salary-heading">My fixed salary</h2>
        <label htmlFor="salary-amount">Monthly salary</label>
        <input id="salary-amount" name="amount" type="number" min="0" max="1000000" step="0.01" defaultValue={salary.amount} required />
        <label htmlFor="salary-currency">Salary currency</label>
        <select id="salary-currency" name="currency" defaultValue={salary.currency}>{options(currencies.includes(salary.currency) ? currencies : [...currencies, salary.currency])}</select>
        <label htmlFor="salary-day">Payday (day of month)</label>
        <input id="salary-day" name="day" type="number" min="1" max="31" defaultValue={salary.day} required />
        <label><input name="active" type="checkbox" defaultChecked={salary.active} /> Active</label>
        <button type="submit" disabled={disabled}>Save salary</button>
      </form>
      <details className="state-card receipt-panel">
        <summary>{`Raises (${setup.raises.length})`}</summary>
        {setup.raises.map((raise) => <p className="activity-row" key={raise.id}><span>{raise.effective_date}{raise.note ? ` · ${raise.note}` : ''}</span><strong>{money(raise.amount, raise.currency)}</strong></p>)}
        <form className="activity-form" key={`raise-${salary.revision}`} aria-label="Record a raise" onSubmit={recordRaise}>
          <label htmlFor="raise-amount">New monthly salary</label>
          <input id="raise-amount" name="amount" type="number" min="0.01" max="1000000" step="0.01" required />
          <label htmlFor="raise-currency">Raise currency</label>
          <select id="raise-currency" name="currency" defaultValue={salary.currency}>{options(currencies.includes(salary.currency) ? currencies : [...currencies, salary.currency])}</select>
          <label htmlFor="raise-date">Effective from</label>
          <input id="raise-date" name="date" type="date" defaultValue={todayIso()} required />
          <label htmlFor="raise-note">Note (optional)</label>
          <input id="raise-note" name="note" maxLength={500} />
          <button type="submit" disabled={disabled}>Record raise</button>
        </form>
      </details>
      </div>
      <div className="split-main">
      <section className="panel">
        <h2 id="history-heading">Income history</h2>
        <label htmlFor="income-month">Month </label>
        <input id="income-month" type="month" value={month} onChange={(event) => { if (event.target.value) setMonth(event.target.value); }} />
        <label htmlFor="income-type-filter"> Type </label>
        <select id="income-type-filter" value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
          <option value="">All types</option>
          {options(INCOME_TYPES)}
        </select>{' '}
        <button type="button" onClick={() => {
          client.downloadExport('income').catch((reason) => setError(reason instanceof Error ? reason.message : 'Could not export the income.'));
        }}>Download all income (xlsx)</button>
        <p className="muted">Editing income does not change the deposits and loan payments that were made from it. When you delete income, you can choose to undo them.</p>
        {shown.length === 0 ? <EmptyState message={income.entries.length === 0 ? 'No income in this month.' : 'No income of this type in this month.'} /> : (
          <div aria-label="Income list">
            {shown.map((entry) => (editing?.id === entry.id ? (
              // The form keeps the revision it was opened with, so a change made elsewhere is a conflict.
              <form className="activity-row activity-edit-form income-edit-form" key={entry.id} aria-label={`Edit ${entry.source}`} onSubmit={(event) => void saveEdit(event, editing)}>
                <label>Date<input name="date" type="date" defaultValue={editing.date ?? ''} required /></label>
                <label>Type<select name="type" defaultValue={editing.income_type}>{options(INCOME_TYPES)}</select></label>
                <label>Amount<input name="actual" type="number" min="0.01" max="1000000" step="0.01" defaultValue={editing.actual} required /></label>
                <label>Budgeted<input name="budgeted" type="number" min="0" max="1000000" step="0.01" defaultValue={editing.budgeted} /></label>
                <label>Currency<select name="currency" defaultValue={editing.currency}>{options(withCurrent(currencies, editing.currency))}</select></label>
                <label>Notes<input name="notes" maxLength={500} defaultValue={editing.notes} /></label>
                <button type="submit" disabled={disabled}>Save</button>
                <button type="button" disabled={busy} onClick={() => setEditing(null)}>Cancel</button>
              </form>
            ) : (
              <article className="activity-row" key={entry.id}>
                <span>{entry.source}<small className="muted">{` · ${entry.date} · ${entry.income_type}${entry.hours ? ` · ${entry.hours} h × ${entry.rate}` : ''}${entry.notes ? ` · ${entry.notes}` : ''}`}</small></span>
                <strong>{fromRecord(entry.actual_eur, entry.actual, entry.currency)}</strong>
                {entry.read_only ? <small className="muted">Automatic entry</small> : (
                  <div className="activity-actions">
                    <button type="button" disabled={disabled} aria-label={`Edit ${entry.source} ${entry.date}`} onClick={() => setEditing(entry)}>Edit</button>
                    <button type="button" disabled={disabled} aria-label={`Delete ${entry.source} ${entry.date}`} onClick={() => (entry.allocations.length > 0 ? setDeleting(entry.id) : void deleteEntry(entry, false))}>Delete</button>
                  </div>
                )}
                {deleting === entry.id && (
                  <div role="group" aria-label={`Delete ${entry.source} ${entry.date}?`}>
                    <p>This income was split automatically. Keep these deposits and loan payments?</p>
                    <ul className="import-issues">
                      {entry.allocations.map((made, index) => <li key={index}>{`${fromEur(made.amount_eur)} · ${made.name}`}</li>)}
                    </ul>
                    <div className="activity-actions">
                      <button type="button" autoFocus disabled={disabled} onClick={() => void deleteEntry(entry, false)}>Delete income, keep them</button>
                      <button type="button" disabled={disabled} onClick={() => void deleteEntry(entry, true)}>Delete income and undo them</button>
                      <button type="button" disabled={busy} onClick={() => setDeleting(null)}>Cancel</button>
                    </div>
                  </div>
                )}
              </article>
            )))}
          </div>
        )}
        {income.deleted.length > 0 && (
          <details className="state-card receipt-panel">
            <summary>{`Recently deleted (${income.deleted.length})`}</summary>
            {income.deleted.map((entry) => (
              <article className="activity-row" key={entry.id}>
                <span>{entry.source}<small className="muted">{` · ${entry.date}`}</small></span>
                <strong>{fromEur(entry.actual_eur)}</strong>
                {!entry.read_only && <button type="button" disabled={disabled} aria-label={`Restore ${entry.source} ${entry.date}`} onClick={() => void change(`restore:${entry.id}`, (key) => client.restoreIncome(entry.id, token, entry.revision, key))}>Restore</button>}
              </article>
            ))}
          </details>
        )}
      </section>

      <section className="panel">
        <h2 id="cards-heading">Recurring income cards</h2>
        {setup.cards.length === 0 ? <EmptyState message="No income cards yet." /> : setup.cards.map((card) => (
          <article className="activity-row" key={card.id}>
            <span>{card.description}<small className="muted">{` · ${card.income_type} · ${card.logged_this_month ? 'logged this month' : card.due_day ? `due on day ${card.due_day}` : 'no due day'}`}</small></span>
            <strong>{money(card.amount, card.currency)}</strong>
            <div className="activity-actions">
              {!card.logged_this_month && <button type="button" disabled={disabled} aria-label={`Log ${card.description}`} onClick={() => void change(`log-card:${card.id}`, (key) => client.logIncome({ card_id: card.id }, token, key))}>Log now</button>}
              {!card.from_salary && <button type="button" disabled={disabled} aria-label={`Edit card ${card.description}`} onClick={() => setEditingCard(card)}>Edit</button>}
              {!card.from_salary && <button type="button" disabled={disabled} aria-label={`Delete card ${card.description}`} onClick={() => void change(`delete-card:${card.id}`, (key) => client.deleteIncomeCard(card.id, token, card.revision, key))}>Delete</button>}
            </div>
          </article>
        ))}
        <details className="fold" key={editingCard?.id ?? 'new'} open={editingCard !== null}>
          <summary>{editingCard ? `Edit ${editingCard.description}` : 'Add an income card'}</summary>
          <form className="state-card activity-form" aria-label="Income card" onSubmit={(event) => void saveCard(event)}>
            <label htmlFor="card-description">Description</label>
            <input id="card-description" name="description" maxLength={120} defaultValue={editingCard?.description} required />
            <label htmlFor="card-type">Card income type</label>
            <select id="card-type" name="type" defaultValue={editingCard?.income_type ?? 'Other'}>{options(INCOME_TYPES)}</select>
            <label htmlFor="card-amount">Card amount</label>
            <input id="card-amount" name="amount" type="number" min="0" max="1000000" step="0.01" defaultValue={editingCard?.amount} required />
            <label htmlFor="card-currency">Card currency</label>
            <select id="card-currency" name="currency" defaultValue={editingCard?.currency}>{options(withCurrent(currencies, editingCard?.currency ?? ''))}</select>
            <label htmlFor="card-due-day">Due day of month (optional)</label>
            <input id="card-due-day" name="due_day" type="number" min="1" max="31" defaultValue={editingCard?.due_day ?? ''} />
            <div className="inline-form">
              <button type="submit" disabled={disabled}>{editingCard ? 'Save card' : 'Add card'}</button>
              {editingCard && <button type="button" disabled={busy} onClick={() => setEditingCard(null)}>Cancel</button>}
            </div>
          </form>
        </details>
      </section>

      <form
        className="state-card" aria-label="Auto-allocation"
        onSubmit={(event) => {
          event.preventDefault();
          void change('allocation', (key) => client.saveAllocation({ enabled: rulesOn, targets }, token, allocation.revision, key));
        }}
      >
        <h2 id="allocation-heading">Auto-allocation of income</h2>
        <p>Each logged income is split by these rules. Goals get a deposit, and loans get an early repayment.</p>
        <label><input type="checkbox" checked={rulesOn} onChange={(event) => setRulesOn(event.target.checked)} /> Split every logged income automatically</label>
        {targets.map((target, index) => {
          const choice = `${target.type}:${target.ref}`;
          const known = [...setup.goals.map((goal) => `goal:${goal}`), ...setup.loans.map((loan) => `loan:${loan.id}`)];
          return (
            <div className="receipt-item" key={index}>
              <select
                aria-label={`Target ${index + 1}`} value={choice}
                onChange={(event) => setTarget(index, { type: event.target.value.slice(0, 4), ref: event.target.value.slice(5) })}
              >
                {!known.includes(choice) && <option value={choice}>{`${targetName(target)} (not available)`}</option>}
                {setup.goals.map((goal) => <option key={goal} value={`goal:${goal}`}>{`Goal: ${goal}`}</option>)}
                {setup.loans.map((loan) => <option key={loan.id} value={`loan:${loan.id}`}>{`Loan: ${loan.name}`}</option>)}
              </select>
              <input
                aria-label={`Percent ${index + 1}`} type="number" min="0.01" max="100" step="0.01" required
                value={target.pct || ''} onChange={(event) => setTarget(index, { pct: Number(event.target.value) })}
              />
              <span>%</span>
              <button type="button" aria-label={`Remove target ${index + 1}`} onClick={() => setTargets(targets.filter((_, position) => position !== index))}>Remove</button>
            </div>
          );
        })}
        <p>{`${Number(totalPct.toFixed(2))}% is split automatically.`}{totalPct > 100 && ' That is more than the income, so the rest comes from your other unallocated cash.'}</p>
        <div className="inline-form">
          <button
            type="button" disabled={setup.goals.length + setup.loans.length === 0}
            onClick={() => setTargets([...targets, setup.goals.length > 0
              ? { type: 'goal', ref: setup.goals[0], pct: 10 } : { type: 'loan', ref: setup.loans[0].id, pct: 10 }])}
          >Add target</button>
          <button type="submit" disabled={disabled}>Save rules</button>
        </div>
        {setup.goals.length + setup.loans.length === 0 && <p><Link to="/plan#savings">Create a savings goal</Link> on the Plan page first.</p>}
      </form>
      </div>
      </div>
    </main>
  );
}
