import { expect, test, type Page } from '@playwright/test';

// Plan savings terms & interest vertical slice (Wave 5E-2): create a goal of
// 600 EUR, open the term deposit "CD-12" for 400 EUR @ 3% funded FROM that
// goal (zero-sum: goal 600 → 200, unallocated untouched), settle it in the
// matured shape (start/maturity deliberately in the past via the open
// payload's dates), then post monthly interest and verify the goals GET
// counts the POSTED credit only. Balances are asserted through the
// authenticated GET payloads and the UI tables; every POST is checked for
// its CSRF token and a non-empty (operation-scoped) Idempotency-Key header.
//
// The interest post has deliberately NO page control (the pinned 5E page
// contract exposes only open/settle/archive), so that step drives the
// authenticated API directly with the session's CSRF token and its own
// idempotency key.
//
// Uses a DEDICATED harness identity (tools/e2e_server.py) rather than the
// savings user: savings.e2e.ts consumes €550 of that user's unallocated pool
// in the same server boot (specs run alphabetically), which would starve the
// 600 EUR goal creation here. Must stay in sync with the constants in
// tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_terms_user';
const PASSWORD = 'e2e-terms-password-1234';
const SEEDED_INCOME = 1000;

const GOAL = 'Term Pot';
const TERM = 'CD-12';
const GOAL_RATE = 3.65; // % per year — drives the ACT/365 accrual below
const TERM_RATE = 3; // % per year
const GOAL_AMOUNT = 600;
const TERM_AMOUNT = 400;

// Fixed past dates make the payout math deterministic: the 1-month term
// 2026-09-01 → 2026-10-01 has already matured, so settling pays the full
// term rate: 400 × (1 + 0.03/12)^1 = 401.00 (interest 1.00).
const START_DATE = '2026-09-01';
const MATURITY_DATE = '2026-10-01';
const TERM_PAYOUT = 401.0;

// Interest posting (asof 2026-10-02, explicit) over the settled goal:
//   09-01 → 10-01 (30 days) at 200 @ 3.65% = 0.60
//   10-01 → 10-02 (2 days, final segment includes asof) at 601 @ 3.65% = 0.1202
//   (the payout keeps the rate of the goal, not the rate of the term)
//   total accrued 0.7202 → €0.72 (ROUND_HALF_UP).
const INTEREST_ASOF = '2026-10-02';
const POSTED_INTEREST = 0.72;

type SavingsGoalRow = {
  goal_name: string; balance_eur: number; target_eur: number;
  interest_rate_pct: number; progress: number; currency: string;
};
type SavingsGoalsPayload = {
  goals: SavingsGoalRow[];
  total_balance_eur: number; interest_total_eur: number; unallocated_eur: number;
};
type TermRow = {
  id: string; goal_name: string; name: string;
  amount_eur: number; currency: string; annual_rate: number;
  current_value_eur: number; maturity_value_eur: number;
  days_left: number | null; matured: boolean; status: string;
  start_date: string | null; maturity_date: string | null;
};
type TermsPayload = { terms: TermRow[]; locked_eur: number; count: number };
type MutationResponse = {
  changed: boolean; revision: number | null;
  affected_ids: string[]; message: string | null;
};

/** Ledger read straight from the API with the page's own session cookie. */
async function savingsGoalsViaApi(page: Page): Promise<SavingsGoalsPayload> {
  const response = await page.request.get('/api/web/v1/plan/savings/goals');
  expect(response.ok(), 'GET /plan/savings/goals should be reachable with the desktop session').toBeTruthy();
  return response.json() as Promise<SavingsGoalsPayload>;
}

async function savingsTermsViaApi(page: Page): Promise<TermsPayload> {
  const response = await page.request.get('/api/web/v1/plan/savings/terms');
  expect(response.ok(), 'GET /plan/savings/terms should be reachable with the desktop session').toBeTruthy();
  return response.json() as Promise<TermsPayload>;
}

/** Capture the next POST to one of the savings mutation endpoints. */
function postTo(page: Page, pathname: string) {
  return page.waitForResponse((response) =>
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === pathname);
}

/** House-convention checks on every app-driven POST. */
function expectHouseHeaders(request: { headers: () => Record<string, string> }) {
  const headers = request.headers();
  expect(headers['idempotency-key']?.length ?? 0,
    'the mutation must carry a non-empty Idempotency-Key').toBeGreaterThan(0);
  expect(headers['x-csrf-token'], 'the mutation must carry the CSRF token').toBeTruthy();
  return headers['idempotency-key'];
}

