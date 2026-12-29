import { expect, test, type Page } from '@playwright/test';

// Entry and history in a small window (NJO-81).
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';

// Headless Chromium hides the scrollbars, but the desktop window shows them.
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } });

async function openActivity(page: Page, width: number, height: number) {
  await page.setViewportSize({ width, height });
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await expect(page.getByLabel('Expense list')).toBeVisible();
  const form = page.getByRole('form', { name: 'Add expense' });
  return { form, submit: form.getByRole('button', { name: 'Add expense' }), more: form.getByRole('button', { name: /details/ }) };
}

const noSidewaysScroll = (page: Page) => page.evaluate(() =>
  document.documentElement.scrollWidth <= document.documentElement.clientWidth);

// 920 x 600 is about the space inside the default window with its frame, and
// 768 x 512 is the default window at 125% scaling.
for (const [width, height] of [[960, 640], [920, 600], [992, 640], [768, 512]]) {
  test(`entry and history search are on screen together at ${width} pixels`, async ({ page }) => {
    const { form, submit, more } = await openActivity(page, width, height);
    for (const part of [form.getByLabel('Description'), form.getByLabel('Date'), submit,
      page.getByLabel('Search descriptions'), page.getByRole('button', { name: 'Search' })]) {
      await expect(part).toBeInViewport({ ratio: 1 });
    }
    await expect(form.getByLabel('Notes (optional)')).toBeHidden();

    // A draft stays when the extra fields close and when the window changes.
    await form.getByLabel('Description').fill('Draft');
    await more.click();
    await form.getByLabel('Notes (optional)').fill('keep me');
    await more.click();
    await expect(more).toHaveText('More details (1 set)');
    await page.setViewportSize({ width: 993, height: 800 });
    await expect(more).toBeHidden();
    await expect(form.getByLabel('Notes (optional)')).toHaveValue('keep me');
    await expect(form.getByLabel('Notes (optional)')).toBeVisible();
    await page.setViewportSize({ width, height });
    await expect(form.getByLabel('Description')).toHaveValue('Draft');
    expect(await noSidewaysScroll(page)).toBe(true);
  });
}

for (const width of [993, 1280]) {
  test(`history is left of the full form at ${width} pixels`, async ({ page }) => {
    const { form, submit, more } = await openActivity(page, width, 800);
    await expect(more).toBeHidden();
    await expect(form.getByLabel('Notes (optional)')).toBeVisible();
    await expect(submit).toBeInViewport({ ratio: 1 });
    const history = (await page.getByRole('region', { name: 'Expense history' }).boundingBox())!;
    const entry = (await form.boundingBox())!;
    expect(history.x + history.width).toBeLessThanOrEqual(entry.x);
    expect(history.y).toBeCloseTo(entry.y, 0);
  });
}

test('the keyboard follows the order on screen in the small window', async ({ page }) => {
  const { form, more } = await openActivity(page, 960, 640);
  await more.click();
  await form.getByLabel('Description').fill('Order');
  await form.getByLabel('Amount (EUR)').fill('1');
  await form.getByLabel('Description').focus();
  const seen: string[] = [];
  let last = { x: -1, y: -1 };
  for (let step = 0; step < 30 && seen.at(-1) !== 'Search descriptions'; step += 1) {
    const spot = await page.evaluate(() => {
      const element = document.activeElement as HTMLInputElement;
      const { x, y, height } = element.getBoundingClientRect();
      return { x, y: y + height / 2 + window.scrollY,
        name: element.getAttribute('aria-label') ?? element.labels?.[0]?.textContent?.trim() ?? element.textContent! };
    });
    // The date field has several stops with the same place.
    if (spot.name !== seen.at(-1)) {
      expect(spot.y > last.y + 12 || (Math.abs(spot.y - last.y) <= 12 && spot.x > last.x), `${spot.name} after ${seen.at(-1)}`).toBe(true);
      seen.push(spot.name);
      last = spot;
    }
    await page.keyboard.press('Tab');
  }
  expect(seen).toEqual(['Description', 'Amount (EUR)', 'Currency', 'Category', 'Date', 'Fewer details', 'Subcategory',
    'Notes (optional)', 'Also save as recurring template', 'Add expense', 'Suggest category', 'Scan receipt',
    'Order emails', 'Search descriptions']);
});

