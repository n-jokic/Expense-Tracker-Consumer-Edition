import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ErrorState, LoadingState } from '../components/States';
import type { ApiClient, OpeningInput, OpeningPreview, SetupPreferences } from '../api/client';
import { todayIso, usePlanActions } from './planActions';
import { currencyOptions } from './SettingsPage';

type Row = Record<string, string>;
type ListKey = 'savings_goals' | 'term_deposits' | 'loans' | 'holdings';

const LISTS: Array<{
  key: ListKey; title: string; item: string; help?: string;
  columns: Array<{ key: string; label: string; type: 'text' | 'number' | 'date' }>;
}> = [
  {
    key: 'savings_goals', title: 'Savings goals', item: 'Goal',
    help: 'Liquid balance excludes money already locked in a term deposit.',
    columns: [
      { key: 'name', label: 'Goal', type: 'text' },
      { key: 'liquid_balance_eur', label: 'Liquid balance (€)', type: 'number' },
      { key: 'target_eur', label: 'Target (€)', type: 'number' },
      { key: 'interest_rate_pct', label: 'Rate %', type: 'number' },
    ],
  },
  {
    key: 'term_deposits', title: 'Term deposits', item: 'Term',
    help: 'The savings goal must be in the list above.',
    columns: [
      { key: 'goal_name', label: 'Savings goal', type: 'text' },
      { key: 'name', label: 'Term name', type: 'text' },
      { key: 'amount_eur', label: 'Principal (€)', type: 'number' },
      { key: 'annual_rate_pct', label: 'Rate %', type: 'number' },
      { key: 'start_date', label: 'Started', type: 'date' },
      { key: 'maturity_date', label: 'Matures', type: 'date' },
    ],
  },
  {
    key: 'loans', title: 'Loans', item: 'Loan',
    help: 'Enter today’s outstanding balance and remaining term, not the original loan amount.',
    columns: [
      { key: 'name', label: 'Loan', type: 'text' },
      { key: 'outstanding_eur', label: 'Outstanding now (€)', type: 'number' },
      { key: 'annual_rate_pct', label: 'Rate %', type: 'number' },
      { key: 'remaining_months', label: 'Months left', type: 'number' },
      { key: 'payment_day', label: 'Payment day', type: 'number' },
    ],
  },
  {
    key: 'holdings', title: 'Stock and ETF holdings', item: 'Holding',
    columns: [
      { key: 'symbol', label: 'Symbol', type: 'text' },
      { key: 'name', label: 'Name', type: 'text' },
      { key: 'quantity', label: 'Quantity', type: 'number' },
      { key: 'cost_eur', label: 'Total cost basis (€)', type: 'number' },
      { key: 'current_value_eur', label: 'Current value (€)', type: 'number' },
    ],
  },
];

const euro = (value: number) => `€${value.toFixed(2)}`;

