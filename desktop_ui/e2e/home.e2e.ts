import { expect, test, type Locator } from '@playwright/test';

// Home charts vertical slice (Wave 5B-2): boot the real shell, sign in and
// verify the hand-rolled SVG charts section renders against the live
// /api/web/v1/home/charts response. The harness seed (tools/e2e_server.py)
// has two EUR expenses and NO income, budgets, savings goals or allocations,
// so budget/allocation/savings must show their empty states; the
// category/allocation bodies are asserted payload-driven because the harness
// clock (real "today") decides which seeded expenses fall in the period.
//
// Must stay in sync with the constants in tools/e2e_server.py.
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';

type HomeChartsPayload = {
  category_totals: Array<{ category: string; amount_eur: number }>;
  budget_vs_actual: Array<{ budget_eur: number }>;
  savings_balance: unknown[];
  allocation: unknown[];
};

/** A dataset either renders its chart figure or its section empty state. */
async function expectChartOrEmpty(
  section: Locator,
  imageName: RegExp,
  emptyMessage: string,
  hasData: boolean,
): Promise<void> {
  const figure = section.getByRole('img', { name: imageName });
  if (hasData) {
    await expect(figure.first()).toBeVisible();
  } else {
    await expect(section.getByRole('status', { name: emptyMessage })).toBeVisible();
    await expect(figure).toHaveCount(0);
  }
}

test('home charts render for the seeded user with per-dataset states', async ({ page }) => {
  // ── Boot the real shell via the startup-secret exchange, then sign in ──────
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  const chartsResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'GET'
    && response.url().includes('/api/web/v1/home/charts?period=current'));
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();

  // The selected-period charts and the rolling cash flow panel have distinct ranges.
  const chartsResponse = await chartsResponsePromise;
  expect(chartsResponse.ok(), 'home charts should load for the signed-in user').toBeTruthy();
  const charts = await chartsResponse.json() as HomeChartsPayload;
  const chartsSection = page.locator('section[aria-label="Home charts"]');
  await expect(chartsSection).toBeVisible();

  // Every chart section heading is present; the secondary charts are folded.
  await expect(chartsSection.getByRole('heading', { name: 'Trend', exact: true })).toBeHidden();
  await chartsSection.getByText('More charts').click();
  for (const heading of ['Spending by category', 'Budgets', 'Trend',
    'Savings balance', 'Where it is allocated', 'Top 10 largest expenses']) {
    await expect(chartsSection.getByRole('heading', { name: heading, exact: true })).toBeVisible();
  }

  // Category donut mirrors the payload (seeded expenses exist, but only when
  // the server's "current" window covers them).
  await expectChartOrEmpty(
    chartsSection, /Spending by category/, 'No expenses for this period.',
    charts.category_totals.length > 0,
  );
  for (const row of charts.category_totals) {
    await expect(chartsSection.getByText(`${row.category} €${row.amount_eur.toFixed(2)}`)).toBeVisible();
  }

  // No budgets, savings goals or allocations are seeded for this user.
  await expect(chartsSection.locator('.budget-bars li')).toHaveCount(charts.budget_vs_actual.filter(row => row.budget_eur > 0).length);
  await expectChartOrEmpty(
    chartsSection, /Savings balance for/, 'No savings goals yet.',
    charts.savings_balance.length > 0,
  );
  await expectChartOrEmpty(
    chartsSection, /Where it is allocated/, 'No allocation data yet.',
    charts.allocation.length > 0,
  );

  // One tap logs an expense, and the numbers follow the chosen period.
  const spent = page.locator('.kpi-grid .state-card').filter({ hasText: 'Spending' }).getByRole('strong');
  const before = Number((await spent.textContent())?.slice(1));
  await page.getByRole('button', { name: 'Coffee · 2.50 EUR' }).click();
  await expect(page.getByText('Coffee logged.')).toBeVisible();
  await expect(spent).toHaveText(`€${(before + 2.5).toFixed(2)}`);
  await page.getByLabel('Period type').selectOption('year');
  await page.getByLabel('Year').fill('2001');
  await expect(spent).toHaveText('€0.00');

  // A folded part stays folded after a restart.
  await page.getByRole('button', { name: 'Fold Recent activity' }).click();
  await expect(page.getByRole('link', { name: 'See all expenses' })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Local intelligence' })).toContainText('categorizer keyword rules');
  await page.reload();
  await page.getByRole('button', { name: 'Show Recent activity' }).click();
  await expect(page.getByRole('link', { name: 'See all expenses' })).toBeVisible();
  await page.getByLabel('Period type').selectOption('year');
  await page.getByLabel('Year').fill('2001');
  await expect(chartsSection.getByText('No expenses for this period.')).toBeVisible();
});

