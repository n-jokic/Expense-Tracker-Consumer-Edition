import { expect, test } from '@playwright/test';

// Portfolio on /wealth (NJO-14): buy, sell, broker import, remove. Every step
// checks that the net worth on the page follows. The price refresh needs the
// internet, so only the unit tests cover it. The user is seeded in
// tools/e2e_server.py.
const USERNAME = 'e2e_portfolio_user';
const PASSWORD = 'e2e-portfolio-password-1234';

test('portfolio: buy, sell, import a broker file and remove a holding', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Wealth', exact: true }).click();

  const unallocated = async () => (await (await page.request.get('/api/web/v1/plan/savings/goals')).json()).unallocated_eur;
  await page.getByText('Record a buy').click();
  await page.getByLabel('Symbol', { exact: true }).fill('vwce');
  await page.getByLabel('Quantity bought').fill('10');
  await page.getByLabel('Total paid, with fees').fill('1000');
  await page.getByRole('button', { name: 'Record buy' }).click();
  const holdings = page.getByRole('table', { name: 'Portfolio holdings' });
  const row = holdings.getByRole('row').filter({ hasText: 'VWCE' });
  await expect(row).toContainText('€1,000.00');
  expect(await unallocated()).toBe(4000);
  // Cash became shares at cost, so the net worth stays.
  await expect(page.getByRole('region', { name: 'Net worth' }).getByText('€5,000.00').first()).toBeVisible();

  await page.getByRole('button', { name: 'Sell VWCE' }).click();
  const sale = page.getByRole('form', { name: 'Sell VWCE' });
  await sale.getByLabel(/Quantity to sell/).fill('4');
  await sale.getByLabel(/Price per unit/).fill('150');
  await sale.getByRole('button', { name: 'Confirm sale' }).click();
  await expect(page.getByRole('alertdialog')).toContainText('more than 10% away from the last known price 100.0000');
  await page.getByRole('button', { name: 'Do not change it' }).click();
  await sale.getByLabel(/Price per unit/).fill('105');
  await sale.getByLabel(/Tax withheld/).fill('5');
  await sale.getByRole('button', { name: 'Confirm sale' }).click();
  await expect(page.getByText('Sold 4 VWCE. The net proceeds are now unallocated cash.')).toBeVisible();
  await expect(row).toContainText('€600.00');
  expect(await unallocated()).toBe(4415);

  await page.getByText('Import a broker file').click();
  await page.getByLabel('Broker file (.csv)').setInputFiles({
    name: 'trades.csv', mimeType: 'text/csv',
    buffer: Buffer.from('trade_date,side,symbol,quantity,price,currency,fees,fx_rate\n'
      + '2026-02-02,buy,AAPL,4,110,USD,0,1.1\n2026-03-02,buy,ASML,1,200,EUR,1,\n'),
  });
  await page.getByRole('button', { name: 'Preview trades' }).click();
  await expect(page.getByText('Expected change of unallocated cash: -€601.00')).toBeVisible();
  await page.getByRole('button', { name: 'Import accepted trades' }).click();
  await expect(page.getByText('Imported 2 trades.')).toBeVisible();
  await expect(page.getByRole('img', { name: /^Allocation: AAPL .*ASML .*VWCE/ })).toBeVisible();
  expect(await unallocated()).toBe(3814);
  await page.getByText('Trades (4)').click();
  await page.getByRole('button', { name: 'Open lots of VWCE' }).click();
  await expect(page.getByRole('table', { name: 'Open lots of VWCE' })).toContainText('€600.00');
  if (process.env.E2E_SCREENSHOT) await page.screenshot({ path: process.env.E2E_SCREENSHOT, fullPage: true });

  await page.getByRole('button', { name: 'Remove ASML' }).click();
  await page.getByRole('button', { name: 'Remove holding' }).click();
  await expect(page.getByText('ASML removed.')).toBeVisible();
  await expect(holdings).not.toContainText('ASML');
  expect(await unallocated()).toBe(4015);
});