test('save, failure, duplicate and Undo stay together, and the total goes back', async ({ page }) => {
  const { form, submit } = await openActivity(page, 960, 640);
  const total = page.locator('.page-head p');
  const spent = async () => Number(/€([\d,.]+) spent/.exec((await total.textContent())!)![1].replaceAll(',', ''));
  const result = form.getByLabel('Save result');
  const undo = form.getByRole('button', { name: 'Undo', exact: true });
  const long = `${Date.now()}${'x'.repeat(200)}`;
  const start = await spent();

  await form.getByLabel('Description').fill(long);
  await form.getByLabel('Amount (EUR)').fill('280');
  await submit.click();
  await expect.poll(spent).toBeCloseTo(start + 280, 2);
  await expect(submit).toHaveText('Add expense');
  expect(await noSidewaysScroll(page), 'a long description wraps').toBe(true);

  // Counts how often a live region of the page gets the message.
  await page.evaluate(() => {
    const said: string[] = [];
    (window as unknown as { said: string[] }).said = said;
    new MutationObserver((changes) => changes.forEach((change) => {
      const text = change.target.textContent ?? '';
      const element = change.target instanceof Element ? change.target : change.target.parentElement;
      if (element?.closest('[role="status"], [role="alert"]') && text) said.push(text);
    })).observe(document.body, { subtree: true, childList: true, characterData: true });
  });

  // A failed request keeps the text.
  await page.route('**/activity/expenses', (route) => route.abort(), { times: 1 });
  await form.getByLabel('Description').fill('Compact lunch');
  await form.getByLabel('Amount (EUR)').fill('4.25');
  await submit.click();
  await expect(form.getByRole('alert')).toBeInViewport({ ratio: 1 });
  await expect(form.getByLabel('Description')).toHaveValue('Compact lunch');
  await expect(form.getByLabel('Amount (EUR)')).toHaveValue('4.25');
  await expect(form.getByRole('button', { name: 'Undo previous change' })).toBeVisible();

  // The retry saves. The message does not wait for a slow reload.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/activity/expenses?*', async (route) => { await held; await route.continue(); }, { times: 1 });
  await submit.click();
  await expect(result).toHaveText('Expense added.');
  await expect(undo).toBeInViewport({ ratio: 1 });
  await expect(undo).toBeDisabled();
  await form.getByLabel('Description').fill('Typed during the reload');
  release();
  await expect.poll(spent).toBeCloseTo(start + 284.25, 2);
  await expect(undo).toBeEnabled();
  await expect(form.getByLabel('Description')).toHaveValue('Typed during the reload');
  expect(await page.evaluate(() => (window as unknown as { said: string[] }).said
    .filter((text) => text === 'Expense added.').length), 'announced once').toBe(1);

  // A duplicate asks first and keeps the text.
  await form.getByLabel('Description').fill('Compact lunch');
  await form.getByLabel('Amount (EUR)').fill('4.25');
  await submit.click();
  await expect(form.getByRole('button', { name: 'Add it anyway' })).toBeInViewport({ ratio: 1 });
  await expect(form.getByLabel('Description')).toHaveValue('Compact lunch');

  await form.getByRole('button', { name: 'Undo previous change' }).click();
  await expect.poll(spent).toBeCloseTo(start + 280, 2);
  await expect(result).toHaveText('Undone.');
  await expect(form.getByRole('button', { name: /^Undo/ })).toHaveCount(0);

  // The Undo of a change in the list is above the list.
  const list = page.getByLabel('Expense list');
  await list.getByRole('button', { name: `Delete ${long}` }).click();
  await expect(page.locator('.split-main .undo-bar')).toBeVisible();
  await expect(form.getByRole('button', { name: /^Undo/ })).toHaveCount(0);
  await expect.poll(spent).toBeCloseTo(start, 2);
});

