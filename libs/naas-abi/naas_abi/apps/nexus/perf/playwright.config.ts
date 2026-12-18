import { defineConfig, devices } from '@playwright/test';

/**
 * Page-load measurement (perf/README.md): one browser, one page at a time, against a
 * running stack. No web server is started here: NEXUS_WEB_URL names the one to measure.
 */
export default defineConfig({
  testDir: '.',
  testMatch: 'page-loads.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 15 * 60 * 1000,
  reporter: 'list',
  // Playwright's own artifacts, next to the reports (git-ignored).
  outputDir: './results/playwright',
  use: {
    ...devices['Desktop Chrome'],
    viewport: { width: 1440, height: 900 },
    ignoreHTTPSErrors: process.env.NEXUS_PERF_INSECURE === '1',
    trace: 'off',
    screenshot: 'off',
  },
});
