export type ApiClient = ReturnType<typeof createApiClient>;

export type Session = {
  authenticated: boolean; user: Record<string, unknown> | null; csrf_token?: string | null;
  setup_complete?: boolean | null; registration_enabled?: boolean;
};
export type RegisterInput = { username: string; email: string; password: string; display_name: string };
// First setup (NJO-49). Preferences send `revision` as If-Match.
export type SetupPreferences = {
  default_currency: string; monthly_budget: number; rates: Record<string, number>; revision: string;
};
type OpeningRow = Record<string, string | number>;
export type OpeningInput = {
  as_of: string; unallocated_cash_eur: number; savings_goals: OpeningRow[];
  term_deposits: OpeningRow[]; loans: OpeningRow[]; holdings: OpeningRow[];
};
export type OpeningPreview = {
  existing_unallocated_eur: number; unallocated_cash_eur: number; resulting_unallocated_eur: number;
  opening_adjustment_eur: number; liquid_savings_eur: number; term_deposits_eur: number;
  loan_principal_eur: number; holding_cost_eur: number;
};
export type Me = Record<string, unknown>;
export type Bootstrap = {
  user_id: number; revision: number;
  settings: {
    default_currency: string | null; monthly_budget: number | null; fun_money: number | null;
    travel_budget: number | null; salary_day: number | null; bill_reminder_days: number | null;
    agent_confirm_threshold_eur: number | null;
  };
  rates: Record<string, number>;
  taxonomy: { categories: string[]; subcategories: Record<string, string[]> };
  server_time: string;
};
export type LoginResult = { user: Me; csrf_token: string; setup_complete?: boolean };
export type DashboardScalar = string | number | boolean;
export type DashboardFilter = {
  field: string;
  operator: 'equals' | 'not_equals' | 'in' | 'greater_than' | 'greater_than_or_equal' | 'less_than' | 'less_than_or_equal';
  value: DashboardScalar | DashboardScalar[];
};
export type DashboardPeriod = {
  mode: 'DASHBOARD' | 'CURRENT' | 'PREVIOUS' | 'CUSTOM';
  start?: string;
  end?: string;
};
export type DashboardSort = {
  field: string;
  direction: 'ascending' | 'descending';
};
export type DashboardQuery = {
  dataset: string;
  metric: string;
  dimensions: string[];
  filters: DashboardFilter[];
  period: DashboardPeriod;
  comparison: 'NONE' | 'PREVIOUS_PERIOD' | 'PREVIOUS_YEAR';
  sort: DashboardSort[];
  limit: number;
};
export type DashboardVisualization = 'KPI' | 'Line' | 'Area' | 'Bar' | 'Stacked bar' | 'Donut' | 'Table';
export type DashboardFormat = 'AUTO' | 'NUMBER' | 'CURRENCY' | 'PERCENT' | 'INTEGER' | 'DECIMAL' | 'COMPACT';
export type DashboardPanel = {
  id: string;
  title: string;
  visualization: DashboardVisualization;
  format: DashboardFormat;
  query: DashboardQuery;
  filter_overrides?: DashboardFilter[];
  filters?: DashboardFilter[];
  metadata?: Record<string, unknown>;
};
export type DashboardLayoutItem = { i: string; x: number; y: number; w: number; h: number };
export type DashboardDefinition = {
  schema_version: 1;
  period?: DashboardPeriod;
  filters?: DashboardFilter[];
  panels: DashboardPanel[];
  layouts?: {
    desktop?: DashboardLayoutItem[];
    tablet?: DashboardLayoutItem[];
    mobile?: DashboardLayoutItem[];
  };
  metadata?: Record<string, unknown>;
};
export type Dashboard = {
  id: string; user_id: number; name: string; scope: 'PERSONAL' | 'HOUSEHOLD';
  household_id: number | null; definition_json: DashboardDefinition;
  definition_version: number; revision: number; is_default: boolean;
  created_at: string; updated_at: string;
};
export type DashboardCatalog = {
  datasets: Record<string, { metrics: string[]; dimensions: string[]; filters: string[] }>;
  metrics: Record<string, Record<string, unknown>>;
  dimensions: Record<string, Record<string, unknown>>;
};
export type DashboardInput = Pick<Dashboard, 'name' | 'scope' | 'definition_json' | 'definition_version' | 'is_default'>;
export type DashboardPanelData = {
  panel_id: string; title: string; query: DashboardQuery;
  rows: Array<Record<string, string | number | boolean | null>>;
};
export type DashboardDataResponse = { dashboard_id: string; panels: DashboardPanelData[] };
export type DashboardDraftResponse = {
  status: 'READY' | 'NEEDS_CLARIFICATION'; definition_json: DashboardDefinition | null;
  explanation: string; warnings: string[]; question: string | null;
  diff?: Record<string, unknown> | null;
};
export type HomeResponse = {
  period: { start: string; end_exclusive: string };
  kpis: Array<{ key: 'safe_to_spend' | 'income' | 'expenditure' | 'plan_progress'; value: number }>;
  attention_items: Array<{ category: string; message: string; amount_eur: number }>;
  recent_activity: Array<{ id: string; date: string; category: string; description: string; amount_eur: number; currency: string }>;
};
// Pinned contract for GET /api/web/v1/home/charts?period=... (Wave 5B-2).
export type HomeChartsResponse = {
  period: { start: string; end_exclusive: string };
  savings_target_pct: number;
  savings_goal_pct: number;
  sparklines: { income: number[]; expenses: number[] };
  category_totals: Array<{ category: string; amount_eur: number }>;
  budget_vs_actual: Array<{ category: string; budget_eur: number; actual_eur: number; status: 'over' | 'near' | 'on_track'; budget_months: number }>;
  monthly_trend: Array<{ month: string; income_eur: number; expenses_eur: number; savings_eur: number }>;
  savings_balance: Array<{ goal: string; series: Array<{ date: string; balance_eur: number }> }>;
  allocation: Array<{ label: string; amount_eur: number }>;
  top_expenses: Array<{ date: string; description: string; category: string; amount: number; currency: string; amount_eur: number }>;
};
// Home extras (NJO-14): GET /home/overview, /home/household and /home/presets.
export type HomeOverview = {
  period: { start: string; end_exclusive: string };
  income_eur: number; previous_income_eur: number;
  expenses_eur: number; previous_expenses_eur: number;
  saved_eur: number; after_funding_eur: number; savings_rate_pct: number;
  fixed_costs_eur: number; bill_count: number;
  debt_eur: number; debt_free_date: string | null; net_worth_eur: number;
  upcoming_bills: Array<{ id: string; due: string; name: string; amount_eur: number }>;
  allocation: { unallocated_eur: number; received_eur: number; spent_eur: number; allocated_eur: number };
  month_plan: { budgets_eur: number; spent_eur: number; reserve_eur: number; unpaid_bills: number };
  fun_money: { spent_eur: number; allowance_eur: number; bonus_eur: number };
  panels: Array<{ id: string; title: string; visualization: 'line' | 'bar' | 'pie'; rows: Array<{ label: string; amount_eur: number }> }>;
  panels_revision: string; in_household: boolean;
  intelligence: string;
};
export type HomeLayout = { folded: string[]; revision: string };
export type HomeHousehold = {
  period: { start: string; end_exclusive: string };
  spending_eur: number; member_count: number;
  category_totals: HomeChartsResponse['category_totals'];
  top_expenses: HomeChartsResponse['top_expenses'];
};
export type OneTapPreset = {
  id: string; label: string; amount: number; currency: string;
  category: string; subcategory: string; description: string;
};
export type HomePresets = {
  presets: OneTapPreset[]; revision: string;
  categories: Record<string, string[]>; currencies: string[];
};
export type ActivityExpenses = {
  count: number; total_eur: number; period: { start: string; end_exclusive: string };
  expenses: HomeResponse['recent_activity'];
};
export type MutationResponse = {
  changed: boolean; revision: number | null; affected_ids: string[];
  undo_token: string | null; message: string | null;
};
// The server converts `amount` in `currency` to EUR with the user's rates.
export type ExpenseCreateInput = {
  description: string; amount: number; currency: string; category?: string; subcategory?: string;
  date?: string; notes?: string; recurring?: boolean; reject_duplicate?: boolean;
  suggestion?: { source: string; category: string; confidence: number | null };
};
export type ExpensePatchInput = Partial<Pick<ExpenseCreateInput,
  'description' | 'amount' | 'currency' | 'category' | 'subcategory' | 'date' | 'notes'>>;
