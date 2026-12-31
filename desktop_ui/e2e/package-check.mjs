// The part of tools/package_check.py that runs in the window of the packaged program.
import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { chromium } from '@playwright/test';

const [port, folder] = process.argv.slice(2);
const file = (name) => path.join(folder, name);

/** The program needs some time to start, so ask until its window answers. */
async function openWindow() {
  for (const end = Date.now() + 180_000; ;) {
    try {
      const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
      const page = browser.contexts().flatMap((context) => context.pages()).find((one) => one.url().startsWith('http://127.0.0.1'));
      if (page) return { browser, page };
      await browser.close();
    } catch (error) {
      if (Date.now() > end) throw error;
    }
    if (Date.now() > end) throw new Error('The window of the program did not open.');
    await new Promise((done) => { setTimeout(done, 1000); });
  }
}

const { browser, page } = await openWindow();
page.setDefaultTimeout(60_000);
console.log(`window: ${await page.title()}, ${browser.version()}`);
await page.getByRole('button', { name: 'Create account' }).click();
await page.getByLabel('Your name').fill('Package Check');
await page.getByLabel('Username').fill('package_check');
await page.getByLabel('Email address').fill('package_check@example.test');
await page.getByLabel('Password', { exact: true }).fill('package-check-1234');
await page.getByLabel('Confirm password').fill('package-check-1234');
await page.getByRole('button', { name: 'Create account' }).click();
await page.getByRole('button', { name: 'Finish later' }).click();
await page.getByRole('heading', { name: 'Home', exact: true }).waitFor();

// The same requests as the pages of the app, with the session of the window.
const answers = await page.evaluate(async ({ statement, receipt, descriptions }) => {
  const call = async (url, options) => {
    const response = await fetch(`/api/web/v1${url}`, options);
    if (!response.ok) throw new Error(`${url}: ${response.status} ${await response.text()}`);
    return response;
  };
  const token = (await (await call('/session')).json()).csrf_token;
  const upload = async (url, field, name, type, base64, more = {}) => {
    const form = new FormData();
    const bytes = Uint8Array.from(atob(base64), (letter) => letter.charCodeAt(0));
    form.append(field, new File([bytes], name, { type }));
    for (const [key, value] of Object.entries(more)) form.append(key, value);
    return (await call(url, { method: 'POST', headers: { 'X-CSRF-Token': token }, body: form })).json();
  };
  const result = {
    statement: await upload('/activity/import/parse', 'file', 'statement.pdf', 'application/pdf', statement, { statement_currency: 'RSD' }),
    receipt: await upload('/activity/receipts/analyze', 'image', 'receipt.jpg', 'image/jpeg', receipt),
  };
  for (const [index, description] of descriptions.entries()) {
    await call('/activity/expenses', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': token, 'Idempotency-Key': `package-check-${index}` },
      body: JSON.stringify({ description, amount: index + 1, currency: 'EUR', category: 'Other', date: '2026-12-01' }),
    });
  }
  const workbook = new Uint8Array(await (await call('/data/exports/expenses')).arrayBuffer());
  return { ...result, workbook: btoa(Array.from(workbook, (byte) => String.fromCharCode(byte)).join('')) };
}, {
  statement: readFileSync(file('statement.pdf'), 'base64'),
  receipt: readFileSync(file('receipt.jpg'), 'base64'),
  descriptions: JSON.parse(readFileSync(file('descriptions.json'), 'utf8')),
});
writeFileSync(file('expenses.xlsx'), Buffer.from(answers.workbook, 'base64'));
writeFileSync(file('answers.json'), JSON.stringify({ statement: answers.statement, receipt: answers.receipt }));
await browser.close();
