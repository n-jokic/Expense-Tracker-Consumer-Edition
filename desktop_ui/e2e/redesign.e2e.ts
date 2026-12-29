import { expect, test } from '@playwright/test';

test('primary pages fit the window and shortcuts keep focus and drafts', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill('e2e_insights_user');
  await page.locator('input[type="password"]').fill('e2e-insights-password-1234');
  await page.getByRole('button', { name: 'Sign in' }).click();
  const menu = page.getByRole('navigation', { name: 'Primary navigation' });
  const open = (name: string) => menu.getByRole('link', { name, exact: true }).click();

  for (const name of ['Home', 'Activity', 'Plan', 'Wealth', 'Insights', 'Settings']) {
    if (name !== 'Home') await open(name === 'Activity' ? 'Add expense' : name);
    await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible();
    if (name === 'Activity') await expect(page.getByLabel('Description', { exact: true })).toBeFocused();
    await page.waitForLoadState('networkidle');
    for (const width of [480, 960, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      await page.emulateMedia({ colorScheme: width === 1280 ? 'dark' : 'light' });
      await expect.poll(() => page.evaluate(() =>
        document.documentElement.scrollWidth - document.documentElement.clientWidth),
      { message: `${name} should fit at ${width}px` }).toBeLessThanOrEqual(0);
      if (process.env.UI_CAPTURE && width >= 960) {
        await page.screenshot({ path: `${process.env.UI_CAPTURE}/${name}-${width}.png` });
      }
    }
  }

  const index = page.getByRole('navigation', { name: 'Settings sections' });
  const displayName = page.getByLabel('Display name', { exact: true });
  await displayName.fill('Unsaved name');
  await index.getByRole('link', { name: 'AI assistant' }).click();
  await expect(page.getByRole('heading', { name: 'AI assistant' })).toBeFocused();
  await index.getByRole('link', { name: 'Profile & currency' }).click();
  await expect(displayName).toHaveValue('Unsaved name');
});
