import { Fragment, useEffect, useState, type FormEvent } from 'react';
import type {
  ApiClient, Bootstrap, SavingsEntry, SavingsGoalRow, SavingsRecords, SavingsTermRow,
} from '../api/client';
import { DateLineChart } from '../components/charts';
import { ConfirmState, EmptyState, ErrorState } from '../components/States';
import { todayIso, usePlanActions, withCurrent } from './planActions';

export function TermEditForm({ term, goals, currencies, client, csrfToken, onChanged, onClose }: {
  term: SavingsTermRow;
  goals: string[];
  currencies: string[];
  client: ApiClient;
  csrfToken: string | null;
  onChanged: () => Promise<void>;
  onClose: (message: string | null, stale?: boolean) => void;
}) {
  const [goal, setGoal] = useState(term.goal_name);
  const [name, setName] = useState(term.name);
  const [amount, setAmount] = useState(String(term.amount));
  const [currency, setCurrency] = useState(term.currency);
  const [rate, setRate] = useState(String(term.annual_rate));
  const [start, setStart] = useState(term.start_date ?? '');
  const [maturity, setMaturity] = useState(term.maturity_date ?? '');
  const { busy, error, run } = usePlanActions('term-edit', onChanged);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken) return;
    let message: string | null = null;
    const result = await run(term.id, async (key) => {
      try {
        const response = await client.editSavingsTerm(term.id, {
          goal_name: goal, name: name.trim(), amount: Number(amount), currency,
          annual_rate: Number(rate), start_date: start, maturity_date: maturity,
        }, csrfToken, term.revision, key);
        message = response.message;
        return response;
      } catch (reason) {
        message = reason instanceof Error ? reason.message : null;
        throw reason;
      }
    });
    if (result !== 'failed') onClose(message, result === 'stale');
  }

  return (
    <form className="activity-edit-form income-edit-form" aria-label={`Edit ${term.name}`} onSubmit={submit}>
      <label>Term deposit name
        <input value={name} maxLength={120} required onChange={(event) => setName(event.target.value)} />
      </label>
      <label>Goal of the term
        <select value={goal} onChange={(event) => setGoal(event.target.value)}>
          {withCurrent(goals, term.goal_name).map((option) => <option key={option}>{option}</option>)}
        </select>
      </label>
      <label>Locked amount
        <input type="number" min="0.01" step="0.01" value={amount} required onChange={(event) => setAmount(event.target.value)} />
      </label>
      <label>Term currency
        <select value={currency} onChange={(event) => setCurrency(event.target.value)}>
          {currencies.map((option) => <option key={option}>{option}</option>)}
        </select>
      </label>
      <label>Term rate (% per year)
        <input type="number" min="0" max="100" step="0.01" value={rate} required onChange={(event) => setRate(event.target.value)} />
      </label>
      <label>Term start
        <input type="date" value={start} required onChange={(event) => setStart(event.target.value)} />
      </label>
      <label>Term maturity
        <input type="date" value={maturity} required onChange={(event) => setMaturity(event.target.value)} />
      </label>
      <p className="muted">If you change the amount, the difference moves out of, or back into, {goal}.</p>
      {error && <ErrorState message={error} />}
      <button type="submit" disabled={!csrfToken || busy}>Save term</button>
      <button type="button" onClick={() => onClose(null)}>Cancel</button>
    </form>
  );
}

const eur = (value: number) => `${value < 0 ? '-' : ''}€${Math.abs(value).toFixed(2)}`;

