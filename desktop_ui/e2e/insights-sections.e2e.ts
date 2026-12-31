import { expect, test, type Page } from '@playwright/test';

// Links to the sections of Insights (NJO-98). The behavior that all pages
// share is tested in settings-sections.e2e.ts.
// The user is seeded in tools/e2e_server.py.
const SECTIONS = ['Category comparison', 'What stands out this month', 'Top categories', 'Unusual expenses', 'Anomalies', 'Salary-cycle forecast',
  'Savings scenario', 'Model quality', 'Predicted next month by category', 'Subscriptions'];

const section = (page: Page, name: string) => page.getByRole('heading', { name, level: 2, exact: true });
const index = (page: Page) => page.getByRole('navigation', { name: 'Insights sections' });

async function openInsights(page: Page) {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill('e2e_insights_user');
  await page.locator('input[type="password"]').fill('e2e-insights-password-1234');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();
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
    await openInsights(page);
    await expect(index(page).getByRole('link')).toHaveText(SECTIONS);
    if (width >= 960) {
      for (const link of await index(page).getByRole('link').all()) await expect(link).toBeInViewport({ ratio: 1 });
    }
    // A scenario that the user tries stays.
    await page.getByLabel(/Change fixed bills/).press('ArrowRight');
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
    await expect(page.getByText('Change fixed bills: 5%')).toBeVisible();
  });
}

test('the forecast opens from its card and its address, also when the observations load late', async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await openInsights(page);
  const card = page.getByRole('link', { name: 'Next month forecast' });
  await card.click();
  await expectOpen(page, 'Predicted next month by category');
  await page.goBack();
  await expect(card).toBeFocused();

  await page.route('**/api/web/v1/insights/overview', async (route) => {
    await new Promise((done) => { setTimeout(done, 700); });
    await route.continue();
  });
  await page.goto('about:blank'); // see settings-sections.e2e.ts (NJO-182)
  await page.goto('/insights#forecast');
  await expect(section(page, 'Salary-cycle forecast')).toBeFocused();
  await expect(page.getByText(/Your biggest spend this month is/)).toBeAttached();
  await expectOpen(page, 'Salary-cycle forecast');
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Forecast method')).toBeFocused();

  // From Insights straight to the recurring bills on Plan.
  await page.getByRole('link', { name: 'recurring bills', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Recurring commitments' })).toBeFocused();
});
