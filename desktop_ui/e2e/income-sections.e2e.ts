import { expect, test, type Page } from '@playwright/test';

// Links to the sections of Income (NJO-98). The behavior that all pages share
// is tested in settings-sections.e2e.ts.
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';
const SECTIONS = ['Log income', 'My fixed salary', 'Income history', 'Recurring income cards', 'Auto-allocation of income'];

const section = (page: Page, name: string) => page.getByRole('heading', { name, level: 2, exact: true });
const index = (page: Page) => page.getByRole('navigation', { name: 'Income sections' });

async function openIncome(page: Page) {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.goto('/income');
  await expect(index(page)).toBeVisible();
  await page.waitForLoadState('networkidle');
}

async function expectOpen(page: Page, name: string) {
  await expect(section(page, name)).toBeFocused();
  await expect(section(page, name)).toBeInViewport({ ratio: 1 });
  // At the top of the window, or as near as the end of the page allows.
  await expect.poll(() => section(page, name).evaluate((heading) => {
    const root = document.documentElement;
    return heading.getBoundingClientRect().top < 60 || root.scrollTop + root.clientHeight >= root.scrollHeight - 2;
  })).toBe(true);
}

// The last size is 960×640 at 200% zoom.
for (const [width, height] of [[1280, 800], [960, 640], [480, 320]]) {
  test(`one key press opens each section at ${width} pixels, and Back returns to the link`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await openIncome(page);
    await expect(index(page).getByRole('link')).toHaveText(SECTIONS);
    if (width >= 960) {
      for (const link of await index(page).getByRole('link').all()) await expect(link).toBeInViewport({ ratio: 1 });
    }
    // Text that is not saved stays.
    await page.getByLabel('Amount', { exact: true }).fill('123');
    await page.getByLabel('Monthly salary', { exact: true }).fill('456');
    for (const name of SECTIONS) {
      const link = index(page).getByRole('link', { name, exact: true });
      await link.focus();
      await page.keyboard.press('Enter');
      await expectOpen(page, name);
      await page.goBack();
      await expect(link).toBeFocused();
      // The browser rounds the scroll position, so a part of a pixel can be cut off.
      await expect(link).toBeInViewport({ ratio: 0.95 });
    }
    await expect(page.getByLabel('Amount', { exact: true })).toHaveValue('123');
    await expect(page.getByLabel('Monthly salary', { exact: true })).toHaveValue('456');
    // A link opens no form.
    await expect(page.getByRole('form', { name: 'Income card' })).toBeHidden();
  });
}

test('the summary cards open their section, and Back returns to the card', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await openIncome(page);
  for (const [label, name] of [['Income in this month', 'Income history'], ['Fixed salary', 'My fixed salary']]) {
    const card = page.getByRole('link', { name: label, exact: true });
    await card.click();
    await expectOpen(page, name);
    await page.goBack();
    await expect(card).toBeFocused();
  }
  await page.goto('/income#history');
  await page.reload();
  await expectOpen(page, 'Income history');
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Month', { exact: true })).toBeFocused();
});
