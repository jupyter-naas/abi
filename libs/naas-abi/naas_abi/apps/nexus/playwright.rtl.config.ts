import path from 'node:path';
import { defineConfig } from '@playwright/test';
import { WEB } from './e2e/sign-in';

/**
 * The right-to-left captures (#2241): e2e/rtl.spec.ts takes the same screens in English and in the
 * mirrored pseudo-language (`ar-XB`), against a running stack (`abi dev up`, a development build:
 * the pseudo-language exists only there). No web server is started: WEB_URL names the web app,
 * NEXUS_API_URL its API. Each screen is compared with the capture of a former run, kept under
 * `test-results/rtl-before/` (git-ignored): take them on the branch the work starts from with
 * `--update-snapshots`, then run again after the change. src/i18n/README.md, "Right to left".
 */

const AUTH_STATE =
  process.env.NEXUS_E2E_STORAGE_STATE || path.join(__dirname, 'test-results', '.auth', 'responsive.json');

const LANGUAGES = ['en', 'ar-XB'] as const;
const SCREENS = [
  { name: 'desktop', width: 1440, height: 900, touch: false },
  { name: 'phone', width: 390, height: 844, touch: true },
] as const;

export default defineConfig({
  testDir: './e2e',
  testMatch: /rtl\.spec\.ts$/,
  outputDir: './test-results/rtl',
  // The former run's captures, by language and screen: `before` is a folder, not a committed baseline.
  snapshotPathTemplate: '{testDir}/../test-results/rtl-before/{projectName}/{arg}{ext}',
  fullyParallel: true,
  workers: Number(process.env.NEXUS_E2E_WORKERS) || 4,
  timeout: 120_000,
  expect: {
    timeout: 30_000,
    // Left to right does not move (D7): more than 0.5 % of a screen changed fails it, with the diff.
    toHaveScreenshot: { maxDiffPixelRatio: 0.005, animations: 'disabled', caret: 'hide' },
  },
  reporter: 'list',
  use: {
    channel: 'chrome',
    baseURL: WEB,
    reducedMotion: 'reduce',
    navigationTimeout: 90_000,
  },
  projects: [
    { name: 'setup', testMatch: /responsive\.setup\.ts$/, metadata: { authState: AUTH_STATE } },
    ...LANGUAGES.flatMap((language) =>
      SCREENS.map(({ name, width, height, touch }) => ({
        name: `${language}-${name}`,
        dependencies: ['setup'],
        metadata: { language },
        use: { viewport: { width, height }, isMobile: touch, hasTouch: touch, storageState: AUTH_STATE },
      })),
    ),
  ],
});
