import { expect, test, type Page } from '@playwright/test';

// Bank-import vertical slice: parse a CSV in the /import page, review the
// duplicate flag + unknown-currency issue, apply the selected rows and verify
// the ledger/audit/revision side effects through the harness probe, then use
// the deterministic keyword suggest on the Activity page.
//
// RECEIPT VERTICAL: intentionally has NO Playwright UI e2e here. The analyze
// endpoint runs the real OCR engine — slow and nondeterministic (confidence
// scores, warnings and parsed fields vary per build/image), which would blow
// the <60s suite budget and flake. It is covered by the desktop_ui vitest
// suites with a mocked ApiClient and by backend route tests that monkeypatch
// the engine instead.
//
// Must stay in sync with the constants in tools/e2e_server.py (the harness
// seeds this user, its two-expense duplicate pair and trusts exactly this
// startup secret).
const STARTUP_SECRET = 'e2e-secret';
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';

// Row A is an exact canonical duplicate of the seeded "Lidl test purchase"
// expense (2026-01-10 / EUR 12.50). Row C uses a currency outside
// DEFAULT_RATES so the preview exercises the unknown-currency issue path.
const DUPLICATE_ROW = { date: '2026-01-10', description: 'Lidl test purchase', amount: '12.50', currency: 'EUR' };
const NEW_ROW = { date: '2026-02-03', amount: '9.90', currency: 'EUR' };
const UNKNOWN_CURRENCY_ROW = { date: '2026-02-04', description: 'E2E import unknown currency', amount: '5.00', currency: 'XYZ' };

