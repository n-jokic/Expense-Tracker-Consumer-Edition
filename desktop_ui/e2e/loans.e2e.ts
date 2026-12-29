import { expect, test } from '@playwright/test';

// Loans on /plan (NJO-13): add, pay, reload, a stale second window, early
// repayment to zero, reopen and delete. The user is seeded in
// tools/e2e_server.py.
const USERNAME = 'e2e_plan_user';
const PASSWORD = 'e2e-plan-password-1234';

test('loans: add, pay once, reject a stale window, repay early, reopen, delete', async ({ page, context }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();

  await page.getByRole('button', { name: 'New loan' }).click();
  const form = page.getByRole('form', { name: 'New loan' });
  await form.getByLabel('Loan name').fill('Car loan');
  await form.getByLabel('Principal').fill('1200');
  await form.getByLabel('Interest (% per year)').fill('0');
  await form.getByLabel('Duration (months)').fill('12');
  await form.getByRole('button', { name: 'Save loan' }).click();
  const card = page.getByRole('article', { name: 'Car loan' });
  await expect(card).toContainText('Remaining €1,200.00');

  const second = await context.newPage();
  await second.goto('/#startup_secret=e2e-secret');
  await second.getByRole('link', { name: 'Plan', exact: true }).click();
  await second.getByRole('button', { name: 'Log payment for Car loan' }).click();

  await page.getByRole('button', { name: 'Log payment for Car loan' }).click();
  await page.getByRole('form', { name: 'Log payment for Car loan' })
    .getByRole('button', { name: 'Log payment' }).click();
  await expect(card).toContainText('Remaining €1,100.00');

  // The second window has not seen the payment, so it must not charge again.
  await second.getByRole('form', { name: 'Log payment for Car loan' })
    .getByRole('button', { name: 'Log payment' }).click();
  await expect(second.getByRole('alert')).toContainText('changed elsewhere');
  await expect(second.getByRole('article', { name: 'Car loan' })).toContainText('Remaining €1,100.00');
  await second.close();

  await page.reload();
  await expect(card).toContainText('Remaining €1,100.00');
  await expect(card).toContainText('Payments (1)');

  await page.getByRole('button', { name: 'Repay Car loan early' }).click();
  const early = page.getByRole('form', { name: 'Early repayment of Car loan' });
  await early.getByLabel('Fee value').fill('10');
  await expect(early).toContainText('Total expense: 1110.00 EUR');
  await early.getByRole('button', { name: 'Log payment' }).click();
  await expect(page.getByText('Car loan is paid off.')).toBeVisible();
  await page.getByText('Paid-off loans (1)').click();
  await page.getByRole('button', { name: 'Reopen Car loan' }).click();
  await expect(card).toContainText('100% repaid');

  await page.getByRole('button', { name: 'Delete Car loan' }).click();
  await page.getByRole('button', { name: 'Delete loan' }).click();
  await expect(page.getByRole('status', { name: 'No active loans.' })).toBeVisible();
  const activity = await (await page.request.get('/api/web/v1/activity/expenses')).json();
  expect(JSON.stringify(activity)).toContain('1110');
});
