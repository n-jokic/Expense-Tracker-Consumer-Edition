import { expect, test, type Page } from '@playwright/test';

// Plan budget-mutations vertical slice: add a category budget on /plan using
// the seeded taxonomy and the form's current year/month defaults, verify the
// CSRF + Idempotency-Key request headers on both mutations, watch the row land
// in the "Budget rows" table, then delete it and confirm the UI table and the
// GET /plan/budgets payload converge back to empty.
//
// The /__e2e/state probe (tools/e2e_server.py) exposes audit + expenses only —
// budget rows are NOT in the probe — so the ledger side-effect is asserted
// through the authenticated GET /api/web/v1/plan/budgets payload instead.
// Deliberately deterministic: no OCR, no ML classifier, fresh DB per boot.
//
// Must stay in sync with the constants in tools/e2e_server.py (the harness
// seeds this user and trusts exactly this startup secret).
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';
const CATEGORY = 'Groceries';
const AMOUNT = 150;

type BudgetRow = {
  id: number; year: number; month: number;
  category: string; subcategory: string; budgeted_eur: number;
};
type PlanBudgetsResponse = { rows: BudgetRow[] };
type MutationResponse = {
  changed: boolean; revision: number | null;
  affected_ids: string[]; message: string | null;
};

/** Ledger read straight from the API with the page's own session cookie. */
async function planBudgetsViaApi(page: Page): Promise<PlanBudgetsResponse> {
  const response = await page.request.get('/api/web/v1/plan/budgets');
  expect(response.ok(), 'GET /plan/budgets should be reachable with the desktop session').toBeTruthy();
  return response.json() as Promise<PlanBudgetsResponse>;
}

test('plan vertical slice: add a category budget with idempotency, see it listed, delete it', async ({ page }) => {
  const now = new Date();
  const year = now.getFullYear();
  const month = now.getMonth() + 1;

  // ── Boot the real shell via the startup-secret exchange, then sign in ──────
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();

  // ── Open Plan via the app's own navigation ─────────────────────────────────
  await page.getByRole('link', { name: 'Plan', exact: true }).click();
  const addForm = page.locator('form[aria-label="Add or update budget"]');
  await expect(addForm).toBeVisible();
  // Zero rows renders the EmptyState convention, not an empty table.
  await expect(page.getByRole('heading', { name: 'All budget rows' })).toBeVisible();
  await expect(page.getByRole('status', { name: 'No budget rows yet.' })).toBeVisible();

  // Fresh DB per boot: the harness starts with zero budget rows.
  expect((await planBudgetsViaApi(page)).rows, 'the seeded database starts without budget rows').toHaveLength(0);

  // ── Add a budget: seeded taxonomy category, 150 EUR, current year/month via
  // the form defaults, blank subcategory (= whole category) ───────────────────
  await page.locator('#budget-amount').fill(String(AMOUNT));
  await page.locator('#budget-currency').selectOption('EUR');
  await page.locator('#budget-category').selectOption(CATEGORY);

  const upsertPromise = page.waitForResponse((response) =>
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/web/v1/plan/budgets');
  await page.getByRole('button', { name: 'Save budget' }).click();
  const upsert = await upsertPromise;
  const upsertRequest = upsert.request();
  const upsertKey = upsertRequest.headers()['idempotency-key'] ?? '';
  expect(upsertKey.length, 'budget upsert must carry a non-empty Idempotency-Key').toBeGreaterThan(0);
  expect(upsertRequest.headers()['x-csrf-token'], 'budget upsert must carry the CSRF token').toBeTruthy();
  expect(upsert.ok(), 'budget upsert should succeed').toBeTruthy();
  const created = await upsert.json() as MutationResponse;
  expect(created.changed).toBe(true);
  expect(created.revision, 'the upsert must report the new data revision').toEqual(expect.any(Number));

  // The row lands in the Budget rows table (defaults: current year/month,
  // blank subcategory rendered as the whole category).
  const table = page.getByRole('table', { name: 'Budget rows' });
  const addedRow = table.getByRole('row').filter({ hasText: CATEGORY });
  await expect(addedRow).toHaveCount(1);
  await expect(addedRow).toContainText('Whole category');
  await expect(addedRow).toContainText('€150.00');

  const listed = await planBudgetsViaApi(page);
  expect(listed.rows).toHaveLength(1);
  expect(listed.rows[0]).toMatchObject({
    year, month, category: CATEGORY, subcategory: '', budgeted_eur: AMOUNT,
  });
  const budgetId = listed.rows[0].id;

  // ── Delete the row: CSRF + Idempotency-Key headers on the DELETE too ───────
  const deletePromise = page.waitForResponse((response) =>
    response.request().method() === 'DELETE'
    && new URL(response.url()).pathname === `/api/web/v1/plan/budgets/${budgetId}`);
  await page.getByRole('button', { name: `Delete ${CATEGORY} budget` }).click();
  await page.getByRole('button', { name: `Confirm: delete ${CATEGORY} budget` }).click();
  const deleted = await deletePromise;
  const deleteRequest = deleted.request();
  const deleteKey = deleteRequest.headers()['idempotency-key'] ?? '';
  expect(deleteKey.length, 'budget delete must carry a non-empty Idempotency-Key').toBeGreaterThan(0);
  expect(deleteKey, 'the delete must use its own idempotency key, not the upsert one').not.toBe(upsertKey);
  expect(deleteRequest.headers()['x-csrf-token'], 'budget delete must carry the CSRF token').toBeTruthy();
  expect(deleted.ok(), 'budget delete should succeed').toBeTruthy();

  // Convergence: the UI returns to the empty state and the API payload to
  // zero rows.
  await expect(page.getByRole('status', { name: 'No budget rows yet.' })).toBeVisible();
  const afterDelete = await planBudgetsViaApi(page);
  expect(afterDelete.rows, 'the deleted budget row must be gone from the ledger').toHaveLength(0);
});