export function SavingsRecordsSection({ client, csrfToken, bootstrap, goals, terms, onChanged }: {
  client: ApiClient;
  csrfToken: string | null;
  bootstrap: Bootstrap | null;
  goals: SavingsGoalRow[];
  terms: SavingsTermRow[];
  onChanged: () => Promise<void>;
}) {
  const [records, setRecords] = useState<SavingsRecords | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [goalForm, setGoalForm] = useState<{ goal: SavingsGoalRow; target: string; rate: string } | null>(null);
  const [entry, setEntry] = useState<SavingsEntry | null>(null);
  const [draft, setDraft] = useState({ date: '', amount: '', currency: '', target: '', rate: '', notes: '' });

  async function reload() {
    try {
      setRecords(await client.savingsRecords());
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load savings entries');
    }
  }

  const { busy, error, message, question, run } = usePlanActions('savings-edit', onChanged);

  // Every savings change on the page reloads the goals or the terms.
  useEffect(() => { void reload(); }, [client, goals, terms]);

  async function saveGoal(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !goalForm) return;
    const { goal, target, rate } = goalForm;
    const result = await run(`goal:${goal.goal_name}`, (key) => client.editSavingsGoal(
      { goal_name: goal.goal_name, target_eur: Number(target), interest_rate: Number(rate) },
      csrfToken, goal.revision, key));
    if (result !== 'failed') setGoalForm(null);
  }

  function openEntry(row: SavingsEntry) {
    setEntry(row);
    setDraft({
      date: row.date ?? '', amount: String(row.amount), currency: row.currency,
      target: String(row.target_eur), rate: String(row.interest_rate), notes: row.notes,
    });
  }

  async function saveEntry(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !entry) return;
    const result = await run(`edit:${entry.id}`, (key, confirmed) => client.editSavingsEntry(entry.id, {
      date: draft.date, amount: Number(draft.amount), currency: draft.currency,
      target_eur: Number(draft.target), interest_rate: Number(draft.rate), notes: draft.notes,
    }, csrfToken, entry.revision, key, confirmed));
    if (result !== 'failed') setEntry(null);
  }

  function act(scope: string, request: (csrf: string, key: string, confirmed: boolean) => Promise<{ message: string | null }>) {
    if (csrfToken) void run(scope, (key, confirmed) => request(csrfToken, key, confirmed));
  }

  if (loadError) return <ErrorState message={loadError} />;
  if (!records) return null;

  const dated = records.entries.filter((row) => row.date !== null).reverse();
  const names = records.goals.map((goal) => goal.goal_name);
  const history = (value: (row: SavingsEntry) => number) => names.map((name) => ({
    label: name,
    points: dated.filter((row) => row.goal_name === name)
      .map((row) => ({ date: row.date as string, value: value(row) })),
  }));
  // A goal without a projection keeps its place, so each goal has one color.
  const projections = records.goals.map((goal) => {
    const balance = goals.find((row) => row.goal_name === goal.goal_name)?.balance_eur;
    return {
      label: goal.goal_name,
      points: goal.months_to_goal && goal.projected_date && balance !== undefined
        ? [{ date: todayIso(), value: balance }, { date: goal.projected_date, value: goal.target_eur }] : [],
    };
  });
  const currencies = Object.keys(bootstrap?.rates ?? {}).sort();
  const trashCount = records.trash.length + records.term_trash.length;

  return (
    <section>
      <h2>Savings progress</h2>
      {question && <ConfirmState question={question} />}
      {(error || message) && (error ? <ErrorState message={error} /> : <p className="state-card" role="status">{message}</p>)}
      <div className="kpi-grid">
        <section className="state-card"><p className="muted">Saved this year</p><strong className="kpi-value">{eur(records.saved_this_year_eur)}</strong></section>
        <section className="state-card"><p className="muted">Interest earned</p><strong className="kpi-value">{eur(records.interest_eur)}</strong></section>
      </div>
      {goals.map((goal) => {
        const progress = records.goals.find((row) => row.goal_name === goal.goal_name);
        const locked = terms.filter((term) => term.goal_name === goal.goal_name && term.status !== 'closed')
          .reduce((sum, term) => sum + term.current_value_eur, 0);
        const total = goal.balance_eur + locked;
        return (
          <article className="state-card" key={goal.goal_name} aria-label={`${goal.goal_name} progress`}>
            <h3>{goal.goal_name}</h3>
            {goal.target_eur > 0 ? (
              <>
                <progress value={Math.min(Math.max(total / goal.target_eur, 0), 1)} aria-label={`${goal.goal_name} saved`} />
                {' '}{Math.round((total / goal.target_eur) * 100)}% of {eur(goal.target_eur)}
              </>
            ) : 'No target set'}
            {total < 0 && <strong> · Overdrawn: the balance is below zero</strong>}
            <p>
              Balance {eur(goal.balance_eur)}{locked > 0 && ` + ${eur(locked)} locked`}
              {progress && ` · Interest earned ${eur(progress.interest_eur)} · Average of the last 3 entries ${eur(progress.average_entry_eur)}`}
              {progress?.months_to_goal && progress.projected_date
                ? ` · Goal in about ${progress.months_to_goal} months (${progress.projected_date.slice(0, 7)})` : ''}
            </p>
            {goalForm?.goal.goal_name === goal.goal_name ? (
              <form className="activity-form" aria-label={`Edit goal ${goal.goal_name}`} onSubmit={saveGoal}>
                <label htmlFor="goal-edit-target">Goal target (€, 0 = none)</label>
                <input id="goal-edit-target" type="number" min="0" step="0.01" required value={goalForm.target}
                       onChange={(event) => setGoalForm({ ...goalForm, target: event.target.value })} />
                <label htmlFor="goal-edit-rate">Goal rate (% per year)</label>
                <input id="goal-edit-rate" type="number" min="0" max="100" step="0.01" required value={goalForm.rate}
                       onChange={(event) => setGoalForm({ ...goalForm, rate: event.target.value })} />
                <p className="muted">Both apply to all entries of this goal, so a new rate also changes past interest that is not posted yet.</p>
                <button type="submit" disabled={!csrfToken || busy}>Save goal</button>
                <button type="button" onClick={() => setGoalForm(null)}>Cancel</button>
              </form>
            ) : (
              <button type="button" aria-label={`Edit target and rate of ${goal.goal_name}`}
                      onClick={() => setGoalForm({ goal, target: String(goal.target_eur), rate: String(goal.interest_rate_pct) })}>
                Edit target and rate
              </button>
            )}
          </article>
        );
      })}
      {dated.length > 0 && (
        <div className="charts-grid">
          <section>
            <h3>Balance over time</h3>
            <DateLineChart ariaLabel="Balance over time" series={history((row) => row.balance_eur)} />
          </section>
          <section>
            <h3>Interest rate over time</h3>
            <DateLineChart ariaLabel="Interest rate over time" series={history((row) => row.interest_rate)}
                           format={(value) => `${value}%`} />
          </section>
          <section className="charts-wide">
            <h3>Goal projections</h3>
            {projections.every((goal) => goal.points.length === 0)
              ? <EmptyState message="No projection yet. A goal needs a target, and recent deposits larger than recent withdrawals." />
              : <DateLineChart ariaLabel="Goal projections" series={projections} />}
          </section>
        </div>
      )}
      {records.entries.length > 0 && (
        <details>
          <summary>Savings entries ({records.entries.length})</summary>
          <div className="table-scroll">
            <table aria-label="Savings entries" className="import-table">
              <thead>
                <tr>
                  <th scope="col">Date</th><th scope="col">Goal</th><th scope="col">Amount</th>
                  <th scope="col">Balance</th><th scope="col">Rate</th><th scope="col">Notes</th><th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {records.entries.map((row) => {
                  const label = `${row.goal_name} entry of ${row.date ?? 'no date'}, ${eur(row.amount_eur)}`;
                  return (
                    <Fragment key={row.id}>
                      <tr>
                        <td>{row.date ?? '—'}</td>
                        <td>{row.goal_name}</td>
                        <td>{eur(row.amount_eur)}{row.currency !== 'EUR' && <small className="muted">{` (${row.amount.toFixed(2)} ${row.currency})`}</small>}</td>
                        <td>{eur(row.balance_eur)}</td>
                        <td>{row.interest_rate}%</td>
                        <td>{row.notes}</td>
                        <td>
                          <button type="button" disabled={busy} aria-label={`Edit ${label}`} onClick={() => openEntry(row)}>Edit</button>
                          {row.owner === null && (
                            <button type="button" disabled={busy} aria-label={`Move ${label} to trash`}
                                    onClick={() => act(`trash:${row.id}`, (csrf, key, confirmed) => client.trashSavingsEntry(row.id, csrf, row.revision, key, confirmed))}>
                              Move to trash
                            </button>
                          )}
                        </td>
                      </tr>
                      {entry?.id === row.id && (
                        <tr>
                          <td colSpan={7}>
                            <form className="activity-edit-form income-edit-form" aria-label={`Edit ${label}`} onSubmit={saveEntry}>
                              {/* The money of an entry from another flow is changed there. */}
                              <label>Entry date
                                <input type="date" value={draft.date} required disabled={entry.owner !== null}
                                       onChange={(event) => setDraft({ ...draft, date: event.target.value })} />
                              </label>
                              <label>Entry amount (negative = withdrawal)
                                <input type="number" step="0.01" value={draft.amount} required disabled={entry.owner !== null}
                                       onChange={(event) => setDraft({ ...draft, amount: event.target.value })} />
                              </label>
                              <label>Entry currency
                                <select value={draft.currency} disabled={entry.owner !== null}
                                        onChange={(event) => setDraft({ ...draft, currency: event.target.value })}>
                                  {withCurrent(currencies, draft.currency).map((option) => <option key={option}>{option}</option>)}
                                </select>
                              </label>
                              <label>Entry target (€)
                                <input type="number" min="0" step="0.01" value={draft.target} required
                                       onChange={(event) => setDraft({ ...draft, target: event.target.value })} />
                              </label>
                              <label>Entry rate (% per year)
                                <input type="number" min="0" max="100" step="0.01" value={draft.rate} required disabled={entry.owner !== null}
                                       onChange={(event) => setDraft({ ...draft, rate: event.target.value })} />
                              </label>
                              <label>Entry notes
                                <input value={draft.notes} maxLength={500} disabled={entry.owner === 'term deposit'}
                                       onChange={(event) => setDraft({ ...draft, notes: event.target.value })} />
                              </label>
                              {entry.owner && <p className="muted">This entry belongs to: {entry.owner}. Its money can be changed only there.</p>}
                              <button type="submit" disabled={!csrfToken || busy}>Save entry</button>
                              <button type="button" onClick={() => setEntry(null)}>Cancel</button>
                            </form>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </details>
      )}
      {trashCount > 0 && (
        <details>
          <summary>Savings trash ({trashCount})</summary>
          {records.trash.map((row) => (
            <article className="activity-row" key={row.id}>
              <span>{row.goal_name}<small className="muted">{` · ${row.date ?? 'no date'} · ${eur(row.amount_eur)}`}</small></span>
              {row.owner === null && (
                <button type="button" disabled={busy} aria-label={`Restore ${row.goal_name} entry of ${row.date ?? 'no date'}`}
                        onClick={() => act(`restore:${row.id}`, (csrf, key, confirmed) => client.restoreSavingsRow(row.id, csrf, key, confirmed))}>Restore</button>
              )}
            </article>
          ))}
          {records.term_trash.map((row) => (
            <article className="activity-row" key={row.id}>
              <span>{row.name}<small className="muted">{` · term deposit of ${row.goal_name} · ${eur(row.amount_eur)}`}</small></span>
              <button type="button" disabled={busy} aria-label={`Restore term deposit ${row.name}`}
                      onClick={() => act(`restore-term:${row.id}`, (csrf, key) => client.restoreSavingsTerm(row.id, csrf, key))}>Restore</button>
            </article>
          ))}
        </details>
      )}
    </section>
  );
}
