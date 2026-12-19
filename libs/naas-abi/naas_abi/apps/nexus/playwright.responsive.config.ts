import path from 'node:path';
import { defineConfig } from '@playwright/test';

/**
 * The responsive checks (#2103): e2e/responsive.spec.ts at four screen sizes, against a running
 * stack (`abi dev up`). No web server is started: WEB_URL names the web app, NEXUS_API_URL its
 * API (the web app's origin when unset). AGENTS.md › Testing and verification › Responsive checks.
 */

const WEB = process.env.WEB_URL || 'http://localhost:3000';
// The session the `setup` project saves (git-ignored), unless one is given.
const AUTH_STATE =
  process.env.NEXUS_E2E_STORAGE_STATE || path.join(__dirname, 'test-results', '.auth', 'responsive.json');
// A phone, a tablet and a computer as Chrome emulates them: touch makes the pointer coarse.
const touch = { isMobile: true, hasTouch: true };

export default defineConfig({
  testDir: './e2e',
  testMatch: /responsive\.spec\.ts$/,
  outputDir: './test-results/responsive',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  // A dev server compiles each route on its first visit: more workers only queue there.
  workers: Number(process.env.NEXUS_E2E_WORKERS) || 4,
  timeout: 120_000,
  expect: { timeout: 30_000 },
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    // The system's Chrome, as the other e2e specs (Playwright's own Chromium is not downloaded).
    channel: 'chrome',
    baseURL: WEB,
    storageState: AUTH_STATE,
    reducedMotion: 'reduce',
    navigationTimeout: 90_000,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'setup', testMatch: /responsive\.setup\.ts$/, metadata: { authState: AUTH_STATE }, use: { storageState: { cookies: [], origins: [] } } },
    {
      name: 'phone',
      dependencies: ['setup'],
      metadata: { screen: 'phone' },
      use: { viewport: { width: 390, height: 844 }, ...touch },
    },
    {
      name: 'phone-landscape',
      dependencies: ['setup'],
      metadata: { screen: 'phone' },
      use: { viewport: { width: 844, height: 390 }, ...touch },
    },
    {
      name: 'tablet',
      dependencies: ['setup'],
      metadata: { screen: 'tablet' },
      use: { viewport: { width: 768, height: 1024 }, ...touch },
    },
    {
      name: 'desktop',
      dependencies: ['setup'],
      metadata: { screen: 'desktop' },
      use: { viewport: { width: 1440, height: 900 } },
    },
  ],
});
