import { expect, test } from '@playwright/test';

// Account creation and first setup (NJO-49). The test creates its own user.
const USERNAME = 'e2e_new_user';
const PASSWORD = 'e2e-new-password-1234';

test('signup: create an account, finish the setup, sign in again', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.getByLabel('Your name').fill('New User');
  await page.getByLabel('Username').fill('e2e_account_taken');
  await page.getByLabel('Email address').fill('e2e_activity_user@example.test');
  await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
  await page.getByLabel('Confirm password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('alert')).toContainText('The account could not be created.');
  await page.getByLabel('Username').fill(USERNAME);
  await page.getByLabel('Email address').fill(`${USERNAME}@example.test`);
  await page.getByRole('button', { name: 'Create account' }).click();

  // The setup does not block the app, and it is offered again after a reload.
  await expect(page.getByRole('heading', { name: 'Welcome, New User!' })).toBeVisible();
  await page.getByRole('button', { name: 'Finish later' }).click();
  await expect(page.getByRole('heading', { name: 'Home', exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole('button', { name: 'Get started' }).click();

  await page.getByLabel('Display currency').selectOption('RSD');
  await page.getByLabel('Exchange rate (1 EUR = ? RSD)').fill('117.5');
  await page.getByLabel('Monthly budget (EUR)').fill('900');
  await page.getByRole('button', { name: 'Save and continue' }).click();

  await page.getByLabel('Unallocated cash (€)').fill('250');
  await page.getByRole('button', { name: 'Add goal' }).click();
  await page.getByLabel('Goal 1: Goal').fill('Emergency');
  await page.getByLabel('Goal 1: Liquid balance (€)').fill('500');
  await page.getByRole('button', { name: 'Add loan' }).click();
  await page.getByLabel('Loan 1: Loan').fill('Car');
  await page.getByLabel('Loan 1: Outstanding now (€)').fill('1000');
  await page.getByRole('button', { name: 'Preview opening position' }).click();
  await expect(page.getByRole('alert')).toHaveText('Car remaining months must be a whole number.');
  await page.getByLabel('Loan 1: Months left').fill('24');
  await page.getByRole('button', { name: 'Preview opening position' }).click();
  await expect(page.getByRole('table', { name: 'Opening position preview' })).toContainText('€250.00');
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/setup.png`, fullPage: true });
  await page.getByRole('button', { name: 'Confirm and finish' }).click();

  await page.getByRole('link', { name: 'Plan', exact: true }).click();
  await expect(page.getByRole('main')).toContainText('Emergency');
  await expect(page.getByRole('main')).toContainText('Car');
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await page.getByLabel('Username').fill(USERNAME);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible();
});