test('terms vertical slice: goal 600, open CD-12 400, zero-sum, settle matured, interest posted', async ({ page }) => {
  // ── Boot the real shell via the startup-secret exchange, then sign in ──────
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();

  // ── Open Plan via the app's own navigation ─────────────────────────────────
  await page.getByRole('link', { name: 'Plan', exact: true }).click();
  await page.locator('summary', { hasText: 'New savings goal' }).click();
  await expect(page.locator('form[aria-label="New savings goal"]')).toBeVisible();
  await expect(page.getByRole('status', { name: 'No savings goals yet.' })).toBeVisible();
  await expect(page.getByRole('status', { name: 'No term deposits yet.' })).toBeVisible();

  // Fresh DB per boot for this dedicated user: zero goals, €1,000 unallocated.
  const seedState = await savingsGoalsViaApi(page);
  expect(seedState.goals, 'the seeded database starts without savings goals').toHaveLength(0);
  expect(seedState.unallocated_eur, 'the seeded income must sit unallocated').toBe(SEEDED_INCOME);

  // ── Create the funding goal: 600 EUR @ 3.65%, booked 2026-09-01 ────────────
  await page.locator('#savings-goal-name').fill(GOAL);
  await page.locator('#savings-goal-rate').fill(String(GOAL_RATE));
  await page.locator('#savings-goal-initial-deposit').fill(String(GOAL_AMOUNT));
  await page.locator('#savings-goal-initial-date').fill(START_DATE);
  const createPromise = postTo(page, '/api/web/v1/plan/savings/goals');
  await page.getByRole('button', { name: 'Create goal' }).click();
  const created = await createPromise;
  expect(created.ok(), 'goal creation should succeed').toBeTruthy();
  const createKey = expectHouseHeaders(created.request());

  let payload = await savingsGoalsViaApi(page);
  expect(payload.goals).toHaveLength(1);
  expect(payload.goals[0]).toMatchObject({
    goal_name: GOAL, balance_eur: GOAL_AMOUNT, currency: 'EUR',
    interest_rate_pct: GOAL_RATE,
  });
  expect(payload.unallocated_eur).toBe(SEEDED_INCOME - GOAL_AMOUNT);

  // ── Open the term: 400 EUR @ 3%, start 2026-09-01, matures 2026-10-01 ──────
  const goalsTable = page.getByRole('table', { name: 'Savings goals' });
  await expect(goalsTable.getByRole('row').filter({ hasText: GOAL })).toContainText('€600.00');

  await page.locator('summary', { hasText: 'Open term deposit' }).click();
  await page.locator('#term-goal').selectOption(GOAL);
  await page.locator('#term-name').fill(TERM);
  await page.locator('#term-amount').fill(String(TERM_AMOUNT));
  expect(await page.locator('#term-rate').inputValue(),
    'the open form defaults the annual rate to 3.0').toBe('3.0');
  await page.locator('#term-start').fill(START_DATE);
  await page.locator('#term-maturity').fill(MATURITY_DATE);
  const openPromise = postTo(page, '/api/web/v1/plan/savings/terms');
  await page.getByRole('button', { name: 'Open term' }).click();
  const opened = await openPromise;
  expect(opened.ok(), 'term open should succeed').toBeTruthy();
  const openRequest = opened.request();
  const openKey = expectHouseHeaders(openRequest);
  expect(openKey, 'the term open must use its own idempotency key, not the goal creation one').not.toBe(createKey);
  expect(JSON.parse(openRequest.postData() ?? '{}')).toEqual({
    goal_name: GOAL, name: TERM, amount: TERM_AMOUNT, currency: 'EUR',
    annual_rate_pct: TERM_RATE, start_date: START_DATE, maturity_date: MATURITY_DATE,
  });
  const openedBody = await opened.json() as MutationResponse;
  expect(openedBody.changed).toBe(true);
  expect(openedBody.affected_ids, 'opening a term writes the account row').toHaveLength(1);

  // Zero-sum: the goal dropped by exactly the term amount, unallocated is
  // untouched (the money moved WITHIN savings, from goal to term).
  await expect(goalsTable.getByRole('row').filter({ hasText: GOAL })).toContainText('€200.00');
  payload = await savingsGoalsViaApi(page);
  expect(payload.goals[0].balance_eur, '600 − 400 locked into the term').toBe(GOAL_AMOUNT - TERM_AMOUNT);
  expect(payload.unallocated_eur, 'the term open must not touch unallocated cash').toBe(SEEDED_INCOME - GOAL_AMOUNT);

  const terms = await savingsTermsViaApi(page);
  expect(terms.count).toBe(1);
  expect(terms.terms[0]).toMatchObject({
    goal_name: GOAL, name: TERM, amount_eur: TERM_AMOUNT,
    currency: 'EUR', annual_rate: TERM_RATE,
    start_date: START_DATE, maturity_date: MATURITY_DATE, status: 'active',
  });
  // 1 month of 0.25%/month compounding, capped at maturity (today ≥ 2026-10-01):
  // 400 × 1.0025^1 = 401.00 both now and at maturity.
  expect(terms.terms[0].current_value_eur).toBe(TERM_PAYOUT);
  expect(terms.terms[0].maturity_value_eur).toBe(TERM_PAYOUT);
  expect(terms.terms[0].matured, 'the past maturity makes this a matured term').toBe(true);
  expect(terms.locked_eur, 'the active term locks its accrued value').toBe(TERM_PAYOUT);

  const termsTable = page.getByRole('table', { name: 'Term deposits' });
  const termRow = termsTable.getByRole('row').filter({ hasText: TERM });
  await expect(termRow).toContainText('€400.00');
  await expect(termRow).toContainText('€401.00');
  await expect(termRow).toContainText('3%');
  await expect(termRow).toContainText(MATURITY_DATE);
  await expect(termRow).toContainText('active');
  const lockedCard = page.locator('.state-card').filter({ hasText: 'Locked (term)' });
  await expect(lockedCard).toBeVisible();
  await expect(lockedCard, 'the Locked (term) KPI comes from the GET payload').toContainText('€401.00');

  // ── Settle the matured term: principal 400 + term interest 1.00 → goal ────
  const termId = terms.terms[0].id;
  const settlePromise = postTo(page, `/api/web/v1/plan/savings/terms/${encodeURIComponent(termId)}/settle`);
  await page.getByRole('button', { name: `Settle ${TERM}` }).click();
  const settled = await settlePromise;
  expect(settled.ok(), 'settle should succeed').toBeTruthy();
  expectHouseHeaders(settled.request());
  expect(JSON.parse(settled.request().postData() ?? 'null'), 'settle takes an empty body').toEqual({});
  const settledBody = await settled.json() as MutationResponse;
  expect(settledBody.message).toBe('Term deposit settled.');

  // The goal is back to 200 + 401 = 601 and the term is closed; unallocated
  // STILL unchanged (the 1.00 interest arrives as income AND a goal credit).
  await expect(goalsTable.getByRole('row').filter({ hasText: GOAL })).toContainText('€601.00');
  await expect(termRow).toContainText('closed');
  await expect(lockedCard, 'a settled term releases the Locked (term) KPI').toContainText('€0.00');
  payload = await savingsGoalsViaApi(page);
  expect(payload.goals[0].balance_eur,
    '200 posted + 400 principal + 1.00 matured interest').toBe(GOAL_AMOUNT - TERM_AMOUNT + TERM_PAYOUT);
  expect(payload.interest_total_eur,
    'term settlement interest is NOT a posted accrual credit').toBe(0);
  expect(payload.unallocated_eur).toBe(SEEDED_INCOME - GOAL_AMOUNT);
  const settledTerms = await savingsTermsViaApi(page);
  expect(settledTerms.terms[0].status).toBe('closed');
  expect(settledTerms.locked_eur, 'a settled term releases its lock').toBe(0);

  // ── Post monthly interest (API-level: the page deliberately has no ────────
  // interest control in the pinned 5E contract). asof 2026-10-02 is explicit:
  //   30 days at 200 @ 3.65% (09-01→10-01) = 0.60
  //   2 days at 601 @ 3.65% (10-01→10-02, final segment includes asof) = 0.1202
  //   → posts €0.72.
  const sessionResponse = await page.request.get('/api/web/v1/session');
  expect(sessionResponse.ok()).toBeTruthy();
  const { csrf_token: csrfToken } = await sessionResponse.json() as { csrf_token: string };
  expect(csrfToken, 'the desktop session must provision a CSRF token').toBeTruthy();

  const posted = await page.request.post('/api/web/v1/plan/savings/interest/post', {
    data: { asof: INTEREST_ASOF },
    headers: { 'X-CSRF-Token': csrfToken, 'Idempotency-Key': 'e2e-interest-post-1' },
  });
  expect(posted.ok(), 'the interest post should succeed').toBeTruthy();
  const postedBody = await posted.json() as MutationResponse;
  expect(postedBody.changed).toBe(true);
  expect(postedBody.message).toBe('Interest posted.');

  payload = await savingsGoalsViaApi(page);
  expect(payload.goals[0].balance_eur, '601 posted + 0.72 posted interest').toBe(601.72);
  expect(payload.interest_total_eur,
    'interest_total counts the POSTED credit only — never pending accrual').toBe(POSTED_INTEREST);
  expect(payload.unallocated_eur,
    'posted interest is income AND a goal credit: unallocated stays flat').toBe(SEEDED_INCOME - GOAL_AMOUNT);

  // A rerun with a fresh key is a true no-op (the accrual marker month is taken).
  const rerun = await page.request.post('/api/web/v1/plan/savings/interest/post', {
    data: { asof: INTEREST_ASOF },
    headers: { 'X-CSRF-Token': csrfToken, 'Idempotency-Key': 'e2e-interest-post-2' },
  });
  expect(rerun.ok()).toBeTruthy();
  const rerunBody = await rerun.json() as MutationResponse;
  expect(rerunBody.changed).toBe(false);
  expect(rerunBody.message).toBe('No interest due.');
  payload = await savingsGoalsViaApi(page);
  expect(payload.goals[0].balance_eur).toBe(601.72);
  expect(payload.interest_total_eur).toBe(POSTED_INTEREST);

  // The UI converges after a reload: the credit is part of the goal balance.
  await page.reload();
  await expect(page.getByRole('table', { name: 'Savings goals' })
    .getByRole('row').filter({ hasText: GOAL })).toContainText('€601.72');
});
