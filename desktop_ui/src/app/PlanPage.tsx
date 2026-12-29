import { Fragment, useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { LoansSection } from './LoansSection';
import { PurchasesSection } from './PurchasesSection';
import { RecurringSection } from './RecurringSection';
import { SavingsRecordsSection, TermEditForm } from './SavingsRecordsSection';
import {
  createOperationKeys, withOperationKey,
  type ApiClient, type Bootstrap, type BudgetRow, type BudgetSuggestion,
  type BudgetUpsertInput, type PlanBudgetsResponse,
  type PlanResponse, type PlanSavingsGoalsResponse, type PlanSavingsTermsResponse,
  type SavingsCreateInput, type SavingsDepositInput, type SavingsGoalRow,
  type SavingsTermOpenInput, type SavingsTermRow,
} from '../api/client';
import { fromEur } from './money';
import { coveredDates } from './period';
import { useSectionLinks } from './sectionLinks';

// "/plan#recurring" opens the section with the heading id "recurring-heading".
const SECTIONS = [
  ['add-budget', 'Add or update budget'], ['overall-budget', 'Overall monthly budget'], ['budgets', 'Budgets'],
  ['savings', 'Savings goals'], ['terms', 'Term deposits'], ['progress', 'Savings progress'],
  ['recurring', 'Recurring commitments'], ['loans', 'Loans'], ['purchases', 'Planned purchases'],
];

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December'] as const;

const CONFLICT_HINT = 'The operation may have already succeeded — check the budget rows before retrying.';
const NOT_FOUND_HINT = 'The budget was possibly already deleted.';
const SAVINGS_CONFLICT_HINT = 'The operation may have already succeeded — check the goals list before retrying.';
// Only these 409s mean the outcome is unknown; a domain conflict such as
// GOAL_NAME_TAKEN must surface verbatim without the replay hint.
const IDEMPOTENCY_CONFLICT_CODES = new Set(['IDEMPOTENCY_UNKNOWN_OUTCOME', 'IDEMPOTENCY_KEY_REUSED']);

// The data changed after this page read it. Nothing was saved, so the page
// shows the current data for the next try.
function isRevisionConflict(reason: unknown): boolean {
  return (reason as { code?: string }).code === 'PLAN_REVISION_CONFLICT';
}

function actionErrorMessage(reason: unknown, fallback: string): string {
  const message = reason instanceof Error ? reason.message : fallback;
  const status = (reason as { status?: number }).status;
  if (status === 404) return `${message} ${NOT_FOUND_HINT}`;
  if (status === 409 && !isRevisionConflict(reason)) return `${message} ${CONFLICT_HINT}`;
  return message;
}

function savingsActionErrorMessage(reason: unknown, fallback: string): string {
  const message = reason instanceof Error ? reason.message : fallback;
  const status = (reason as { status?: number }).status;
  const code = (reason as { code?: string }).code ?? '';
  // INSUFFICIENT_FUNDS and GOAL_NOT_EMPTY (422) carry the amounts/blockers in
  // the message itself, so it must surface verbatim — no hints appended.
  if (status === 409 && IDEMPOTENCY_CONFLICT_CODES.has(code)) {
    return `${message} ${SAVINGS_CONFLICT_HINT}`;
  }
  return message;
}

function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

// Term-deposit maturity default: one calendar year out. The Date constructor
// rolls Feb 29 over to Mar 1 in non-leap target years.
function plusOneYearIso(): string {
  const now = new Date();
  const next = new Date(now.getFullYear() + 1, now.getMonth(), now.getDate());
  return `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}-${String(next.getDate()).padStart(2, '0')}`;
}

function budgetName(row: BudgetRow): string {
  const scope = row.subcategory ? `${row.category} › ${row.subcategory}` : row.category;
  return `${scope} budget for ${MONTHS[row.month - 1]} ${row.year}`;
}

export function PlanPage({ client, live, csrfToken }: {
  client: ApiClient;
  live: boolean;
  csrfToken: string | null;
}) {
  const [plan, setPlan] = useState<PlanResponse | null>(null);
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [budgets, setBudgets] = useState<PlanBudgetsResponse | null>(null);
  const [suggestions, setSuggestions] = useState<BudgetSuggestion[] | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [budgetsError, setBudgetsError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [overallBusy, setOverallBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [year, setYear] = useState(String(new Date().getFullYear()));
  const [month, setMonth] = useState(String(new Date().getMonth() + 1));
  const [category, setCategory] = useState('');
  const [subcategory, setSubcategory] = useState('');
  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState('EUR');
  const [overallAmount, setOverallAmount] = useState('');
  const [overallCurrency, setOverallCurrency] = useState('EUR');
  // ── Savings money-flow state (Wave 5D-2) ───────────────────────────────────
  const [savings, setSavings] = useState<PlanSavingsGoalsResponse | null>(null);
  const [savingsError, setSavingsError] = useState<string | null>(null);
  const [savingsBusyScope, setSavingsBusyScope] = useState<string | null>(null);
  const [activeGoalForm, setActiveGoalForm] = useState<{ goal: string; action: 'deposit' | 'withdraw' | 'rename' } | null>(null);
  const [goalName, setGoalName] = useState('');
  const [goalTarget, setGoalTarget] = useState('');
  const [goalCurrency, setGoalCurrency] = useState('EUR');
  const [goalInterestRate, setGoalInterestRate] = useState('');
  const [goalInitialDeposit, setGoalInitialDeposit] = useState('');
  const [goalInitialDate, setGoalInitialDate] = useState(todayIso());
  const [movementAmount, setMovementAmount] = useState('');
  const [movementCurrency, setMovementCurrency] = useState('EUR');
  const [movementDate, setMovementDate] = useState(todayIso());
  const [movementNotes, setMovementNotes] = useState('');
  const [renameName, setRenameName] = useState('');
  // ── Savings term deposits (Wave 5E-2) ──────────────────────────────────────
  const [terms, setTerms] = useState<PlanSavingsTermsResponse | null>(null);
  const [termsError, setTermsError] = useState<string | null>(null);
  const [termBusyScope, setTermBusyScope] = useState<string | null>(null);
  const [termGoal, setTermGoal] = useState('');
  const [termName, setTermName] = useState('');
  const [termAmount, setTermAmount] = useState('');
  const [termCurrency, setTermCurrency] = useState('EUR');
  const [termRate, setTermRate] = useState('3.0');
  const [termStart, setTermStart] = useState(todayIso());
  const [termMaturity, setTermMaturity] = useState(plusOneYearIso());
  const [termNotes, setTermNotes] = useState('');
  const [editingTerm, setEditingTerm] = useState<string | null>(null);
  const operationKeys = useMemo(() => createOperationKeys('plan'), []);

  useSectionLinks(plan !== null);

  function operationKey(scope: string) {
    return operationKeys.key(scope);
  }

  function releaseOperationKey(scope: string) {
    operationKeys.release(scope);
  }

  // Refreshers never reject: a failed reload after a successful mutation must
  // not surface as "could not save" — they report through their own state.
  async function refreshBudgetRows() {
    try {
      setBudgets(await client.planBudgets());
      setBudgetsError(null);
    } catch (reason) {
      setBudgetsError(reason instanceof Error ? reason.message : 'Could not load budget rows');
    }
  }

  async function refreshPlanSummary() {
    try {
      setPlan(await client.plan());
    } catch (reason) {
      setFormError((current) => current
        ?? (reason instanceof Error ? reason.message : 'Could not refresh the plan summary.'));
    }
  }

  async function refreshSavingsGoals() {
    try {
      setSavings(await client.savingsGoals());
      setSavingsError(null);
    } catch (reason) {
      setSavingsError(reason instanceof Error ? reason.message : 'Could not load savings goals');
    }
  }

  async function refreshSavingsTerms() {
    try {
      setTerms(await client.savingsTerms());
      setTermsError(null);
    } catch (reason) {
      setTermsError(reason instanceof Error ? reason.message : 'Could not load term deposits');
    }
  }

  useEffect(() => {
    if (!live) return;
    let active = true;
    client.plan().then((data) => {
      if (active) setPlan(data);
    }).catch((reason) => {
      if (active) setError(reason instanceof Error ? reason.message : 'Could not load Plan');
    });
    client.bootstrap().then((data) => {
      if (!active) return;
      setBootstrap(data);
      const fallbackCurrency = data.settings.default_currency
        || Object.keys(data.rates)[0] || 'EUR';
      setCategory((current) => current || data.taxonomy.categories[0] || '');
      setCurrency((current) => current || fallbackCurrency);
      setOverallCurrency((current) => current || fallbackCurrency);
      setGoalCurrency((current) => current || fallbackCurrency);
      setTermCurrency((current) => current || fallbackCurrency);
    }).catch((reason) => {
      if (active) setFormError(reason instanceof Error ? reason.message : 'Could not load categories');
    });
    void refreshBudgetRows();
    void refreshSavingsGoals();
    void refreshSavingsTerms();
    return () => { active = false; };
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><h1>Plan</h1><EmptyState message="Plan is ready for the next feature slice." /></main>;
  if (error && !plan) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!plan) return <main className="page" id="main-content"><LoadingState message="Loading your plan…" /></main>;

  const budgetRows = budgets?.rows ?? [];
  const overallBudget = budgets?.overall_budget_eur ?? 0;
  const monthSpent = budgets?.month_spent_eur ?? 0;
  const categories = bootstrap?.taxonomy.categories ?? [];
  const subcategoryOptions = bootstrap?.taxonomy.subcategories[category] ?? [];

  function currencyOptions(current: string): string[] {
    const supported = Object.keys(bootstrap?.rates ?? {}).sort();
    return current && !supported.includes(current) ? [current, ...supported] : supported;
  }

  async function suggestBudgets() {
    setFormError(null);
    try {
      setSuggestions(await client.budgetSuggestions());
    } catch (reason) {
      setFormError(actionErrorMessage(reason, 'Could not load suggestions.'));
    }
  }

  // Fills the form only. The amount is in EUR, so the currency must be too.
  function applySuggestion(item: BudgetSuggestion) {
    setCategory(item.category);
    setSubcategory('');
    setAmount(String(item.amount_eur));
    setCurrency('EUR');
  }

  async function saveBudget(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !budgets || !category.trim() || !(Number(amount) > 0)) return;
    setBusy(true);
    setFormError(null);
    setSavedMessage(null);
    const scope = 'budget-upsert';
    const body: BudgetUpsertInput = {
      year: Number(year), month: Number(month), category: category.trim(),
      subcategory, amount: Number(amount), currency,
    };
    const saved = budgets.rows.find((row) => row.year === body.year && row.month === body.month
      && row.category === body.category && row.subcategory === body.subcategory);
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.upsertBudget(body, csrfToken, saved?.revision ?? 'new', operationKey(scope)));
      setSavedMessage(result.message || `Budget saved for ${body.category}.`);
      setAmount('');
      await Promise.all([refreshBudgetRows(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      if (isRevisionConflict(reason)) await refreshBudgetRows();
      setFormError(actionErrorMessage(reason, 'Could not save the budget.'));
    } finally {
      setBusy(false);
    }
  }

  async function saveOverallBudget(event: FormEvent) {
    event.preventDefault();
    // 0 is valid here: it clears the overall monthly budget (legacy parity).
    // The category form above stays strictly > 0.
    if (!csrfToken || !budgets || overallAmount.trim() === '' || !(Number(overallAmount) >= 0)) return;
    setOverallBusy(true);
    setFormError(null);
    setSavedMessage(null);
    const scope = 'overall-budget';
    const clearing = Number(overallAmount) === 0;
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.setOverallBudget(
          { amount: Number(overallAmount), currency: overallCurrency },
          csrfToken, budgets.overall_budget_revision, operationKey(scope),
        ));
      setSavedMessage(result.message
        || (clearing ? 'Overall monthly budget cleared.' : 'Overall monthly budget saved.'));
      setOverallAmount('');
      await Promise.all([refreshBudgetRows(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      if (isRevisionConflict(reason)) await refreshBudgetRows();
      setFormError(actionErrorMessage(reason, 'Could not save the overall monthly budget.'));
    } finally {
      setOverallBusy(false);
    }
  }

  async function deleteBudgetRow(row: BudgetRow) {
    if (!csrfToken) return;
    setDeletingId(row.id);
    setFormError(null);
    setSavedMessage(null);
    const scope = `delete:${row.id}`;
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.deleteBudget(row.id, csrfToken, row.revision, operationKey(scope)));
      setSavedMessage(result.message || `Budget deleted for ${row.category}.`);
      await Promise.all([refreshBudgetRows(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      // A 404 means the row is already gone from the ledger — resync the table.
      if ((reason as { status?: number }).status === 404 || isRevisionConflict(reason)) {
        await refreshBudgetRows();
      }
      setFormError(actionErrorMessage(reason, 'Could not delete the budget.'));
    } finally {
      setConfirmDeleteId(null);
      setDeletingId(null);
    }
  }

  // ── Savings money-flow (Wave 5D-2) ─────────────────────────────────────────

  function goalCreateReady(): boolean {
    return Boolean(csrfToken) && goalName.trim() !== '' && Number(goalInitialDeposit) > 0;
  }

  async function createGoal(event: FormEvent) {
    event.preventDefault();
    if (!goalCreateReady()) return;
    const csrf = csrfToken as string;
    setSavingsBusyScope('savings-create');
    setFormError(null);
    setSavedMessage(null);
    const scope = 'savings-create';
    const body: SavingsCreateInput = {
      goal_name: goalName.trim(),
      currency: goalCurrency,
      ...(goalTarget.trim() === '' ? {} : { target_amount: Number(goalTarget) }),
      ...(goalInterestRate.trim() === '' ? {} : { interest_rate_pct: Number(goalInterestRate) }),
      initial_deposit: { amount: Number(goalInitialDeposit), currency: goalCurrency, date: goalInitialDate },
    };
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.createSavingsGoal(body, csrf, operationKey(scope)));
      // A result-less resolve must still count as success: the refreshers
      // below are the source of truth, the message is cosmetic.
      setSavedMessage(result?.message || `Savings goal ${body.goal_name} created.`);
      setGoalName('');
      setGoalTarget('');
      setGoalInterestRate('');
      setGoalInitialDeposit('');
      setGoalInitialDate(todayIso());
      await Promise.all([refreshSavingsGoals(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      setFormError(savingsActionErrorMessage(reason, 'Could not create the savings goal.'));
    } finally {
      setSavingsBusyScope(null);
    }
  }

  // As in "Savings progress": money locked in a term still counts for its goal.
  const lockedIn = (goalName: string) => (terms?.terms ?? [])
    .filter((term) => term.goal_name === goalName && term.status !== 'closed')
    .reduce((sum, term) => sum + term.current_value_eur, 0);

  function openGoalForm(goal: SavingsGoalRow, action: 'deposit' | 'withdraw' | 'rename') {
    setActiveGoalForm({ goal: goal.goal_name, action });
    // The movement currency defaults to the goal's own currency; the date to
    // today; the rename field to the current name.
    setMovementCurrency(goal.currency);
    setMovementDate(todayIso());
    setMovementAmount('');
    setMovementNotes('');
    setRenameName(goal.goal_name);
    setFormError(null);
    setSavedMessage(null);
  }

  async function submitGoalMovement(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !activeGoalForm || activeGoalForm.action === 'rename') return;
    if (!(Number(movementAmount) > 0)) return;
    const { goal, action } = activeGoalForm;
    const scope = `${action === 'deposit' ? 'savings-deposit' : 'savings-withdraw'}:${goal}`;
    setSavingsBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    const body: SavingsDepositInput = {
      goal_name: goal,
      amount: Number(movementAmount),
      currency: movementCurrency,
      date: movementDate,
      ...(movementNotes.trim() === '' ? {} : { notes: movementNotes.trim() }),
    };
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        action === 'deposit'
          ? client.depositToSavings(body, csrfToken, operationKey(scope))
          : client.withdrawFromSavings(body, csrfToken, operationKey(scope)));
      setSavedMessage(result.message
        || (action === 'deposit' ? 'Deposit recorded.' : 'Withdrawal recorded.'));
      setActiveGoalForm(null);
      await Promise.all([refreshSavingsGoals(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      // INSUFFICIENT_FUNDS surfaces the server message verbatim: it names the
      // amounts, so appending a hint would bury them.
      setFormError(savingsActionErrorMessage(reason,
        action === 'deposit' ? 'Could not record the deposit.' : 'Could not record the withdrawal.'));
    } finally {
      setSavingsBusyScope(null);
    }
  }

  async function submitGoalRename(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !activeGoalForm || activeGoalForm.action !== 'rename') return;
    const newName = renameName.trim();
    if (newName === '' || newName === activeGoalForm.goal) return;
    const { goal } = activeGoalForm;
    const revision = savings?.goals.find((item) => item.goal_name === goal)?.revision;
    if (revision === undefined) return;
    const scope = `savings-rename:${goal}`;
    setSavingsBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.renameSavingsGoal({ old_name: goal, new_name: newName }, csrfToken, revision, operationKey(scope)));
      setSavedMessage(result.message || `Goal renamed to ${newName}.`);
      setActiveGoalForm(null);
      await Promise.all([refreshSavingsGoals(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      // GOAL_NAME_TAKEN is a plain domain conflict: verbatim, no replay hint.
      if (isRevisionConflict(reason)) await refreshSavingsGoals();
      setFormError(savingsActionErrorMessage(reason, 'Could not rename the savings goal.'));
    } finally {
      setSavingsBusyScope(null);
    }
  }

  async function archiveGoal(goal: SavingsGoalRow) {
    if (!csrfToken) return;
    const scope = `savings-archive:${goal.goal_name}`;
    setSavingsBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.archiveSavingsGoal({ goal_name: goal.goal_name }, csrfToken, goal.revision, operationKey(scope)));
      setSavedMessage(result.message || `Savings goal ${goal.goal_name} archived.`);
      setActiveGoalForm(null);
      await Promise.all([refreshSavingsGoals(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      // GOAL_NOT_EMPTY (422) carries the service message listing what blocks.
      if (isRevisionConflict(reason)) await refreshSavingsGoals();
      setFormError(savingsActionErrorMessage(reason, 'Could not archive the savings goal.'));
    } finally {
      setSavingsBusyScope(null);
    }
  }

  // ── Savings term deposits (Wave 5E-2) ──────────────────────────────────────
  // Settle pays into the goal, Archive moves a settled term to the trash. Edit
  // and restore are in SavingsRecordsSection.

  function termOpenReady(): boolean {
    return Boolean(csrfToken) && termGoal !== '' && termName.trim() !== '' && Number(termAmount) > 0;
  }

  async function openTerm(event: FormEvent) {
    event.preventDefault();
    if (!termOpenReady()) return;
    const csrf = csrfToken as string;
    const scope = 'term-open';
    setTermBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    const body: SavingsTermOpenInput = {
      goal_name: termGoal,
      name: termName.trim(),
      amount: Number(termAmount),
      currency: termCurrency,
      annual_rate_pct: Number(termRate),
      start_date: termStart,
      maturity_date: termMaturity,
      ...(termNotes.trim() === '' ? {} : { notes: termNotes.trim() }),
    };
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.openSavingsTerm(body, csrf, operationKey(scope)));
      setSavedMessage(result?.message || `Term deposit ${body.name} opened.`);
      setTermName('');
      setTermAmount('');
      setTermNotes('');
      setTermStart(todayIso());
      setTermMaturity(plusOneYearIso());
      await Promise.all([refreshSavingsTerms(), refreshSavingsGoals(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      // INSUFFICIENT_FUNDS (known goal, short principal) and GOAL_NOT_FOUND
      // (404, unknown goal) both carry their amounts in the server message —
      // surfaced verbatim, no replay hint appended.
      setFormError(savingsActionErrorMessage(reason, 'Could not open the term deposit.'));
    } finally {
      setTermBusyScope(null);
    }
  }

  async function settleTerm(term: SavingsTermRow) {
    if (!csrfToken) return;
    const scope = `term-settle:${term.id}`;
    setTermBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.settleSavingsTerm(term.id, csrfToken, term.revision, operationKey(scope)));
      setSavedMessage(result.message || `Term deposit ${term.name} settled.`);
      await Promise.all([refreshSavingsTerms(), refreshSavingsGoals(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      if (isRevisionConflict(reason)) await refreshSavingsTerms();
      setFormError(savingsActionErrorMessage(reason, 'Could not settle the term deposit.'));
    } finally {
      setTermBusyScope(null);
    }
  }

  async function archiveTerm(term: SavingsTermRow) {
    if (!csrfToken) return;
    const scope = `term-archive:${term.id}`;
    setTermBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.archiveSavingsTerm(term.id, csrfToken, term.revision, operationKey(scope)));
      setSavedMessage(result.message || `Term deposit ${term.name} archived.`);
      await Promise.all([refreshSavingsTerms(), refreshPlanSummary()]);
      releaseOperationKey(scope);
    } catch (reason) {
      // The active-term guard (422) names the blocked amount in its message.
      if (isRevisionConflict(reason)) await refreshSavingsTerms();
      setFormError(savingsActionErrorMessage(reason, 'Could not archive the term deposit.'));
    } finally {
      setTermBusyScope(null);
    }
  }

  async function refreshSavings() {
    await Promise.all([refreshSavingsGoals(), refreshSavingsTerms(), refreshPlanSummary()]);
  }

  return (
    <main className="page" id="main-content">
      <h1>Plan</h1>
      <p className="muted">{coveredDates(plan.period)} · planned money and commitments</p>
      <nav className="section-links" aria-label="Plan sections">
        {SECTIONS.map(([name, label]) => <Link to={`#${name}`} key={name}>{label}</Link>)}
      </nav>
      <div className="kpi-grid">
        <section className="state-card"><p className="muted">Unallocated</p><strong className="kpi-value">{fromEur(plan.unallocated_eur)}</strong><small className="muted">All time</small></section>
        <section className="state-card"><p className="muted"><Link to="#budgets">Budget remaining</Link></p><strong className="kpi-value">{fromEur(plan.budget_remaining_eur)}</strong><small className="muted">{plan.budget_total_eur <= 0 ? 'No budget for this month' : !budgets ? 'This month' : overallBudget > 0 ? 'This month, overall budget' : 'This month, budgeted categories'}</small></section>
        <section className="state-card"><p className="muted"><Link to="#loans">Debt</Link></p><strong className="kpi-value">{fromEur(plan.debt.total_debt_eur)}</strong><small className="muted">Today</small></section>
        <section className="state-card"><p className="muted"><Link to="#recurring">Recurring / month</Link></p><strong className="kpi-value">{fromEur(plan.recurring_monthly_total_eur)}</strong></section>
      </div>
      {formError && <ErrorState message={formError} />}
      {savedMessage && <p className="state-card" role="status">{savedMessage}</p>}
      <div className="split">
        <div className="split-side">
          <form className="state-card activity-form" aria-label="Add or update budget" onSubmit={saveBudget}>
            <h2 id="add-budget-heading">Add or update budget</h2>
            <button type="button" onClick={() => void suggestBudgets()}>Suggest from my history</button>
            {suggestions?.length === 0 && (
              <p role="status">Not enough history yet. Suggestions need 3 months with expenses.</p>
            )}
            {suggestions && suggestions.length > 0 && (
              <div role="group" aria-label="Suggested monthly budgets">
                <p className="muted">From your last 6 months with expenses. Nothing is saved until you save the form.</p>
                {suggestions.map((item) => (
                  <p className="activity-row" key={item.category}>
                    <span>{item.category} · {fromEur(item.amount_eur)}</span>
                    {categories.includes(item.category) && item.amount_eur > 0 && (
                      <button type="button" aria-label={`Use the suggestion for ${item.category}`}
                              onClick={() => applySuggestion(item)}>Use</button>
                    )}
                  </p>
                ))}
                <button type="button" onClick={() => setSuggestions(null)}>Clear suggestions</button>
              </div>
            )}
            <div className="inline-form">
              <div>
                <label htmlFor="budget-year">Year</label>
                <input id="budget-year" type="number" min="2000" max="2100" value={year} onChange={(event) => setYear(event.target.value)} required />
              </div>
              <div>
                <label htmlFor="budget-month">Month</label>
                <select id="budget-month" value={month} onChange={(event) => setMonth(event.target.value)}>
                  {MONTHS.map((name, index) => <option key={name} value={String(index + 1)}>{name}</option>)}
                </select>
              </div>
            </div>
            <label htmlFor="budget-category">Category</label>
            <select
              id="budget-category" value={category} required
              onChange={(event) => { setCategory(event.target.value); setSubcategory(''); }}
            >
              {categories.map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
            <label htmlFor="budget-subcategory">Subcategory</label>
            <select id="budget-subcategory" value={subcategory} onChange={(event) => setSubcategory(event.target.value)}>
              <option value="">Whole category</option>
              {subcategoryOptions.map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
            <label htmlFor="budget-amount">Budget amount</label>
            <input id="budget-amount" type="number" min="0.01" step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} required />
            <label htmlFor="budget-currency">Budget currency</label>
            <select id="budget-currency" value={currency} onChange={(event) => setCurrency(event.target.value)}>
              {currencyOptions(currency).map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
            <button type="submit" disabled={!csrfToken || !budgets || busy || !category || !(Number(amount) > 0)}>
              {busy ? 'Saving…' : 'Save budget'}
            </button>
          </form>
          <form className="state-card activity-form" aria-label="Overall monthly budget" onSubmit={saveOverallBudget}>
            <h2 id="overall-budget-heading">Overall monthly budget</h2>
            {budgets && (overallBudget > 0 ? (
              <p>{fromEur(monthSpent)} of {fromEur(overallBudget)} spent ({Math.round((monthSpent / overallBudget) * 100)}%). {monthSpent > overallBudget
                ? `${fromEur(monthSpent - overallBudget)} over this month.`
                : `${fromEur(overallBudget - monthSpent)} left this month.`}</p>
            ) : <p className="muted">No overall budget is set.</p>)}
            <label htmlFor="overall-budget-amount">Overall amount</label>
            <input id="overall-budget-amount" type="number" min="0" step="0.01" value={overallAmount} onChange={(event) => setOverallAmount(event.target.value)} required />
            <p className="muted">0 clears the overall budget.</p>
            <label htmlFor="overall-budget-currency">Overall currency</label>
            <select id="overall-budget-currency" value={overallCurrency} onChange={(event) => setOverallCurrency(event.target.value)}>
              {currencyOptions(overallCurrency).map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
            <button
              type="submit"
              disabled={!csrfToken || !budgets || overallBusy || overallAmount.trim() === '' || !(Number(overallAmount) >= 0)}
            >
              {overallBusy ? 'Saving…' : 'Save overall budget'}
            </button>
          </form>
        </div>
        <div className="split-main">
          <section className="panel">
            <h2 id="budgets-heading">Budgets</h2>
            {plan.budgets.length === 0 ? <EmptyState message="No budgets for this period." /> : plan.budgets.map((item) => (
              <article className="activity-row" key={item.category}>
                <span>{item.category}<small className="muted">{' · '}{Math.round(item.utilization * 100)}% used</small></span>
                <strong>{fromEur(item.remaining_eur)} left</strong>
              </article>
            ))}
          </section>
          <section className="panel">
            <h2>All budget rows</h2>
            {budgetsError && <ErrorState message={budgetsError} />}
            {budgetRows.length === 0 && !budgetsError ? <EmptyState message="No budget rows yet." /> : (
              <div className="table-scroll">
                <table aria-label="Budget rows" className="import-table">
                  <thead>
                    <tr>
                      <th scope="col">Year</th>
                      <th scope="col">Month</th>
                      <th scope="col">Category</th>
                      <th scope="col">Subcategory</th>
                      <th scope="col">Amount</th>
                      <th scope="col">Spent</th>
                      <th scope="col">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {budgetRows.map((row) => (
                      <tr key={row.id}>
                        <td>{row.year}</td>
                        <td>{MONTHS[row.month - 1]}</td>
                        <td>{row.category}</td>
                        <td>{row.subcategory || 'Whole category'}</td>
                        <td>{fromEur(row.budgeted_eur)}</td>
                        <td>{fromEur(row.spent_eur)}{row.budgeted_eur > 0
                          && ` (${Math.round((row.spent_eur / row.budgeted_eur) * 100)}%)`}</td>
                        <td>
                          {confirmDeleteId === row.id ? (
                            <>
                              <button
                                type="button" disabled={deletingId === row.id}
                                onClick={() => void deleteBudgetRow(row)}
                                aria-label={`Confirm: delete ${budgetName(row)}`}
                              >
                                {deletingId === row.id ? 'Deleting…' : 'Confirm delete'}
                              </button>
                              <button type="button" disabled={deletingId === row.id}
                                      onClick={() => setConfirmDeleteId(null)}>Cancel</button>
                            </>
                          ) : (
                            <button type="button" onClick={() => setConfirmDeleteId(row.id)}
                                    aria-label={`Delete ${budgetName(row)}`}>Delete</button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      </div>
      <section className="panel">
        <h2 id="savings-heading">Savings goals</h2>
        {savings && (
          <div className="kpi-grid">
            <section className="state-card"><p className="muted">Total saved</p><strong className="kpi-value">{fromEur(savings.total_balance_eur)}</strong></section>
            <section className="state-card"><p className="muted">Unallocated cash</p><strong className="kpi-value">{fromEur(savings.unallocated_eur)}</strong></section>
          </div>
        )}
        {savingsError && <ErrorState message={savingsError} />}
        {savingsError !== null
          ? null
          : (savings?.goals.length ?? 0) === 0
            ? <EmptyState message="No savings goals yet." />
            : savings === null ? null : (
            <div className="table-scroll">
              <table aria-label="Savings goals" className="import-table">
                <thead>
                  <tr>
                    <th scope="col">Goal</th>
                    <th scope="col">Balance</th>
                    <th scope="col">Target</th>
                    <th scope="col">Funded</th>
                    <th scope="col">Interest rate</th>
                    <th scope="col">Currency</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(savings?.goals ?? []).map((goal) => (
                    <Fragment key={goal.goal_name}>
                      <tr>
                        <td>{goal.goal_name}</td>
                        <td>{fromEur(goal.balance_eur)}</td>
                        <td>{goal.target_eur > 0 ? fromEur(goal.target_eur) : '—'}</td>
                        <td>{goal.target_eur > 0 ? `${Math.round(((goal.balance_eur + lockedIn(goal.goal_name)) / goal.target_eur) * 100)}%` : '—'}</td>
                        <td>{`${goal.interest_rate_pct}%`}</td>
                        <td>{goal.currency}</td>
                        <td>
                          <button
                            type="button" onClick={() => openGoalForm(goal, 'deposit')}
                            aria-label={`Deposit to ${goal.goal_name}`}
                          >
                            Deposit
                          </button>
                          <button
                            type="button" onClick={() => openGoalForm(goal, 'withdraw')}
                            aria-label={`Withdraw from ${goal.goal_name}`}
                          >
                            Withdraw
                          </button>
                          <button
                            type="button" onClick={() => openGoalForm(goal, 'rename')}
                            aria-label={`Rename ${goal.goal_name}`}
                          >
                            Rename
                          </button>
                          <button
                            type="button"
                            disabled={savingsBusyScope === `savings-archive:${goal.goal_name}`}
                            onClick={() => void archiveGoal(goal)}
                            aria-label={`Archive ${goal.goal_name}`}
                          >
                            {savingsBusyScope === `savings-archive:${goal.goal_name}` ? 'Archiving…' : 'Archive'}
                          </button>
                        </td>
                      </tr>
                      {activeGoalForm?.goal === goal.goal_name && (
                        <tr>
                          <td colSpan={7}>
                            {activeGoalForm.action === 'rename' ? (
                              <form className="inline-form" aria-label={`Rename ${goal.goal_name}`} onSubmit={submitGoalRename}>
                                <div>
                                  <label htmlFor="savings-rename-name">New name</label>
                                  <input id="savings-rename-name" value={renameName} onChange={(event) => setRenameName(event.target.value)} />
                                </div>
                                <button
                                  type="submit"
                                  disabled={savingsBusyScope === `savings-rename:${goal.goal_name}`
                                    || renameName.trim() === '' || renameName.trim() === goal.goal_name}
                                >
                                  {savingsBusyScope === `savings-rename:${goal.goal_name}` ? 'Renaming…' : 'Save name'}
                                </button>
                                <button type="button" onClick={() => setActiveGoalForm(null)}>Cancel</button>
                              </form>
                            ) : (
                              <form
                                className="inline-form"
                                aria-label={activeGoalForm.action === 'deposit'
                                  ? `Deposit to ${goal.goal_name}`
                                  : `Withdraw from ${goal.goal_name}`}
                                onSubmit={submitGoalMovement}
                              >
                                <div>
                                  <label htmlFor="savings-movement-amount">Amount</label>
                                  <input id="savings-movement-amount" type="number" min="0.01" step="0.01" value={movementAmount} onChange={(event) => setMovementAmount(event.target.value)} />
                                </div>
                                <div>
                                  <label htmlFor="savings-movement-currency">Currency</label>
                                  <select id="savings-movement-currency" value={movementCurrency} onChange={(event) => setMovementCurrency(event.target.value)}>
                                    {currencyOptions(movementCurrency).map((option) => <option key={option} value={option}>{option}</option>)}
                                  </select>
                                </div>
                                <div>
                                  <label htmlFor="savings-movement-date">Date</label>
                                  <input id="savings-movement-date" type="date" value={movementDate} onChange={(event) => setMovementDate(event.target.value)} />
                                </div>
                                <div>
                                  <label htmlFor="savings-movement-notes">Notes</label>
                                  <input id="savings-movement-notes" value={movementNotes} onChange={(event) => setMovementNotes(event.target.value)} />
                                </div>
                                <button
                                  type="submit"
                                  disabled={savingsBusyScope !== null || !(Number(movementAmount) > 0)}
                                >
                                  {savingsBusyScope === `${activeGoalForm.action === 'deposit' ? 'savings-deposit' : 'savings-withdraw'}:${goal.goal_name}`
                                    ? 'Recording…'
                                    : activeGoalForm.action === 'deposit' ? 'Record deposit' : 'Record withdrawal'}
                                </button>
                                <button type="button" onClick={() => setActiveGoalForm(null)}>Cancel</button>
                              </form>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        <details className="fold">
          <summary>New savings goal</summary>
          <form className="state-card activity-form" aria-label="New savings goal" onSubmit={createGoal}>
            <label htmlFor="savings-goal-name">Goal name</label>
            <input id="savings-goal-name" value={goalName} onChange={(event) => setGoalName(event.target.value)} required />
            <div className="inline-form">
              <div>
                <label htmlFor="savings-goal-target">Target amount</label>
                <input id="savings-goal-target" type="number" min="0" step="0.01" value={goalTarget} onChange={(event) => setGoalTarget(event.target.value)} />
              </div>
              <div>
                <label htmlFor="savings-goal-currency">Currency</label>
                <select id="savings-goal-currency" value={goalCurrency} onChange={(event) => setGoalCurrency(event.target.value)}>
                  {currencyOptions(goalCurrency).map((option) => <option key={option} value={option}>{option}</option>)}
                </select>
              </div>
            </div>
            <label htmlFor="savings-goal-rate">Interest rate (% per year)</label>
            <input id="savings-goal-rate" type="number" min="0" step="0.01" value={goalInterestRate} onChange={(event) => setGoalInterestRate(event.target.value)} />
            <div className="inline-form">
              <div>
                <label htmlFor="savings-goal-initial-deposit">Initial deposit amount</label>
                <input id="savings-goal-initial-deposit" type="number" min="0.01" step="0.01" value={goalInitialDeposit} onChange={(event) => setGoalInitialDeposit(event.target.value)} />
              </div>
              <div>
                <label htmlFor="savings-goal-initial-date">Initial deposit date</label>
                <input id="savings-goal-initial-date" type="date" value={goalInitialDate} onChange={(event) => setGoalInitialDate(event.target.value)} />
              </div>
            </div>
            <button type="submit" disabled={!goalCreateReady() || savingsBusyScope === 'savings-create'}>
              {savingsBusyScope === 'savings-create' ? 'Creating…' : 'Create goal'}
            </button>
          </form>
        </details>
      </section>
      <section className="panel">
        <h2 id="terms-heading">Term deposits</h2>
        {terms && (
          <div className="kpi-grid">
            <section className="state-card"><p className="muted">Locked (term)</p><strong className="kpi-value">{fromEur(terms.locked_eur)}</strong></section>
          </div>
        )}
        {termsError && <ErrorState message={termsError} />}
        {termsError !== null
          ? null
          : (terms?.terms.length ?? 0) === 0
            ? <EmptyState message="No term deposits yet." />
            : terms === null ? null : (
            <div className="table-scroll">
              <table aria-label="Term deposits" className="import-table">
                <thead>
                  <tr>
                    <th scope="col">Goal</th>
                    <th scope="col">Name</th>
                    <th scope="col">Deposited</th>
                    <th scope="col">Now</th>
                    <th scope="col">At maturity</th>
                    <th scope="col">Rate</th>
                    <th scope="col">Matures</th>
                    <th scope="col">Status</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(terms?.terms ?? []).map((term) => (
                    <Fragment key={term.id}>
                    <tr>
                      <td>{term.goal_name}</td>
                      <td>{term.name}</td>
                      <td>{fromEur(term.amount_eur)}</td>
                      <td>{fromEur(term.current_value_eur)}</td>
                      <td>{fromEur(term.maturity_value_eur)}</td>
                      <td>{`${term.annual_rate}%`}{term.early_annual_rate !== null && ` · early ${term.early_annual_rate}%`}</td>
                      <td>{term.maturity_date ?? '—'}</td>
                      <td>{term.status}</td>
                      <td>
                        {term.status === 'active' && (
                          <>
                            <button
                              type="button"
                              disabled={termBusyScope === `term-settle:${term.id}`}
                              onClick={() => void settleTerm(term)}
                              aria-label={`Settle ${term.name}`}
                            >
                              {termBusyScope === `term-settle:${term.id}` ? 'Settling…' : 'Settle'}
                            </button>
                            <button type="button" onClick={() => setEditingTerm(term.id)}
                                    aria-label={`Edit ${term.name}`}>Edit</button>
                          </>
                        )}
                        <button
                          type="button"
                          disabled={termBusyScope === `term-archive:${term.id}`}
                          onClick={() => void archiveTerm(term)}
                          aria-label={`Archive ${term.name}`}
                        >
                          {termBusyScope === `term-archive:${term.id}` ? 'Archiving…' : 'Archive'}
                        </button>
                      </td>
                    </tr>
                    {editingTerm === term.id && (
                      <tr>
                        <td colSpan={9}>
                          <TermEditForm
                            term={term} goals={(savings?.goals ?? []).map((goal) => goal.goal_name)}
                            currencies={currencyOptions(term.currency)} client={client} csrfToken={csrfToken}
                            onChanged={refreshSavings}
                            onClose={(message, stale) => {
                              setEditingTerm(null);
                              setSavedMessage(stale ? null : message);
                              setFormError(stale ? message : null);
                            }}
                          />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        <details className="fold">
          <summary>Open term deposit</summary>
          <form className="state-card activity-form" aria-label="Open term deposit" onSubmit={openTerm}>
            <label htmlFor="term-goal">Funded from goal</label>
            <select id="term-goal" value={termGoal} required onChange={(event) => setTermGoal(event.target.value)}>
              <option value="">Select a goal</option>
              {(savings?.goals ?? []).map((goal) => <option key={goal.goal_name} value={goal.goal_name}>{goal.goal_name}</option>)}
            </select>
            <label htmlFor="term-name">Term name</label>
            <input id="term-name" value={termName} onChange={(event) => setTermName(event.target.value)} required />
            <div className="inline-form">
              <div>
                <label htmlFor="term-amount">Amount</label>
                <input id="term-amount" type="number" min="0.01" step="0.01" value={termAmount} onChange={(event) => setTermAmount(event.target.value)} required />
              </div>
              <div>
                <label htmlFor="term-currency">Currency</label>
                <select id="term-currency" value={termCurrency} onChange={(event) => setTermCurrency(event.target.value)}>
                  {currencyOptions(termCurrency).map((option) => <option key={option} value={option}>{option}</option>)}
                </select>
              </div>
            </div>
            <div className="inline-form">
              <div>
                <label htmlFor="term-rate">Annual rate (%)</label>
                <input id="term-rate" type="number" min="0" max="100" step="0.01" value={termRate} onChange={(event) => setTermRate(event.target.value)} />
              </div>
              <div>
                <label htmlFor="term-start">Start date</label>
                <input id="term-start" type="date" value={termStart} onChange={(event) => setTermStart(event.target.value)} />
              </div>
              <div>
                <label htmlFor="term-maturity">Maturity date</label>
                <input id="term-maturity" type="date" value={termMaturity} onChange={(event) => setTermMaturity(event.target.value)} />
              </div>
            </div>
            <label htmlFor="term-notes">Notes</label>
            <input id="term-notes" value={termNotes} onChange={(event) => setTermNotes(event.target.value)} />
            <p className="muted">Locking moves money from the goal into the term — the goal balance drops by the amount. Early withdrawal before maturity pays principal only, no interest, unless an early rate was agreed with the bank separately.</p>
            <button type="submit" disabled={!termOpenReady() || termBusyScope === 'term-open'}>
              {termBusyScope === 'term-open' ? 'Opening…' : 'Open term'}
            </button>
          </form>
        </details>
      </section>
      <section className="panel">
        <h2 id="progress-heading">Savings progress</h2>
        {savings && terms ? (
          <SavingsRecordsSection client={client} csrfToken={csrfToken} bootstrap={bootstrap}
                                 goals={savings.goals} terms={terms.terms} onChanged={refreshSavings} />
        ) : <p className="muted">{savingsError || termsError ? 'Not available, because the savings data could not load.' : 'Loading…'}</p>}
      </section>
      <RecurringSection client={client} csrfToken={csrfToken} bootstrap={bootstrap}
                        onChanged={refreshPlanSummary} />
      <LoansSection client={client} csrfToken={csrfToken} bootstrap={bootstrap}
                    debt={plan.debt} onChanged={refreshPlanSummary} />
      <PurchasesSection client={client} csrfToken={csrfToken} bootstrap={bootstrap}
                        onChanged={refreshPlanSummary} />
    </main>
  );
}