test('primary navigation stays together at desktop sizes and remains reachable at zoom widths', async ({ page }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  const nav = page.getByRole('navigation', { name: 'Primary navigation' });
  const links = nav.locator('.topbar a');
  const go = async (name: string) => {
    await nav.getByRole('link', { name, exact: true }).click();
    await expect(nav.getByRole('link', { name, exact: true })).toHaveAttribute('aria-current', 'page');
  };
  await expect(nav).toBeVisible();
  for (const width of [960, 1280, 768, 480]) {
    await page.setViewportSize({ width, height: 640 });
    for (const name of ['Home', 'Plan', 'Activity', 'Import', 'Income']) {
      await go(name);
      await expect(links).toHaveCount(name === 'Activity' ? 6 : 7);
      const geometry = await links.evaluateAll(elements => elements.map(element => {
        const { top, left, right } = element.getBoundingClientRect();
        return { top, fits: left >= 0 && right <= document.documentElement.clientWidth };
      }));
      expect(geometry.every(link => link.fits)).toBe(true);
      if (width >= 960) expect(new Set(geometry.map(link => Math.round(link.top))).size).toBe(1);
    }
  }
  await go('Home');
  const skip = page.getByRole('link', { name: 'Skip to main content' });
  await skip.focus();
  await expect(skip).toBeInViewport();
  await skip.press('Enter');
  await expect(page).toHaveURL(/#main-content$/);
});

// NJO-90: this user has spent EUR 280 this month and has no budget.
test('home names the dates and the budget behind its numbers', async ({ page }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill('e2e_compare_user');
  await page.locator('input[type="password"]').fill('e2e-compare-password-1234');
  await page.getByRole('button', { name: 'Sign in' }).click();
  const budget = page.getByRole('region', { name: 'Left to spend this month' });
  await expect(budget).toContainText('€280.00 spent this month · bills still to pay €0.00 (0)');
  await expect(budget.getByRole('link', { name: 'Set a budget' })).toBeVisible();

  const dates = page.locator('.period-dates');
  await page.getByLabel('Period type').selectOption('year');
  await page.getByLabel('Year').fill('2024');
  await expect(dates).toHaveText('1 Jan 2024 – 31 Dec 2024');
  await expect(page.getByText('Spending by category and budgets for 1 Jan 2024 – 31 Dec 2024')).toBeVisible();
  await page.getByLabel('Period type').selectOption('month');
  await page.getByLabel('Month', { exact: true }).fill('2024-02');
  await expect(dates).toHaveText('1 Feb 2024 – 29 Feb 2024');

  // A period that is still loading does not get the numbers of the old one.
  let answer = () => {};
  const held = new Promise<void>((resolve) => { answer = resolve; });
  await page.route('**/home/overview?period=2024-12', async (route) => { await held; await route.continue(); });
  await page.getByLabel('Month', { exact: true }).fill('2024-12');
  await expect(dates).toHaveText('1 Feb 2024 – 29 Feb 2024 · Loading the chosen period…');
  answer();
  await expect(dates).toHaveText('1 Dec 2024 – 31 Dec 2024');
  // The budget part always describes this month.
  await expect(budget).toContainText('€280.00 spent this month');
});

// NJO-125: `.panel + .panel` added a second margin inside grids that have a gap.
test('home panels in a grid start at the same height and have equal spaces', async ({ page }) => {
  await page.route('**/home/overview*', async (route) => {
    const response = await route.fetch();
    const overview = await response.json();
    overview.panels = ['A', 'B', 'C'].map((id) => ({
      id, title: `Chart ${id}`, visualization: 'bar', rows: [{ label: 'Food', amount_eur: 10 }, { label: 'Transport', amount_eur: 6 }],
    }));
    await route.fulfill({ response, json: overview });
  });
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('region', { name: 'Chart C', exact: true })).toBeVisible();
  // One reading for all panels, because charts that load later move the page.
  const measure = () => page.evaluate(() => {
    const box = (name: string) => document.querySelector(`section[aria-label="${name}"]`)!.getBoundingClientRect();
    const space = (above: string, below: string) => Math.round(box(below).top - box(above).bottom);
    return {
      step: Math.round(box('Chart B').top - box('Chart A').top),
      charts: space('Chart A', 'Chart C'),
      stack: space('Recent activity', 'One-tap logging'),
      column: space('Chart A', 'Chart B'),
    };
  });

  await page.setViewportSize({ width: 1280, height: 800 });
  expect(await measure()).toMatchObject({ step: 0, charts: 16, stack: 16 });
  // One column: the same space between all panels.
  await page.setViewportSize({ width: 960, height: 800 });
  expect(await measure()).toMatchObject({ column: 16, stack: 16 });
});