for (const [width, height] of [[960, 640], [1280, 800], [768, 512]]) {
  test(`Undo of a list change is on screen far down in the history at ${width} pixels (NJO-113)`, async ({ page }) => {
    const { form } = await openActivity(page, width, height);
    const name = `Long list ${width} ${Date.now()}`;
    const { csrf_token: csrf } = await (await page.request.get('/api/web/v1/session')).json() as { csrf_token: string };
    const headers = () => ({ 'X-CSRF-Token': csrf, 'Idempotency-Key': crypto.randomUUID() });
    await Promise.all(Array.from({ length: 50 }, async (_, index) => {
      const response = await page.request.post('/api/web/v1/activity/expenses', {
        headers: headers(),
        data: { description: `${name} n${index}`, amount: 5, currency: 'EUR', category: 'Other', subcategory: '',
          date: `2025-03-${String(1 + index % 28).padStart(2, '0')}`, notes: '', recurring: false, reject_duplicate: false },
      });
      expect(response.ok(), await response.text()).toBeTruthy();
    }));
    await page.getByLabel('Search descriptions').fill(name);
    await page.getByLabel('Search descriptions').press('Enter');
    const rows = page.getByLabel('Expense list').locator('article');
    await expect(rows).toHaveCount(50);
    const undo = page.locator('.undo-bar').getByRole('button', { name: 'Undo' });

    // Edit and delete the last row.
    await rows.last().getByRole('button', { name: /^Edit/ }).click();
    const edit = page.getByRole('form', { name: /^Edit/ });
    await edit.getByLabel('Notes').fill('changed');
    await edit.getByRole('button', { name: 'Save' }).click();
    await expect(rows.last()).toContainText('changed');
    await expect(undo).toBeInViewport({ ratio: 1 });
    await expect(form.getByRole('button', { name: /^Undo/ })).toHaveCount(0);
    await rows.last().getByRole('button', { name: /^Delete/ }).click();
    await expect(rows).toHaveCount(49);
    await expect(undo).toBeInViewport({ ratio: 1 });
    if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/undo-${width}.png` });

    // At any scroll position, the bar is over no checkbox and no button of a row.
    const step = await rows.first().evaluate((row) => row.getBoundingClientRect().height / 4);
    for (let part = 0; part < 4; part += 1) {
      const covered = await page.evaluate((distance) => {
        window.scrollBy(0, -distance);
        const bar = document.querySelector('.undo-bar')!.getBoundingClientRect();
        return [...document.querySelectorAll('.expense-row :is(input, button)')].filter((control) => {
          const box = control.getBoundingClientRect();
          return box.right > bar.left && box.left < bar.right && box.bottom > bar.top && box.top < bar.bottom;
        }).length;
      }, step);
      expect(covered).toBe(0);
    }

    // The keyboard goes from Undo to the history below it, and back up the list no
    // focused control is behind the bar.
    await undo.focus();
    await page.keyboard.press('Tab');
    await expect(page.getByLabel('Search descriptions')).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect(undo).toBeFocused();
    await rows.nth(20).getByRole('button', { name: /^Edit/ }).focus();
    for (let step = 0; step < 24; step += 1) {
      await page.keyboard.press('Shift+Tab');
      const [control, bar] = await page.evaluate(() => [document.activeElement!, document.querySelector('.undo-bar')!]
        .map((element) => element.getBoundingClientRect().toJSON() as DOMRect));
      expect(control.top).toBeGreaterThanOrEqual(bar.bottom);
    }

    // A failed Undo says so next to the button, and the next one works.
    await rows.last().scrollIntoViewIfNeeded();
    await page.route('**/undo', (route) => route.abort(), { times: 1 });
    await undo.click();
    await expect(page.locator('.split-main').getByRole('alert')).toBeInViewport({ ratio: 1 });
    await expect(undo).toBeInViewport({ ratio: 1 });
    if (process.env.E2E_SHOTS) {
      await page.emulateMedia({ colorScheme: 'dark' });
      await page.screenshot({ path: `${process.env.E2E_SHOTS}/failed-${width}.png` });
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: `${process.env.E2E_SHOTS}/top-${width}.png` });
    }
    await undo.click();
    await expect(rows).toHaveCount(50);
    await expect(undo).toHaveCount(0);
    expect(await noSidewaysScroll(page)).toBe(true);

    // Other tests share this user and need few expenses.
    const { items } = await (await page.request.get('/api/web/v1/activity/history', { params: { search: name } })).json() as {
      items: Array<{ id: string; revision: string }> };
    const response = await page.request.post('/api/web/v1/activity/expenses/trash', {
      headers: headers(), data: { items: items.map(({ id, revision }) => ({ id, revision })) },
    });
    expect(response.ok(), await response.text()).toBeTruthy();
  });
}
