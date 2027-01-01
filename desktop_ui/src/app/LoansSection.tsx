import { useEffect, useState, type FormEvent } from 'react';
import type { ApiClient, Bootstrap, FeeType, LoanItem, PlanResponse } from '../api/client';
import { EmptyState, ErrorState } from '../components/States';
import { todayIso, usePlanActions, withCurrent } from './planActions';
import { fromEur, fromRecord } from './money';

function emptyTerms() {
  return {
    name: '', principal: '', currency: 'EUR', rate: '6', start: todayIso(), term: '36',
    day: '1', feeType: 'fixed' as FeeType, feeValue: '0', notes: '',
  };
}

export function LoansSection({ client, csrfToken, bootstrap, debt, onChanged }: {
  client: ApiClient;
  csrfToken: string | null;
  bootstrap: Bootstrap | null;
  debt: PlanResponse['debt'];
  onChanged: () => Promise<void>;
}) {
  const [loans, setLoans] = useState<LoanItem[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // One form at a time: 'terms' without a loan means a new loan.
  const [form, setForm] = useState<{ kind: 'terms' | 'payment' | 'early' | 'delete'; loan: LoanItem | null } | null>(null);
  const [terms, setTerms] = useState(emptyTerms);
  const [amount, setAmount] = useState('');
  const [date, setDate] = useState(todayIso());
  const [saveFee, setSaveFee] = useState(false);

  async function reload() {
    try {
      setLoans((await client.loans()).items);
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load loans');
    }
  }

  const { busy, error, message, run } = usePlanActions('loan', async () => {
    await Promise.all([reload(), onChanged()]);
  });

  useEffect(() => { void reload(); }, [client]);

  const currencies = Object.keys(bootstrap?.rates ?? {}).sort();
  const active = loans?.filter((loan) => loan.status !== 'paid_off') ?? [];
  const archived = loans?.filter((loan) => loan.status === 'paid_off') ?? [];
  const fee = terms.feeType === 'percent'
    ? Number(amount) * Number(terms.feeValue) / 100 : Number(terms.feeValue);

  function openForm(kind: 'terms' | 'payment' | 'early' | 'delete', loan: LoanItem | null) {
    setForm({ kind, loan });
    setTerms(loan ? {
      name: loan.name, principal: String(loan.principal), currency: loan.currency,
      rate: String(loan.annual_rate), start: loan.start_date ?? '', term: String(loan.term_months),
      day: String(loan.payment_day), feeType: loan.early_repayment_surcharge_type,
      feeValue: String(loan.early_repayment_surcharge_value), notes: loan.notes,
    } : emptyTerms());
    setAmount(String((kind === 'early' ? loan?.payoff_amount : loan?.expected_payment) ?? ''));
    setDate(todayIso());
    setSaveFee(false);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !form) return;
    const { kind, loan } = form;
    const result = await run(`${kind}:${loan?.id ?? 'new'}`, (key) => {
      if (loan && kind === 'payment') {
        return client.payLoan(loan.id, { amount: Number(amount), date }, csrfToken, loan.revision, key);
      }
      if (loan && kind === 'early') {
        return client.repayLoanEarly(loan.id, {
          principal: Number(amount), fee_type: terms.feeType, fee_value: Number(terms.feeValue),
          date, save_fee_as_default: saveFee,
        }, csrfToken, loan.revision, key);
      }
      if (loan && kind === 'delete') {
        return client.deleteLoan(loan.id, csrfToken, loan.revision, key);
      }
      const body = {
        name: terms.name.trim(), principal: Number(terms.principal), currency: terms.currency,
        annual_rate: Number(terms.rate), start_date: terms.start, term_months: Number(terms.term),
        payment_day: Number(terms.day), early_repayment_surcharge_type: terms.feeType,
        early_repayment_surcharge_value: Number(terms.feeValue), notes: terms.notes,
      };
      return loan ? client.updateLoan(loan.id, body, csrfToken, loan.revision, key)
        : client.createLoan(body, csrfToken, key);
    });
    if (result !== 'failed') setForm(null);
  }

  function setArchived(loan: LoanItem, value: boolean) {
    if (!csrfToken) return;
    void run(`archive:${loan.id}`, (key) =>
      client.setLoanArchived(loan.id, value, csrfToken, loan.revision, key));
  }

  const feeFields = (
    <div className="inline-form">
      <div>
        <label htmlFor="loan-fee-type">Early repayment fee</label>
        <select id="loan-fee-type" value={terms.feeType}
                onChange={(event) => setTerms({ ...terms, feeType: event.target.value as FeeType })}>
          <option value="fixed">Fixed amount ({terms.currency})</option>
          <option value="percent">Percentage</option>
        </select>
      </div>
      <div>
        <label htmlFor="loan-fee-value">Fee value</label>
        <input id="loan-fee-value" type="number" min="0" step="0.01" required value={terms.feeValue}
               max={terms.feeType === 'percent' ? 100 : undefined}
               onChange={(event) => setTerms({ ...terms, feeValue: event.target.value })} />
      </div>
    </div>
  );

  const titles = {
    terms: form?.loan ? `Edit ${form.loan.name}` : 'New loan',
    payment: `Log payment for ${form?.loan?.name}`,
    early: `Early repayment of ${form?.loan?.name}`,
    delete: `Delete ${form?.loan?.name}?`,
  };

  function renderLoan(loan: LoanItem) {
    return (
      <article className="state-card" key={loan.id} aria-label={loan.name}>
        <h3>{loan.name}</h3>
        <progress value={loan.repaid_ratio} aria-label={`${loan.name} repaid`} />
        {' '}{Math.round(loan.repaid_ratio * 100)}% repaid
        {loan.overdue && <strong> · Payment overdue</strong>}
        <p>
          Remaining {loan.remaining === null ? `${fromEur(loan.remaining_eur)} (no rate for ${loan.currency})`
            : fromRecord(loan.remaining_eur, loan.remaining, loan.currency)}
          {' · '}{loan.annual_rate}% · {loan.term_months} months · payment day {loan.payment_day}
        </p>
        {loan.status === 'active' && (
          <p>
            Monthly {fromEur(loan.monthly_payment_eur)}
            {' '}(next: {fromEur(loan.next_interest_eur)} interest, {fromEur(loan.next_principal_eur)} principal)
            {' · '}
            {loan.payoff_date ? `Paid off by ${loan.payoff_date} (${loan.remaining_months} months)`
              : 'Never paid off at this payment'}
          </p>
        )}
        <p>Interest and fees paid {fromEur(loan.interest_paid_eur)} · Total cost {fromEur(loan.total_cost_eur)}</p>
        {loan.notes && <p>{loan.notes}</p>}
        <div>
          {loan.status === 'active' ? (
            <>
              <button type="button" disabled={busy} aria-label={`Log payment for ${loan.name}`}
                      onClick={() => openForm('payment', loan)}>Log payment</button>
              {' '}
              <button type="button" disabled={busy || loan.remaining_eur <= 0} aria-label={`Repay ${loan.name} early`}
                      onClick={() => openForm('early', loan)}>Early repayment</button>
              {' '}
              <button type="button" disabled={busy} aria-label={`Mark ${loan.name} paid off`}
                      onClick={() => setArchived(loan, true)}>Mark paid off</button>
            </>
          ) : (
            <button type="button" disabled={busy} aria-label={`Reopen ${loan.name}`}
                    onClick={() => setArchived(loan, false)}>Reopen</button>
          )}
          {' '}
          <button type="button" disabled={busy} aria-label={`Edit ${loan.name}`}
                  onClick={() => openForm('terms', loan)}>Edit</button>
          {' '}
          <button type="button" disabled={busy} aria-label={`Delete ${loan.name}`}
                  onClick={() => openForm('delete', loan)}>Delete</button>
        </div>
        <details>
          <summary>Payments ({loan.payments.length})</summary>
          {loan.payments.map((payment) => (
            <article className="activity-row" key={payment.id}>
              <span>{payment.date}<small className="muted">{payment.type === 'early' ? ' · Early repayment' : ' · Payment'}</small></span>
              <strong>
                {fromEur(payment.amount_eur)}
                {payment.surcharge_eur > 0 && ` (fee ${fromEur(payment.surcharge_eur)})`}
              </strong>
            </article>
          ))}
        </details>
      </article>
    );
  }

  return (
    <section className="panel">
      <h2 id="loans-heading">Loans</h2>
      {debt.active_loan_count > 0 && (
        <p className="muted">
          Total debt {fromEur(debt.total_debt_eur)} · {fromEur(debt.monthly_payments_eur)} per month
          {debt.debt_free_date && ` · debt-free by ${debt.debt_free_date}`}
        </p>
      )}
      {form ? (
        <form className="state-card activity-form" aria-label={titles[form.kind]} onSubmit={submit}>
          <h3>{titles[form.kind]}</h3>
          {form.kind === 'terms' && (
            <>
              <label htmlFor="loan-name">Loan name</label>
              <input id="loan-name" value={terms.name} maxLength={120} required
                     onChange={(event) => setTerms({ ...terms, name: event.target.value })} />
              <div className="inline-form">
                <div>
                  <label htmlFor="loan-principal">Principal</label>
                  <input id="loan-principal" type="number" min="0.01" step="0.01" value={terms.principal} required
                         onChange={(event) => setTerms({ ...terms, principal: event.target.value })} />
                </div>
                <div>
                  <label htmlFor="loan-currency">Loan currency</label>
                  <select id="loan-currency" value={terms.currency}
                          onChange={(event) => setTerms({ ...terms, currency: event.target.value })}>
                    {withCurrent(currencies, terms.currency).map((option) => <option key={option}>{option}</option>)}
                  </select>
                </div>
              </div>
              <div className="inline-form">
                <div>
                  <label htmlFor="loan-rate">Interest (% per year)</label>
                  <input id="loan-rate" type="number" min="0" max="100" step="0.01" value={terms.rate} required
                         onChange={(event) => setTerms({ ...terms, rate: event.target.value })} />
                </div>
                <div>
                  <label htmlFor="loan-start">Loan start date</label>
                  <input id="loan-start" type="date" value={terms.start} required
                         onChange={(event) => setTerms({ ...terms, start: event.target.value })} />
                </div>
              </div>
              <div className="inline-form">
                <div>
                  <label htmlFor="loan-term">Duration (months)</label>
                  <input id="loan-term" type="number" min="1" max="600" value={terms.term} required
                         onChange={(event) => setTerms({ ...terms, term: event.target.value })} />
                </div>
                <div>
                  <label htmlFor="loan-day">Payment day</label>
                  <input id="loan-day" type="number" min="1" max="31" value={terms.day} required
                         onChange={(event) => setTerms({ ...terms, day: event.target.value })} />
                </div>
              </div>
              {feeFields}
              <label htmlFor="loan-notes">Loan notes</label>
              <input id="loan-notes" value={terms.notes} maxLength={500}
                     onChange={(event) => setTerms({ ...terms, notes: event.target.value })} />
            </>
          )}
          {(form.kind === 'payment' || form.kind === 'early') && (
            <>
              <label htmlFor="loan-amount">{form.kind === 'early' ? 'Principal' : 'Payment'} ({terms.currency})</label>
              <input id="loan-amount" type="number" min="0.01" step="0.01" value={amount} required
                     onChange={(event) => setAmount(event.target.value)} />
              <label htmlFor="loan-date">Payment date</label>
              <input id="loan-date" type="date" value={date} required
                     max={form.kind === 'early' ? todayIso() : undefined}
                     onChange={(event) => setDate(event.target.value)} />
            </>
          )}
          {form.kind === 'early' && (
            <>
              {form.loan && form.loan.payoff_amount !== form.loan.remaining && (
                <p>To close the loan today, repay {form.loan.payoff_amount?.toFixed(2)} {terms.currency}. This includes the interest of this month.</p>
              )}
              {feeFields}
              <label>
                <input type="checkbox" checked={saveFee} onChange={(event) => setSaveFee(event.target.checked)} />
                {' '}Save as the default fee of this loan
              </label>
              <p>Total expense: {(Number(amount) + fee).toFixed(2)} {terms.currency}, of which {fee.toFixed(2)} is the fee.</p>
            </>
          )}
          {form.kind === 'delete' && (
            <p>The loan is removed. Payments that you already logged remain as expenses.</p>
          )}
          <button type="submit" disabled={!csrfToken || busy}>
            {form.kind === 'delete' ? 'Delete loan' : form.kind === 'terms' ? 'Save loan' : 'Log payment'}
          </button>
          <button type="button" onClick={() => setForm(null)}>Cancel</button>
        </form>
      ) : (
        <button type="button" onClick={() => openForm('terms', null)}>New loan</button>
      )}
      {(error ?? loadError) && <ErrorState message={(error ?? loadError) as string} />}
      {message && <p className="state-card" role="status">{message}</p>}
      {loans && active.length === 0 && <EmptyState message="No active loans." />}
      {active.map(renderLoan)}
      {archived.length > 0 && (
        <details>
          <summary>Paid-off loans ({archived.length})</summary>
          {archived.map(renderLoan)}
        </details>
      )}
    </section>
  );
}
