import { ArrowRight, CalendarDays, ChartNoAxesColumnIncreasing, Landmark, Repeat2, Wallet } from 'lucide-react';
import { EmptyState } from '../components/States';
import type { PlanResponse, PlanSavingsGoalsResponse, PlanSavingsTermsResponse } from '../api/client';
import { Metric } from './Metric';
import { fromEur } from './money';

const periodFormat = new Intl.DateTimeFormat('en-US', {
  month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC',
});
const percentFormat = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 1 });
const visibleBudgetCount = 4;

type CategoryBudget = PlanResponse['budgets'][number];

function BudgetChart({ budgets }: { budgets: CategoryBudget[] }) {
  const ranked = [...budgets].sort((first, second) => {
    if (first.budgeted_eur <= 0 || second.budgeted_eur <= 0) {
      return Number(second.budgeted_eur > 0) - Number(first.budgeted_eur > 0)
        || first.category.localeCompare(second.category);
    }
    return second.utilization - first.utilization || first.category.localeCompare(second.category);
  });
  const rates = budgets.filter((item) => item.budgeted_eur > 0).map((item) => item.utilization);
  const minRate = Math.min(0, ...rates);
  const maxRate = Math.max(1, ...rates);
  // Steps of 25 points keep the reference line stable for small changes. Cap
  // large outliers so ordinary usage remains readable on the same scale.
  const start = Math.max(-0.5, Math.floor(minRate * 4) / 4);
  const end = Math.min(2, Math.ceil(maxRate * 4) / 4);
  const position = (rate: number) => ((rate - start) / (end - start)) * 100;

  function renderBudget(item: CategoryBudget) {
    const hasBudget = item.budgeted_eur > 0;
    const over = hasBudget && item.remaining_eur < 0;
    const rate = Math.max(start, Math.min(end, item.utilization));
    return (
      <li key={item.category} className="plan-budget-item">
        <div className="plan-budget-line">
          <strong>{item.category}</strong>
          {hasBudget && (
            <span className="plan-budget-rate" data-over={over}>
              {item.utilization < 0 ? `${percentFormat.format(-item.utilization)} net credit` : `${percentFormat.format(item.utilization)} used`}
            </span>
          )}
        </div>
        {hasBudget && (
          <div className="plan-budget-track" aria-hidden="true">
            <span className="plan-budget-fill" data-over={over} style={{
              left: `${position(Math.min(0, rate))}%`,
              width: `${Math.abs(rate) / (end - start) * 100}%`,
            }} />
            <span className="plan-budget-limit" style={{ left: `${position(1)}%` }} />
          </div>
        )}
        <div className="plan-budget-line plan-budget-detail">
          <span>{fromEur(item.actual_eur)} net spent{hasBudget && ` of ${fromEur(item.budgeted_eur)}`}</span>
          <span data-over={over}>
            {hasBudget ? `${fromEur(Math.abs(item.remaining_eur))} ${over ? 'over' : 'left'}` : 'No positive limit'}
          </span>
        </div>
      </li>
    );
  }

  return (
    <section className="panel plan-budget-overview" aria-labelledby="plan-budget-heading">
      <h2 id="plan-budget-heading">Budgets</h2>
      {ranked.length === 0 ? (
        <>
          <EmptyState message="No budgets for this period." />
          <a className="plan-action" href="#plan-budget-tools">Set a category budget <ArrowRight size={15} aria-hidden="true" /></a>
        </>
      ) : (
        <>
          <p className="plan-panel-note muted">Category limits ranked by share used.</p>
          {rates.length > 0 && (
            <div className="plan-budget-scale" aria-hidden="true">
              {start < 0 && <span style={{ left: 0 }}>{percentFormat.format(start)}</span>}
              <span style={{ left: `${position(0)}%` }}>0%</span>
              <span style={{ left: `${position(1)}%` }}>100% limit</span>
              {end > 1 && <span style={{ left: '100%' }}>{percentFormat.format(end)}</span>}
            </div>
          )}
          <ul className="plan-budget-list" role="list">{ranked.slice(0, visibleBudgetCount).map(renderBudget)}</ul>
          {ranked.length > visibleBudgetCount && (
            <details className="plan-budget-more">
              <summary>{`Show ${ranked.length - visibleBudgetCount} more ${ranked.length - visibleBudgetCount === 1 ? 'category' : 'categories'}`}</summary>
              <ul className="plan-budget-list" role="list">{ranked.slice(visibleBudgetCount).map(renderBudget)}</ul>
            </details>
          )}
          {(minRate < start || maxRate > end) && (
            <p className="plan-panel-note muted">Bar lengths are capped at {percentFormat.format(start)} to {percentFormat.format(end)}. Each row shows the actual rate.</p>
          )}
        </>
      )}
    </section>
  );
}

