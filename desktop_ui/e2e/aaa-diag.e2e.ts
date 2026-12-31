import { test, type Page } from '@playwright/test';

// Temporary diagnosis of NJO-182. This branch is never merged.
const USERNAME = 'e2e_activity_user';
const PASSWORD = 'e2e-password-1234';

async function signIn(page: Page) {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill(USERNAME);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('heading', { name: 'Home', level: 1 }).waitFor();
}

for (const mode of ['before', 'after']) {
  test(`diagnosis ${mode}`, async ({ page }) => {
    test.setTimeout(330_000);
    const log: string[] = [];
    const start = Date.now();
    const note = (text: string) => { log.push(`${Date.now() - start} ${text}`); };
    const open = new Map<object, string>();
    page.on('request', (r) => { open.set(r, r.url()); note(`request ${r.url()}`); });
    page.on('requestfinished', (r) => { open.delete(r); note(`finished ${r.url()}`); });
    page.on('requestfailed', (r) => { open.delete(r); note(`failed ${r.failure()?.errorText} ${r.url()}`); });
    page.on('framenavigated', (f) => note(`NAVIGATED ${f.url()}`));
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Network.enable');
    cdp.on('Network.requestWillBeSent', (e) => note(`cdp sent ${e.requestId} loader ${e.loaderId} ${e.request.url}`));
    cdp.on('Network.loadingFinished', (e) => note(`cdp finished ${e.requestId}`));
    cdp.on('Network.loadingFailed', (e) => note(`cdp failed ${e.requestId} ${e.errorText} canceled=${e.canceled}`));
    await signIn(page);
    {
      for (const part of ['goals', 'terms']) {
        await page.route(`**/api/web/v1/plan/savings/${part}`, async (route) => {
          await new Promise((done) => { setTimeout(done, 100); });
          await route.continue();
        });
      }
    }
    let hangs = 0;
    let runs = 0;
    while (Date.now() - start < 150_000 && hangs < 12) {
      runs += 1;
      log.length = 0;
      open.clear();
      // The page that is left sends requests all the time, so that the race is likely.
      const chatter = () => page.evaluate(() => { setInterval(() => { void fetch('/api/web/v1/session').catch(() => {}); }, 2); });
      if (mode === 'before') await page.goto('/');
      await chatter();
      if (mode === 'after') await page.goto('about:blank');
      await page.goto(runs % 2 ? '/plan#progress' : '/settings#ai');
      try {
        await page.waitForLoadState('networkidle', { timeout: 8_000 });
      } catch {
        hangs += 1;
        console.log(`DIAG ${mode} HANG in run ${runs}; open: ${JSON.stringify([...open.values()])}`);
      }
    }
    console.log(`DIAG ${mode} total: ${runs} runs, ${hangs} hangs`);
  });
}