// Activity history over all months (NJO-44). Changes send `revision` as If-Match.
export type HistoryExpense = {
  id: string; date: string | null; category: string; subcategory: string; description: string;
  amount: number; currency: string; amount_eur: number; notes: string; revision: string;
};
// Order email candidates. `uid` names the unread email of a fetched one.
export type EmailCandidate = {
  description: string; amount: number; category: string; subcategory: string; date: string | null;
  /** null: the email does not name the currency clearly. */
  currency: string | null;
  confidence: number; source_email: string | null; uid: string | null;
};
export type FetchedEmails = { candidates: EmailCandidate[]; checked: number; uids_without_candidates: string[] };
export type ExpenseHistory = { total: number; offset: number; items: HistoryExpense[] };
export type ExpenseHistoryQuery = {
  search?: string; categories?: string[]; currencies?: string[];
  deleted?: boolean; limit?: number; offset?: number;
};
export type TravelTrip = {
  id: string; name: string; destination: string; start_date: string | null; end_date: string | null;
  envelope_eur: number; envelope_amount: number | null; envelope_currency: string; dest_currency: string;
  spent_eur: number; remaining_eur: number; status: 'ACTIVE' | 'UPCOMING' | 'PAST'; revision: number;
  latitude: number | null; longitude: number | null; geocoded_at: string | null;
  checklist_done: number; checklist_total: number;
  // Renderable checklist rows (Wave 7, legacy checkbox parity): non-dict
  // junk in the stored list is filtered server-side.
  checklist: TravelChecklistItem[];
  participants: string[];
  // Pacing; days is 0 when the trip has no dates.
  days: number; elapsed_days: number; per_day_eur: number; planned_to_date_eur: number;
  pace: 'fast' | 'on' | 'none';
  pace_series: { date: string; spent_eur: number; planned_eur: number }[];
  // Upcoming trips: what the vacation goal does not cover yet.
  savings_gap_eur: number; savings_per_month_eur: number;
};
// Travel budget and spending of one period (NJO-45). A save of the settings
// sends `revision` as If-Match.
export type TravelOverviewResponse = {
  start: string; through: string; years: number[];
  spent_eur: number; budget_eur: number;
  months: { month: string; spent_eur: number }[];
  vacation_saved_eur: number | null;
};
export type TravelBudgetSettings = {
  budget_eur: number; categories: string[]; options: string[]; revision: string;
};
export type TravelPlace = { name: string; latitude: number; longitude: number };
export type TravelWeatherDay = {
  date: string; t_max: number | null; t_min: number | null; precip_mm: number | null;
};
export type TravelResponse = {
  as_of: string; trips: TravelTrip[]; total_envelope_eur: number; total_spent_eur: number;
};
// Pinned contracts for the Travel trip mutations (Wave 7). The update body
// carries ONLY the legacy-sent keys (checklist / destination / participants)
// — a generic trip edit (envelope/dates/name) is deliberately absent, the
// legacy page has none. Checklist items mirror the stored {text, done} rows.
export type TravelChecklistItem = { text: string; done: boolean };
export type TravelMutationResponse = MutationResponse & { trip_id: string | null };
export type TravelCreateInput = {
  name: string; destination?: string;
  start_date?: string | null; end_date?: string | null;
  envelope_eur?: number; envelope_amount?: number | null;
  envelope_currency?: string | null; dest_currency?: string;
  participants?: string[] | null; checklist?: TravelChecklistItem[] | null;
};
export type TravelUpdateInput = {
  checklist?: TravelChecklistItem[];
  destination?: string;
  participants?: string[];
  latitude?: number;
  longitude?: number;
};
export type PlanResponse = {
  period: { start: string; end_exclusive: string };
  unallocated_eur: number; budget_total_eur: number; budget_spent_eur: number; budget_remaining_eur: number;
  budgets: Array<{ category: string; budgeted_eur: number; actual_eur: number; remaining_eur: number; utilization: number }>;
  savings_goals: Array<{ goal_name: string; balance_eur: number; target_eur: number; progress: number; interest_rate_pct: number }>;
  recurring_monthly_total_eur: number;
  recurring: Array<{ description: string; category: string; amount_eur: number }>;
  debt: { total_debt_eur: number; monthly_payments_eur: number; debt_free_date: string | null; active_loan_count: number };
  big_purchases: Array<{ id: string; name: string; category: string; price_eur: number; status: string; importance: string; funding_source: string }>;
};
// Settings categories (NJO-14). Changes send the list `revision` as If-Match.
export type SettingsCategory = {
  name: string; subcategories: string[]; reserved: boolean;
  expense_count: number; recurring_count: number; budget_count: number; purchase_count: number;
};
// Paired phones and sync conflicts (NJO-14). A resolve sends the conflict's
// `revision` as If-Match.
export type SyncConflict = {
  id: number; table_name: string; record_id: string; title: string; created_at: string | null;
  record_exists: boolean; in_trash: boolean; fields: Array<{ name: string; device: unknown; server: unknown }>;
  revision: string;
};
export type SyncOverview = {
  devices: Array<{ id: string; name: string; last_sync_at: string | null; expires_at: string | null }>;
  conflicts: SyncConflict[]; conflict_count: number;
};
export type PairingCode = { code: string; payload: string; qr: string[] };
// Export, backup and inbox (NJO-14). Each form sends its own `revision` as
// If-Match. A blank token or password keeps the stored one.
export type DataSettings = {
  exports: Array<{ name: string; rows: number }>;
  last_backup: string | null;
  last_backup_error: string | null;
  github: {
    enabled: boolean; repo: string; retention_days: number; token_set: boolean; running: boolean;
    last_at: string | null; last_status: string | null; last_error: string | null; revision: string;
  };
  inbox: { host: string; user: string; password_set: boolean; revision: string };
  email: Omit<EmailSettingsInput, 'password'> & { password_set: boolean; revision: string };
};
export type EmailSettingsInput = {
  enabled: boolean; alert_email: string; host: string; port: number; user: string;
  password: string | null; reminder_days: number; weekly_summary: boolean;
};
export type SettingsCategories = { categories: SettingsCategory[]; revision: string };
// Plan recurring templates (NJO-13). Changes send `revision` as If-Match.
export type RecurringInput = {
  description: string; category: string; subcategory: string;
  amount: number; currency: string; due_day: number | null;
  start_month: string | null; notes: string; active: boolean;
};
export type RecurringTemplate = RecurringInput & {
  id: string; amount_eur: number; due_date: string | null; sort_order: number;
  // 'average': the average per month of a weekly, quarterly or yearly payment (NJO-178).
  state: 'due' | 'overdue' | 'logged' | 'average' | 'upcoming' | 'inactive';
  revision: string;
};
export type RecurringResponse = {
  items: RecurringTemplate[]; order_revision: string;
  collapsed_groups: string[]; layout_revision: string;
};
// Plan loans (NJO-13). `remaining`, `payoff_amount` and `expected_payment` are in the loan currency.
export type FeeType = 'fixed' | 'percent';
export type LoanInput = {
  name: string; principal: number; currency: string; annual_rate: number;
  start_date: string; term_months: number; payment_day: number;
  early_repayment_surcharge_type: FeeType; early_repayment_surcharge_value: number;
  notes: string;
};
export type LoanItem = Omit<LoanInput, 'start_date'> & {
  id: string; start_date: string | null; principal_eur: number;
  status: 'active' | 'paid_off';
  monthly_payment_eur: number; remaining_eur: number; remaining: number | null;
  payoff_amount: number | null; expected_payment: number | null; remaining_months: number; payoff_date: string | null;
  interest_paid_eur: number; next_interest_eur: number; next_principal_eur: number;
  total_cost_eur: number; repaid_ratio: number; overdue: boolean;
  payments: Array<{ id: string; date: string; amount_eur: number; surcharge_eur: number; type: string }>;
  revision: string;
};
export type EarlyRepaymentInput = {
  principal: number; fee_type: FeeType; fee_value: number; date: string;
  save_fee_as_default: boolean;
};
// Planned purchases (NJO-13). `funding_goal_ref` is a `ref` of `goals`.
export type PurchaseStatus = 'wishlist' | 'saving' | 'bought';
export type PurchaseInput = {
  name: string; category: string; price: number; currency: string;
  usage_hours: number; importance: number; status: PurchaseStatus; notes: string;
  funding_source: 'unallocated' | 'savings_goal' | 'new_goal' | null;
  funding_goal_ref: string | null;
  new_goal_name?: string; new_goal_target_eur?: number;
};
export type PurchaseItem = Omit<PurchaseInput, 'funding_source' | 'new_goal_name' | 'new_goal_target_eur'> & {
  id: string; funding_source: 'unallocated' | 'savings_goal' | null;
  price_eur: number; buy_price_eur: number | null; funding_summary: string;
  work_hours: number | null; quadrant: string | null; revision: string;
};
export type PurchasesResponse = {
  items: PurchaseItem[]; goals: Array<{ ref: string; name: string }>;
  hourly_rate_eur: number; hourly_rate_source: 'income' | 'salary' | 'none';
  median_work_hours: number; median_usage_hours: number; order_revision: string;
  collapsed_groups: string[]; layout_revision: string;
};
// Pinned contracts for the Plan budget-mutation endpoints (Wave 5C-2).
export type BudgetRow = {
  id: number; year: number; month: number;
  category: string; subcategory: string; budgeted_eur: number; spent_eur: number;
  revision: string;
};
export type PlanBudgetsResponse = {
  rows: BudgetRow[]; overall_budget_eur: number; overall_budget_revision: string; month_spent_eur: number;
};
export type BudgetSuggestion = { category: string; amount_eur: number };
export type BudgetUpsertInput = {
  year: number; month: number; category: string;
  subcategory: string; // "" = whole category
  amount: number; currency: string;
};
export type OverallBudgetInput = { amount: number; currency: string };
// Pinned contracts for the Plan savings money-flow endpoints (Wave 5D-2).
export type SavingsGoalRow = {
  goal_name: string; balance_eur: number; target_eur: number;
  interest_rate_pct: number; progress: number; currency: string; revision: string;
};
export type PlanSavingsGoalsResponse = {
  goals: SavingsGoalRow[];
  total_balance_eur: number; interest_total_eur: number; unallocated_eur: number;
};
export type SavingsInitialDepositInput = {
  amount: number; currency?: string; date?: string; notes?: string;
};
export type SavingsCreateInput = {
  goal_name: string; target_amount?: number; currency?: string;
  interest_rate_pct?: number; initial_deposit: SavingsInitialDepositInput;
};
export type SavingsDepositInput = {
  goal_name: string; amount: number; currency?: string;
  date?: string; notes?: string; target_amount?: number;
};
export type SavingsWithdrawInput = Omit<SavingsDepositInput, 'target_amount'>;
export type SavingsRenameInput = { old_name: string; new_name: string };
export type SavingsArchiveInput = { goal_name: string };
// Pinned contracts for the Plan savings term-deposit + interest endpoints
// (Wave 5E-2). Term rows mirror the backend's TermItem exactly: ids-only in
// paths, native currency alongside the EUR amount, the legacy term card's
// value math (current_value_eur compounds monthly up to min(maturity,
// today); maturity_value_eur projects to maturity; days_left/matured come
// from the same read).
export type SavingsTermRow = {
  id: string; goal_name: string; name: string; amount: number;
  amount_eur: number; currency: string; annual_rate: number; early_annual_rate: number | null;
  current_value_eur: number; maturity_value_eur: number;
  days_left: number | null; matured: boolean;
  status: string;
  start_date: string | null; maturity_date: string | null; revision: string;
};
export type PlanSavingsTermsResponse = {
  terms: SavingsTermRow[];
  locked_eur: number; count: number;
};
export type SavingsTermOpenInput = {
  goal_name: string; name: string; amount: number; currency: string;
  annual_rate_pct: number; start_date: string; maturity_date: string;
  notes?: string;
};
export type SavingsInterestPostInput = { asof?: string };
export type SavingsEntry = {
  id: string; date: string | null; goal_name: string; amount: number; currency: string;
  amount_eur: number; target_eur: number; interest_rate: number; notes: string;
  balance_eur: number; owner: string | null; revision: string;
};
export type SavingsRecords = {
  entries: SavingsEntry[]; trash: SavingsEntry[];
  term_trash: { id: string; name: string; goal_name: string; amount_eur: number; revision: string }[];
  goals: {
    goal_name: string; interest_eur: number; average_entry_eur: number; target_eur: number;
    months_to_goal: number | null; projected_date: string | null;
  }[];
  saved_this_year_eur: number; interest_eur: number;
};
export type SavingsGoalEditInput = { goal_name: string; target_eur: number; interest_rate: number };
export type SavingsEntryEditInput = {
  date: string; amount: number; currency: string; target_eur: number; interest_rate: number; notes: string;
};
export type SavingsTermEditInput = {
  goal_name: string; name: string; amount: number; currency: string;
  annual_rate: number; start_date: string; maturity_date: string;
};
// The current month: rule-based cards (** marks bold) and every category.
export type InsightsOverview = {
  cards: Array<{ severity: 'success' | 'info' | 'warning' | 'error'; text: string }>;
  categories: Array<{ category: string; current_eur: number; previous_eur: number; change_pct: number; direction: 'up' | 'down' | 'same' }>;
};
export type ForecastMethod = 'average' | 'recent' | 'model';
export type DailySpending = {
  through: string; previous_start: string; previous_eur: number[]; current_eur: number[];
};
export type InsightsResponse = {
  period: { start: string; end_exclusive: string };
  trend: { current_eur: number; previous_eur: number; change_pct: number; direction: string };
  top_categories: Array<{ category: string; amount_eur: number }>;
  unusual_expenses: Array<{ id: string; date: string; description: string; category: string; amount_eur: number }>;
  forecast: { total_eur: number | null; lower_eur: number | null; upper_eur: number | null; fallback: boolean; history_months: number; selected_model: string; selection_reason: string;
    backtest_origins: number;
    metrics: Array<{ model: string; mae_eur: number | null; smape_pct: number | null; bias_eur: number | null }>;
    by_category: Array<{ category: string; amount_eur: number }>;
  };
  anomalies: Array<{ date: string | null; description: string; category: string; amount_eur: number; anomaly_score: number; severity: string; reasons: string[] }>;
  // Wave-8D additive sections. forecast_depth mirrors the legacy forecast
  // page's default "Period average" salary-cycle projection (burn rate +
  // naive ±15% band + fixed/discretionary split + budget verdict); it is
  // null when the user has no expenses (the legacy empty state).
  forecast_depth: {
    cycle_start: string; cycle_end: string; cycle_anchored: boolean;
    days_in_period: number; days_elapsed: number; days_remaining: number;
    spent_so_far_eur: number; daily_avg_eur: number;
    projected_total_eur: number; lower_eur: number; upper_eur: number;
    band_basis: string; method: ForecastMethod; salary_eur: number;
    fixed_eur: number; discretionary_eur: number; under_fixed: boolean;
    budget_total_eur: number; on_track: boolean;
    over_under_eur: number; target_per_day_eur: number;
  } | null;
  // Subscription watch. "Add" sends a row to POST /plan/recurring.
  subscriptions: Array<{
    description: string; category: string; amount_eur: number;
    price: number; price_currency: string;
    // The average per month, for a recurring bill (NJO-172).
    monthly_price: number; monthly_eur: number;
    // Active recurring bills of the same merchant (NJO-169).
    bills: Array<{
      id: string; description: string; category: string; due_day: number | null; start_month: string | null;
      amount: number; currency: string; amount_eur: number; same_price: boolean;
    }>;
    months_seen: number; avg_gap_days: number; cadence: string;
    amount_change_pct: number; price_change_narrative: string | null;
    last_date: string;
  }>;
};
// Pinned contract for GET /api/web/v1/wealth (Wave 5G, unit G1). Term
// deposits are NOT part of this response — the canonical term read is
// PlanSavingsTermsResponse (GET /plan/savings/terms); each holding carries
// value_eur (quantity * last_price converted to EUR, the legacy portfolio
// Value column) so the page derives Gain = value_eur - cost_eur.
export type WealthResponse = {
  as_of: string; net_worth_eur: number; unallocated_eur: number; savings_eur: number; locked_eur: number; portfolio_eur: number; debt_eur: number;
  holdings: Array<{ id: string; symbol: string; name: string; quantity: number; currency: string; cost_eur: number; last_price: number; last_price_date: string | null; value_eur: number }>;
};
// GET /portfolio: open holdings with their lots, all trades and value per day.
export type PortfolioHolding = {
  id: string; symbol: string; name: string; quantity: number; currency: string;
  cost_eur: number; last_price: number; last_price_date: string | null; value_eur: number; no_rate: boolean;
  latest_rate: number | null; revision: string;
  lots: Array<{ date: string | null; quantity: number; cost_eur: number; rate: number }>;
};
export type PortfolioResponse = {
  holdings: PortfolioHolding[];
  trades: Array<{
    id: string; date: string; side: string; symbol: string; quantity: number; price: number;
    currency: string; fees_eur: number; tax_eur: number; net_cash_eur: number; basis_eur: number;
    broker: string; external_id: string | null;
  }>;
  value_history: Array<{ date: string; value_eur: number }>;
  history_estimated: boolean;
};
export type PortfolioBuyInput = {
  symbol: string; name: string; quantity: number; total: number; currency: string; trade_date: string;
};
export type PortfolioSellInput = {
  quantity: number; price: number; sell_date: string; withheld_tax_eur: number;
};
export type PortfolioImportInput = { content: string; format: 'generic' | 'ibkr'; account_ref: string };
export type PortfolioImportPreview = {
  accepted: Array<{
    row: number; date: string; side: string; symbol: string; quantity: number; price: number;
    currency: string; fees: number; tax: number; fx_rate: number;
  }>;
  rejected: Array<{ row: number; issue: string }>;
  unsupported: Array<{ row: number; issue: string }>;
  duplicates: number; cash_change_eur: number;
};
// Pinned contracts for the Household endpoints (Wave 5G, unit G2). GET
// /household exposes owner_id, invite_code (legacy parity: visible to ALL
// members so it can be re-shared) and the household-level share config
// (share prefs are owner-only and household-wide, not per-member).
export type ShareLevel = 'hidden' | 'visible' | 'editable';
export type HouseholdResponse = {
  household: {
    id: number; name: string; membership_revision: number;
    owner_id: number | null; invite_code: string | null;
    share_prefs: Record<string, ShareLevel | string>;
    members: Array<{ id: number; display_name: string }>;
    spending_by_category: Array<{ category: string; amount_eur: number }>;
    spending_by_member: Array<{ member_id: number; amount_eur: number }>;
  } | null;
};
export type HouseholdMutationResponse = MutationResponse & { invite_code: string | null };
export type HouseholdCreateInput = { name: string };
export type HouseholdJoinInput = { invite_code: string };
export type HouseholdSharePrefsInput = { prefs: Record<string, string> };
// Pinned contracts for the Settings endpoints (Wave 5G-G3). GET /settings is
// a STRICT allowlist (extra="forbid" server model): the safe bootstrap keys
// plus display_name (User row), the EFFECTIVE rate table (1 EUR = X, defaults
// merged under the stored manual overrides) and rates_updated_at — no
// credential-shaped key can ever appear. PATCH /settings supports ONLY the
// three editable fields below this slice (password, credentials, budgets,
// categories etc. are rejected 422); a failed rates refresh is a 200 with
// changed=false and the exact legacy message.
export type SettingsView = {
  display_name: string | null;
  default_currency: string | null;
  monthly_budget: number | null; fun_money: number | null;
  fun_categories: string[] | null;
  travel_budget: number | null; travel_categories: string[] | null;
  salary_day: number | null; bill_reminder_days: number | null;
  agent_confirm_threshold_eur: number | null;
  rates: Record<string, number>;
  rates_updated_at: string | null; default_rates: string[];
  revision: string;
};
export type SettingsUpdateInput = {
  currency?: string; rates?: Record<string, number>; display_name?: string;
};
// Pinned contracts for the AI-assistant settings endpoints (Wave 8-B — the
// legacy Settings AI tab, app_pages/settings_ai.py, as data). GET
// /settings/ai is a STRICT allowlist (extra="forbid" server model) carrying
// the NON-SECRET projection ONLY: provider, api family, base/model, local
// model + GPU layers, the local runtime
// status and the boolean api_key_set — the stored ciphertext has no field
// and its value can never reach the wire. PATCH /settings/ai mirrors the
// legacy save; ai_api_key is WRITE-ONLY (blank/omitted = keep the stored
// key — the legacy form has no clear affordance) and the server encrypts it
// on arrival. POST /settings/ai/test-summary is the legacy "Test summary"
// button against the saved settings: ok=true carries the summary,
// ok=false the exact legacy failure message.
export type AiSettingsView = {
  ai_provider: 'none' | 'local' | 'api' | string | null;
  ai_api_kind: 'openai_compatible' | 'anthropic' | 'gemini' | string | null;
  ai_api_base: string | null;
  ai_api_model: string | null;
  ai_local_model: string | null;
  ai_local_gpu_layers: number | null;
  ai_local_context: number | null;
  api_key_set: boolean;
  ai_local_runtime_ready: boolean | null;
  ai_local_runtime_diagnostic: string | null;
  revision: string;
};
export type AiSettingsUpdateInput = {
  ai_provider?: 'none' | 'local' | 'api';
  ai_api_kind?: 'openai_compatible' | 'anthropic' | 'gemini';
  ai_api_base?: string; ai_api_model?: string;
  ai_local_model?: string; ai_local_gpu_layers?: number; ai_local_context?: number;
  ai_api_key?: string;
};
export type AiTestSummaryResponse = {
  ok: boolean; summary: string | null; message: string | null;
};
// Pinned contracts for the Ask surface (Wave 8-C) — the MOBILE wire
// semantics (api.py /api/v2/ask + /ask/apply) on the desktop endpoints.
// POST /ask is deterministic-first (ai.orchestrator.try_deterministic with
// inert settings): proposals are returned, never executed; the desktop
// delta engages the full orchestrator ONLY when the user's stored AI
// settings yield a usable provider (local runtime ready, or an API
// provider under the W8-B disclosure posture) — otherwise the response
// carries requires_local_model=true plus a helpful message. tool_calls
// mirror the orchestrator's AdvisorToolCall {tool, arguments, result,
// error} with the sanitized result payload; every outbound string has
// passed the ai.safety boundary server-side and renders as text.
export type AskToolCall = {
  tool: string; arguments: Record<string, unknown>;
  result: Record<string, unknown>; error: string | null;
  // `recipe` and `limit` are set when the chart can be saved to Home.
  chart?: { type: 'line' | 'bar' | 'pie'; title: string; rows: Array<{ label: string; amount_eur: number }>;
            recipe: string | null; limit: number | null } | null;
};
export type AskMessage = { role: 'user' | 'assistant'; content: string };
export type AskProposal = {
  type: string; category: string | null; amount_eur: number | null;
  year: number | null; month: number | null; proposed?: boolean;
  requires_confirmation?: boolean; message?: string;
  // The budget that the change replaces (null = none yet) and its revision,
  // which apply sends back as If-Match. Absent when no category was found.
  current_eur?: number | null; revision?: string;
};
// A change that the model offers. Nothing is saved until the user confirms it:
// then the page sends `body` to the endpoint of the normal form.
export type AskChange = {
  title: string; note: string | null; id: string | null; revision: string | null;
  fields: Array<{ label: string; value: string; was: string | null }>;
} & (
  | { action: 'add_expense'; body: ExpenseCreateInput }
  | { action: 'update_expense'; body: ExpensePatchInput }
  | { action: 'add_income'; body: IncomeCreateInput }
  | { action: 'add_recurring_template' | 'update_recurring_template'; body: RecurringInput }
  | { action: 'delete_expense' | 'delete_recurring_template'; body: Record<string, never> }
);
export type AskResponse = {
  answer: string | null; tool_calls: AskToolCall[];
  proposal: AskProposal | null; change?: AskChange | null; error: string | null;
  diagnostic?: string | null; requires_local_model: boolean;
  message?: string | null;
};
// The apply body carries the pinned proposal FIELDS + the explicit
// confirmed flag (the UI Apply button IS the confirmation — proposals are
// never auto-executed). The server re-validates everything and answers 409
// PROPOSAL_REVISION_CONFLICT when the budget changed since the proposal.
export type AskApplyInput = {
  type: string; category?: string | null; amount_eur?: number | null;
  year?: number | null; month?: number | null; confirmed: boolean;
};
export type AskApplyResponse = {
  applied: boolean; requires_confirmation: boolean;
  threshold_eur?: number | null; revision?: number | null;
  affected_ids?: string[];
};
// Pinned contracts for the ML-model endpoints (Wave 8-A) — the legacy
// Settings "ML" tab (app_pages/settings.py tab_ml) as data. GET /ml/models
// is a STRICT allowlist (extra="forbid" server model): versions grouped per
// name with the ACTIVE row, the CANDIDATE (newest version awaiting review)
// and the tab's verbatim candidate-status strings, plus the ml_status_line
// composition and the labelled-expense count. Artifact paths/hashes have NO
// field — server filesystem details never reach the wire. Mutations send the
// revision that was read as If-Match; the response adds the affected version,
// and its revision is the model lifecycle revision, not the data revision.
// Ids are ml_models ROW ids and travel in paths only.
export type MlModelVersion = {
  id: number; name: string; version: number; trained_rows: number;
  trained_at: string; dataset_fingerprint: string;
  metrics: Record<string, number>; is_active: boolean; revision: number;
};
export type MlMutationResponse = MutationResponse & { version: number | null };
export type MlModelGroup = {
  name: string;
  active: MlModelVersion | null;
  active_stale: boolean;
  candidate: MlModelVersion | null;
  candidate_status: string | null;
  versions: MlModelVersion[];
};
export type MlModelsResponse = {
  models: MlModelGroup[];
  active_model_id: number | null;
  status_line: string;
  labelled_count: number;
};
// Pinned contract for GET /api/web/v1/audit-log (Wave 5G, unit G4). The
// window is the latest `limit` entries (default 200, cap 1000); action is
// an exact-match filter and agent_only keeps rows whose action is AGENT or
// whose JSON details carry the quoted "via" key (the legacy _is_agent
// discriminators). details is the RAW stored string — the page
// pretty-prints JSON blobs; count == rows.length (post-filter, post-cap).
export type AuditLogRow = {
  id: number; timestamp: string; action: string; table_name: string;
  details: string; via_agent: boolean;
};
export type AuditLogResponse = { rows: AuditLogRow[]; count: number };
export type AuditLogParams = { limit?: number; action?: string; agentOnly?: boolean };
// Pinned contract for GET /api/web/v1/rewards (Wave 5G, unit G5). READ-ONLY
// mirror of app_pages/rewards.py: the fun-money band (this-month fun spend vs
// allowance incl. the active milestone bonus, progress clamped to [0,1] with
// 0.0 for a non-positive allowance), the logging streak plus the page's
// best-streak metric, the badge wall in catalog order (persisted earned_at
// dates, locked badges carrying the legacy progress hints), the recent
// unlocks feed (newest first, capped at 6), the next-milestone hint, and the
// custom milestones with their live metric values. Custom-milestone
// create/delete are mutations and deliberately absent. All money values are
// EUR as stored (amount_eur columns; settings fun money/bonuses are EUR).
export type FunMoneyBlock = {
  spent_eur: number; allowance_eur: number; bonus_eur: number; progress_ratio: number;
  // The edit form (NJO-14): `base_eur` is the allowance without a bonus.
  base_eur: number; categories: string[]; category_options: string[];
  queued_bonuses: Array<{ month: string; amount_eur: number }>; revision: string;
};
export type EarnedMilestoneRef = { id: string; earned_at: string | null };
export type MilestonesBlock = {
  catalog_total: number; earned_count: number;
  earned: EarnedMilestoneRef[]; next_hint: string | null;
};
export type BadgeCard = {
  id: string; title: string; icon: string; desc: string; reward_eur: number;
  earned: boolean; earned_at: string | null; progress_hint: string | null;
};
export type UnlockItem = { id: string; title: string; icon: string; earned_at: string | null };
export type CustomMilestoneItem = {
  id: string; title: string; metric: string; metric_label: string;
  target: number; reward_eur: number; value: number; progress: number;
  achieved: boolean; achieved_at: string | null; revision: string;
};
export type RewardsResponse = {
  as_of: string;
  fun_money: FunMoneyBlock;
  streak: number; best_streak: number;
  milestones: MilestonesBlock;
  badges: BadgeCard[];
  recent_unlocks: UnlockItem[];
  custom_milestones: CustomMilestoneItem[];
  metrics: Array<{ id: string; label: string }>;
};
export type ImportSuggestion = {
  source: string; category: string; subcategory: string;
  confidence: number | null; subcategory_source: string | null;
  subcategory_confidence: number | null; model_version: number | null;
};
export type ImportPreviewRow = {
  date: string; description: string; amount: number; currency: string;
  amount_eur: number | null; category: string; subcategory: string;
  suggestion: ImportSuggestion; duplicate: boolean; issues: string[];
  /** No exchange rate for the day of the row: amount_eur uses the latest one. */
  latest_rate: boolean;
};
export type ImportCounts = {
  total: number; importable: number; duplicate: number; invalid: number; unreadable: number; incoming: number;
  above_amount_limit?: number;
};
export type ImportParseResponse = {
  format: string; statement_currency: string; invert_sign: boolean;
  /** unknown: statement_currency is only a proposal that the user has to confirm. */
  currency_source: 'column' | 'text' | 'user' | 'unknown';
  unknown_currencies: string[]; rows: ImportPreviewRow[]; counts: ImportCounts;
  incoming_totals: { currency: string; amount: number }[];
};
export type ImportApplyRow = {
  date: string; description?: string; amount: number;
  currency?: string | null; category?: string | null; subcategory?: string | null;
};
export type ImportApplyRequest = {
  rows: ImportApplyRow[]; statement_currency?: string | null;
  skipped_duplicates?: Pick<ImportPreviewRow, 'date' | 'description' | 'amount' | 'currency'>[];
};
export type ImportSummary = { imported: number; skipped_duplicate: number; skipped_invalid: number; failed: number };
export type ImportApplyResponse = {
  changed: boolean; revision: number | null; affected_ids: string[];
  message: string | null; summary: ImportSummary;
};
export type CategorySuggestion = {
  description: string; source: string; category: string; subcategory: string;
  confidence: number | null; subcategory_source: string | null;
  subcategory_confidence: number | null; model_version: number | null;
};
export type ReceiptField = { value: unknown; confidence: number; alternatives: unknown[]; missing: boolean };
export type ReceiptFields = {
  date: ReceiptField; amount: ReceiptField; description: ReceiptField;
  category: ReceiptField; subcategory: ReceiptField; currency: ReceiptField; notes: ReceiptField;
};
export type ReceiptLineItem = { description: string; qty: number; unit_price: number | null; line_total: number };
export type ReceiptAnalyzeResponse = {
  ok: boolean; engine: string; fallback_code: string | null;
  fields: ReceiptFields; line_items: ReceiptLineItem[];
  total_stated: number | null; reconcile_delta: number | null;
  raw_text: string; warnings: string[];
};
export type ReceiptItemInput = {
  description: string; amount: number; currency?: string | null; date?: string | null;
  category?: string; subcategory?: string; notes?: string;
};
export type ReceiptItemsInput = {
  items: ReceiptItemInput[]; source_total?: number | null; override_total_mismatch?: boolean;
};
export type ReceiptSaveResponse = {
  changed: boolean; revision: number | null; affected_ids: string[]; message: string | null;
};

