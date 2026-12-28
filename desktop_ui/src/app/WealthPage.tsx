import { useEffect, useState } from 'react';
import { PortfolioSection } from './PortfolioSection';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, PlanSavingsTermsResponse, WealthResponse } from '../api/client';
import { fromEur } from './money';

export function WealthPage({ client, live, csrfToken = null }: { client: ApiClient; live: boolean; csrfToken?: string | null }) {
  const [wealth, setWealth] = useState<WealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Term deposits come from the canonical term read (GET /plan/savings/terms),
  // not from /wealth — the Wealth response no longer duplicates them.
  const [terms, setTerms] = useState<PlanSavingsTermsResponse | null>(null);
  const [termsError, setTermsError] = useState<string | null>(null);

  // After a trade, a failed reload keeps the page: the old totals stay.
  async function reloadWealth() {
    setWealth(await client.wealth().catch(() => wealth));
  }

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
        <section className="state-card"><p className="muted">Net worth</p><strong className="kpi-value">{fromEur(wealth.net_worth_eur)}</strong></section>
        <section className="state-card"><p className="muted">Savings</p><strong className="kpi-value">{fromEur(wealth.savings_eur)}</strong></section>
        <section className="state-card"><p className="muted">Locked</p><strong className="kpi-value">{fromEur(wealth.locked_eur)}</strong></section>
        <section className="state-card"><p className="muted">Portfolio</p><strong className="kpi-value">{fromEur(wealth.portfolio_eur)}</strong></section>
        <section className="state-card"><p className="muted">Debt</p><strong className="kpi-value">{fromEur(wealth.debt_eur)}</strong></section>
      </div>
      <PortfolioSection client={client} csrfToken={csrfToken} onChanged={reloadWealth} />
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
                    <th scope="col">Current value</th>
                    <th scope="col">Maturity value</th>
                    <th scope="col">Matures</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {terms.terms.map((term) => (
                    <tr key={term.id}>
                      <td>{term.goal_name}</td>
                      <td>{term.name}</td>
                      <td>{fromEur(term.current_value_eur)}</td>
                      <td>{fromEur(term.maturity_value_eur)}</td>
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

// days-left chip, or the matured flag once the maturity date has passed;
// undated terms have neither.
function maturityChip(daysLeft: number | null, matured: boolean): string {
  if (matured) return 'Matured';
  if (daysLeft === null) return '—';
  return `${daysLeft} days left`;
}
