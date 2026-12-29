import { expect, test, type Page } from '@playwright/test';

// AI settings (NJO-10): no control offers a receipt upload, a saved value
// survives a reload, and a second window with an old form gets a conflict
// instead of overwriting the first one.
//
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';
const API_KEY = 'sk-e2e-not-a-real-key';

function aiSave(page: Page) {
  return page.waitForResponse((response) =>
    response.request().method() === 'PATCH'
    && response.url().endsWith('/api/web/v1/settings/ai'));
}

test('AI settings: no receipt upload control, and a stale window conflicts', async ({ page, context }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Settings', exact: true }).click();

  await page.getByLabel('AI provider').selectOption('api');
  await expect(page.getByLabel('Platform API key')).toBeVisible();
  await expect(page.getByText(/cloud OCR/i)).toHaveCount(0);

  await page.getByLabel('Model name').fill('first-model');
  await page.getByLabel('Platform API key').fill(API_KEY);
  let response = aiSave(page);
  await page.getByRole('button', { name: 'Save AI settings' }).click();
  expect((await response).status()).toBe(200);
  await expect(page.getByRole('status', { name: 'AI settings saved.' })).toBeVisible();
  await expect(page.getByText('API key: set')).toBeVisible();

  // The second window loads the same settings, then the first one saves again.
  const second = await context.newPage();
  await second.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await second.getByRole('link', { name: 'Settings', exact: true }).click();
  await expect(second.getByLabel('Model name')).toHaveValue('first-model');
  await page.getByLabel('Model name').fill('second-model');
  response = aiSave(page);
  await page.getByRole('button', { name: 'Save AI settings' }).click();
  expect((await response).status()).toBe(200);

  await second.getByLabel('Model name').fill('stale-model');
  response = aiSave(second);
  await second.getByRole('button', { name: 'Save AI settings' }).click();
  expect((await response).status()).toBe(409);
  await expect(second.getByRole('alert')).toContainText('Settings were changed elsewhere');
  await expect(second.getByLabel('Model name')).toHaveValue('second-model');

  // After the reload the same window can save.
  await second.getByLabel('Model name').fill('third-model');
  response = aiSave(second);
  await second.getByRole('button', { name: 'Save AI settings' }).click();
  expect((await response).status()).toBe(200);

  await page.reload();
  await expect(page.getByLabel('Model name')).toHaveValue('third-model');
  const view = await page.request.get('/api/web/v1/settings/ai');
  expect(await view.text()).not.toContain(API_KEY);
});

test('display currency: pages convert, records keep the typed amount', async ({ page }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  const seeded = page.getByRole('article').filter({ hasText: 'Lidl test purchase' }).first();
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await expect(seeded).toContainText('€12.50');

  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Default display currency').selectOption('RSD');
  await page.locator('summary', { hasText: 'Rates (1 EUR' }).click();
  await page.getByLabel('1 EUR = ? RSD').fill('100');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByRole('status', { name: /^Saved/ })).toBeVisible();

  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await expect(seeded).toContainText('1,250 din (12.50 EUR)');
  // A new start of the app reads the currency before it shows a page.
  await page.reload();
  await expect(seeded).toContainText('1,250 din (12.50 EUR)');

  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Default display currency').selectOption('EUR');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByRole('status', { name: /^Saved/ })).toBeVisible();
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await expect(seeded).toContainText('€12.50');
});

test('display currency: a page opened during the save changes when the save ends', async ({ page }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Default display currency').selectOption('RSD');
  await page.locator('summary', { hasText: 'Rates (1 EUR' }).click();
  await page.getByLabel('1 EUR = ? RSD').fill('100');

  // The save request waits until Activity is open and has typed text.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/web/v1/settings', async (route) => {
    if (route.request().method() === 'PATCH') await held;
    await route.continue();
  });
  await page.getByRole('button', { name: 'Save settings' }).click();
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  const seeded = page.getByRole('article').filter({ hasText: 'Lidl test purchase' }).first();
  await expect(seeded).toContainText('€12.50');
  await page.getByLabel('Description', { exact: true }).fill('Typed during the save');
  release();
  await expect(seeded).toContainText('1,250 din (12.50 EUR)');
  await expect(page.getByLabel('Description', { exact: true })).toHaveValue('Typed during the save');

  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Default display currency').selectOption('EUR');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByRole('status', { name: /^Saved/ })).toBeVisible();
});
