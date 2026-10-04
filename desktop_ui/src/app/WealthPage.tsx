import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, PlanSavingsTermsResponse, WealthResponse } from '../api/client';

export function WealthPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [wealth, setWealth] = useState<WealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Term deposits come from the canonical term read (GET /plan/savings/terms),
  // not from /wealth — the Wealth response no longer duplicates them.
  const [terms, setTerms] = useState<PlanSavingsTermsResponse | null>(null);
  const [termsError, setTermsError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.wealth().then(setWealth).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Wealth');
    });
    client.savingsTerms().then(setTerms).catch((reason) => {
      setTermsError(reason instanceof Error ? reason.message : 'Could not load term deposits');
    });
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Wealth</h1><EmptyState message="Wealth is ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!wealth) return <main className="page" id="main-content"><LoadingState message="Loading your net worth…" /></main>;

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Wealth</h1>
      <p className="muted">{wealth.as_of} · your private balance sheet</p>
      <div className="kpi-grid">
        <section className="state-card"><p className="muted">Net worth</p><strong className="kpi-value">€{wealth.net_worth_eur.toFixed(2)}</strong></section>
        <section className="state-card"><p className="muted">Savings</p><strong className="kpi-value">€{wealth.savings_eur.toFixed(2)}</strong></section>
        <section className="state-card"><p className="muted">Locked</p><strong className="kpi-value">€{wealth.locked_eur.toFixed(2)}</strong></section>
        <section className="state-card"><p className="muted">Portfolio</p><strong className="kpi-value">€{wealth.portfolio_eur.toFixed(2)}</strong></section>
        <section className="state-card"><p className="muted">Debt</p><strong className="kpi-value">€{wealth.debt_eur.toFixed(2)}</strong></section>
      </div>
      <section>
        <h2>Holdings</h2>
        {wealth.holdings.length === 0 ? <EmptyState message="No portfolio holdings yet." /> : (
          <div className="table-scroll">
            <table aria-label="Portfolio holdings" className="import-table">
              <thead>
                <tr>
                  <th scope="col">Symbol</th>
                  <th scope="col">Name</th>
                  <th scope="col">Quantity</th>
                  <th scope="col">Currency</th>
                  <th scope="col">Cost (EUR)</th>
                  <th scope="col">Last price</th>
                  <th scope="col">Value (EUR)</th>
                  <th scope="col">Gain (EUR)</th>
                </tr>
              </thead>
              <tbody>
                {wealth.holdings.map((holding) => (
                  <tr key={holding.id}>
                    <td>{holding.symbol}</td>
                    <td>{holding.name}</td>
                    <td>{holding.quantity}</td>
                    <td>{holding.currency}</td>
                    <td>€{holding.cost_eur.toFixed(2)}</td>
                    <td>{holding.last_price}{holding.last_price_date ? <small className="muted">{` · ${holding.last_price_date}`}</small> : null}</td>
                    <td>€{holding.value_eur.toFixed(2)}</td>
                    <td>{formatGain(holding.value_eur - holding.cost_eur)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section>
        <h2>Term deposits</h2>
        {termsError && <ErrorState message={termsError} />}
        {termsError !== null
          ? null
          : terms === null
            ? null
            : terms.terms.length === 0
              ? <EmptyState message="No term deposits yet." />
              : (
            <div className="table-scroll">
              <table aria-label="Term deposits" className="import-table">
                <thead>
                  <tr>
                    <th scope="col">Goal</th>
                    <th scope="col">Name</th>
                    <th scope="col">Current value (EUR)</th>
                    <th scope="col">Maturity value (EUR)</th>
                    <th scope="col">Matures</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {terms.terms.map((term) => (
                    <tr key={term.id}>
                      <td>{term.goal_name}</td>
                      <td>{term.name}</td>
                      <td>€{term.current_value_eur.toFixed(2)}</td>
                      <td>€{term.maturity_value_eur.toFixed(2)}</td>
                      <td>{maturityChip(term.days_left, term.matured)}</td>
                      <td>{term.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
              )}
      </section>
    </main>
  );
}

// Legacy portfolio Gain column: signed EUR, sign before the currency;
// zero (incl. -0) renders unsigned, never as "-€0.00".
function formatGain(gain: number): string {
  if (gain === 0) return '€0.00'; // -0 === 0, so this guards negative zero too
  return gain > 0 ? `+€${gain.toFixed(2)}` : `-€${Math.abs(gain).toFixed(2)}`;
}

// days-left chip, or the matured flag once the maturity date has passed;
// undated terms have neither.
function maturityChip(daysLeft: number | null, matured: boolean): string {
  if (matured) return 'Matured';
  if (daysLeft === null) return '—';
  return `${daysLeft} days left`;
}
