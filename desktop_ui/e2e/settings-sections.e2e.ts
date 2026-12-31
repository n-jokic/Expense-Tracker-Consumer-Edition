import { expect, test, type Page } from '@playwright/test';

// Links to a named section of Settings (NJO-92).
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';
const SECTIONS = ['Profile & currency', 'Account', 'Categories', 'Your data', 'Phones and sync', 'AI assistant', 'ML models'];

async function signIn(page: Page) {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
}

const section = (page: Page, name: string) => page.getByRole('heading', { name, level: 2, exact: true });
const index = (page: Page) => page.getByRole('navigation', { name: 'Settings sections' });

async function expectOpen(page: Page, name: string) {
  await expect(section(page, name)).toBeFocused();
  await page.waitForLoadState('networkidle');
  await expect(section(page, name)).toBeFocused();
  await expect(section(page, name)).toBeInViewport({ ratio: 1 });
  // At the top of the window, or as near as the end of the page allows.
  await expect.poll(() => section(page, name).evaluate((heading) => {
    const root = document.documentElement;
    return heading.getBoundingClientRect().top < 60 || root.scrollTop + root.clientHeight >= root.scrollHeight - 2;
  })).toBe(true);
}

/** The parts above "AI assistant" answer late and then push it down. */
async function slowSections(page: Page) {
  for (const part of ['settings/categories', 'data', 'sync']) {
    await page.route(`**/api/web/v1/${part}`, async (route) => {
      await new Promise((done) => { setTimeout(done, 700); });
      await route.continue();
    });
  }
}

for (const [width, height] of [[1280, 800], [960, 640], [768, 512]]) {
  test(`the Home shortcut opens AI assistant at ${width} pixels`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await signIn(page);
    await slowSections(page);
    const shortcut = page.getByRole('link', { name: 'AI and model settings' });
    await shortcut.click();
    await expectOpen(page, 'AI assistant');
    expect(new URL(page.url()).hash).toBe('#ai');

    // Back goes to Home, and Enter on the link does the same as a click.
    await page.goBack();
    await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
    await shortcut.focus();
    await page.keyboard.press('Enter');
    await expectOpen(page, 'AI assistant');
    // The keyboard continues inside the section.
    await expect(page.getByLabel('AI provider')).toBeVisible();
    await page.keyboard.press('Tab');
    await expect(page.getByLabel('AI provider')).toBeFocused();

    await page.reload();
    await expectOpen(page, 'AI assistant');

    // General is the page itself, from its start.
    await page.getByRole('link', { name: 'General', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeInViewport();
    expect(new URL(page.url()).hash).toBe('');
    await page.reload();
    await expect(section(page, 'AI assistant')).toBeAttached();
    await page.waitForLoadState('networkidle');
    expect(await page.evaluate(() => document.activeElement === document.body && window.scrollY === 0)).toBe(true);
  });
}

test('with two columns, a section that loads late does not move the opened one away', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await signIn(page);
  for (const [hash, name, late] of [
    ['sync', 'Phones and sync', 'data'], ['ai', 'AI assistant', 'sync'], ['ml', 'ML models', 'settings/ai'],
  ]) {
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(`**/api/web/v1/${late}`, async (route) => { await held; await route.continue(); });
    // An empty page first, so that the next address loads the page again. After a page of the
    // app, a late request of that page could count for the next one and never end (NJO-182).
    await page.goto('about:blank');
    await page.goto(`/settings#${hash}`);
    await expect(section(page, name)).toBeFocused();
    // The other sections are complete, so only the late one changes the layout.
    await expect(page.getByRole('button', { name: /^Edit/ }).first()).toBeVisible();
    if (late !== 'data') await expect(page.getByRole('button', { name: /^expenses \(/ })).toBeVisible();
    if (late !== 'sync') await expect(page.getByText('No open conflicts.')).toBeVisible();
    if (late !== 'settings/ai') await expect(page.getByLabel('AI provider')).toBeVisible();
    const answered = page.waitForResponse(`**/api/web/v1/${late}`);
    release();
    await answered;
    await expectOpen(page, name);
    await page.unroute(`**/api/web/v1/${late}`);
  }
});

test('the section list opens every section, and Back returns to the link', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await signIn(page);
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await expect(index(page).getByRole('link')).toHaveText(SECTIONS);
  // Text that is not saved stays.
  await page.getByLabel('Display name').fill('Not saved yet');
  for (const name of SECTIONS) {
    const link = index(page).getByRole('link', { name, exact: true });
    await link.focus();
    await page.keyboard.press('Enter');
    await expectOpen(page, name);
    await page.goBack();
    await expect(link).toBeFocused();
    await expect(link).toBeInViewport({ ratio: 1 });
  }
  await expect(page.getByLabel('Display name')).toHaveValue('Not saved yet');

  // Back from one section to another one, and the same link twice.
  await index(page).getByRole('link', { name: 'Your data' }).click();
  await expectOpen(page, 'Your data');
  await index(page).getByRole('link', { name: 'ML models' }).click();
  await expectOpen(page, 'ML models');
  await page.goBack();
  await expectOpen(page, 'Your data');
  await index(page).getByRole('link', { name: 'Your data' }).click();
  await expectOpen(page, 'Your data');
});

test('the user can scroll away while other sections still load', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await signIn(page);
  await slowSections(page);
  await page.getByRole('link', { name: 'AI and model settings' }).click();
  await expect(section(page, 'AI assistant')).toBeFocused();
  await page.mouse.move(400, 300);
  await page.mouse.wheel(0, -5000);
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeInViewport();
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeInViewport();
});

test('a link to a section starts no pairing and opens no account form', async ({ page }) => {
  const writes: string[] = [];
  await signIn(page);
  page.on('request', (request) => { if (request.method() !== 'GET') writes.push(request.url()); });
  await page.goto('/settings#sync');
  await expectOpen(page, 'Phones and sync');
  await expect(page.getByRole('button', { name: 'Pair a new phone' })).toBeVisible();
  await expect(page.getByRole('group', { name: 'Pairing code' })).toHaveCount(0);
  await index(page).getByRole('link', { name: 'Account' }).click();
  await expectOpen(page, 'Account');
  await expect(page.getByLabel('Current password')).toBeHidden();
  await expect(page.getByLabel('Your password')).toBeHidden();
  expect(writes).toEqual([]);
});
