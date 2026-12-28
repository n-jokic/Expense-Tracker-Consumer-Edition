import { expect, test, type Page } from '@playwright/test';

// Account and categories on /settings (NJO-14). The user is seeded in
// tools/e2e_server.py with one expense in Groceries and one in Other.
const USERNAME = 'e2e_account_user';
const PASSWORD = 'e2e-account-password-1234';
const NEW_PASSWORD = 'e2e-account-changed-5678';

async function signIn(page: Page, password: string) {
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
}

test('account: categories, phones, password, sign out and account deletion', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await signIn(page, PASSWORD);
  await page.getByRole('link', { name: 'Settings', exact: true }).click();

  const table = page.getByRole('table', { name: 'Categories' });
  await page.getByRole('button', { name: 'Edit Groceries' }).click();
  const edit = page.getByRole('form', { name: 'Edit Groceries' });
  await edit.getByLabel('Name', { exact: true }).fill('Food at home');
  await edit.getByRole('button', { name: 'Save changes' }).click();
  await expect(table).toContainText('Food at home');

  await page.getByRole('button', { name: 'Delete Food at home' }).click();
  const removal = page.getByRole('form', { name: 'Delete Food at home' });
  await expect(removal).toContainText('Used by 1 expenses');
  await removal.getByLabel('Move them to').selectOption('Dining Out');
  await removal.getByRole('button', { name: 'Move and delete' }).click();
  await expect(table).not.toContainText('Food at home');

  const sync = page.getByRole('region', { name: 'Phones and sync' });
  await sync.getByRole('button', { name: 'Pair a new phone' }).click();
  await expect(sync.getByRole('img', { name: 'Pairing QR code' })).toBeVisible();
  await sync.getByRole('button', { name: 'Done' }).click();
  await expect(sync.getByRole('row', { name: 'description Chair from the phone E2E seed office chair' })).toBeVisible();
  await sync.getByRole('button', { name: 'Keep the phone version' }).click();
  await expect(sync).toContainText('No open conflicts.');
  await sync.getByRole('button', { name: 'Revoke E2E phone' }).click();
  await sync.getByRole('button', { name: 'Yes, revoke E2E phone' }).click();
  await expect(sync).toContainText('No phones are paired yet.');

  const password = page.getByRole('form', { name: 'Change password' });
  await password.getByLabel('Current password').fill(PASSWORD);
  await password.getByLabel('New password', { exact: true }).fill(NEW_PASSWORD);
  await password.getByLabel('Confirm new password').fill(NEW_PASSWORD);
  await password.getByRole('button', { name: 'Change password' }).click();
  await expect(password.getByRole('status')).toHaveText('Password changed successfully.');

  await page.getByRole('button', { name: 'Sign out' }).click();
  await signIn(page, PASSWORD);
  await expect(page.getByRole('alert')).toBeVisible();
  await signIn(page, NEW_PASSWORD);

  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByText('Delete my account').click();
  await page.getByLabel('Type DELETE to confirm').fill('DELETE');
  await page.getByRole('button', { name: 'Delete account permanently' }).click();
  await signIn(page, NEW_PASSWORD);
  await expect(page.getByRole('alert')).toHaveText('Incorrect username or password');
});
