import { expect, test, type Page } from '@playwright/test';

// Must stay in sync with the constants in tools/e2e_server.py (the harness
// seeds this user and trusts exactly this startup secret).
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';

type BootstrapInfo = { user_id: number; revision: number };
type E2EState = {
  user_id: number;
  revision: number;
  audit: Array<{ id: number; action: string; table_name: string; record_id: string; details: unknown }>;
  expenses: Array<{ id: string; description: string; amount_eur: number; is_deleted: boolean }>;
};

/** Bootstrap via the page's own session cookie (revision/user side-effects). */
async function bootstrap(page: Page): Promise<BootstrapInfo> {
  const response = await page.request.get('/api/web/v1/bootstrap');
  expect(response.ok(), 'bootstrap should be reachable with the desktop session').toBeTruthy();
  return response.json() as Promise<BootstrapInfo>;
}

/** Harness-only read-only probe: audit log + expenses straight from the DB. */
async function e2eState(page: Page): Promise<E2EState> {
  const response = await page.request.get('/__e2e/state');
  expect(response.ok(), 'harness state probe should be reachable').toBeTruthy();
  return response.json() as Promise<E2EState>;
}

/** commands.py writes audit details like {"via": "desktop", "command": "add_expense"}. */
function auditCommands(state: E2EState): string[] {
  return state.audit.map((entry) => (
    entry.details && typeof entry.details === 'object' && 'command' in entry.details
      ? String((entry.details as { command: unknown }).command)
      : ''
  ));
}

test('activity vertical slice: boot, sign in, add, audit/revision, edit, delete, undo', async ({ page }) => {
  const description = `E2E Playwright coffee ${Date.now()}`;
  const editedDescription = `${description} XL`;

  // ── Boot the real shell via the startup-secret exchange ────────────────────
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();

  // ── Sign in through the app (bootstrap cookie -> session cookie + CSRF) ───
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();

  // ── Open Activity via the app's own navigation ─────────────────────────────
  await page.getByRole('link', { name: 'Activity' }).click();
  const addForm = page.locator('form[aria-label="Add expense"]');
  await expect(addForm).toBeVisible();
  const expenseList = page.locator('div[aria-label="Expense list"]');

  // ── Add a transaction through the real form (Idempotency-Key + CSRF) ──────
  const createResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'POST'
    && response.url().includes('/api/web/v1/activity/expenses'));
  const revisionBefore = (await bootstrap(page)).revision;
  await page.locator('#expense-description').fill(description);
  await page.locator('#expense-amount').fill('12.34');
  await page.getByRole('button', { name: 'Add expense' }).click();
  const createResponse = await createResponsePromise;
  const createRequest = createResponse.request();
  expect(createRequest.headers()['x-csrf-token'], 'mutations must carry the CSRF token').toBeTruthy();
  expect(createRequest.headers()['idempotency-key'], 'mutations must carry an Idempotency-Key').toBeTruthy();
  const created = await createResponse.json() as {
    changed: boolean; revision: number; affected_ids: string[]; undo_token: string | null;
  };
  expect(created.changed).toBe(true);
  expect(created.undo_token).toBeTruthy();
  expect(created.affected_ids).toHaveLength(1);
  const expenseId = created.affected_ids[0];

  // Revision and audit side-effects happened (API + DB assertion) ─────────────
  const stateAfterCreate = await e2eState(page);
  expect(stateAfterCreate.revision).toBeGreaterThan(revisionBefore);
  expect(stateAfterCreate.audit[0]).toMatchObject({
    action: 'AGENT', table_name: 'expenses', record_id: expenseId,
    details: { via: 'desktop', command: 'add_expense' },
  });

  // UI refresh shows the row; the activity API agrees ─────────────────────────
  await expect(expenseList.getByText(description)).toBeVisible();
  await expect(expenseList.getByText('€12.34')).toBeVisible();
  const activityResponse = await page.request.get('/api/web/v1/activity/expenses?period=current&limit=20');
  const activity = await activityResponse.json() as {
    expenses: Array<{ id: string; description: string; amount_eur: number }>;
  };
  expect(activity.expenses.some((row) => row.id === expenseId && row.description === description)).toBe(true);
  const bootstrapAfterCreate = await bootstrap(page);
  expect(bootstrapAfterCreate.revision).toBe(created.revision);

  // ── Edit it ─────────────────────────────────────────────────────────────────
  await page.getByRole('button', { name: `Edit ${description}` }).click();
  await page.locator('input[id^="edit-description-"]').fill(editedDescription);
  await page.locator('input[id^="edit-amount-"]').fill('18.5');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(expenseList.getByText(editedDescription)).toBeVisible();
  await expect(expenseList.getByText('€18.50')).toBeVisible();
  const auditAfterEdit = auditCommands(await e2eState(page));
  expect(auditAfterEdit[0]).toBe('update_expense');

  // ── Delete it ───────────────────────────────────────────────────────────────
  await page.getByRole('button', { name: `Delete ${editedDescription}` }).click();
  await expect(expenseList.getByText(editedDescription)).toHaveCount(0);
  const stateAfterDelete = await e2eState(page);
  expect(auditCommands(stateAfterDelete)[0]).toBe('delete_expense');
  const deletedRow = stateAfterDelete.expenses.find((row) => row.id === expenseId);
  expect(deletedRow, 'deleted expense stays in the DB as a soft delete').toBeTruthy();
  expect(deletedRow?.is_deleted).toBe(true);

  // ── Undo restores it ────────────────────────────────────────────────────────
  await page.locator('.undo-bar').getByRole('button', { name: 'Undo' }).click();
  await expect(expenseList.getByText(editedDescription)).toBeVisible();
  await expect(expenseList.getByText('€18.50')).toBeVisible();
  const stateAfterUndo = await e2eState(page);
  expect(stateAfterUndo.audit[0]).toMatchObject({
    action: 'RESTORE', table_name: 'expenses', record_id: expenseId,
    details: { via: 'undo', command: 'restore_expense' },
  });
  expect(stateAfterUndo.expenses.find((row) => row.id === expenseId)?.is_deleted).toBe(false);
  await expect(page.locator('.undo-bar')).toHaveCount(0);
});

