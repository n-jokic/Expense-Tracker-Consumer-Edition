import { expect, test, type Page } from '@playwright/test';

// Links to the sections of Plan (NJO-98). The behavior that all pages share is
// tested in settings-sections.e2e.ts.
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';
const SECTIONS = ['Manage budgets', 'Overall monthly budget', 'Savings goals', 'Term deposits',
  'Savings progress', 'Recurring commitments', 'Loans', 'Planned purchases'];

const section = (page: Page, name: string) => page.getByRole('heading', { name, level: 2, exact: true });
const index = (page: Page) => page.getByRole('navigation', { name: 'Planning tools' });

async function openPlan(page: Page) {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();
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
    await openPlan(page);
    await expect(index(page).getByRole('link')).toHaveText(SECTIONS);
    if (width >= 960) {
      for (const link of await index(page).getByRole('link').all()) await expect(link).toBeInViewport({ ratio: 1 });
    }
    // Text that is not saved stays.
    await page.getByLabel('Budget amount').fill('123');
    for (const name of SECTIONS) {
      const link = index(page).getByRole('link', { name, exact: true });
      await link.focus();
      await page.keyboard.press('Enter');
      await expectOpen(page, name === 'Manage budgets' ? 'Add or update budget' : name);
      await page.goBack();
      await expect(link).toBeFocused();
      // The browser rounds the scroll position, so a part of a pixel can be cut off.
      await expect(link).toBeInViewport({ ratio: 0.95 });
    }
    await expect(page.getByLabel('Budget amount')).toHaveValue('123');
    // A link opens no form.
    await expect(page.getByRole('form', { name: 'New recurring template' })).toHaveCount(0);
    await expect(page.getByRole('form', { name: 'New savings goal' })).toBeHidden();
  });
}

test('the summary cards open their section, and Back returns to the card', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await openPlan(page);
  for (const [label, name] of [
    ['Debt', 'Loans'], ['Recurring / month', 'Recurring commitments'], ['Manage savings', 'Savings goals'],
  ]) {
    const card = page.getByRole('link', { name: label, exact: true });
    await card.click();
    await expectOpen(page, name);
    await page.goBack();
    await expect(card).toBeFocused();
  }
});

test('an address opens its section at the top while the savings data loads late', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await openPlan(page);
  for (const part of ['goals', 'terms']) {
    await page.route(`**/api/web/v1/plan/savings/${part}`, async (route) => {
      await new Promise((done) => { setTimeout(done, 700); });
      await route.continue();
    });
  }
  for (const [hash, name] of [['progress', 'Savings progress'], ['loans', 'Loans']]) {
    await page.goto('about:blank'); // see settings-sections.e2e.ts (NJO-182)
    await page.goto(`/plan#${hash}`);
    await expect(section(page, name)).toBeFocused();
    await expect(page.getByText('Saved this year')).toBeAttached();
    await page.waitForLoadState('networkidle');
    await expectOpen(page, name);
  }
});

test('"Set a budget" on Home opens the budget form', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await openPlan(page);
  await page.getByRole('link', { name: 'Home', exact: true }).click();
  await page.getByRole('link', { name: 'Set a budget' }).click();
  await expectOpen(page, 'Add or update budget');
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'Suggest from my history' })).toBeFocused();
});