function SavingsAllocation({ savings, terms, unallocated, unavailable }: {
  savings: PlanSavingsGoalsResponse | null;
  terms: PlanSavingsTermsResponse | null;
  unallocated: number;
  unavailable: boolean;
}) {
  const loaded = savings !== null && terms !== null && !unavailable;
  const goalBalance = savings?.total_balance_eur ?? 0;
  const lockedBalance = terms?.locked_eur ?? 0;
  const total = goalBalance + lockedBalance;
  const canSplit = loaded && total > 0 && goalBalance >= 0 && lockedBalance >= 0;

  return (
    <section className="panel plan-allocation" aria-labelledby="plan-allocation-heading">
      <h2 id="plan-allocation-heading">Savings allocation</h2>
      {loaded ? (
        <>
          <div className="plan-allocation-total">
            <strong>{fromEur(total)}</strong>
            <span className="muted">In goals and term deposits</span>
          </div>
          {canSplit && (
            <div className="plan-allocation-track" aria-hidden="true">
              <span style={{ width: `${goalBalance / total * 100}%` }} />
            </div>
          )}
          <dl className="plan-allocation-breakdown">
            <div><dt>In savings goals</dt><dd>{fromEur(goalBalance)}</dd></div>
            <div><dt>Locked in term deposits</dt><dd>{fromEur(lockedBalance)}</dd></div>
          </dl>
          {unallocated < 0 && (
            <p className="plan-allocation-callout">Recorded spending and allocations exceed available funds by {fromEur(-unallocated)}.</p>
          )}
          {goalBalance === 0 && lockedBalance === 0 && unallocated >= 0 && (
            <p className="plan-panel-note muted">Set a goal to start assigning money to savings.</p>
          )}
        </>
      ) : (
        <p className="plan-panel-note muted">{unavailable ? 'Savings allocation is unavailable.' : 'Loading savings allocation…'}</p>
      )}
      <a className="plan-action" href="#plan-savings">Manage savings <ArrowRight size={15} aria-hidden="true" /></a>
    </section>
  );
}

export function PlanOverview({ plan, savings, terms, allocationUnavailable }: {
  plan: PlanResponse;
  savings: PlanSavingsGoalsResponse | null;
  terms: PlanSavingsTermsResponse | null;
  allocationUnavailable: boolean;
}) {
  const start = new Date(`${plan.period.start}T00:00:00Z`);
  const inclusiveEnd = new Date(Date.parse(`${plan.period.end_exclusive}T00:00:00Z`) - 86_400_000);
  const activeLoans = plan.debt.active_loan_count;
  const hasBudget = plan.budget_total_eur > 0;

  return (
    <>
      <header className="page-head">
        <h1>Plan</h1>
        <p className="plan-period"><CalendarDays size={16} aria-hidden="true" />{periodFormat.formatRange(start, inclusiveEnd)}</p>
      </header>
      <nav className="plan-shortcuts" aria-label="Planning tools">
        <a href="#plan-budget-tools">Manage budgets</a>
        <a href="#plan-savings">Savings goals</a>
        <a href="#plan-terms">Term deposits</a>
        <a href="#plan-recurring">Recurring commitments</a>
        <a href="#plan-loans">Loans</a>
        <a href="#plan-purchases">Planned purchases</a>
      </nav>
      <div className="kpi-grid metric-strip">
        <Metric icon={Wallet} label="Unallocated" value={fromEur(plan.unallocated_eur)} note="All time · after allocations" />
        <Metric icon={ChartNoAxesColumnIncreasing} label="Budget remaining" value={hasBudget ? fromEur(plan.budget_remaining_eur) : '—'}
          note={hasBudget ? `${fromEur(plan.budget_spent_eur)} of ${fromEur(plan.budget_total_eur)} net spent` : 'No spending limit set'} />
        <Metric icon={Landmark} label="Debt" value={fromEur(plan.debt.total_debt_eur)}
          note={`${activeLoans} active ${activeLoans === 1 ? 'loan' : 'loans'}`} />
        <Metric icon={Repeat2} label="Recurring / month" value={fromEur(plan.recurring_monthly_total_eur)} note="From active commitments" />
      </div>
      <div className="plan-overview-grid">
        <BudgetChart budgets={plan.budgets} />
        <SavingsAllocation savings={savings} terms={terms} unallocated={plan.unallocated_eur} unavailable={allocationUnavailable} />
      </div>
    </>
  );
}
