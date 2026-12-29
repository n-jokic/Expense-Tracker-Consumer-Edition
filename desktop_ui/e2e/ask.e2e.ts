import { expect, test, type Page } from '@playwright/test';

// Ask proposals (NJO-11): the change is applied only by the button, a retry
// after a lost response replays the first result, and a window with an old
// proposal gets a conflict.
//
// Must stay in sync with the constants in tools/e2e_server.py. This uses the
// terms user because plan.e2e.ts expects the shared user to have no budgets.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_terms_user';
const PASSWORD = 'e2e-terms-password-1234';
const APPLY_PATH = '/api/web/v1/ask/apply';

async function openAsk(page: Page) {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();
  await page.getByRole('link', { name: 'Ask', exact: true }).click();
}

async function ask(page: Page, question: string) {
  await page.getByLabel('Your question').fill(question);
  await page.getByRole('button', { name: 'Ask', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Apply change' })).toBeVisible();
}

async function budgets(page: Page): Promise<number[]> {
  const response = await page.request.get('/api/web/v1/plan/budgets');
  expect(response.ok()).toBeTruthy();
  const { rows } = await response.json() as { rows: { category: string; budgeted_eur: number }[] };
  return rows.filter((row) => row.category === 'Dining Out').map((row) => row.budgeted_eur);
}

async function dataRevision(page: Page): Promise<number> {
  return (await (await page.request.get('/api/web/v1/bootstrap')).json()).revision as number;
}

test('Ask: apply survives a lost response, and a stale proposal conflicts', async ({ page, context }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();
  await page.getByRole('link', { name: 'Ask', exact: true }).click();

  await ask(page, 'Set my Dining Out budget to 350');
  await expect(page.getByText(/Category: Dining Out · New budget: €350.00 · Period:/)).toBeVisible();
  await expect(page.getByText('No budget is set for this category and period yet.')).toBeVisible();
  expect(await budgets(page), 'a proposal writes nothing').toEqual([]);

  // The server commits the first request, but the browser never sees it.
  const keys: string[] = [];
  let lose = true;
  await page.route(`**${APPLY_PATH}`, async (route) => {
    keys.push(route.request().headers()['idempotency-key']);
    if (!lose) return route.continue();
    lose = false;
    expect((await route.fetch()).status()).toBe(200);
    return route.abort('connectionreset');
  });
  await page.getByRole('button', { name: 'Apply change' }).click();
  await expect(page.getByRole('alert')).toContainText('No answer from the server');
  const revision = await dataRevision(page);
  expect(await budgets(page)).toEqual([350]);

  await page.getByRole('button', { name: 'Apply change' }).click();
  await expect(page.getByRole('status', { name: `Budget updated — revision ${revision}.` })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Apply change' })).toHaveCount(0);
  expect(keys[0]).toBeTruthy();
  expect(keys).toEqual([keys[0], keys[0]]);
  expect(await dataRevision(page), 'the retry writes nothing').toBe(revision);

  // Two windows hold a proposal for the same budget; the first one applies.
  const second = await context.newPage();
  await second.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await second.getByRole('link', { name: 'Insights', exact: true }).click();
  await second.getByRole('link', { name: 'Ask', exact: true }).click();
  await ask(second, 'Set my Dining Out budget to 500');
  await expect(second.getByText('Replaces the current budget of €350.00.')).toBeVisible();
  await ask(page, 'Set my Dining Out budget to 400');
  await page.getByRole('button', { name: 'Apply change' }).click();
  await expect(page.getByRole('status', { name: /Budget updated/ })).toBeVisible();

  const stale = second.waitForResponse((response) => response.url().endsWith(APPLY_PATH));
  await second.getByRole('button', { name: 'Apply change' }).click();
  expect((await stale).status()).toBe(409);
  await expect(second.getByRole('alert')).toContainText('changed after the proposal');
  await expect(second.getByRole('button', { name: 'Apply change' })).toHaveCount(0);
  expect(await budgets(page)).toEqual([400]);

  // A chart answer can be saved to Home, and the chat survives the visit.
  await page.getByLabel('Your question').fill('Show my spending trend chart');
  await page.getByRole('button', { name: 'Ask', exact: true }).click();
  await page.getByRole('button', { name: 'Save chart to Home' }).click();
  await expect(page.getByText('Chart saved to Home.')).toBeVisible();
  await page.getByRole('link', { name: 'Home', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Saved charts' }).getByRole('heading', { name: 'Spending by month' })).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();
  await page.getByRole('link', { name: 'Ask', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Earlier in this chat' })).toContainText('Show my spending trend chart');
});

test('Ask: a change that the model offers is saved only by Confirm, and can be undone', async ({ page }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();
  await page.getByRole('link', { name: 'Ask', exact: true }).click();

  const saved = async () => {
    const response = await page.request.get('/api/web/v1/activity/history?search=Offered%20lunch');
    expect(response.ok()).toBeTruthy();
    return (await response.json() as { total: number }).total;
  };
  // No model runs here, so only its answer is replaced. The rest is real; the
  // same shape comes from the server in tests/test_desktop_ask.py.
  await page.route('**/api/web/v1/ask', (route) => route.fulfill({ json: {
    answer: 'Add an expense: Description Offered lunch. Nothing is saved until you confirm it.',
    tool_calls: [], proposal: null, error: null, diagnostic: null, requires_local_model: false, message: null,
    change: {
      action: 'add_expense', title: 'Add an expense', note: null, id: null, revision: null,
      fields: [{ label: 'Description', value: 'Offered lunch', was: null }, { label: 'Amount', value: '5.00 EUR', was: null },
               { label: 'Date', value: '2026-01-15', was: null }, { label: 'Category', value: 'Dining Out', was: null }],
      body: { description: 'Offered lunch', amount: 5, currency: 'EUR', category: 'Dining Out', subcategory: '', date: '2026-01-15' },
    },
  } }));
  await page.getByLabel('Your question').fill('Add 5 euro for lunch');
  await page.getByRole('button', { name: 'Ask', exact: true }).click();
  const card = page.getByRole('group', { name: 'Offered change' });
  await expect(card).toContainText('Amount: 5.00 EUR');
  expect(await saved(), 'an offer writes nothing').toBe(0);
  await card.getByRole('button', { name: 'Confirm' }).click();
  await expect(card.getByText('Expense added.')).toBeVisible();
  expect(await saved()).toBe(1);
  await card.getByRole('button', { name: 'Undo' }).click();
  await expect(card.getByRole('button', { name: 'Undo' })).toHaveCount(0);
  expect(await saved()).toBe(0);
});

// 768 x 512 is the default window at 125% scaling.
for (const [width, height] of [[960, 640], [768, 512]]) {
  test(`Ask: every result starts on screen at ${width} pixels, also in a long chat`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await openAsk(page);
    const input = page.getByLabel('Your question');
    const answer = page.getByRole('region', { name: 'Assistant answer' });
    const questions = ['How much did I spend this month?', 'Show my spending trend chart',
      'What was my biggest expense category?', 'How does this month compare to last month?',
      'How much fun money do I have left?', 'Show my category breakdown chart'];
    for (const question of questions) {
      await input.fill(question);
      await input.press('Enter');
      await expect(answer).toContainText(`You: ${question}`);
      // No scroll happened: the start of the answer is on the first screen.
      expect(await page.evaluate(() => window.scrollY)).toBe(0);
      await expect(answer.getByRole('status')).toBeInViewport({ ratio: 1 });
      await expect(answer.getByRole('status')).not.toContainText(/\[[a-z]+_[a-z_]+\]/);
      await expect(input).toBeFocused();
    }

    // The sources open with the keyboard. The last answer can have a chart button before them.
    const sources = answer.locator('summary', { hasText: 'Sources' });
    for (let step = 0; step < 4 && !(await sources.evaluate((node) => node === document.activeElement)); step++) await page.keyboard.press('Tab');
    await expect(sources).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(answer.getByText('Calculation: category_breakdown')).toBeVisible();

    // No AI provider is set up in this test server.
    await input.fill('What mindset should I have about money?');
    await input.press('Enter');
    await expect(answer.getByRole('status')).toContainText('No AI provider is configured');
    await expect(answer.getByRole('status')).toBeInViewport({ ratio: 1 });

    // A failed request, then the same question again.
    await page.route('**/api/web/v1/ask', (route) => route.abort('connectionreset'), { times: 1 });
    await input.fill(questions[0]);
    await input.press('Enter');
    await expect(page.getByRole('alert')).toBeInViewport({ ratio: 1 });
    await expect(input).toHaveValue(questions[0]);
    await input.press('Enter');
    await expect(answer).toContainText(`You: ${questions[0]}`);
    await expect(page.getByRole('alert')).toHaveCount(0);
  });
}
