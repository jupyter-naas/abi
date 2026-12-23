import path from 'node:path';
import { defineConfig } from '@playwright/test';
import { BREAKPOINTS } from './apps/web/src/lib/breakpoints';
import { WEB } from './e2e/sign-in';

/**
 * The responsive checks (#2103): e2e/responsive.spec.ts at four screen sizes, against a running
 * stack (`abi dev up`). No web server is started: WEB_URL names the web app, NEXUS_API_URL its
 * API (the web app's origin when unset). AGENTS.md › Testing and verification › Responsive checks.
 */

// The session the `setup` project saves (git-ignored), unless one is given.
export const AUTH_STATE =
  process.env.NEXUS_E2E_STORAGE_STATE || path.join(__dirname, 'test-results', '.auth', 'responsive.json');

// A phone held both ways, a tablet and a computer, as Chrome emulates them: touch makes the
// pointer coarse. The tablet is the app's first tablet width (lib/breakpoints.ts); the phone held
// sideways must stay under its `phoneLandscapeHeight`, or the app takes it for a tablet.
export const SCREENS = [
  { name: 'phone', screen: 'phone', width: 390, height: 844, touch: true },
  { name: 'phone-landscape', screen: 'phone', width: 844, height: 390, touch: true },
  { name: 'tablet', screen: 'tablet', width: BREAKPOINTS.tablet, height: 1024, touch: true },
  { name: 'desktop', screen: 'desktop', width: 1440, height: 900, touch: false },
] as const;
if (SCREENS[1].height > BREAKPOINTS.phoneLandscapeHeight) throw new Error('phone-landscape is a tablet for the app');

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
    reducedMotion: 'reduce',
    navigationTimeout: 90_000,
    screenshot: 'only-on-failure',
    trace: 'on-first-retry',
  },
  projects: [
    { name: 'setup', testMatch: /responsive\.setup\.ts$/, metadata: { authState: AUTH_STATE } },
    ...SCREENS.map(({ name, screen, width, height, touch }) => ({
      name,
      dependencies: ['setup'],
      metadata: { screen },
      use: { viewport: { width, height }, isMobile: touch, hasTouch: touch, storageState: AUTH_STATE },
    })),
  ],
});
