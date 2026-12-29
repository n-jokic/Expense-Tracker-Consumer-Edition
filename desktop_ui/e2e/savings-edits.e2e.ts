import { expect, test } from '@playwright/test';

// Savings edits on /plan (NJO-14): a term edit moves money, goal target and
// rate, entry edit, trash and restore, charts. The user is seeded in
// tools/e2e_server.py.
const USERNAME = 'e2e_wealth_user';
const PASSWORD = 'e2e-wealth-password-1234';

test('savings: edit a term, a goal and an entry, then trash and restore', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();

  const unallocated = async () => (await (await page.request.get('/api/web/v1/plan/savings/goals')).json()).unallocated_eur;
  await page.locator('summary', { hasText: 'New savings goal' }).click();
  await expect(page.locator('form[aria-label="New savings goal"]')).toBeVisible();
  const before = await unallocated();
  await page.locator('#savings-goal-name').fill('Sabbatical');
  await page.locator('#savings-goal-initial-deposit').fill('600');
  await page.locator('#savings-goal-initial-date').fill('2026-03-01');
  await page.getByRole('button', { name: 'Create goal' }).click();
  const goalRow = page.getByRole('table', { name: 'Savings goals' }).getByRole('row').filter({ hasText: 'Sabbatical' });
  await expect(goalRow).toContainText('€600.00');

  await page.locator('summary', { hasText: 'Open term deposit' }).click();
  await page.locator('#term-goal').selectOption('Sabbatical');
  await page.locator('#term-name').fill('Bond');
  await page.locator('#term-amount').fill('400');
  await page.getByRole('button', { name: 'Open term' }).click();
  await expect(goalRow).toContainText('€200.00');

  // The extra 100 € must come out of the goal, not out of thin air.
  await page.getByRole('button', { name: 'Edit Bond' }).click();
  const termForm = page.getByRole('form', { name: 'Edit Bond' });
  await termForm.getByLabel('Locked amount').fill('900');
  await termForm.getByRole('button', { name: 'Save term' }).click();
  await expect(termForm.getByRole('alert')).toContainText('cannot lock 500.00 € more');
  await termForm.getByLabel('Locked amount').fill('500');
  await termForm.getByRole('button', { name: 'Save term' }).click();
  await expect(page.getByText('100.00 € taken from Sabbatical.')).toBeVisible();
  await expect(goalRow).toContainText('€100.00');
  expect(await unallocated()).toBe(before - 600);

  await page.getByRole('button', { name: 'Edit target and rate of Sabbatical' }).click();
  const goalForm = page.getByRole('form', { name: 'Edit goal Sabbatical' });
  await goalForm.getByLabel('Goal target (€, 0 = none)').fill('1200');
  await goalForm.getByLabel('Goal rate (% per year)').fill('2');
  await goalForm.getByRole('button', { name: 'Save goal' }).click();
  const card = page.getByRole('article', { name: 'Sabbatical progress' });
  await expect(card).toContainText('50% of €1,200.00');

  await page.getByText(/^Savings entries \(/).click();
  await page.getByRole('button', { name: 'Edit Sabbatical entry of 2026-03-01, €600.00' }).click();
  const entryForm = page.getByRole('form', { name: /Edit Sabbatical entry/ });
  await entryForm.getByLabel('Entry amount (negative = withdrawal)').fill('700');
  await entryForm.getByRole('button', { name: 'Save entry' }).click();
  await expect(goalRow).toContainText('€200.00');
  await expect(page.getByRole('img', { name: /^Balance over time: Sabbatical €200.00/ })).toBeVisible();
  if (process.env.E2E_SCREENSHOT) await page.screenshot({ path: process.env.E2E_SCREENSHOT, fullPage: true });

  await page.locator('#savings-goal-name').fill('Mistake');
  await page.locator('#savings-goal-initial-deposit').fill('50');
  await page.locator('#savings-goal-initial-date').fill('2026-04-01');
  await page.getByRole('button', { name: 'Create goal' }).click();
  await page.getByRole('button', { name: 'Move Mistake entry of 2026-04-01, €50.00 to trash' }).click();
  await page.getByText('Savings trash (1)').click();
  expect(await unallocated()).toBe(before - 700);
  await page.getByRole('button', { name: 'Restore Mistake entry of 2026-04-01' }).click();
  await expect(page.getByRole('article', { name: 'Mistake progress' })).toContainText('Balance €50.00');
  expect(await unallocated()).toBe(before - 750);
});
