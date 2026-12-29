import { expect, test, type Page } from '@playwright/test';

// Plan savings money-flow vertical slice (Wave 5D-1): create a goal by its
// first 500 EUR deposit, deposit 250 more, withdraw 200, hit the service's
// GOAL_NOT_EMPTY blocker on an archive attempt, then rename the goal. Every
// balance is asserted through the authenticated GET /plan/savings/goals
// payload and the UI table row; every mutation is checked for its CSRF token
// and a non-empty (operation-scoped) Idempotency-Key header.
//
// Goal identity is the NAME string and names never travel in URL paths, so
// the adversarial "Vacation / Travel" (spaces + slash) must survive the whole
// flow untouched.
//
// Uses the savings-specific harness user (tools/e2e_server.py) because the
// shared e2e_activity_user deliberately has NO income — home.e2e.ts pins its
// empty-chart invariants — and savings movements draw on unallocated cash.
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_savings_user';
const PASSWORD = 'e2e-savings-password-1234';
const SEEDED_INCOME = 1000;
const GOAL = 'Vacation / Travel';
const RENAMED = 'Summer 2026';

type SavingsGoalRow = {
  goal_name: string; balance_eur: number; target_eur: number;
  interest_rate_pct: number; progress: number; currency: string;
};
type SavingsGoalsPayload = {
  goals: SavingsGoalRow[];
  total_balance_eur: number; interest_total_eur: number; unallocated_eur: number;
};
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

/** Capture the next POST to one of the savings mutation endpoints. */
function postTo(page: Page, pathname: string) {
  return page.waitForResponse((response) =>
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === pathname);
}

