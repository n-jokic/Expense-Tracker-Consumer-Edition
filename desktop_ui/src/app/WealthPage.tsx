import { useEffect, useState } from 'react';
import { ArrowDown, CalendarDays, Landmark, Wallet } from 'lucide-react';
import { PortfolioSection } from './PortfolioSection';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, PlanSavingsTermsResponse, WealthResponse } from '../api/client';
import { fromEur } from './money';
import './wealth.css';

const shareFormat = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 1 });

function BalanceSheet({ wealth }: { wealth: WealthResponse }) {
  const assets = wealth.unallocated_eur + wealth.savings_eur + wealth.portfolio_eur;
  // Wealth's savings subtotal already includes the value of locked deposits.
  const mix = [
    { key: 'cash', label: 'Unallocated cash', value: wealth.unallocated_eur },
    { key: 'liquid', label: 'Liquid savings', value: wealth.savings_eur - wealth.locked_eur },
    { key: 'locked', label: 'Locked', value: wealth.locked_eur },
    { key: 'portfolio', label: 'Portfolio', value: wealth.portfolio_eur },
  ];
  const hasNegativeBalance = mix.some(({ value }) => value < 0);
  const showShares = assets > 0 && !hasNegativeBalance;

  return (
    <div className="wealth-overview">
      <section className="panel wealth-worth" aria-labelledby="wealth-worth-heading">
        <h2 id="wealth-worth-heading"><Wallet size={18} aria-hidden="true" />Net worth</h2>
        <strong className="wealth-worth-value" data-negative={wealth.net_worth_eur < 0}>{fromEur(wealth.net_worth_eur)}</strong>
        <p className="muted">Cash, savings and investments less debt</p>
        <dl className="wealth-worth-totals">
          <div><dt>Total assets</dt><dd>{fromEur(assets)}</dd></div>
          <div><dt>Debt</dt><dd>{fromEur(wealth.debt_eur)}</dd></div>
        </dl>
      </section>
      <section className="panel wealth-composition" aria-labelledby="wealth-mix-heading">
        <div className="wealth-mix-header">
          <h2 id="wealth-mix-heading"><Landmark size={17} aria-hidden="true" />Asset mix</h2>
          <p>Savings <strong>{fromEur(wealth.savings_eur)}</strong></p>
        </div>
        {showShares ? (
          <div className="wealth-mix-bar" aria-hidden="true">
            {mix.filter(({ value }) => value > 0).map(({ key, value }) => (
              <span key={key} data-asset={key} style={{ width: `${value / assets * 100}%` }} />
            ))}
          </div>
        ) : (
          <p className="wealth-mix-note muted">
            {hasNegativeBalance ? 'Asset shares are unavailable while a balance is negative.' : 'No assets to break down yet.'}
          </p>
        )}
        {wealth.unallocated_eur < 0 && (
          <p className="wealth-mix-note">
            Unallocated cash is below zero and lowers your net worth: your recorded expenses, savings and investments
            are more than your recorded income and loans. Usually an income entry is missing.
          </p>
        )}
        <dl className="wealth-mix-rows" data-shares={showShares}>
          {mix.map(({ key, label, value }) => (
            <div className="wealth-mix-row" data-asset={key} key={key}>
              <dt><span aria-hidden="true" />{label}</dt>
              <dd>{fromEur(value)}</dd>
              {showShares && <dd className="wealth-mix-share" title="Share of total assets">{shareFormat.format(value / assets)}</dd>}
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}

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

  if (!live) return <main className="page" id="main-content"><h1>Wealth</h1><EmptyState message="Wealth is ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!wealth) return <main className="page" id="main-content"><LoadingState message="Loading your net worth…" /></main>;

  return (
    <main className="page wealth-page" id="main-content">
      <header className="page-head wealth-header">
        <h1>Wealth</h1>
        <p className="wealth-as-of"><CalendarDays size={15} aria-hidden="true" />As of <time dateTime={wealth.as_of}>{wealth.as_of}</time></p>
      </header>
      <BalanceSheet wealth={wealth} />
      <nav className="wealth-jump" aria-label="Wealth sections">
        <a href="#wealth-portfolio">Portfolio <ArrowDown size={14} aria-hidden="true" /></a>
        <a href="#wealth-terms">Term deposits <ArrowDown size={14} aria-hidden="true" /></a>
      </nav>
      <div className="wealth-portfolio" id="wealth-portfolio" tabIndex={-1}>
        <PortfolioSection client={client} csrfToken={csrfToken} onChanged={reloadWealth} />
      </div>
      <section className="panel wealth-terms" id="wealth-terms" aria-labelledby="wealth-terms-heading" tabIndex={-1}>
        <h2 id="wealth-terms-heading">Term deposits</h2>
        {termsError !== null ? <ErrorState message={termsError} /> : terms === null ? (
          <LoadingState message="Loading term deposits…" />
        ) : terms.terms.length === 0 ? <EmptyState message="No term deposits yet." /> : (
          <div className="table-scroll" role="region" aria-label="Term deposit records" tabIndex={0}>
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
                    <td>
                      <span className="wealth-maturity" data-matured={term.matured}>
                        {maturityLabel(term.days_left, term.matured)}
                      </span>
                    </td>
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
function maturityLabel(daysLeft: number | null, matured: boolean): string {
  if (matured) return 'Matured';
  if (daysLeft === null) return '—';
  return `${daysLeft} days left`;
}
