import { expect, test, type Page } from '@playwright/test';

// Where the keyboard goes after Add, Edit, Save and Cancel (NJO-89), and Delete (NJO-122).
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';

async function signIn(page: Page) {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
}

const onBody = (page: Page) => page.evaluate(() => document.activeElement === document.body);

test('only the Add expense link moves the focus to Description', async ({ page }) => {
  await signIn(page);
  const add = page.getByRole('link', { name: 'Add expense' });
  const description = page.locator('#expense-description');
  const list = page.locator('section[aria-label="Expense history"]');

  await add.focus();
  await page.keyboard.press('Enter');
  await expect(description).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.locator('#expense-amount')).toBeFocused();

  // The browser keeps the state of the link for a refresh, Back and Forward.
  await page.reload();
  await expect(list).toContainText('Expense history');
  await expect(description).toBeVisible();
  expect(await onBody(page), 'refresh').toBe(true);
  await page.getByRole('link', { name: 'Plan', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
  await page.goBack();
  await expect(description).toBeVisible();
  await expect(description).not.toBeFocused();
  await page.goBack();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.goForward();
  await expect(description).toBeVisible();
  await expect(description).not.toBeFocused();

  // Ordinary navigation keeps the focus on the menu link.
  await page.getByRole('link', { name: 'Home', exact: true }).click();
  const menu = page.getByRole('link', { name: 'Activity', exact: true });
  await menu.focus();
  await page.keyboard.press('Enter');
  await expect(description).toBeVisible();
  await expect(menu).toBeFocused();

  // During a slow load the user can move on: the focus stays there.
  await page.getByRole('link', { name: 'Home', exact: true }).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/activity/expenses?*', async (route) => { await held; await route.continue(); }, { times: 1 });
  await add.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Loading activity…')).toBeVisible();
  await page.getByRole('link', { name: 'Income', exact: true }).focus();
  release();
  await expect(description).toBeVisible();
  await expect(page.getByRole('link', { name: 'Income', exact: true })).toBeFocused();
});

test('Edit, Cancel and Save keep the keyboard at the row', async ({ page }) => {
  const name = `E2E focus ${Date.now()}`;
  await signIn(page);
  const { csrf_token: csrf } = await (await page.request.get('/api/web/v1/session')).json() as { csrf_token: string };
  // The last two are equal in all that the row shows.
  for (const date of ['2025-03-05', '2025-03-04', '2025-03-03', '2025-03-03']) {
    const response = await page.request.post('/api/web/v1/activity/expenses', {
      headers: { 'X-CSRF-Token': csrf, 'Idempotency-Key': crypto.randomUUID() },
      data: { description: name, amount: 5, currency: 'EUR', category: 'Other', subcategory: '', date, notes: '', recurring: false, reject_duplicate: false },
    });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await page.getByLabel('Search descriptions').fill(name);
  await page.getByLabel('Search descriptions').press('Enter');
  const list = page.getByLabel('Expense list');
  await expect(list.locator('article')).toHaveCount(4);
  const edit = (date: string) => list.getByRole('button', { name: `Edit ${name}, ${date}, €5.00`, exact: true });

  // Every row action has its own name.
  const names = await list.locator('article button').evaluateAll((buttons) => buttons.map((button) => button.getAttribute('aria-label')));
  expect(new Set(names).size).toBe(8);

  // The keyboard and the pointer both show the actions of a row.
  const actions = list.locator('article').nth(1).locator('.activity-actions');
  await page.mouse.move(0, 0);
  await expect(actions).toHaveCSS('opacity', '0');
  await list.locator('article').nth(1).hover();
  await expect(actions).toHaveCSS('opacity', '1');
  await page.mouse.move(0, 0);
  await expect(actions).toHaveCSS('opacity', '0');
  await list.locator('article').nth(1).getByRole('checkbox').focus();
  await page.keyboard.press('Tab');
  await expect(edit('2025-03-04')).toBeFocused();
  await expect(actions).toHaveCSS('opacity', '1');

  // Edit, then Cancel with the keyboard.
  await page.keyboard.press('Enter');
  const form = list.getByRole('form');
  await expect(form.getByLabel('Description')).toBeFocused();
  const save = (await form.getByRole('button', { name: 'Save' }).boundingBox())!;
  const cancel = (await form.getByRole('button', { name: 'Cancel' }).boundingBox())!;
  expect(cancel.y).toBeCloseTo(save.y, 0);
  expect(cancel.x - save.x - save.width).toBeLessThan(16);
  await form.getByRole('button', { name: 'Cancel' }).press('Enter');
  await expect(edit('2025-03-04')).toBeFocused();

  // A failed save keeps the form and the button.
  await page.keyboard.press('Enter');
  await form.getByLabel('Notes').fill('kept');
  await page.route('**/activity/expenses/*', (route) => route.abort(), { times: 1 });
  await form.getByRole('button', { name: 'Save' }).press('Enter');
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(form.getByRole('button', { name: 'Save' })).toBeFocused();

  // Save returns to the row, and it stays there after the reload of the list.
  await page.keyboard.press('Enter');
  await expect(list).toContainText('kept');
  await expect(edit('2025-03-04')).toBeFocused();

  // The new date moves the row to the top.
  await page.keyboard.press('Enter');
  await form.getByLabel('Date').fill('2025-03-06');
  await form.getByLabel('Date').press('Enter');
  await expect(list.locator('article').first()).toContainText('2025-03-06');
  await expect(edit('2025-03-06')).toBeFocused();

  // The row no longer matches the search: the next row gets the focus.
  await page.keyboard.press('Enter');
  await form.getByLabel('Description').fill('Gone');
  await page.keyboard.press('Enter');
  await expect(list.locator('article')).toHaveCount(3);
  await expect(edit('2025-03-05')).toBeFocused();

  // There is no next row after the last one: the history title gets it.
  await list.locator('article').last().getByRole('button', { name: /^Edit/ }).press('Enter');
  await form.getByLabel('Description').fill('Gone');
  await page.keyboard.press('Enter');
  await expect(list.locator('article')).toHaveCount(2);
  await expect(page.getByRole('heading', { name: 'Expense history' })).toBeFocused();

  // Other tests share this user and need few expenses.
  for (const search of [name, 'Gone']) {
    const { items } = await (await page.request.get('/api/web/v1/activity/history', { params: { search } })).json() as {
      items: Array<{ id: string; revision: string }> };
    const response = await page.request.post('/api/web/v1/activity/expenses/trash', {
      headers: { 'X-CSRF-Token': csrf, 'Idempotency-Key': crypto.randomUUID() },
      data: { items: items.map(({ id, revision }) => ({ id, revision })) },
    });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
});

test('Delete and the Add expense button keep the keyboard on the page', async ({ page }) => {
  const name = `E2E focus ${Date.now()}`;
  await signIn(page);
  const { csrf_token: csrf } = await (await page.request.get('/api/web/v1/session')).json() as { csrf_token: string };
  for (const date of ['2025-03-05', '2025-03-04', '2025-03-03', '2025-03-02', '2025-03-01']) {
    const response = await page.request.post('/api/web/v1/activity/expenses', {
      headers: { 'X-CSRF-Token': csrf, 'Idempotency-Key': crypto.randomUUID() },
      data: { description: name, amount: 5, currency: 'EUR', category: 'Other', subcategory: '', date, notes: '', recurring: false, reject_duplicate: false },
    });
    expect(response.ok(), await response.text()).toBeTruthy();
  }
  // Two rows per page, so that the last row of a page has a next row.
  await page.route(/\/activity\/history\?(?!.*deleted=true)/, (route) => {
    const url = new URL(route.request().url());
    url.searchParams.set('limit', '2');
    return route.continue({ url: url.href });
  });
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await page.getByLabel('Search descriptions').fill(name);
  await page.getByLabel('Search descriptions').press('Enter');
  const list = page.getByLabel('Expense list');
  const pager = page.getByRole('navigation', { name: 'History pages' });
  const button = (action: string, date: string) =>
    list.getByRole('button', { name: `${action} ${name}, ${date}, €5.00`, exact: true });
  await expect(pager).toContainText('1–2 of 5');

  // A failed delete stays on the button.
  await page.route('**/activity/expenses/*', (route) => route.abort(), { times: 1 });
  await button('Delete', '2025-03-05').press('Enter');
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(button('Delete', '2025-03-05')).toBeFocused();

  // The next row, also when it comes from the next page.
  await page.keyboard.press('Enter');
  await expect(pager).toContainText('1–2 of 4');
  await expect(button('Edit', '2025-03-04')).toBeFocused();
  await button('Delete', '2025-03-03').press('Enter');
  await expect(pager).toContainText('1–2 of 3');
  await expect(button('Edit', '2025-03-02')).toBeFocused();

  // During a slow delete the user can move on: the focus stays there.
  let release = () => {};
  let held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/activity/expenses/*', async (route) => { await held; await route.continue(); }, { times: 1 });
  await button('Delete', '2025-03-04').press('Enter');
  await expect(button('Delete', '2025-03-04')).toBeDisabled();
  await page.locator('#expense-notes').focus();
  release();
  await expect(pager).toContainText('1–2 of 2');
  await expect(page.locator('#expense-notes')).toBeFocused();

  // There is no next row after the last one: the history title gets the focus.
  await button('Delete', '2025-03-01').press('Enter');
  await expect(pager).toContainText('1–1 of 1');
  await expect(page.getByRole('heading', { name: 'Expense history' })).toBeFocused();

  // Add: a failure stays on the button, a success goes to the next entry.
  const description = page.locator('#expense-description');
  const amount = page.locator('#expense-amount');
  const form = page.getByRole('form', { name: 'Add expense' });
  const add = form.getByRole('button', { name: 'Add expense' });
  await description.fill(name);
  await amount.fill('6');
  await page.route('**/activity/expenses', (route) => route.abort(), { times: 1 });
  await add.press('Enter');
  await expect(form.getByRole('alert')).toBeVisible();
  await expect(add).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(description).toHaveValue('');
  await expect(description).toBeFocused();

  // The same expense again: the warning stays, then "Add it anyway" saves it.
  await description.fill(name);
  await amount.fill('6');
  await add.press('Enter');
  await expect(form.getByRole('alert')).toBeVisible();
  await expect(add).toBeFocused();
  await form.getByRole('button', { name: 'Add it anyway' }).press('Enter');
  await expect(description).toHaveValue('');
  await expect(description).toBeFocused();

  // Enter in a field keeps that field, and a slow save does not take the focus back.
  await description.fill(name);
  await amount.fill('7');
  await amount.press('Enter');
  await expect(description).toHaveValue('');
  await expect(add).toHaveText('Add expense');
  await expect(amount).toBeFocused();
  await description.fill(name);
  await amount.fill('8');
  held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/activity/expenses', async (route) => { await held; await route.continue(); }, { times: 1 });
  await add.press('Enter');
  await expect(form.getByRole('button', { name: 'Saving…' })).toBeDisabled();
  await page.getByLabel('Search descriptions').focus();
  release();
  await expect(description).toHaveValue('');
  await expect(add).toHaveText('Add expense');
  await expect(page.getByLabel('Search descriptions')).toBeFocused();

  // Other tests share this user and need few expenses.
  const { items } = await (await page.request.get('/api/web/v1/activity/history', { params: { search: name } })).json() as {
    items: Array<{ id: string; revision: string }> };
  const response = await page.request.post('/api/web/v1/activity/expenses/trash', {
    headers: { 'X-CSRF-Token': csrf, 'Idempotency-Key': crypto.randomUUID() },
    data: { items: items.map(({ id, revision }) => ({ id, revision })) },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
});