test('savings vertical slice: create 500, deposit 250, withdraw 200, archive blocked, rename', async ({ page }) => {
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

  // Fresh DB per boot: zero goals, and the seeded income sits unallocated.
  const seedState = await savingsGoalsViaApi(page);
  expect(seedState.goals, 'the seeded database starts without savings goals').toHaveLength(0);
  expect(seedState.unallocated_eur, 'the seeded income must sit unallocated').toBe(SEEDED_INCOME);

  // ── Create the goal: the first 500 EUR deposit IS the creation ─────────────
  await page.locator('#savings-goal-name').fill(GOAL);
  await page.locator('#savings-goal-target').fill('2000');
  await page.locator('#savings-goal-initial-deposit').fill('500');
  const createPromise = postTo(page, '/api/web/v1/plan/savings/goals');
  await page.getByRole('button', { name: 'Create goal' }).click();
  const created = await createPromise;
  const createRequest = created.request();
  expect(createRequest.headers()['idempotency-key']?.length ?? 0,
    'goal creation must carry a non-empty Idempotency-Key').toBeGreaterThan(0);
  expect(createRequest.headers()['x-csrf-token'], 'goal creation must carry the CSRF token').toBeTruthy();
  expect(created.ok(), 'goal creation should succeed').toBeTruthy();
  const createdBody = await created.json() as MutationResponse;
  expect(createdBody.changed).toBe(true);
  expect(createdBody.affected_ids, 'the first deposit writes exactly one row').toHaveLength(1);
  expect(createdBody.revision, 'the creation must report the new data revision').toEqual(expect.any(Number));

  const table = page.getByRole('table', { name: 'Savings goals' });
  const row = table.getByRole('row').filter({ hasText: GOAL });
  await expect(row).toContainText('€500.00');
  let payload = await savingsGoalsViaApi(page);
  expect(payload.goals).toHaveLength(1);
  expect(payload.goals[0]).toMatchObject({
    goal_name: GOAL, balance_eur: 500, target_eur: 2000, currency: 'EUR',
  });
  expect(payload.total_balance_eur).toBe(500);
  expect(payload.unallocated_eur).toBe(SEEDED_INCOME - 500);
  const createKey = createRequest.headers()['idempotency-key'];

  // ── Deposit 250 more into the same goal ────────────────────────────────────
  await page.getByRole('button', { name: `Deposit to ${GOAL}` }).click();
  const depositForm = page.getByRole('form', { name: `Deposit to ${GOAL}` });
  await depositForm.locator('#savings-movement-amount').fill('250');
  const depositPromise = postTo(page, '/api/web/v1/plan/savings/deposit');
  await depositForm.getByRole('button', { name: 'Record deposit' }).click();
  const deposited = await depositPromise;
  const depositRequest = deposited.request();
  expect(depositRequest.headers()['idempotency-key']?.length ?? 0).toBeGreaterThan(0);
  expect(depositRequest.headers()['idempotency-key'],
    'the deposit must use its own idempotency key, not the creation one').not.toBe(createKey);
  expect(depositRequest.headers()['x-csrf-token']).toBeTruthy();
  expect(deposited.ok(), 'the deposit should succeed').toBeTruthy();

  await expect(row).toContainText('€750.00');
  payload = await savingsGoalsViaApi(page);
  expect(payload.goals[0].balance_eur).toBe(750);
  expect(payload.unallocated_eur).toBe(SEEDED_INCOME - 750);

  // ── Withdraw 200 from the goal ─────────────────────────────────────────────
  await page.getByRole('button', { name: `Withdraw from ${GOAL}` }).click();
  const withdrawForm = page.getByRole('form', { name: `Withdraw from ${GOAL}` });
  await withdrawForm.locator('#savings-movement-amount').fill('200');
  const withdrawPromise = postTo(page, '/api/web/v1/plan/savings/withdraw');
  await withdrawForm.getByRole('button', { name: 'Record withdrawal' }).click();
  const withdrawn = await withdrawPromise;
  expect(withdrawn.request().headers()['idempotency-key']?.length ?? 0).toBeGreaterThan(0);
  expect(withdrawn.request().headers()['x-csrf-token']).toBeTruthy();
  expect(withdrawn.ok(), 'the withdrawal should succeed').toBeTruthy();

  await expect(row).toContainText('€550.00');
  payload = await savingsGoalsViaApi(page);
  expect(payload.goals[0].balance_eur, '550 = 500 + 250 - 200 posted principal').toBe(550);
  expect(payload.unallocated_eur).toBe(SEEDED_INCOME - 550);

  // ── Archive attempt: the goal still holds principal → GOAL_NOT_EMPTY ───────
  const archivePromise = postTo(page, '/api/web/v1/plan/savings/goals/archive');
  await page.getByRole('button', { name: `Archive ${GOAL}` }).click();
  const archived = await archivePromise;
  expect(archived.status(), 'archiving a goal with principal must be rejected').toBe(422);
  const archiveBody = await archived.json() as { error: { code: string; message: string } };
  expect(archiveBody.error.code).toBe('GOAL_NOT_EMPTY');
  const blocker = page.getByRole('alert').filter({ hasText: 'not empty' });
  await expect(blocker).toContainText('550.00');
  // Nothing was archived: the goal survives intact under its own name.
  payload = await savingsGoalsViaApi(page);
  expect(payload.goals, 'the blocked archive must not touch the ledger').toHaveLength(1);
  expect(payload.goals[0].balance_eur).toBe(550);

  // ── Rename the goal (Savings rows + term linkage move together) ────────────
  await page.getByRole('button', { name: `Rename ${GOAL}` }).click();
  const renameForm = page.getByRole('form', { name: `Rename ${GOAL}` });
  await renameForm.locator('#savings-rename-name').fill(RENAMED);
  const renamePromise = postTo(page, '/api/web/v1/plan/savings/goals/rename');
  await renameForm.getByRole('button', { name: 'Save name' }).click();
  const renamed = await renamePromise;
  expect(renamed.request().headers()['idempotency-key']?.length ?? 0).toBeGreaterThan(0);
  expect(renamed.request().headers()['x-csrf-token']).toBeTruthy();
  expect(renamed.ok(), 'the rename should succeed').toBeTruthy();

  // Convergence: UI table and GET payload agree on the new identity and the
  // unchanged balances.
  await expect(table.getByRole('row').filter({ hasText: RENAMED })).toContainText('€550.00');
  await expect(table.getByRole('row').filter({ hasText: GOAL })).toHaveCount(0);
  payload = await savingsGoalsViaApi(page);
  expect(payload.goals).toHaveLength(1);
  expect(payload.goals[0]).toMatchObject({ goal_name: RENAMED, balance_eur: 550, target_eur: 2000 });
  expect(payload.total_balance_eur).toBe(550);
  expect(payload.unallocated_eur).toBe(SEEDED_INCOME - 550);
});
