import { expect, test } from '@playwright/test';

// Planned purchases on /plan (NJO-13): add, reload, buy once with a stale
// second window, refund and delete. The user is seeded in tools/e2e_server.py.
const USERNAME = 'e2e_plan_user';
const PASSWORD = 'e2e-plan-password-1234';

test('purchases: add, buy once, reject a stale window, refund, delete', async ({ page, context }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();

  const add = async (name: string, price: string, funding: string) => {
    await page.getByRole('button', { name: 'New planned purchase' }).click();
    const form = page.getByRole('form', { name: 'New planned purchase' });
    await form.getByLabel('Item name').fill(name);
    await form.getByLabel('Price', { exact: true }).fill(price);
    await form.getByLabel('Pay from').selectOption(funding);
    if (funding === 'new_goal') await form.getByLabel('New goal name').fill(`${name} fund`);
    await form.getByRole('button', { name: 'Save item' }).click();
    await expect(page.getByRole('table', { name: 'Planned purchases' })).toContainText(name);
  };
  await add('Camera', '321.50', 'unallocated');
  await add('Piano', '900', 'new_goal');
  const table = page.getByRole('table', { name: 'Planned purchases' });
  await expect(table).toContainText('Piano fund');

  const second = await context.newPage();
  await second.goto('/#startup_secret=e2e-secret');
  await second.getByRole('link', { name: 'Plan', exact: true }).click();
  await second.getByRole('button', { name: 'Buy Camera' }).click();

  await page.getByRole('button', { name: 'Buy Camera' }).click();
  await page.getByRole('button', { name: 'Log expense' }).click();
  await expect(page.getByText('Bought items (1)')).toBeVisible();

  // The second window still shows the item as open, so it must not buy again.
  await second.getByRole('button', { name: 'Log expense' }).click();
  await expect(second.getByRole('alert')).toContainText('changed elsewhere');
  await expect(second.getByText('Bought items (1)')).toBeVisible();
  await second.close();

  const bought = async () => {
    const activity = await (await page.request.get('/api/web/v1/activity/expenses')).json();
    return JSON.stringify(activity).split('Camera (big purchase)').length - 1;
  };
  expect(await bought()).toBe(1);

  // The new savings goal is empty, so it cannot pay for the item.
  await page.getByRole('button', { name: 'Buy Piano' }).click();
  await page.getByRole('button', { name: 'Log expense' }).click();
  await expect(page.getByRole('alert')).toContainText('cannot fund');
  await page.getByRole('button', { name: 'Cancel' }).click();

  await page.reload();
  await page.getByText('Bought items (1)').click();
  await page.getByRole('button', { name: 'Refund Camera' }).click();
  await expect(table).toContainText('Camera');
  expect(await bought()).toBe(0);

  await page.getByRole('button', { name: 'Delete Camera' }).click();
  await page.getByRole('button', { name: 'Delete item' }).click();
  await expect(table).not.toContainText('Camera');
});
