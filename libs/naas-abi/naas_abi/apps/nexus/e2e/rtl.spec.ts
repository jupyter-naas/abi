import { expect, test, type Page } from '@playwright/test';
import { LANGUAGE_COOKIE } from '../apps/web/src/i18n/config';
import { localeDirection } from '../apps/web/src/i18n/direction';
import { firstWorkspace } from './sign-in';

/**
 * Right-to-left captures (#2241), run by playwright.rtl.config.ts: each screen in English and in the
 * mirrored pseudo-language (`ar-XB`: the English texts, right to left), at a computer's and a phone's
 * size. Each one checks `<html dir>` and is compared with the former run's capture, so a change shows
 * what moved: in English nothing should (D7), mirrored what the area fixed. Read-only: the pages are
 * only opened. An area adds its screens to ROUTES.
 *
 *   pnpm test:rtl --update-snapshots   # on the starting branch: the captures before
 *   pnpm test:rtl                      # after the change: fails on a screen that moved, with its diff
 */

type Route = {
  name: string;
  path: (workspace: string, organization: string) => string;
  desktopOnly?: boolean;
  /** Captured without a session, as a visitor sees it. */
  signedOut?: boolean;
  /** What to do on the page before the capture (open a menu, a popover). */
  act?: (page: Page) => Promise<void>;
};

const openFirstColumnFilter = (page: Page) => page.locator('[data-filter-trigger]').first().click();

const ROUTES: Route[] = [
  { name: 'theme', path: () => '/settings/theme', desktopOnly: true },
  { name: 'home', path: (w) => `/workspace/${w}/home` },
  { name: 'chat', path: (w) => `/workspace/${w}/chat` },
  // A thread with a code block: NEXUS_E2E_CONVERSATION names one of the workspace's conversations.
  ...(process.env.NEXUS_E2E_CONVERSATION
    ? [{ name: 'chat-thread', path: (w: string) => `/workspace/${w}/chat/${process.env.NEXUS_E2E_CONVERSATION}` }]
    : []),
  { name: 'search', path: (w) => `/workspace/${w}/search` },
  { name: 'files', path: (w) => `/workspace/${w}/files` },
  // S4 (#2245): Files, Office, Tasks, Apps, Marketplace and Orchestrations.
  { name: 'documents', path: (w) => `/workspace/${w}/documents` },
  { name: 'sheets', path: (w) => `/workspace/${w}/sheets` },
  { name: 'tasks', path: (w) => `/workspace/${w}/tasks` },
  { name: 'apps', path: (w) => `/workspace/${w}/apps` },
  { name: 'marketplace', path: (w) => `/workspace/${w}/marketplace` },
  { name: 'orchestrations', path: (w) => `/workspace/${w}/orchestrations`, desktopOnly: true },
  { name: 'account', path: () => '/account/profile' },
  { name: 'account-api-keys', path: () => '/account/api-keys', desktopOnly: true },
  { name: 'account-appearance', path: () => '/account/appearance', desktopOnly: true },
  { name: 'login', path: () => '/auth/login', signedOut: true },
  { name: 'workspace-settings', path: (w) => `/workspace/${w}/settings/general`, desktopOnly: true },
  // System, Activity and Analytics (#2249)
  { name: 'system', path: () => '/settings/system', desktopOnly: true },
  { name: 'system-traces', path: () => '/settings/system/traces', desktopOnly: true },
  { name: 'system-orchestrations', path: () => '/settings/system/orchestrations', desktopOnly: true },
  { name: 'data-graph', path: () => '/settings/data/knowledge-graph', desktopOnly: true },
  { name: 'data-objects', path: () => '/settings/data/object-storage', desktopOnly: true },
  { name: 'data-documents', path: () => '/settings/data/documents', desktopOnly: true },
  { name: 'analytics', path: () => '/settings/analytics', desktopOnly: true },
  { name: 'activity-log', path: () => '/settings/activity/log', desktopOnly: true },
  { name: 'activity-requests', path: () => '/settings/activity/requests', desktopOnly: true },
  { name: 'maps', path: (w) => `/workspace/${w}/maps` },
  { name: 'datasets', path: (w) => `/workspace/${w}/datasets` },
  { name: 'vectors', path: (w) => `/workspace/${w}/vectors` },
  { name: 'code', path: (w) => `/workspace/${w}/code` },
  { name: 'graph', path: (w) => `/workspace/${w}/graph/explorer` },
  { name: 'graph-instances', path: (w) => `/workspace/${w}/graph/explorer?tab=instances` },
  { name: 'graph-explore', path: (w) => `/workspace/${w}/graph/explore`, desktopOnly: true },
  { name: 'ontology', path: (w) => `/workspace/${w}/ontology` },
  // S7: Settings, Access and People (#2248).
  { name: 'platform-general', path: () => '/settings/general', desktopOnly: true },
  { name: 'platform-users', path: () => '/settings/users' },
  { name: 'platform-users-filter', path: () => '/settings/users', desktopOnly: true, act: openFirstColumnFilter },
  { name: 'platform-language', path: () => '/settings/language', desktopOnly: true },
  { name: 'org-users', path: (_w, o) => `/organizations/${o}/settings/users`, desktopOnly: true },
  { name: 'policy-editor', path: () => '/settings/access/policies/builtin.admin', desktopOnly: true },
];

