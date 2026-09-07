import { defineConfig } from '@playwright/test';

// The port must be known before the harness boots so Playwright can poll
// /health for readiness; override with E2E_PORT when it collides locally.
const port = Number(process.env.E2E_PORT || 8931);
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: './e2e',
  // *.e2e.ts (not *.spec.ts) keeps vitest (`npm test`) from picking these up.
  testMatch: '**/*.e2e.ts',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL,
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'node e2e/web-server.mjs',
    url: `${baseURL}/health`,
    timeout: 120_000,
    reuseExistingServer: !process.env.CI,
    env: { E2E_PORT: String(port) },
  },
});
