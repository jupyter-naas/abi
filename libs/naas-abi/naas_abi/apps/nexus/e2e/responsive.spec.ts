import { expect, test, type Page } from '@playwright/test';
import { LIMITS, auditPage, watchConsole } from './responsive-audit';

/**
 * Responsive checks (#2103), kept from the mobile audit of #2114: the key screens at a phone
 * held both ways, a tablet and a computer (playwright.responsive.config.ts), against a running
 * stack signed in as `NEXUS_ADMIN_EMAIL`. Each screen must have:
 *   - on a touch screen, no field under 16 px and no kit control (`touch-target`) under 40 px;
 *   - no control passing the right edge of a header or a toolbar by more than 4 px, and no title
 *     row whose actions squeeze its text to a column under 160 px (a cut title, or a line wrapped
 *     to three or more);
 *   - on a phone, no footer, the bottom bar on a list screen (not on a detail), and the
 *     desktop-only gate on a desktop-only feature, which a tablet and a computer open;
 *   - no console error (responsive-audit.ts allows one, and says why).
 *
 * The workspace is `NEXUS_E2E_WORKSPACE`, else the first one the API lists; the chat and the
 * document are the workspace's first. A screen whose item is missing is skipped. Read-only: the
 * pages are only opened. Run it: AGENTS.md › Testing and verification › Responsive checks.
 *
 * `NEXUS_E2E_LANGUAGE` runs the same screens in another language (#2138, #2186): the person's
 * choice, set as the `nexus-language` cookie. `fr` needs an account that chose French (Account ›
 * Appearance), which the page mirrors in that cookie; `en-XA` is the pseudo-language (development
 * only, any account). Each screen then also checks `<html lang>` and keeps a
 * screenshot, `<language>-<screen>.png`, beside the test's results.
 */

type Screen = 'phone' | 'tablet' | 'desktop';
/** What a phone shows there: a list (with the bottom bar), a detail (without), the gate. */
type PhoneView = 'list' | 'detail' | 'gate' | 'page';
type Targets = { workspace: string; chat?: string; document?: string };
type Route = { name: string; phone: PhoneView; path: (targets: Targets) => string | undefined };

const ws = (targets: Targets, rest = '') => `/workspace/${targets.workspace}${rest}`;

const ROUTES: Route[] = [
  { name: 'chat list', phone: 'list', path: (t) => ws(t, '/chat') },
  { name: 'chat thread', phone: 'detail', path: (t) => t.chat && ws(t, `/chat/${t.chat}`) },
  { name: 'files', phone: 'list', path: (t) => ws(t, '/files') },
  { name: 'search', phone: 'list', path: (t) => ws(t, '/search') },
  { name: 'home', phone: 'list', path: (t) => ws(t, '/home') },
  { name: 'documents list', phone: 'list', path: (t) => ws(t, '/documents') },
  { name: 'document', phone: 'detail', path: (t) => t.document && ws(t, `/documents/${t.document}`) },
  { name: 'orchestrations', phone: 'list', path: (t) => ws(t, '/orchestrations') },
  { name: 'account list', phone: 'page', path: () => '/account' },
  { name: 'account detail', phone: 'page', path: () => '/account/profile' },
  { name: 'desktop-only gate', phone: 'gate', path: (t) => ws(t, '/graph') },
  { name: 'settings gate', phone: 'gate', path: (t) => ws(t, '/settings/general') },
  { name: 'settings list', phone: 'gate', path: (t) => ws(t, '/settings/agents') },
];

const BOTTOM_BAR = 'nav[data-mobile-bottom-nav]';
const FOOTER = '[data-platform-status-footer]';
const GATE = '[data-desktop-only-gate]';
// Loading indicators (the perf spec's): the page is measured once they are gone.
const LOADING = '[aria-busy="true"], .animate-pulse, [role="progressbar"]';

let targets: Targets | undefined;

const LANGUAGE = process.env.NEXUS_E2E_LANGUAGE || '';
const PSEUDO = 'en-XA';
// The language is the person's choice (#2186): its cookie. The browser's language no longer counts
// inside the app. A language Nexus has must also be the signed-in account's own (Account ›
// Appearance), which the page mirrors in that cookie: an account that chose none clears it. The
// pseudo-language is a browser's own and is never mirrored.
test.beforeEach(async ({ context, baseURL }) => {
  if (LANGUAGE) await context.addCookies([{ name: 'nexus-language', value: LANGUAGE, url: baseURL! }]);
});

