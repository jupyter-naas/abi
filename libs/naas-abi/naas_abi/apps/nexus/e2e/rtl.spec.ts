import { expect, test, type Page } from '@playwright/test';
import { LANGUAGE_COOKIE } from '../apps/web/src/i18n/config';
import { localeDirection } from '../apps/web/src/i18n/direction';
import { firstWorkspace } from './sign-in';

/**
 * Right-to-left captures (#2241), run by playwright.rtl.config.ts: each screen in English,
 * French, Arabic and the mirrored pseudo-language (`ar-XB`: the English texts, right to left), at a
 * computer's, a tablet's and a phone's size. Each one checks `<html dir>` and is compared with the former run's capture, so a change shows
 * what moved: in English nothing should (D7), mirrored what the area fixed. Read-only: the pages are
 * only opened. An area adds its screens to ROUTES.
 *
 *   pnpm test:rtl --update-snapshots   # on the starting branch: the captures before
 *   pnpm test:rtl                      # after the change: fails on a screen that moved, with its diff
 */

type Route = {
  name: string;
  path: (workspace: string, organization: string) => string;
  /** Not on a phone, where the screen has no such control. */
  desktopOnly?: boolean;
  /** Captured without a session, as a visitor sees it. */
  signedOut?: boolean;
  /** What to do on the page before the capture (open a menu, a popover). */
  act?: (page: Page) => Promise<void>;
};

const openFirstColumnFilter = (page: Page) => page.locator('[data-filter-trigger]').first().click();

const ROUTES: Route[] = [
  { name: 'theme', path: () => '/settings/theme' },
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
  { name: 'orchestrations', path: (w) => `/workspace/${w}/orchestrations` },
  { name: 'account', path: () => '/account/profile' },
  { name: 'account-api-keys', path: () => '/account/api-keys' },
  { name: 'account-appearance', path: () => '/account/appearance' },
  { name: 'login', path: () => '/auth/login', signedOut: true },
  { name: 'workspace-settings', path: (w) => `/workspace/${w}/settings/general` },
  // System, Activity and Analytics (#2249)
  { name: 'system', path: () => '/settings/system' },
  { name: 'system-traces', path: () => '/settings/system/traces' },
  { name: 'system-orchestrations', path: () => '/settings/system/orchestrations' },
  { name: 'data-graph', path: () => '/settings/data/knowledge-graph' },
  { name: 'data-objects', path: () => '/settings/data/object-storage' },
  { name: 'data-documents', path: () => '/settings/data/documents' },
  { name: 'analytics', path: () => '/settings/analytics' },
  { name: 'activity-log', path: () => '/settings/activity/log' },
  { name: 'activity-requests', path: () => '/settings/activity/requests' },
  { name: 'maps', path: (w) => `/workspace/${w}/maps` },
  { name: 'datasets', path: (w) => `/workspace/${w}/datasets` },
  { name: 'vectors', path: (w) => `/workspace/${w}/vectors` },
  { name: 'code', path: (w) => `/workspace/${w}/code` },
  { name: 'graph', path: (w) => `/workspace/${w}/graph/explorer` },
  { name: 'graph-instances', path: (w) => `/workspace/${w}/graph/explorer?tab=instances` },
  { name: 'graph-explore', path: (w) => `/workspace/${w}/graph/explore` },
  { name: 'ontology', path: (w) => `/workspace/${w}/ontology` },
  // S7: Settings, Access and People (#2248).
  { name: 'platform-general', path: () => '/settings/general' },
  { name: 'platform-users', path: () => '/settings/users' },
  { name: 'platform-users-filter', path: () => '/settings/users', desktopOnly: true, act: openFirstColumnFilter },
  { name: 'platform-language', path: () => '/settings/language' },
  { name: 'org-users', path: (_w, o) => `/organizations/${o}/settings/users` },
  { name: 'policy-editor', path: () => '/settings/access/policies/builtin.admin' },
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
  // The cookie follows the account's language (src/i18n/locale-sync.tsx), and one account serves
  // every project: its session says the project's language, or the page would go back to English.
  await context.route(/\/api\/auth\/(oidc\/session|me)$/, async (route) => {
    const response = await route.fetch();
    if (!response.ok()) return route.fulfill({ response });
    const body = await response.json();
    const json = body.user ? { ...body, user: { ...body.user, language } } : { ...body, language };
    return route.fulfill({ response, json });
  });
});

// A session asked for again as the test ends is nobody's answer to wait for.
test.afterEach(({ context }) => context.unrouteAll({ behavior: 'ignoreErrors' }));

/**
 * Wait until the page is done: no loading indicator, and its text the same for two seconds (a
 * "Loading…" line has no marker, and reads backwards in the pseudo-language). A page that never
 * settles is captured as it is after 45 s.
 */
async function settle(page: Page): Promise<void> {
  // The answers first: a busy machine can hold a page still for two seconds before its data. A page
  // that polls or streams is never idle.
  let answered = false;
  void page
    .waitForLoadState('networkidle', { timeout: 15_000 })
    .catch(() => undefined)
    .then(() => (answered = true));
  const deadline = Date.now() + 45_000;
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
    } else if (answered && Date.now() - stableSince >= 2000) {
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
      // The sign-in page as a visitor sees it: no session, the browser's language (the
      // pseudo-language: its cookie).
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
    expect(await page.evaluate(() => document.documentElement.dir || 'ltr'), '<html dir>').toBe(localeDirection(language));
    // The development server's own badge is not the page.
    await page.addStyleTag({ content: 'nextjs-portal { display: none !important; }' });
    await expect(page).toHaveScreenshot(`${route.name}.png`);
  });
}
