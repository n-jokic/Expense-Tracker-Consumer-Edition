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

test('purchases: drag, and move and collapse a category, all kept after a reload', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();

  const table = page.getByRole('table', { name: 'Planned purchases' });
  for (const [name, category] of [['Tent', 'Shopping'], ['Stove', 'Shopping'], ['Freezer', 'Groceries']]) {
    await page.getByRole('button', { name: 'New planned purchase' }).click();
    const form = page.getByRole('form', { name: 'New planned purchase' });
    await form.getByLabel('Item name').fill(name);
    await form.getByLabel('Item category').selectOption(category);
    await form.getByLabel('Price', { exact: true }).fill('50');
    await form.getByRole('button', { name: 'Save item' }).click();
    await expect(table).toContainText(name);
  }
  const names = async () => (await table.getByRole('button', { name: /^Buy / })
    .evaluateAll((buttons) => buttons.map((button) => button.getAttribute('aria-label')?.slice(4))))
    .filter((name) => name !== 'Piano');
  const row = (name: string) => table.getByRole('row').filter({ hasText: name });

  // The row can be dragged only when the save and every reload have ended.
  await expect(row('Freezer')).toHaveAttribute('draggable', 'true');
  // Both rows must be on the screen, because a scroll after the mouse button
  // goes down would start the drag on another row.
  await row('Stove').scrollIntoViewIfNeeded();
  // The upper half of the row: the item goes above it.
  await row('Freezer').dragTo(row('Stove'), {
    sourcePosition: { x: 20, y: 10 }, targetPosition: { x: 20, y: 5 },
  });
  await expect(table).toContainText('Shopping (3)');
  expect(await names()).toEqual(['Tent', 'Freezer', 'Stove']);

  // The edit form can move it back.
  await page.getByRole('button', { name: 'Edit Freezer' }).click();
  await page.getByLabel('Item category').selectOption('Groceries');
  await page.getByRole('button', { name: 'Save item' }).click();
  await expect(table).toContainText('Shopping (2)');
  const first = (await table.getByRole('button', { name: /^Collapse category/ }).first()
    .getAttribute('aria-label'))?.replace('Collapse category ', '');
  await page.getByRole('button', { name: `Move category ${first} down` }).click();
  await expect(page.getByRole('button', { name: `Move category ${first} up` })).toBeEnabled();
  await page.getByRole('button', { name: 'Collapse category Shopping' }).click();
  await expect(table).not.toContainText('Tent');
  await page.reload();
  await expect(page.getByRole('button', { name: 'Expand category Shopping' })).toBeVisible();
  await expect(page.getByRole('button', { name: `Move category ${first} up` })).toBeEnabled();
  await expect(table).not.toContainText('Tent');

  // A drop on the heading of a collapsed category puts the item at its end.
  await row('Freezer').dragTo(row('Shopping (2)'), { sourcePosition: { x: 20, y: 10 } });
  await expect(table).toContainText('Shopping (3)');
  await page.getByRole('button', { name: 'Expand category Shopping' }).click();
  await expect(table).toContainText('Tent');
  expect(await names()).toEqual(['Tent', 'Stove', 'Freezer']);
});