/** Legacy onboarding.py: currency and budget, then the opening position. */
export function SetupPage({ client, csrfToken, displayName, onFinished, onLater }: {
  client: ApiClient;
  csrfToken: string;
  displayName: string;
  onFinished: () => void;
  onLater: () => void;
}) {
  const [step, setStep] = useState(0);
  const [stored, setStored] = useState<SetupPreferences | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [currency, setCurrency] = useState('EUR');
  const [rate, setRate] = useState('');
  const [budget, setBudget] = useState('0');
  const [asOf, setAsOf] = useState(todayIso());
  const [cash, setCash] = useState('0');
  const [rows, setRows] = useState<Record<ListKey, Row[]>>(
    { savings_goals: [], term_deposits: [], loans: [], holdings: [] });
  // The confirm button sends exactly what was previewed.
  const [preview, setPreview] = useState<{ input: OpeningInput; result: OpeningPreview } | null>(null);
  const { busy, error, run } = usePlanActions('setup', async () => {});

  const load = useCallback(async () => {
    const view = await client.setupPreferences();
    const code = view.default_currency;
    setStored(view);
    setCurrency(code);
    setRate(String(view.rates[code] ?? ''));
    setBudget(String(view.monthly_budget));
  }, [client]);

  useEffect(() => {
    load().catch((reason) => setLoadError(reason instanceof Error ? reason.message : 'Could not load the setup'));
  }, [load]);

  async function savePreferences(event: FormEvent) {
    event.preventDefault();
    if (!stored) return;
    const result = await run('preferences', (key) => client.saveSetupPreferences({
      default_currency: currency,
      rate: currency === 'EUR' ? null : Number(rate),
      monthly_budget: Number(budget || 0),
    }, csrfToken, stored.revision, key));
    if (result === 'saved') setStep(2);
    if (result === 'stale') await load().catch(() => {});
  }

  function changeRows(key: ListKey, next: Row[]) {
    setRows((current) => ({ ...current, [key]: next }));
    setPreview(null);
  }

  // An empty row is dropped. An empty cell is left out: the server uses its
  // default or names the row that needs a value.
  function filledRows(key: ListKey): Array<Record<string, string | number>> {
    const { columns } = LISTS.find((list) => list.key === key)!;
    return rows[key].map((row) => Object.fromEntries(columns
      .filter((column) => (row[column.key] ?? '').trim() !== '')
      .map((column) => [column.key, column.type === 'number' ? Number(row[column.key]) : row[column.key]])))
      .filter((row) => Object.keys(row).length > 0);
  }

  async function previewOpening(event: FormEvent) {
    event.preventDefault();
    const input: OpeningInput = {
      as_of: asOf, unallocated_cash_eur: Number(cash || 0),
      savings_goals: filledRows('savings_goals'), term_deposits: filledRows('term_deposits'),
      loans: filledRows('loans'), holdings: filledRows('holdings'),
    };
    setPreview(null);
    await run('preview', async () => {
      setPreview({ input, result: await client.previewOpening(input, csrfToken) });
      return { message: null };
    });
  }

  async function finish(input: OpeningInput) {
    const result = await run('finish', (key) => client.finishSetup(input, csrfToken, key));
    if (result === 'saved') onFinished();
    // Finished in another window, or the answer to an earlier try was lost.
    if (result === 'stale' && (await client.session().catch(() => null))?.setup_complete) onFinished();
  }

  if (loadError) {
    return <main className="page" id="main-content"><ErrorState message={loadError} /><button type="button" onClick={onLater}>Finish later</button></main>;
  }
  if (!stored) return <main className="page" id="main-content"><LoadingState message="Loading the setup…" /></main>;

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      {step === 0 && <>
        <h1>Welcome, {displayName}!</h1>
        <p className="muted">Let&apos;s get you set up. It only takes 2 minutes.</p>
        <div className="setup-cards">
          <section className="state-card"><h2>Track expenses</h2><p>Log every purchase. It takes seconds.</p></section>
          <section className="state-card"><h2>Set budgets</h2><p>Define spending limits per category.</p></section>
          <section className="state-card"><h2>Get insights</h2><p>See where your money is going automatically.</p></section>
        </div>
        <div className="setup-actions"><button type="button" onClick={() => setStep(1)}>Get started</button></div>
      </>}

      {step === 1 && <>
        <h1>Step 1 of 2: your currency and budget</h1>
        <p className="muted">You can change the currency any time in Settings.</p>
        <form className="state-card activity-form" aria-label="Currency and budget" onSubmit={savePreferences}>
          <label htmlFor="setup-currency">Display currency</label>
          <select id="setup-currency" value={currency} onChange={(event) => {
            setCurrency(event.target.value);
            setRate(String(stored.rates[event.target.value] ?? ''));
          }}>
            {currencyOptions(stored.rates).map((code) => <option key={code}>{code}</option>)}
          </select>
          {currency !== 'EUR' && <>
            <label htmlFor="setup-rate">Exchange rate (1 EUR = ? {currency})</label>
            <input id="setup-rate" type="number" min="0.0001" step="any" required value={rate} onChange={(event) => setRate(event.target.value)} />
          </>}
          <label htmlFor="setup-budget">Monthly budget (EUR)</label>
          <input id="setup-budget" type="number" min="0" step="any" aria-describedby="setup-budget-help" value={budget} onChange={(event) => setBudget(event.target.value)} />
          <small id="setup-budget-help" className="muted">Your total spending limit per month. You can set category limits later.</small>
          {error && <p className="form-error" role="alert">{error}</p>}
          <button type="submit" disabled={busy}>Save and continue</button>
        </form>
      </>}

      {step === 2 && <>
        <h1>Step 2 of 2: your opening position</h1>
        <p className="muted">Add what you have today. All amounts here are in EUR. You can add history later.</p>
        <form aria-label="Opening position" onSubmit={previewOpening}>
          <div className="state-card activity-form">
            <label htmlFor="setup-as-of">As of</label>
            <input id="setup-as-of" type="date" required max={todayIso()} value={asOf} onChange={(event) => { setAsOf(event.target.value); setPreview(null); }} />
            <label htmlFor="setup-cash">Unallocated cash (€)</label>
            <input id="setup-cash" type="number" step="any" aria-describedby="setup-cash-help" value={cash} onChange={(event) => { setCash(event.target.value); setPreview(null); }} />
            <small id="setup-cash-help" className="muted">Cash not assigned to savings, term deposits, holdings, or another purpose. It may be negative.</small>
          </div>
          {LISTS.map(({ key, title, item, help, columns }) => (
            <section className="state-card" key={key} aria-label={title}>
              <h2>{title}</h2>
              {help && <p className="muted">{help}</p>}
              {rows[key].length > 0 && <div className="table-scroll">
                <table aria-label={title} className="setup-table">
                  <thead><tr>{columns.map((column) => <th scope="col" key={column.key}>{column.label}</th>)}<th scope="col">Remove</th></tr></thead>
                  <tbody>{rows[key].map((row, index) => (
                    <tr key={index}>
                      {columns.map((column) => <td key={column.key}>
                        <input type={column.type} step={column.type === 'number' ? 'any' : undefined}
                               aria-label={`${item} ${index + 1}: ${column.label}`} value={row[column.key] ?? ''}
                               onChange={(event) => changeRows(key, rows[key].map((other, at) => (
                                 at === index ? { ...other, [column.key]: event.target.value } : other)))} />
                      </td>)}
                      <td><button type="button" aria-label={`Remove ${item.toLowerCase()} ${index + 1}`} onClick={() => changeRows(key, rows[key].filter((_, at) => at !== index))}>Remove</button></td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>}
              <div className="setup-actions"><button type="button" onClick={() => changeRows(key, [...rows[key], {}])}>Add {item.toLowerCase()}</button></div>
            </section>
          ))}
          {error && <p className="form-error" role="alert">{error}</p>}
          <div className="setup-actions">
            <button type="submit" disabled={busy}>Preview opening position</button>
            <button type="button" disabled={busy} onClick={() => void finish({
              as_of: todayIso(), unallocated_cash_eur: 0,
              savings_goals: [], term_deposits: [], loans: [], holdings: [],
            })}>Start with no opening balances</button>
          </div>
        </form>
        {preview && <section className="state-card" aria-label="Opening position preview">
          <h2>Check the result</h2>
          <table aria-label="Opening position preview">
            <tbody>
              <tr><th scope="row">Existing unallocated cash</th><td>{euro(preview.result.existing_unallocated_eur)}</td></tr>
              <tr><th scope="row">Opening cash to add</th><td>{euro(preview.result.unallocated_cash_eur)}</td></tr>
              <tr><th scope="row">Resulting unallocated cash</th><td>{euro(preview.result.resulting_unallocated_eur)}</td></tr>
            </tbody>
          </table>
          <p className="muted">
            Opening adjustment {euro(preview.result.opening_adjustment_eur)} + loans {euro(preview.result.loan_principal_eur)} − liquid
            savings {euro(preview.result.liquid_savings_eur)} − terms {euro(preview.result.term_deposits_eur)} − holding
            cost {euro(preview.result.holding_cost_eur)} = opening cash {euro(preview.result.unallocated_cash_eur)}.
          </p>
          <p>Confirming adds these records in one transaction. You can edit single records later.</p>
          <button type="button" disabled={busy} onClick={() => void finish(preview.input)}>Confirm and finish</button>
        </section>}
      </>}
      <div className="setup-actions"><button type="button" disabled={busy} onClick={onLater}>Finish later</button></div>
    </main>
  );
}
