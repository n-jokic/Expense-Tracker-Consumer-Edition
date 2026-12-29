import { expect, test } from '@playwright/test';

// Forecast methods, savings scenario and model quality on /insights (NJO-47), cards and
// subscriptions (NJO-52).
// The user is seeded in tools/e2e_server.py.
test('insights: change the method, try a savings scenario, read the model quality', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill('e2e_insights_user');
  await page.locator('input[type="password"]').fill('e2e-insights-password-1234');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();

  const backtest = page.getByRole('table', { name: 'Model backtest' });
  await expect(backtest.getByRole('row').filter({ hasText: 'last month' })).toBeVisible();
  await expect(page.getByText(/5 rolling origins/)).toBeVisible();
  const categories = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Predicted next month by category' }) });
  await expect(categories.getByText('Travel')).toBeVisible();

  const answer = page.waitForResponse((response) => response.url().includes('/insights/cycle?method=model'));
  await page.getByLabel('Forecast method').selectOption('model');
  const model = await (await answer).json();
  expect(model.method).toBe('model');
  await expect(page.getByText(`€${model.lower_eur.toFixed(2)} – €${model.upper_eur.toFixed(2)}`)).toBeVisible();

  await expect(page.getByText('Monthly income: €1,000.00')).toBeVisible();
  await page.getByLabel(/Monthly income/).press('Home');
  await expect(page.getByText('Monthly income: €0.00')).toBeVisible();
  await expect(page.getByText('This scenario spends more than you earn.')).toBeVisible();
  await page.getByLabel(/Change fixed bills/).press('ArrowRight');
  await expect(page.getByText('Change fixed bills: 5%')).toBeVisible();

  await expect(page.getByText(/Your biggest spend this month is/)).toBeVisible();
  await expect(page.getByRole('slider', { name: 'Inspect spending by day' })).toBeVisible();
  await page.getByRole('button', { name: 'Calendar', exact: true }).click();
  await expect(page.getByRole('group', { name: /daily spending/ })).toBeVisible();
  await page.getByRole('button', { name: 'Cumulative', exact: true }).click();
  await page.getByText(/View all \d+ categor/).click();
  await expect(page.getByRole('table', { name: 'Categories by month' }).getByText('Travel')).toBeVisible();
  await page.getByRole('button', { name: 'Add Travel to recurring bills' }).click();
  await expect(page.getByText('Template saved.')).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();
  await expect(page.getByRole('table', { name: 'Recurring templates' }).getByText('Travel').first()).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();
  await expect(page.getByText(/Your fixed costs are/)).toBeVisible();
  if (process.env.E2E_SHOT) await page.screenshot({ path: process.env.E2E_SHOT, fullPage: true });
});

// NJO-84: 280 against 290 was -3.4% on Insights and -3.5% on Ask.
test('insights and ask show the same percentage', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill('e2e_compare_user');
  await page.locator('input[type="password"]').fill('e2e-compare-password-1234');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Insights', exact: true }).click();
  await expect(page.getByText('-3.4%', { exact: true })).toBeVisible();
  await expect(page.getByText('3.4% less', { exact: true })).toBeVisible();
  await expect(page.getByText(/down 3\.4% vs last month/)).toBeVisible();
  await page.getByText(/View all \d+ categor/).click();
  await expect(page.getByRole('table', { name: 'Categories by month' }).getByText('▼ 3.4%')).toBeVisible();

  await page.getByRole('link', { name: 'Ask', exact: true }).click();
  await page.getByLabel('Your question').fill('Compare this month vs last month');
  await page.getByRole('button', { name: 'Ask', exact: true }).click();
  await expect(page.getByText(/difference €-10\.00 \(-3\.4%\)/)).toBeVisible();
});
