import { expect, test, type Page } from '@playwright/test';

// Income vertical slice (NJO-12): log income without and with auto-allocation,
// reload, edit, delete and restore. Income, cash and savings are read from the
// API after each step. Uses its own income-backed harness user, because the
// other specs count on the balances of theirs.
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_income_user';
const PASSWORD = 'e2e-income-password-1234';
const SEEDED_INCOME = 1000;
const GOAL = 'Holiday';

async function balances(page: Page) {
  const income = await (await page.request.get('/api/web/v1/income')).json() as {
    total_eur: number; unallocated_eur: number; entries: { id: string }[];
  };
  const savings = await (await page.request.get('/api/web/v1/plan/savings/goals')).json() as {
    total_balance_eur: number;
  };
  return {
    income: income.total_eur, entries: income.entries.length,
    cash: income.unallocated_eur, savings: savings.total_balance_eur,
  };
}

async function logFreelance(page: Page, amount: string) {
  const form = page.getByRole('form', { name: 'Log income' });
  await form.getByLabel('Income type').selectOption('Freelance');
  await form.getByLabel('Amount', { exact: true }).fill(amount);
  const sent = page.waitForResponse((response) => response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/web/v1/income/entries');
  await form.getByRole('button', { name: 'Save income' }).click();
  return sent;
}

test('income: log with and without auto-allocation, reload, edit, delete, restore', async ({ page }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();

  // A goal for the rules, funded with 100 of the seeded income.
  await page.getByRole('link', { name: 'Plan', exact: true }).click();
  await page.locator('summary', { hasText: 'New savings goal' }).click();
  await page.locator('#savings-goal-name').fill(GOAL);
  await page.locator('#savings-goal-initial-deposit').fill('100');
  await page.getByRole('button', { name: 'Create goal' }).click();
  await expect(page.getByRole('table', { name: 'Savings goals' })).toContainText(GOAL);

  // ── Without allocation: the whole amount stays unallocated ─────────────────
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await page.getByRole('link', { name: 'Income', exact: true }).click();
  await expect(page.getByRole('status', { name: 'No income in this month.' })).toBeVisible();
  const logged = await logFreelance(page, '400');
  expect(logged.ok()).toBeTruthy();
  expect(logged.request().headers()['idempotency-key']).toBeTruthy();
  expect(logged.request().headers()['x-csrf-token']).toBeTruthy();
  await expect(page.getByLabel('Income list')).toContainText('€400.00');
  expect(await balances(page)).toEqual({ income: 400, entries: 1, cash: SEEDED_INCOME - 100 + 400, savings: 100 });

  // The same entry again is refused, and nothing moves.
  expect((await logFreelance(page, '400')).status()).toBe(409);
  await expect(page.getByRole('alert')).toContainText('already exists');
  expect((await balances(page)).entries).toBe(1);

  // ── With a 25 % rule ───────────────────────────────────────────────────────
  const rules = page.getByRole('form', { name: 'Auto-allocation' });
  await rules.getByLabel('Split every logged income automatically').check();
  await rules.getByRole('button', { name: 'Add target' }).click();
  await rules.getByLabel('Percent 1').fill('25');
  await rules.getByRole('button', { name: 'Save rules' }).click();
  await expect(page.getByRole('status', { name: 'Last change' })).toContainText('Allocation rules saved.');
  expect((await logFreelance(page, '200')).ok()).toBeTruthy();
  await expect(page.getByRole('status', { name: 'Last change' })).toContainText(`Moved €50.00 to ${GOAL}`);
  const split = { income: 600, entries: 2, cash: 1450, savings: 150 };
  expect(await balances(page)).toEqual(split);

  // ── The page shows the same after a reload ─────────────────────────────────
  await page.reload();
  const list = page.getByLabel('Income list');
  await expect(list.getByRole('article')).toHaveCount(2);
  await expect(page.getByLabel('Percent 1')).toHaveValue('25');
  expect(await balances(page)).toEqual(split);

  // ── Edit 200 to 250, delete it, restore it ─────────────────────────────────
  await list.getByRole('article').filter({ hasText: '€200.00' }).getByRole('button', { name: /^Edit/ }).click();
  const edit = page.getByRole('form', { name: 'Edit Freelance' });
  await edit.getByLabel('Amount').fill('250');
  await edit.getByRole('button', { name: 'Save' }).click();
  await expect(list).toContainText('€250.00');
  expect(await balances(page)).toEqual({ ...split, income: 650, cash: 1500 });
  await list.getByRole('article').filter({ hasText: '€250.00' }).getByRole('button', { name: /^Delete/ }).click();
  await list.getByRole('button', { name: 'Delete income, keep them' }).click();
  await expect(list.getByRole('article')).toHaveCount(1);
  expect(await balances(page)).toEqual({ income: 400, entries: 1, cash: 1250, savings: 150 });
  await page.getByText('Recently deleted (1)').click();
  await page.getByRole('button', { name: /^Restore Freelance/ }).click();
  await expect(list.getByRole('article')).toHaveCount(2);
  expect(await balances(page)).toEqual({ ...split, income: 650, cash: 1500 });

  // ── Delete it again and undo its automatic deposit of 50 ───────────────────
  await list.getByRole('article').filter({ hasText: '€250.00' }).getByRole('button', { name: /^Delete/ }).click();
  await list.getByRole('button', { name: 'Delete income and undo them' }).click();
  await expect(list.getByRole('article')).toHaveCount(1);
  expect(await balances(page)).toEqual({ income: 400, entries: 1, cash: 1300, savings: 100 });
});