export type IncomeEntry = {
  id: string; date: string | null; source: string; income_type: string;
  hours: number | null; rate: number | null; budgeted: number; actual: number;
  currency: string; budgeted_eur: number; actual_eur: number; notes: string;
  // read_only: the entry belongs to another money flow, such as term interest.
  read_only: boolean; revision: string;
  // Automatic deposits and loan payments that were made from this income.
  allocations: { type: 'goal' | 'loan'; name: string; amount_eur: number }[];
};
export type IncomeResponse = {
  start: string; end_exclusive: string; entries: IncomeEntry[]; total_eur: number;
  deleted: IncomeEntry[]; unallocated_eur: number;
};
export type IncomeCard = {
  id: string; description: string; income_type: string; amount: number; currency: string;
  due_day: number | null; logged_this_month: boolean; from_salary: boolean; revision: string;
};
export type AllocationTarget = { type: string; ref: string; pct: number };
export type IncomeSetup = {
  salary: { amount: number; currency: string; day: number; active: boolean; revision: string };
  raises: { id: string; amount: number; currency: string; amount_eur: number; effective_date: string | null; note: string }[];
  cards: IncomeCard[];
  allocation: { enabled: boolean; targets: AllocationTarget[]; revision: string };
  goals: string[]; loans: { id: string; name: string }[];
};
export type IncomeCreateInput = {
  income_type?: string; amount?: number; currency?: string; date?: string;
  hours?: number; rate?: number; budgeted?: number; notes?: string;
  use_fixed_salary?: boolean; record_raise?: boolean; card_id?: string;
};
export type IncomePatchInput = {
  date?: string; income_type?: string; actual?: number; budgeted?: number;
  currency?: string; notes?: string;
};
export type IncomeCardInput = {
  description: string; income_type: string; amount: number; currency: string; due_day: number | null;
};
export type AllocationResult = AllocationTarget & { amount_eur: number; detail: string | null; error: string | null };
export type IncomeMutationResponse = {
  changed: boolean; revision: number | null; affected_ids: string[]; message: string | null;
  allocation: {
    enabled: boolean; scaled: boolean; applied: AllocationResult[];
    skipped: AllocationResult[]; errors: AllocationResult[];
  } | null;
};

