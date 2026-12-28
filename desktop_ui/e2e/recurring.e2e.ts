import { expect, test } from '@playwright/test';

// Recurring templates on /plan (NJO-13): add, log the actual amount, reload,
// then a stale second tab, edit and remove. The user is seeded in
// tools/e2e_server.py.
const USERNAME = 'e2e_plan_user';
const PASSWORD = 'e2e-plan-password-1234';

test('recurring: add, log once, reject a stale tab, edit, remove', async ({ page, context }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();

  await page.getByRole('button', { name: 'New template' }).click();
  const form = page.getByRole('form', { name: 'New recurring template' });
  await form.getByLabel('Description').fill('Internet');
  await form.getByLabel('Typical amount').fill('30');
  await form.getByLabel('Due day (optional)').fill('31');
  await form.getByRole('button', { name: 'Save template' }).click();
  const row = page.getByRole('table', { name: 'Recurring templates' })
    .getByRole('row').filter({ hasText: 'Internet' });
  await expect(row).toContainText('€30.00');
  await expect(row).toContainText('Due');

  const staleTab = await context.newPage();
  await staleTab.goto('/#startup_secret=e2e-secret');
  await staleTab.getByRole('link', { name: 'Plan', exact: true }).click();
  await staleTab.getByRole('button', { name: 'Edit Internet' }).click();

  await page.getByRole('button', { name: 'Log Internet' }).click();
  const log = page.getByRole('form', { name: 'Log Internet' });
  await log.getByLabel('Actual amount (EUR)').fill('34.50');
  await log.getByRole('button', { name: 'Log expense' }).click();
  await expect(row).toContainText('Logged this month');
  await page.reload();
  await expect(row).toContainText('Logged this month');
  const activity = await (await page.request.get('/api/web/v1/activity/expenses')).json();
  expect(JSON.stringify(activity)).toContain('34.5');

  await page.getByRole('button', { name: 'Edit Internet' }).click();
  const edit = page.getByRole('form', { name: 'Edit recurring template' });
  await edit.getByLabel('Typical amount').fill('35');
  await edit.getByRole('button', { name: 'Save changes' }).click();
  await expect(row).toContainText('€35.00');

  // The second tab still holds the old revision: it must not undo the edit.
  const staleForm = staleTab.getByRole('form', { name: 'Edit recurring template' });
  await staleForm.getByLabel('Typical amount').fill('10');
  await staleForm.getByRole('button', { name: 'Save changes' }).click();
  await expect(staleTab.getByRole('alert')).toContainText('changed elsewhere');
  await expect(staleTab.getByRole('table', { name: 'Recurring templates' })).toContainText('€35.00');
  await staleTab.close();

  await page.getByRole('button', { name: 'Remove Internet' }).click();
  await expect(page.getByRole('status', { name: 'No recurring commitments.' })).toBeVisible();
  await expect(page.getByText('Removed templates (1)')).toBeVisible();
});