test('activity: foreign amount, duplicate warning, filters, trash and restore', async ({ page }) => {
  const name = `E2E museum ${Date.now()}`;
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Activity', exact: true }).click();

  // An old date: the page showed only the current month before NJO-44.
  const form = page.getByRole('form', { name: 'Add expense' });
  const fill = async () => {
    await form.getByLabel('Description').fill(name);
    await form.getByLabel('Date').fill('2025-02-03');
    await form.getByLabel('Currency').selectOption('USD');
    await form.getByLabel('Amount (USD)').fill('20');
    await form.getByLabel('Notes (optional)').fill('two tickets');
    await form.getByRole('button', { name: 'Add expense' }).click();
  };
  await fill();
  await expect(form.getByLabel('Description')).toHaveValue('');
  const list = page.getByLabel('Expense list');
  await page.getByLabel('Search descriptions').fill(name);
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(list.locator('article')).toHaveCount(1);
  await expect(list).toContainText('(20.00 USD)');
  await expect(list).toContainText('two tickets');

  // The same entry again needs a confirmation.
  await fill();
  await form.getByRole('button', { name: 'Add it anyway' }).click();
  await expect(list.locator('article')).toHaveCount(2);

  await list.getByRole('button', { name: `Edit ${name}` }).first().click();
  const edit = page.getByRole('form', { name: `Edit ${name}` });
  await edit.getByLabel('Currency').selectOption('EUR');
  await edit.getByLabel('Date').fill('2025-02-04');
  await edit.getByRole('button', { name: 'Save' }).click();
  await expect(list).toContainText('€20.00');
  await expect(list).toContainText('2025-02-04');

  await page.getByText('Currencies: all').click();
  await page.getByRole('group', { name: 'Filter currencies' }).getByLabel('USD').check();
  await expect(list.locator('article')).toHaveCount(1);
  await page.getByRole('group', { name: 'Filter currencies' }).getByLabel('USD').uncheck();
  await expect(list.locator('article')).toHaveCount(2);

  await list.getByLabel(`Select ${name}`).first().check();
  await list.getByLabel(`Select ${name}`).last().check();
  await page.getByRole('button', { name: 'Move 2 selected to trash' }).click();
  await expect(page.getByText('No expenses match these filters.')).toBeVisible();
  await page.getByText(/^Recently deleted/).click();
  await page.getByRole('button', { name: `Restore ${name}` }).first().click();
  await expect(list.locator('article')).toHaveCount(1);

  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download all expenses (Excel)' }).click();
  expect((await download).suggestedFilename()).toBe('expenses_export.xlsx');

  // An order email books nothing until the user books an item.
  await page.getByText('Order emails', { exact: true }).click();
  await page.getByLabel('Email text').fill(
    `Order confirmation\n\nThanks for your order on 2025-02-05.\n\n1 x ${name} lamp 24.90\nTotal 24.90\n`);
  await page.getByRole('button', { name: 'Find items' }).click();
  await expect(page.getByLabel('Email items').locator('article')).toHaveCount(1);
  await expect(list.locator('article')).toHaveCount(1);
  // The email names no currency, so the user has to choose one.
  await expect(page.getByRole('button', { name: /^Book / })).toBeDisabled();
  await page.getByLabel(/^Currency of /).selectOption('EUR');
  await page.getByRole('button', { name: /^Book / }).click();
  await expect(page.getByLabel('Email items')).toHaveCount(0);
  await expect(list.locator('article')).toHaveCount(2);
  await expect(list).toContainText('€24.90');
});
