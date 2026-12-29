import { expect, test, type Page } from '@playwright/test';

// The menu keeps its place when the page changes (NJO-80).
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';
const DESTINATIONS = ['Home', 'Activity', 'Plan', 'Wealth', 'Insights', 'Settings'];

// Headless Chromium hides the scrollbars, but the desktop window shows them.
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } });

async function signIn(page: Page) {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
}

/** Opens a page from the menu and returns the place of each menu item. */
async function openAndMeasure(page: Page, section: string, subpage: string | null, heading: string) {
  const menu = page.getByRole('navigation', { name: 'Primary navigation' });
  await menu.locator('.topbar').getByRole('link', { name: section, exact: true }).click();
  if (subpage) await menu.locator('.subnav').getByRole('link', { name: subpage, exact: true }).click();
  await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible();
  await page.waitForLoadState('networkidle');
  return page.evaluate(() => ({
    items: [...document.querySelectorAll('.topbar .nav-link')].map((link) => {
      const { x, y } = link.getBoundingClientRect();
      return { name: link.textContent, x, y };
    }),
    centers: [...document.querySelectorAll('.topbar a')].map((link) => {
      const { y, height } = link.getBoundingClientRect();
      return Math.round(y + height / 2);
    }),
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  }));
}

const PAGES: Array<[string, string | null, string]> = [
  ['Home', null, 'Home'], ['Plan', null, 'Plan'], ['Activity', 'Import', 'Import'],
  ['Activity', 'Income', 'Income'], ['Activity', null, 'Activity'],
];

// 920 is about the space inside the default 960 window with its frame.
// 872, 768 and 480 are the default window at 110%, 125% and 200% zoom.
for (const [width, height] of [[1280, 800], [960, 640], [920, 600], [872, 580], [768, 512], [480, 320]]) {
  test(`the menu keeps its place at ${width} pixels`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await signIn(page);
    const measured = [];
    for (const [section, subpage, heading] of PAGES) {
      measured.push(await openAndMeasure(page, section, subpage, heading));
    }
    for (const place of measured) {
      expect(place.items.map((item) => item.name)).toEqual(DESTINATIONS);
      place.items.forEach((item, index) => {
        expect(item.x, `${item.name} moved sideways`).toBeCloseTo(measured[0].items[index].x, 0);
        expect(item.y, `${item.name} moved to another row`).toBeCloseTo(measured[0].items[index].y, 0);
      });
      expect(place.overflow, 'no horizontal scroll').toBeLessThanOrEqual(0);
      if (width >= 768) expect(new Set(place.centers).size, 'all menu items are in one row').toBe(1);
    }
  });
}

test('the keyboard reaches the skip link and every menu item in the order on screen', async ({ page }) => {
  await page.setViewportSize({ width: 480, height: 320 });
  await signIn(page);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();

  await page.keyboard.press('Tab');
  const skipLink = page.getByRole('link', { name: 'Skip to main content' });
  await expect(skipLink).toBeFocused();
  await expect(skipLink).toBeInViewport({ ratio: 1 });

  let last = { x: -1, y: -1 };
  for (const name of ['Home', 'Activity', 'Plan', 'Wealth', 'Insights', 'Add expense', 'Settings']) {
    await page.keyboard.press('Tab');
    const link = page.locator('.topbar').getByRole('link', { name, exact: true });
    await expect(link).toBeFocused();
    await expect(link).toBeInViewport({ ratio: 1 });
    expect(await link.evaluate((element) => getComputedStyle(element).outlineStyle)).not.toBe('none');
    const box = (await link.boundingBox())!;
    const center = { x: box.x, y: box.y + box.height / 2 };
    expect(center.y > last.y + 5 || (Math.abs(center.y - last.y) <= 5 && center.x > last.x)).toBe(true);
    last = center;
  }

  // The skip link goes past the menu, into the page.
  await skipLink.focus();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Tab');
  expect(await page.evaluate(() => document.activeElement?.closest('main')?.id)).toBe('main-content');
});
