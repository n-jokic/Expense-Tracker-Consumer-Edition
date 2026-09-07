import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, WealthResponse } from '../api/client';

export function WealthPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [wealth, setWealth] = useState<WealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.wealth().then(setWealth).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load Wealth');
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
      <div className="plan-grid">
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
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <section>
          <h2>Term accounts</h2>
          {wealth.term_accounts.length === 0 ? <EmptyState message="No term accounts yet." /> : wealth.term_accounts.map((account) => (
            <p className="activity-row" key={account.id}>
              <span>{account.name}<small className="muted">{` · ${account.goal_name} · ${account.annual_rate}%`}</small></span>
              <strong>€{account.amount_eur.toFixed(2)}</strong>
            </p>
          ))}
        </section>
      </div>
    </main>
  );
}