const LOADING = '[aria-busy="true"], .animate-pulse, [role="progressbar"]';

let workspace: string | undefined;
let organization: string | undefined;

test.beforeAll(async ({ playwright }, testInfo) => {
  const { id, api } = await firstWorkspace(playwright.request, testInfo);
  workspace = id;
  const organizations = await api.get('/api/organizations');
  organization = organizations.ok() ? ((await organizations.json()) as { id: string }[])[0]?.id : undefined;
  await api.dispose();
});

test.beforeEach(async ({ context, baseURL }, testInfo) => {
  const language = testInfo.project.metadata.language as string;
  await context.addCookies([{ name: LANGUAGE_COOKIE, value: language, url: baseURL! }]);
});

/**
 * Wait until the page is done: no loading indicator, and its text the same for two seconds (a
 * "Loading…" line has no marker, and reads backwards in the pseudo-language). A page that never
 * settles is captured as it is after 30 s.
 */
async function settle(page: Page): Promise<void> {
  const deadline = Date.now() + 30_000;
  let previous = '';
  let stableSince = Date.now();
  while (Date.now() < deadline) {
    const { text, loading } = await page.evaluate(
      (selector) => ({ text: document.body.innerText, loading: !!document.querySelector(selector) }),
      LOADING,
    );
    if (text !== previous || loading) {
      previous = text;
      stableSince = Date.now();
    } else if (Date.now() - stableSince >= 2000) {
      return;
    }
    await page.waitForTimeout(250);
  }
}

for (const route of ROUTES) {
  test(route.name, async ({ page }, testInfo) => {
    test.skip(!!route.desktopOnly && testInfo.project.name.endsWith('phone'), 'a desktop-only screen');
    const language = testInfo.project.metadata.language as string;
    test.skip(route.path.length > 1 && !organization, 'no organization');
    if (route.signedOut) {
      // The sign-in page as a visitor sees it: no session, only the language cookie.
      await page.context().clearCookies();
      await page.context().addCookies([{ name: LANGUAGE_COOKIE, value: language, url: testInfo.project.use.baseURL! }]);
    }
    await page.goto(route.path(workspace!, organization ?? ''), { waitUntil: 'domcontentloaded' });
    if (!route.signedOut) await expect(page).not.toHaveURL(/\/auth\/login|\/idp\//);
    await expect(page.locator('main, header, form').first()).toBeVisible();
    await settle(page);
    if (route.act) {
      await route.act(page);
      await settle(page);
    }
    expect(await page.evaluate(() => document.documentElement.dir), '<html dir>').toBe(localeDirection(language));
    await expect(page).toHaveScreenshot(`${route.name}.png`);
  });
}