type BootstrapInfo = { user_id: number; revision: number };
type E2EState = {
  user_id: number;
  revision: number;
  audit: Array<{ id: number; action: string; table_name: string; record_id: string; details: unknown }>;
  expenses: Array<{ id: string; description: string; amount_eur: number; is_deleted: boolean }>;
};
type ImportParseResponse = {
  format: string;
  statement_currency: string;
  unknown_currencies: string[];
  rows: Array<{ date: string; description: string; amount: number; currency: string;
    amount_eur: number | null; duplicate: boolean; issues: string[] }>;
  counts: { total: number; importable: number; duplicate: number; invalid: number; unreadable: number; incoming: number; above_amount_limit: number };
  incoming_totals: Array<{ currency: string; amount: number }>;
};
type ImportApplyResponse = {
  changed: boolean;
  revision: number | null;
  affected_ids: string[];
  summary: { imported: number; skipped_duplicate: number; skipped_invalid: number; failed: number };
};
type SuggestResponse = {
  description: string;
  source: string;
  category: string;
  subcategory: string;
  confidence: number | null;
  subcategory_source: string | null;
  subcategory_confidence: number | null;
  model_version: number | null;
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

test('import vertical slice: parse CSV, duplicate flag, apply with idempotency, keyword suggest', async ({ page }) => {
  const newDescription = `E2E import hardware store ${Date.now()}`;
  const csv = [
    'Date,Description,Amount,Currency',
    `${DUPLICATE_ROW.date},${DUPLICATE_ROW.description},-${DUPLICATE_ROW.amount},${DUPLICATE_ROW.currency}`,
    `${NEW_ROW.date},${newDescription},-${NEW_ROW.amount},${NEW_ROW.currency}`,
    `${UNKNOWN_CURRENCY_ROW.date},${UNKNOWN_CURRENCY_ROW.description},-${UNKNOWN_CURRENCY_ROW.amount},${UNKNOWN_CURRENCY_ROW.currency}`,
    '2026-02-05,E2E import unreadable amount,€7.00,EUR',
    '2026-02-06,E2E import salary,90000,RSD',
  ].join('\n');

  // ── Boot the real shell via the startup-secret exchange, then sign in ──────
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();

  // ── Open Import via the app's own navigation ────────────────────────────────
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await page.getByRole('link', { name: 'Import' }).click();
  const importForm = page.locator('form[aria-label="Import statement"]');
  await expect(importForm).toBeVisible();

  // ── Upload an in-memory CSV; the parse response must be the multipart POST ──
  const parseResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'POST'
    && response.url().includes('/api/web/v1/activity/import/parse'));
  await page.locator('#import-file').setInputFiles({
    name: 'e2e-statement.csv', mimeType: 'text/csv', buffer: Buffer.from(csv, 'utf8'),
  });
  await page.getByRole('button', { name: 'Parse file' }).click();
  const parseResponse = await parseResponsePromise;
  expect(parseResponse.ok(), 'import parse should succeed').toBeTruthy();
  const parsed = await parseResponse.json() as ImportParseResponse;
  expect(parsed.counts).toEqual({
    total: 3, importable: 1, duplicate: 1, invalid: 1,
    unreadable: 1, incoming: 1, above_amount_limit: 0,
  });
  expect(parsed.incoming_totals).toEqual([{ currency: 'RSD', amount: 90000 }]);
  expect(parsed.statement_currency).toBe('EUR');
  expect(parsed.unknown_currencies).toEqual(['XYZ']);
  expect(parsed.rows[0].duplicate, 'row A must be flagged as a duplicate of the seeded expense').toBe(true);
  expect(parsed.rows[1].duplicate).toBe(false);
  expect(parsed.rows[2].issues).toContain('no exchange rate for XYZ');

  // ── Review table: duplicate badge, auto-un-included row, currency warning ──
  const review = page.locator('section[aria-label="Statement review"]');
  await expect(review.getByText('1 importable · 1 duplicate · 1 invalid')).toBeVisible();
  await expect(review.getByText(/^1 row of the file is not in this list/)).toBeVisible();
  await expect(review.getByText('1 incoming payment (90,000 RSD) is not imported.')).toBeVisible();
  await expect(review.getByText(/Unknown currency: XYZ\./)).toBeVisible();
  const duplicateRow = review.locator('tbody tr').nth(0);
  await expect(duplicateRow.locator('.duplicate-badge')).toHaveText('Duplicate');
  await expect(duplicateRow.getByRole('checkbox'), 'duplicate row must be auto-un-included').not.toBeChecked();
  await expect(review.locator('tbody tr').nth(1).getByRole('checkbox')).toBeChecked();
  await expect(review.locator('tbody tr').nth(2).getByRole('checkbox')).toBeChecked();

  // ── Apply the two selected rows (Idempotency-Key + CSRF must be sent) ──────
  const revisionBefore = (await bootstrap(page)).revision;
  const applyResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'POST'
    && response.url().includes('/api/web/v1/activity/import/apply'));
  await page.getByRole('button', { name: 'Import 2 selected rows' }).click();
  const applyResponse = await applyResponsePromise;
  const applyRequest = applyResponse.request();
  const idempotencyKey = applyRequest.headers()['idempotency-key'] ?? '';
  expect(idempotencyKey.length, 'import apply must carry a non-empty Idempotency-Key').toBeGreaterThan(0);
  expect(applyRequest.headers()['x-csrf-token'], 'import apply must carry the CSRF token').toBeTruthy();
  expect(applyResponse.ok(), 'import apply should succeed').toBeTruthy();
  const applied = await applyResponse.json() as ImportApplyResponse;
  expect(applied.changed).toBe(true);
  expect(applied.affected_ids, 'only the new row is written; the invalid row is skipped server-side').toHaveLength(1);
  const importedId = applied.affected_ids[0];
  expect(applied.summary).toEqual({ imported: 1, skipped_duplicate: 0, skipped_invalid: 1, failed: 0 });

  // Summary card reflects the per-row independence counts ──────────────────────
  const summaryCard = page.locator('section[aria-label="Import summary"]');
  await expect(summaryCard.getByText('Imported 1 · Duplicates skipped 0 · Invalid skipped 1 · Failed 0')).toBeVisible();

  // DB side-effects: revision bump, one CREATE audit row, no duplicate copy ────
  const stateAfterApply = await e2eState(page);
  expect(stateAfterApply.revision).toBeGreaterThan(revisionBefore);
  expect(stateAfterApply.audit[0]).toMatchObject({
    action: 'CREATE', table_name: 'expenses', record_id: importedId,
  });
  const auditDetails = stateAfterApply.audit[0].details as { description?: string; notes?: string } | null;
  expect(auditDetails?.description, 'the CREATE audit row must be for the new import row').toBe(newDescription);
  expect(auditDetails?.notes).toBe('Imported from bank statement');
  const duplicateCopies = stateAfterApply.expenses.filter((row) => row.description === DUPLICATE_ROW.description);
  expect(duplicateCopies, 'the duplicate row must NOT be written a second time').toHaveLength(1);
  const importedRow = stateAfterApply.expenses.find((row) => row.id === importedId);
  expect(importedRow?.description).toBe(newDescription);
  expect(importedRow?.amount_eur ?? 0).toBeCloseTo(9.9, 2);
  expect(importedRow?.is_deleted).toBe(false);

  // ── Activity page: deterministic keyword suggest (no ML, seeded user stays
  // under forecasting's MIN_LABELLED_FOR_TRAINING) ─────────────────────────────
  // exact: true — the import summary also renders a "Back to Activity" link.
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await expect(page.locator('form[aria-label="Add expense"]')).toBeVisible();
  const suggestResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'GET'
    && response.url().includes('/api/web/v1/activity/categorization/suggest'));
  await page.locator('#expense-description').fill('lidl weekly groceries');
  await page.getByRole('button', { name: 'Suggest category' }).click();
  const suggestResponse = await suggestResponsePromise;
  expect(suggestResponse.ok(), 'categorization suggest should succeed').toBeTruthy();
  const suggestion = await suggestResponse.json() as SuggestResponse;
  expect(suggestion.source, 'the keyword map must decide while no classifier is trained').toBe('keywords');
  expect(suggestion.category).toBe('Groceries');
  expect(suggestion.subcategory).toBe('Groceries');
  expect(suggestion.confidence).toBeNull();
  // The quick-add form reflects the suggestion (deterministic keyword path).
  await expect(page.locator('#expense-category')).toHaveValue('Groceries');
  await expect(page.locator('#expense-subcategory')).toHaveValue('Groceries');
  const addForm = page.locator('form[aria-label="Add expense"]');
  await expect(addForm.getByText('Suggested Groceries / Groceries via keywords')).toBeVisible();
});

test('a file without a currency is not imported before the user confirms one', async ({ page }) => {
  await page.goto(`/#startup_secret=${STARTUP_SECRET}`);
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Activity', exact: true }).click();
  await page.getByRole('link', { name: 'Import' }).click();
  await page.locator('#import-file').setInputFiles({
    name: 'izvod.csv', mimeType: 'text/csv',
    buffer: Buffer.from('Datum;Opis;Isplata;Uplata;Stanje\n15.01.2026;MAXI BEOGRAD;2.350,40;;97.649,60\n', 'utf8'),
  });
  await page.getByRole('button', { name: 'Parse file' }).click();

  const importButton = page.getByRole('button', { name: 'Import 1 selected row' });
  await expect(importButton).toBeDisabled();
  await expect(page.getByLabel('Amount for row 1')).toBeDisabled();
  await page.getByLabel('Currency of this file').selectOption('RSD');
  await page.getByRole('button', { name: 'Use RSD' }).click();
  await expect(importButton).toBeEnabled();
  await expect(page.getByLabel('Currency for row 1')).toHaveValue('RSD');
});