type ApiError = Error & { status?: number; code?: string };

// Caller-managed idempotency keys for pages, shared with the dashboard
// client flow. A key survives retries of the SAME logical action (its
// scope) and is released once a response was received — any numeric HTTP
// status rolls the server claim back — so ONLY a fetch rejection (no
// response at all) keeps the key for the replay.
export type OperationKeys = {
  key: (scope: string) => string;
  release: (scope: string) => void;
};

export function createOperationKeys(prefix = 'operation'): OperationKeys {
  const keys = new Map<string, string>();
  return {
    key(scope: string): string {
      const existing = keys.get(scope);
      if (existing) return existing;
      const generated = typeof globalThis.crypto?.randomUUID === 'function'
        ? globalThis.crypto.randomUUID()
        : `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
      keys.set(scope, generated);
      return generated;
    },
    release(scope: string): void {
      keys.delete(scope);
    },
  };
}

export async function withOperationKey<T>(keys: OperationKeys, scope: string,
                                          request: () => Promise<T>): Promise<T> {
  try {
    const result = await request();
    keys.release(scope);
    return result;
  } catch (reason) {
    if (typeof (reason as ApiError)?.status === 'number') {
      keys.release(scope);
    }
    throw reason;
  }
}

const confirmation = (confirmed: boolean) => (confirmed ? '?confirmed=true' : '');

export function createApiClient(baseUrl = '') {
  // Dashboard mutations carry an Idempotency-Key that is stable across
  // retries of the SAME logical action (same scope). The key is released
  // once a response was received (any status — failed commands roll the
  // server claim back) and retained ONLY when fetch itself threw, because
  // a missing response means the mutation may have committed and a retry
  // must reuse the same key. Mirrors the LiveActivityPage operationKey flow.
  const dashboardOperationKeys = createOperationKeys('dashboard');

  function dashboardOperationKey(scope: string): string {
    return dashboardOperationKeys.key(scope);
  }

  async function withDashboardOperationKey<T>(scope: string,
                                              request: () => Promise<T>): Promise<T> {
    return withOperationKey(dashboardOperationKeys, scope, request);
  }

  async function get<T>(path: string): Promise<T> {
    const response = await fetch(`${baseUrl}${path}`, { credentials: 'include' });
    if (!response.ok) throw await requestError(response);
    return response.json() as Promise<T>;
  }

  async function post<T>(path: string, body: unknown, csrfToken?: string,
                         idempotencyKey?: string, revision?: number | string): Promise<T> {
    const response = await fetch(`${baseUrl}${path}`, {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        ...(csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
        ...(revision === undefined ? {} : { 'If-Match': String(revision) }),
        ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
      },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw await requestError(response);
    return response.json() as Promise<T>;
  }

  // Multipart upload (receipt analyze, import parse). No Content-Type
  // header here — the browser must set the multipart boundary itself.
  async function postForm<T>(path: string, form: FormData,
                             csrfToken?: string): Promise<T> {
    const response = await fetch(`${baseUrl}${path}`, {
      method: 'POST',
      credentials: 'include',
      headers: {
        ...(csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
      },
      body: form,
    });
    if (!response.ok) throw await requestError(response);
    return response.json() as Promise<T>;
  }

  async function patch<T>(path: string, body: unknown, csrfToken: string,
                          revision?: number | string, idempotencyKey?: string): Promise<T> {
    const response = await fetch(`${baseUrl}${path}`, {
      method: 'PATCH', credentials: 'include',
      headers: {
        'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken,
        ...(revision === undefined ? {} : { 'If-Match': String(revision) }),
        ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
      },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw await requestError(response);
    return response.json() as Promise<T>;
  }

  async function remove<T>(path: string, csrfToken: string, revision?: number | string,
                           idempotencyKey?: string): Promise<T> {
    const response = await fetch(`${baseUrl}${path}`, {
      method: 'DELETE', credentials: 'include',
      headers: {
        'X-CSRF-Token': csrfToken,
        ...(revision === undefined ? {} : { 'If-Match': String(revision) }),
        ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
      },
    });
    if (!response.ok) throw await requestError(response);
    return response.json() as Promise<T>;
  }

  // Fetched first, so that a failure is an error message and not a broken file.
  async function download(path: string, filename: string): Promise<void> {
    const response = await fetch(`${baseUrl}${path}`, { credentials: 'include' });
    if (!response.ok) throw await requestError(response);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    // The browser reads the URL after the click returns.
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }

  async function requestError(response: Response): Promise<ApiError> {
    const error = new Error(`Request failed: ${response.status}`) as ApiError;
    error.status = response.status;
    try {
      const body = await response.json() as { error?: { message?: string; code?: string } };
      if (body.error?.message) error.message = body.error.message;
      // The envelope code lets callers separate domain conflicts (e.g. a
      // 409 GOAL_NAME_TAKEN) from idempotency replays on the same status.
      if (body.error?.code) error.code = body.error.code;
    } catch { /* keep the status fallback */ }
    return error;
  }

  return {
    session: () => get<Session>('/api/web/v1/session'),
    me: () => get<Me>('/api/web/v1/me'),
    bootstrap: () => get<Bootstrap>('/api/web/v1/bootstrap'),
    home: (period = 'current') => get<HomeResponse>(`/api/web/v1/home?period=${encodeURIComponent(period)}`),
    homeOverview: (period = 'current') => get<HomeOverview>(`/api/web/v1/home/overview?period=${encodeURIComponent(period)}`),
    homeHousehold: (period = 'current') => get<HomeHousehold>(`/api/web/v1/home/household?period=${encodeURIComponent(period)}`),
    homeLayout: () => get<HomeLayout>('/api/web/v1/home/layout'),
    foldHomePart: (part: string, folded: boolean, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/home/layout', { part, folded }, csrfToken, idempotencyKey, revision),
    homePresets: () => get<HomePresets>('/api/web/v1/home/presets'),
    savePresets: (presets: OneTapPreset[], csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/home/presets', { presets }, csrfToken, idempotencyKey, revision),
    logPreset: (id: string, amount: number | undefined, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/home/presets/${encodeURIComponent(id)}/log`, amount === undefined ? {} : { amount }, csrfToken, idempotencyKey),
    addHomePanel: (panel: { title: string; recipe: string; visualization: string; limit: number }, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/home/panels', panel, csrfToken, idempotencyKey),
    moveHomePanel: (id: string, direction: 'up' | 'down', csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/home/panels/${encodeURIComponent(id)}/move`, { direction }, csrfToken, idempotencyKey, revision),
    deleteHomePanel: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<MutationResponse>(`/api/web/v1/home/panels/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    homeCharts: (period = 'current') => {
      const params = new URLSearchParams({ period });
      return get<HomeChartsResponse>(`/api/web/v1/home/charts?${params.toString()}`);
    },
    activityExpenses: (period = 'current', category?: string, limit = 20) => {
      const params = new URLSearchParams({ period, limit: String(limit) });
      if (category) params.set('category', category);
      return get<ActivityExpenses>(`/api/web/v1/activity/expenses?${params.toString()}`);
    },
    createExpense: (body: ExpenseCreateInput, csrfToken: string, idempotencyKey?: string) => post<MutationResponse>('/api/web/v1/activity/expenses', body, csrfToken, idempotencyKey),
    expenseHistory: ({ search = '', categories = [], currencies = [], deleted = false, limit = 50, offset = 0 }: ExpenseHistoryQuery = {}) => {
      const params = new URLSearchParams({ search, deleted: String(deleted), limit: String(limit), offset: String(offset) });
      categories.forEach((category) => params.append('category', category));
      currencies.forEach((currency) => params.append('currency', currency));
      return get<ExpenseHistory>(`/api/web/v1/activity/history?${params.toString()}`);
    },
    parseEmail: (text: string, csrfToken: string) => post<{ candidates: EmailCandidate[] }>('/api/web/v1/activity/email/parse', { text }, csrfToken),
    fetchEmails: (csrfToken: string) => post<FetchedEmails>('/api/web/v1/activity/email/fetch', {}, csrfToken),
    markEmailsSeen: async (uids: string[], csrfToken: string) => {
      const response = await fetch(`${baseUrl}/api/web/v1/activity/email/seen`, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
        body: JSON.stringify({ uids }),
      });
      if (!response.ok) throw await requestError(response);
    },
    updateExpense: (id: string, body: ExpensePatchInput, csrfToken: string, revision: string, idempotencyKey?: string) => patch<MutationResponse>(`/api/web/v1/activity/expenses/${encodeURIComponent(id)}`, body, csrfToken, revision, idempotencyKey),
    deleteExpense: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) => remove<MutationResponse>(`/api/web/v1/activity/expenses/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    trashExpenses: (items: Array<{ id: string; revision: string }>, csrfToken: string, idempotencyKey?: string) => post<MutationResponse>('/api/web/v1/activity/expenses/trash', { items }, csrfToken, idempotencyKey),
    restoreExpense: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) => post<MutationResponse>(`/api/web/v1/activity/expenses/${encodeURIComponent(id)}/restore`, {}, csrfToken, idempotencyKey, revision),
    undoExpense: (tokenId: string, csrfToken: string, idempotencyKey?: string) => post<MutationResponse>('/api/web/v1/activity/undo', { token_id: tokenId }, csrfToken, idempotencyKey),
    analyzeReceipt: (file: File, csrfToken?: string) => {
      const form = new FormData();
      form.append('image', file);
      return postForm<ReceiptAnalyzeResponse>('/api/web/v1/activity/receipts/analyze', form, csrfToken);
    },
    saveReceiptItems: (body: ReceiptItemsInput, csrfToken: string, idempotencyKey?: string) => post<ReceiptSaveResponse>('/api/web/v1/activity/receipts/items', body, csrfToken, idempotencyKey),
    parseImport: (file: File, statementCurrency?: string | null, invertSign = false, csrfToken?: string) => {
      const form = new FormData();
      form.append('file', file);
      if (statementCurrency) form.append('statement_currency', statementCurrency);
      form.append('invert_sign', String(invertSign));
      return postForm<ImportParseResponse>('/api/web/v1/activity/import/parse', form, csrfToken);
    },
    applyImport: (body: ImportApplyRequest, csrfToken: string, idempotencyKey?: string) => post<ImportApplyResponse>('/api/web/v1/activity/import/apply', body, csrfToken, idempotencyKey),
    suggestCategory: (description: string) => get<CategorySuggestion>(`/api/web/v1/activity/categorization/suggest?description=${encodeURIComponent(description)}`),
    travel: (asOf?: string, limit = 50) => {
      const params = new URLSearchParams({ limit: String(limit) });
      if (asOf) params.set('as_of', asOf);
      return get<TravelResponse>(`/api/web/v1/travel?${params.toString()}`);
    },
    travelOverview: (start: string, through: string) =>
      get<TravelOverviewResponse>(`/api/web/v1/travel/overview?${new URLSearchParams({ start, through }).toString()}`),
    travelSettings: () => get<TravelBudgetSettings>('/api/web/v1/travel/settings'),
    saveTravelSettings: (body: { budget_eur: number; categories: string[] }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/travel/settings', body, csrfToken, idempotencyKey, revision),
    travelPlaces: (query: string) =>
      get<TravelPlace[]>(`/api/web/v1/travel/places?${new URLSearchParams({ q: query }).toString()}`),
    tripWeather: (tripId: string) =>
      get<TravelWeatherDay[]>(`/api/web/v1/travel/trips/${encodeURIComponent(tripId)}/weather`),
    createTrip: (body: TravelCreateInput, csrfToken: string, idempotencyKey?: string) =>
      post<TravelMutationResponse>('/api/web/v1/travel/trips', body, csrfToken, idempotencyKey),
    updateTrip: (tripId: string, body: TravelUpdateInput, revision: number, csrfToken: string, idempotencyKey?: string) =>
      post<TravelMutationResponse>(`/api/web/v1/travel/trips/${encodeURIComponent(tripId)}/update`, body, csrfToken, idempotencyKey, revision),
    deleteTrip: (tripId: string, revision: number, csrfToken: string, idempotencyKey?: string) =>
      post<TravelMutationResponse>(`/api/web/v1/travel/trips/${encodeURIComponent(tripId)}/delete`, {}, csrfToken, idempotencyKey, revision),
    plan: (period = 'current', limit = 50) => {
      const params = new URLSearchParams({ period, limit: String(limit) });
      return get<PlanResponse>('/api/web/v1/plan?' + params.toString());
    },
    // The rows of every month, newest first.
    planBudgets: () => get<PlanBudgetsResponse>('/api/web/v1/plan/budgets?all_months=true'),
    budgetSuggestions: () => get<BudgetSuggestion[]>('/api/web/v1/plan/budgets/suggestions'),
    // The revision is 'new' for a budget that does not exist yet.
    upsertBudget: (body: BudgetUpsertInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/budgets', body, csrfToken, idempotencyKey, revision),
    deleteBudget: (id: number, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<MutationResponse>(`/api/web/v1/plan/budgets/${id}`, csrfToken, revision, idempotencyKey),
    setOverallBudget: (body: OverallBudgetInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/budgets/overall', body, csrfToken, idempotencyKey, revision),
    recurring: () => get<RecurringResponse>('/api/web/v1/plan/recurring'),
    createRecurring: (body: RecurringInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/recurring', body, csrfToken, idempotencyKey),
    updateRecurring: (id: string, body: RecurringInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<MutationResponse>(`/api/web/v1/plan/recurring/${encodeURIComponent(id)}`, body, csrfToken, revision, idempotencyKey),
    removeRecurring: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<MutationResponse>(`/api/web/v1/plan/recurring/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    logRecurring: (id: string, body: { amount: number; date: string }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/recurring/${encodeURIComponent(id)}/log`, body, csrfToken, idempotencyKey, revision),
    reorderRecurring: (body: { category: string; ids: string[] }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/recurring/reorder', body, csrfToken, idempotencyKey, revision),
    savePlanLayout: (area: 'recurring' | 'big_purchases', body: { group_order: string[]; collapsed_groups: string[] },
                     csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/layout/${area}`, body, csrfToken, idempotencyKey, revision),
    loans: () => get<{ items: LoanItem[] }>('/api/web/v1/plan/loans'),
    createLoan: (body: LoanInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/loans', body, csrfToken, idempotencyKey),
    updateLoan: (id: string, body: LoanInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<MutationResponse>(`/api/web/v1/plan/loans/${encodeURIComponent(id)}`, body, csrfToken, revision, idempotencyKey),
    deleteLoan: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<MutationResponse>(`/api/web/v1/plan/loans/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    payLoan: (id: string, body: { amount: number; date: string }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/loans/${encodeURIComponent(id)}/payments`, body, csrfToken, idempotencyKey, revision),
    repayLoanEarly: (id: string, body: EarlyRepaymentInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/loans/${encodeURIComponent(id)}/early-repayment`, body, csrfToken, idempotencyKey, revision),
    setLoanArchived: (id: string, archived: boolean, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/loans/${encodeURIComponent(id)}/${archived ? 'archive' : 'reopen'}`, {}, csrfToken, idempotencyKey, revision),
    purchases: () => get<PurchasesResponse>('/api/web/v1/plan/purchases'),
    createPurchase: (body: PurchaseInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/purchases', body, csrfToken, idempotencyKey),
    updatePurchase: (id: string, body: PurchaseInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<MutationResponse>(`/api/web/v1/plan/purchases/${encodeURIComponent(id)}`, body, csrfToken, revision, idempotencyKey),
    deletePurchase: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<MutationResponse>(`/api/web/v1/plan/purchases/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    buyPurchase: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/purchases/${encodeURIComponent(id)}/buy`, {}, csrfToken, idempotencyKey, revision),
    refundPurchase: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/purchases/${encodeURIComponent(id)}/refund`, {}, csrfToken, idempotencyKey, revision),
    reorderPurchases: (body: { category: string; ids: string[] }, csrfToken: string, orderRevision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/purchases/reorder', body, csrfToken, idempotencyKey, orderRevision),
    savingsGoals: () => get<PlanSavingsGoalsResponse>('/api/web/v1/plan/savings/goals'),
    createSavingsGoal: (body: SavingsCreateInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/savings/goals', body, csrfToken, idempotencyKey),
    renameSavingsGoal: (body: SavingsRenameInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/savings/goals/rename', body, csrfToken, idempotencyKey, revision),
    archiveSavingsGoal: (body: SavingsArchiveInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/savings/goals/archive', body, csrfToken, idempotencyKey, revision),
    depositToSavings: (body: SavingsDepositInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/savings/deposit', body, csrfToken, idempotencyKey),
    withdrawFromSavings: (body: SavingsWithdrawInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/savings/withdraw', body, csrfToken, idempotencyKey),
    restoreSavingsRow: (savingsId: string, csrfToken: string, revision: string, idempotencyKey?: string, confirmed = false) =>
      post<MutationResponse>(`/api/web/v1/plan/savings/rows/${encodeURIComponent(savingsId)}/restore${confirmation(confirmed)}`, {}, csrfToken, idempotencyKey, revision),
    savingsRecords: () => get<SavingsRecords>('/api/web/v1/plan/savings/entries'),
    editSavingsGoal: (body: SavingsGoalEditInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<MutationResponse>('/api/web/v1/plan/savings/goals', body, csrfToken, revision, idempotencyKey),
    editSavingsEntry: (id: string, body: SavingsEntryEditInput, csrfToken: string, revision: string, idempotencyKey?: string, confirmed = false) =>
      patch<MutationResponse>(`/api/web/v1/plan/savings/entries/${encodeURIComponent(id)}${confirmation(confirmed)}`, body, csrfToken, revision, idempotencyKey),
    trashSavingsEntry: (id: string, csrfToken: string, revision: string, idempotencyKey?: string, confirmed = false) =>
      remove<MutationResponse>(`/api/web/v1/plan/savings/entries/${encodeURIComponent(id)}${confirmation(confirmed)}`, csrfToken, revision, idempotencyKey),
    editSavingsTerm: (id: string, body: SavingsTermEditInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<MutationResponse>(`/api/web/v1/plan/savings/terms/${encodeURIComponent(id)}`, body, csrfToken, revision, idempotencyKey),
    savingsTerms: () => get<PlanSavingsTermsResponse>('/api/web/v1/plan/savings/terms'),
    openSavingsTerm: (body: SavingsTermOpenInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/savings/terms', body, csrfToken, idempotencyKey),
    settleSavingsTerm: (termId: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/savings/terms/${encodeURIComponent(termId)}/settle`, {}, csrfToken, idempotencyKey, revision),
    archiveSavingsTerm: (termId: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/savings/terms/${encodeURIComponent(termId)}/archive`, {}, csrfToken, idempotencyKey, revision),
    restoreSavingsTerm: (termId: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/plan/savings/terms/${encodeURIComponent(termId)}/restore`, {}, csrfToken, idempotencyKey, revision),
    postSavingsInterest: (body: SavingsInterestPostInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/plan/savings/interest/post', body, csrfToken, idempotencyKey),
    income: (period = 'current') =>
      get<IncomeResponse>(`/api/web/v1/income?${new URLSearchParams({ period }).toString()}`),
    incomeSetup: () => get<IncomeSetup>('/api/web/v1/income/setup'),
    logIncome: (body: IncomeCreateInput, csrfToken: string, idempotencyKey?: string) =>
      post<IncomeMutationResponse>('/api/web/v1/income/entries', body, csrfToken, idempotencyKey),
    updateIncome: (id: string, body: IncomePatchInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<IncomeMutationResponse>(`/api/web/v1/income/entries/${encodeURIComponent(id)}`, body, csrfToken, revision, idempotencyKey),
    deleteIncome: (id: string, undoAllocations: boolean, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<IncomeMutationResponse>(`/api/web/v1/income/entries/${encodeURIComponent(id)}?undo_allocations=${undoAllocations}`, csrfToken, revision, idempotencyKey),
    restoreIncome: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<IncomeMutationResponse>(`/api/web/v1/income/entries/${encodeURIComponent(id)}/restore`, {}, csrfToken, idempotencyKey, revision),
    saveSalary: (body: { amount: number; currency: string; day: number; active: boolean }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<IncomeMutationResponse>('/api/web/v1/income/salary', body, csrfToken, revision, idempotencyKey),
    recordRaise: (body: { amount: number; currency: string; effective_date: string; note: string }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<IncomeMutationResponse>('/api/web/v1/income/raises', body, csrfToken, idempotencyKey, revision),
    addIncomeCard: (body: IncomeCardInput, csrfToken: string, idempotencyKey?: string) =>
      post<IncomeMutationResponse>('/api/web/v1/income/cards', body, csrfToken, idempotencyKey),
    updateIncomeCard: (id: string, body: IncomeCardInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<IncomeMutationResponse>(`/api/web/v1/income/cards/${encodeURIComponent(id)}`, body, csrfToken, revision, idempotencyKey),
    deleteIncomeCard: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<IncomeMutationResponse>(`/api/web/v1/income/cards/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    saveAllocation: (body: { enabled: boolean; targets: AllocationTarget[] }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<IncomeMutationResponse>('/api/web/v1/income/allocation', body, csrfToken, revision, idempotencyKey),
    insights: (period = 'current', limit = 5) => {
      const params = new URLSearchParams({ period, limit: String(limit) });
      return get<InsightsResponse>('/api/web/v1/insights?' + params.toString());
    },
    portfolio: () => get<PortfolioResponse>('/api/web/v1/portfolio'),
    buyHolding: (body: PortfolioBuyInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/portfolio/buys', body, csrfToken, idempotencyKey),
    sellHolding: (id: string, body: PortfolioSellInput, csrfToken: string, revision: string, idempotencyKey?: string, confirmed = false) =>
      post<MutationResponse>(`/api/web/v1/portfolio/holdings/${encodeURIComponent(id)}/sell${confirmation(confirmed)}`, body, csrfToken, idempotencyKey, revision),
    removeHolding: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<MutationResponse>(`/api/web/v1/portfolio/holdings/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    refreshPrices: (csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/portfolio/prices/refresh', {}, csrfToken, idempotencyKey),
    previewPortfolioImport: (body: PortfolioImportInput, csrfToken: string) =>
      post<PortfolioImportPreview>('/api/web/v1/portfolio/import/preview', body, csrfToken),
    importPortfolio: (body: PortfolioImportInput, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/portfolio/import', body, csrfToken, idempotencyKey),
    dailySpending: () => get<DailySpending>('/api/web/v1/insights/daily'),
    insightsOverview: () => get<InsightsOverview>('/api/web/v1/insights/overview'),
    insightsSummary: (csrfToken: string) =>
      post<{ summary: string | null; message: string | null }>('/api/web/v1/insights/summary', {}, csrfToken),
    cycleForecast: (method: ForecastMethod) =>
      get<InsightsResponse['forecast_depth']>('/api/web/v1/insights/cycle?method=' + method),
    wealth: (limit = 50) => get<WealthResponse>('/api/web/v1/wealth?limit=' + limit),
    household: () => get<HouseholdResponse>('/api/web/v1/household'),
    createHousehold: (body: HouseholdCreateInput, csrfToken: string, idempotencyKey?: string) =>
      post<HouseholdMutationResponse>('/api/web/v1/household', body, csrfToken, idempotencyKey),
    joinHousehold: (body: HouseholdJoinInput, csrfToken: string, idempotencyKey?: string) =>
      post<HouseholdMutationResponse>('/api/web/v1/household/join', body, csrfToken, idempotencyKey),
    leaveHousehold: (csrfToken: string, idempotencyKey?: string) =>
      post<HouseholdMutationResponse>('/api/web/v1/household/leave', {}, csrfToken, idempotencyKey),
    kickHouseholdMember: (memberId: number, csrfToken: string, idempotencyKey?: string) =>
      post<HouseholdMutationResponse>(`/api/web/v1/household/members/${memberId}/kick`, {}, csrfToken, idempotencyKey),
    saveHouseholdSharePrefs: (body: HouseholdSharePrefsInput, csrfToken: string, idempotencyKey?: string) =>
      post<HouseholdMutationResponse>('/api/web/v1/household/share-prefs', body, csrfToken, idempotencyKey),
    regenerateHouseholdInvite: (csrfToken: string, idempotencyKey?: string) =>
      post<HouseholdMutationResponse>('/api/web/v1/household/invite/regenerate', {}, csrfToken, idempotencyKey),
    settings: () => get<SettingsView>('/api/web/v1/settings'),
    updateSettings: (body: SettingsUpdateInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<MutationResponse>('/api/web/v1/settings', body, csrfToken, revision, idempotencyKey),
    refreshRates: (csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/settings/rates/refresh', {}, csrfToken, idempotencyKey),
    changePassword: (body: { current_password: string; new_password: string }, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/account/password', body, csrfToken, idempotencyKey),
    deleteAccount: (password: string, csrfToken: string) =>
      post<{ authenticated: boolean }>('/api/web/v1/account/delete',
        { confirm: 'DELETE', current_password: password }, csrfToken),
    syncOverview: () => get<SyncOverview>('/api/web/v1/sync'),
    createPairingCode: (csrfToken: string) =>
      post<PairingCode>('/api/web/v1/sync/pairing-codes', {}, csrfToken),
    revokeDevice: (id: string, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/sync/devices/${encodeURIComponent(id)}/revoke`, {}, csrfToken, idempotencyKey),
    resolveConflict: (id: number, choice: 'device' | 'server', csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>(`/api/web/v1/sync/conflicts/${id}/resolve`, { choice }, csrfToken, idempotencyKey, revision),
    dataSettings: () => get<DataSettings>('/api/web/v1/data'),
    downloadExport: (name: string | null) => download(
      name === null ? '/api/web/v1/data/export.zip' : `/api/web/v1/data/exports/${encodeURIComponent(name)}`,
      name === null ? 'expense_tracker_export.zip' : `${name}_export.xlsx`),
    backupNow: (csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/data/backup', {}, csrfToken, idempotencyKey),
    saveGithubBackup: (body: { enabled: boolean; repo: string; retention_days: number; token: string | null }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/data/github', body, csrfToken, idempotencyKey, revision),
    githubBackupNow: (csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/data/github/run', {}, csrfToken, idempotencyKey),
    saveInbox: (body: { host: string; user: string; password: string | null }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/data/inbox', body, csrfToken, idempotencyKey, revision),
    saveEmailAlerts: (body: EmailSettingsInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/data/email', body, csrfToken, idempotencyKey, revision),
    sendTestEmail: (csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/data/email/test', {}, csrfToken, idempotencyKey),
    categories: () => get<SettingsCategories>('/api/web/v1/settings/categories'),
    addCategory: (body: { name: string; subcategories: string[] }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/settings/categories', body, csrfToken, idempotencyKey, revision),
    editCategory: (body: { name: string; new_name: string; subcategories: string[] }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/settings/categories/edit', body, csrfToken, idempotencyKey, revision),
    reorderCategories: (names: string[], csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/settings/categories/reorder', { names }, csrfToken, idempotencyKey, revision),
    deleteCategory: (body: { name: string; move_to: string | null }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/settings/categories/delete', body, csrfToken, idempotencyKey, revision),
    aiSettings: () => get<AiSettingsView>('/api/web/v1/settings/ai'),
    updateAiSettings: (body: AiSettingsUpdateInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      patch<MutationResponse>('/api/web/v1/settings/ai', body, csrfToken, revision, idempotencyKey),
    testAiSummary: (csrfToken: string, idempotencyKey?: string) =>
      post<AiTestSummaryResponse>('/api/web/v1/settings/ai/test-summary', {}, csrfToken, idempotencyKey),
    ask: (question: string, csrfToken: string, history: AskMessage[] = []) =>
      post<AskResponse>('/api/web/v1/ask', { question, history }, csrfToken),
    applyAskProposal: (body: AskApplyInput, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<AskApplyResponse>('/api/web/v1/ask/apply', body, csrfToken, idempotencyKey, revision),
    mlModels: () => get<MlModelsResponse>('/api/web/v1/ml/models'),
    activateMlModel: (modelId: number, revision: number, csrfToken: string, idempotencyKey?: string) =>
      post<MlMutationResponse>(`/api/web/v1/ml/models/${modelId}/activate`, {}, csrfToken, idempotencyKey, revision),
    deactivateMlModel: (modelId: number, revision: number, csrfToken: string, idempotencyKey?: string) =>
      post<MlMutationResponse>(`/api/web/v1/ml/models/${modelId}/deactivate`, {}, csrfToken, idempotencyKey, revision),
    discardMlModel: (modelId: number, revision: number, csrfToken: string, idempotencyKey?: string) =>
      post<MlMutationResponse>(`/api/web/v1/ml/models/${modelId}/discard`, {}, csrfToken, idempotencyKey, revision),
    auditLog: (params: AuditLogParams = {}) => {
      const query = new URLSearchParams();
      if (params.limit !== undefined) query.set('limit', String(params.limit));
      if (params.action) query.set('action', params.action);
      if (params.agentOnly) query.set('agent_only', 'true');
      const suffix = query.toString();
      return get<AuditLogResponse>(`/api/web/v1/audit-log${suffix ? `?${suffix}` : ''}`);
    },
    rewards: () => get<RewardsResponse>('/api/web/v1/rewards'),
    checkRewards: (csrfToken: string) =>
      post<{ awarded: Array<{ title: string; icon: string; reward_eur: number }> }>('/api/web/v1/rewards/check', {}, csrfToken),
    saveFunMoney: (body: { amount_eur: number; categories: string[] }, csrfToken: string, revision: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/rewards/fun-money', body, csrfToken, idempotencyKey, revision),
    addMilestone: (body: { title: string; metric: string; target: number; reward_eur: number }, csrfToken: string, idempotencyKey?: string) =>
      post<MutationResponse>('/api/web/v1/rewards/milestones', body, csrfToken, idempotencyKey),
    deleteMilestone: (id: string, csrfToken: string, revision: string, idempotencyKey?: string) =>
      remove<MutationResponse>(`/api/web/v1/rewards/milestones/${encodeURIComponent(id)}`, csrfToken, revision, idempotencyKey),
    dashboardCatalog: () => get<DashboardCatalog>('/api/web/v1/dashboard-catalog'),
    dashboards: () => get<Dashboard[]>('/api/web/v1/dashboards'),
    dashboard: (id: string) => get<Dashboard>(`/api/web/v1/dashboards/${encodeURIComponent(id)}`),
    dashboardData: (id: string) => get<DashboardDataResponse>('/api/web/v1/dashboards/' + encodeURIComponent(id) + '/data'),
    panelPreview: (query: DashboardQuery, title: string, csrfToken: string) => post<DashboardPanelData>('/api/web/v1/panel-previews', { query, title }, csrfToken),
    dashboardDraft: (instruction: string, currentDefinition: DashboardDefinition, csrfToken: string) => post<DashboardDraftResponse>('/api/web/v1/dashboard-drafts', { instruction, current_definition: currentDefinition }, csrfToken),
    createDashboard: (body: DashboardInput, csrfToken: string) =>
      withDashboardOperationKey('create', () =>
        post<Dashboard>('/api/web/v1/dashboards', body, csrfToken, dashboardOperationKey('create'))),
    updateDashboard: (id: string, body: Partial<DashboardInput>, csrfToken: string, revision: number) => {
      const scope = `update:${id}`;
      return withDashboardOperationKey(scope, () =>
        patch<Dashboard>(`/api/web/v1/dashboards/${encodeURIComponent(id)}`, body, csrfToken, revision, dashboardOperationKey(scope)));
    },
    deleteDashboard: (id: string, csrfToken: string, revision: number) => {
      const scope = `delete:${id}`;
      return withDashboardOperationKey(scope, () =>
        remove<{ deleted: boolean; revision: number }>(`/api/web/v1/dashboards/${encodeURIComponent(id)}`, csrfToken, revision, dashboardOperationKey(scope)));
    },
    exchangeStartupSecret: (secret: string) => post<{ ready: boolean }>('/api/web/v1/session/exchange', { secret }),
    login: (username: string, password: string) => post<LoginResult>('/api/web/v1/session/login', { username, password }),
    register: (body: RegisterInput, idempotencyKey: string) =>
      post<{ created: boolean }>('/api/web/v1/session/register', body, undefined, idempotencyKey),
    setupPreferences: () => get<SetupPreferences>('/api/web/v1/setup/preferences'),
    saveSetupPreferences: (body: { default_currency: string; rate: number | null; monthly_budget: number }, csrfToken: string, revision: string, idempotencyKey: string) =>
      post<MutationResponse>('/api/web/v1/setup/preferences', body, csrfToken, idempotencyKey, revision),
    previewOpening: (body: OpeningInput, csrfToken: string) =>
      post<OpeningPreview>('/api/web/v1/setup/opening/preview', body, csrfToken),
    finishSetup: (body: OpeningInput, csrfToken: string, idempotencyKey: string) =>
      post<MutationResponse>('/api/web/v1/setup/opening', body, csrfToken, idempotencyKey),
    logout: (csrfToken: string) => fetch(`${baseUrl}/api/web/v1/session`, {
      method: 'DELETE', credentials: 'include', headers: { 'X-CSRF-Token': csrfToken },
    }).then(async (response) => {
      if (!response.ok) throw await requestError(response);
      return response.json() as Promise<{ authenticated: boolean }>;
    }),
  };
}
