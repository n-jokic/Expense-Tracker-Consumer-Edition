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

test('recurring: drag a template to another category with the mouse', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();

  const table = page.getByRole('table', { name: 'Recurring templates' });
  for (const [name, category] of [['Streaming', 'Shopping'], ['Vegetable box', 'Groceries']]) {
    await page.getByRole('button', { name: 'New template' }).click();
    const form = page.getByRole('form', { name: 'New recurring template' });
    await form.getByLabel('Description').fill(name);
    await form.getByLabel('Category', { exact: true }).selectOption(category);
    await form.getByLabel('Typical amount').fill('12');
    await form.getByRole('button', { name: 'Save template' }).click();
    await expect(table).toContainText(name);
  }
  const row = (name: string) => table.getByRole('row').filter({ hasText: name });
  // The row can be dragged only when the save and every reload have ended.
  await expect(row('Streaming')).toHaveAttribute('draggable', 'true');
  // The lower half of the row: the template goes below it.
  await row('Streaming').dragTo(row('Vegetable box'), {
    sourcePosition: { x: 20, y: 10 }, targetPosition: { x: 20, y: 35 },
  });
  await expect(table).toContainText('Groceries (2)');
  await page.reload();
  await expect(table.getByRole('row')).toContainText(['Description', 'Groceries (2)', 'Vegetable box', 'Streaming']);
});