test.beforeAll(async ({ playwright }, testInfo) => {
  const api = await playwright.request.newContext({
    baseURL: process.env.NEXUS_API_URL || testInfo.project.use.baseURL,
    storageState: testInfo.project.use.storageState,
  });
  const read = async (path: string) => {
    const response = await api.get(path);
    return response.ok() ? response.json() : undefined;
  };
  const workspace =
    process.env.NEXUS_E2E_WORKSPACE || ((await read('/api/workspaces')) as { id: string }[] | undefined)?.[0]?.id;
  if (!workspace) throw new Error('No workspace: set NEXUS_E2E_WORKSPACE, or NEXUS_API_URL to the API the session opens');
  const query = `workspace_id=${encodeURIComponent(workspace)}`;
  const [chats, documents] = (await Promise.all([
    read(`/api/chat/conversations?${query}&limit=1`),
    read(`/api/documents/projects?${query}`),
  ])) as [{ id: string }[] | undefined, { slug: string; archived?: boolean }[] | undefined];
  targets = { workspace, chat: chats?.[0]?.id, document: documents?.find((d) => !d.archived)?.slug };
  await api.dispose();
});

/** Wait for the page to stop loading; a page that keeps a spinner is measured as it is. */
async function settle(page: Page): Promise<void> {
  await page
    .waitForFunction((loading) => !document.querySelector(loading) && !/^\s*(Loading|Chargement|\[Ļóáðíñĝ)/.test(document.body.innerText), LOADING, {
      timeout: 30_000,
      polling: 250,
    })
    .catch(() => {});
  await page.waitForTimeout(800);
}

for (const route of ROUTES) {
  test(route.name, async ({ page }, testInfo) => {
    const screen = testInfo.project.metadata.screen as Screen;
    const path = route.path(targets!);
    test.skip(!path, `the workspace has no item for ${route.name}`);

    const consoleErrors = watchConsole(page);

    await page.goto(path!, { waitUntil: 'domcontentloaded' });
    await expect(page).not.toHaveURL(/\/auth\/login|\/idp\//);
    const gate = page.locator(GATE);
    const bottomBar = page.locator(BOTTOM_BAR);
    // The screen's own frame is there before anything is counted absent.
    const main = page.locator('main, header').first();
    const phoneView = { list: bottomBar, detail: page.locator('[data-mobile-shell]'), gate, page: main };
    await expect(screen === 'phone' ? phoneView[route.phone] : main).toBeVisible();
    await settle(page);

    if (screen === 'phone') {
      await expect.soft(page.locator(FOOTER), 'a phone has no footer').toHaveCount(0);
      if (route.phone === 'detail') await expect.soft(bottomBar, 'a detail has no bottom bar').toHaveCount(0);
    } else if (route.phone === 'gate') {
      await expect.soft(gate, 'a tablet and a computer open desktop-only features').toHaveCount(0);
    }

    const audit = await page.evaluate(auditPage, LIMITS);
    const { fields, targets: controls, bars } = audit.measured;
    testInfo.annotations.push({ type: 'measured', description: `${fields} fields, ${controls} kit controls, ${bars} bars` });
    expect.soft(audit.coarse, 'a touch screen has a coarse pointer').toBe(screen !== 'desktop');
    expect.soft(audit.smallFields, `fields under ${LIMITS.minFieldPx} px`).toEqual([]);
    expect.soft(audit.smallTargets, `kit controls under ${LIMITS.minTargetPx} px`).toEqual([]);
    expect.soft(audit.clipped, 'controls clipped at the right edge of a header or toolbar').toEqual([]);
    expect.soft(audit.squeezed, 'title rows squeezed by their actions').toEqual([]);
    expect.soft(consoleErrors(), 'console errors').toEqual([]);

    if (LANGUAGE) {
      expect.soft(await page.evaluate(() => document.documentElement.lang), '<html lang>').toBe(LANGUAGE);
      await page.screenshot({ path: testInfo.outputPath(`${LANGUAGE}-${route.name.replace(/\W+/g, '-')}.png`) });
    }
  });
}
