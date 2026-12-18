import { mkdirSync, readFileSync, existsSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test';

/**
 * Page loads of each feature's default page and of one detail page per feature
 * (perf/README.md). For each page:
 *   - cold: a new browser context (empty HTTP cache, no app state), `goto`;
 *   - warm: the second visit in the same tab: away to another feature through the
 *     dock, then back through the dock (`rail`) or the browser's Back (`back`).
 * Measured: time to first content (cold: First Contentful Paint; warm: the new URL
 * painted), time to data shown (no API request in flight for QUIET_MS and no loading
 * indicator left), and the number and bytes of API requests.
 *
 * The pages come from scenario.json (`page`, `detail_page`), the session from the
 * cache `nexus_perf.py signin` writes. Read-only: the pages are only opened.
 */

const WEB = (process.env.NEXUS_WEB_URL || '').replace(/\/$/, '');
const API = (process.env.NEXUS_API_URL || '').replace(/\/$/, '');
const HERE = __dirname;
const SCENARIO = process.env.NEXUS_PERF_SCENARIO || path.join(HERE, 'scenario.json');
const SESSIONS = process.env.NEXUS_PERF_SESSIONS || path.join(os.homedir(), '.cache', 'nexus-perf', 'sessions.json');
const OUT = process.env.NEXUS_PERF_OUT || path.join(HERE, 'results');
const ONLY = (process.env.NEXUS_PERF_PAGES || '').split(',').map((s) => s.trim()).filter(Boolean);
const QUIET_MS = Number(process.env.NEXUS_PERF_QUIET_MS || 500);
const SETTLE_TIMEOUT_MS = Number(process.env.NEXUS_PERF_SETTLE_TIMEOUT_MS || 30_000);
// A dev server compiles a route on its first request: open every page once, unmeasured.
const WARMUP = process.env.NEXUS_PERF_WARMUP !== '0';
// Requests that stay open (streams, sockets, long polls) do not hold "data shown" back.
const LONG_LIVED = /\/(events|stream|ws|websocket|sse)(\/|\?|$)/;
const LOADING = '[aria-busy="true"], .animate-pulse, [role="progressbar"]';

type CallSpec = { name: string; path: string; ids?: string };
type FeatureSpec = { page?: string; detail_page?: string; list?: CallSpec[]; weight?: number; rail?: string };
type Scenario = { auth?: boolean; features: Record<string, FeatureSpec> };
type ApiCall = { method: string; path: string; status: number; ms: number; bytes: number };
type Visit = {
  firstContentMs: number | null;
  dataShownMs: number;
  settled: boolean;
  apiRequests: number;
  apiBytes: number;
  slowest: ApiCall | null;
  calls: ApiCall[];
  mode?: string;
};
type PageResult = { feature: string; kind: 'default' | 'detail'; route: string; cold?: Visit; warm?: Visit; error?: string };

const scenario: Scenario = JSON.parse(readFileSync(SCENARIO, 'utf8'));
const results: PageResult[] = [];

function users(): string[] {
  const raw = process.env.NEXUS_PERF_PAGE_USER || process.env.NEXUS_PERF_USERS || '';
  const lines = raw.startsWith('@') ? readFileSync(raw.slice(1), 'utf8').split('\n') : raw.split(',');
  return lines.map((l) => l.trim()).filter((l) => l && !l.startsWith('#'));
}

function sessionCookies(): Array<Record<string, unknown>> {
  if (scenario.auth === false) return [];
  const email = users()[0];
  if (!email) throw new Error('Set NEXUS_PERF_USERS (or NEXUS_PERF_PAGE_USER): the account the pages open as');
  if (!existsSync(SESSIONS)) throw new Error(`No session cache at ${SESSIONS}: run \`nexus_perf.py signin\` first`);
  const store = JSON.parse(readFileSync(SESSIONS, 'utf8'));
  const session = store.sessions?.[email];
  if (!session) throw new Error(`${email} is not signed in: run \`nexus_perf.py signin\``);
  const web = new URL(WEB);
  return [
    ...session.cookies,
    // The web app's own "signed in" flag (lib/auth-session.ts), read by its middleware.
    { name: 'nexus-auth-flag', value: 'true', domain: web.hostname, path: '/', sameSite: 'Lax', expires: -1 },
  ];
}

function fill(template: string, values: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (all, key: string) =>
    key in values ? encodeURIComponent(values[key]) : all,
  );
}

function pickIds(payload: unknown, spec: string): string[] {
  let nodes: unknown[] = [payload];
  for (const part of spec.split('.')) {
    const next: unknown[] = [];
    for (const node of nodes) {
      if (part === '*' && Array.isArray(node)) next.push(...node);
      else if (node && typeof node === 'object' && part in (node as Record<string, unknown>)) {
        next.push((node as Record<string, unknown>)[part]);
      }
    }
    nodes = next;
  }
  return nodes.filter((n) => typeof n === 'string' || typeof n === 'number').map(String).filter(Boolean);
}

async function newContext(browser: Browser): Promise<BrowserContext> {
  const context = await browser.newContext();
  const cookies = sessionCookies();
  if (cookies.length) await context.addCookies(cookies as never);
  return context;
}

async function workspaceId(context: BrowserContext): Promise<string> {
  if (process.env.NEXUS_PERF_WORKSPACE) return process.env.NEXUS_PERF_WORKSPACE;
  if (scenario.auth === false) return '';
  const response = await context.request.get(`${API}/api/workspaces`);
  const body = await response.json();
  const items = Array.isArray(body) ? body : body.items ?? body.workspaces ?? [];
  if (!items.length) throw new Error('The account opens no workspace: set NEXUS_PERF_WORKSPACE');
  return String(items[0].id);
}

/** Record the API traffic of one visit, from `go()` until the page settled. */
async function measure(page: Page, go: () => Promise<void>, cold: boolean): Promise<Visit> {
  const t0 = Date.now();
  const started = new Map<Request, number>();
  const calls: ApiCall[] = [];
  let lastActivity = t0;
  const onRequest = (request: Request) => {
    if (!request.url().startsWith(API)) return;
    started.set(request, Date.now());
    lastActivity = Date.now();
  };
  const onDone = async (request: Request) => {
    const begun = started.get(request);
    if (begun === undefined) return;
    started.delete(request);
    lastActivity = Date.now();
    const response = await request.response().catch(() => null);
    const sizes = await request.sizes().catch(() => ({ responseBodySize: 0 }));
    const url = new URL(request.url());
    calls.push({
      method: request.method(),
      path: url.pathname + url.search,
      status: response?.status() ?? 0,
      ms: Date.now() - begun,
      bytes: sizes.responseBodySize,
    });
  };
  page.on('request', onRequest);
  page.on('requestfinished', onDone);
  page.on('requestfailed', onDone);
  try {
    await go();
    let firstContentMs: number | null = null;
    if (cold) {
      firstContentMs = await page
        .waitForFunction(
          () => {
            const fcp = performance.getEntriesByName('first-contentful-paint')[0];
            return fcp ? performance.timeOrigin + fcp.startTime : null;
          },
          null,
          { timeout: SETTLE_TIMEOUT_MS },
        )
        .then(async (handle) => Number(await handle.jsonValue()) - t0)
        .catch(() => null);
    } else {
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      firstContentMs = Date.now() - t0;
    }
    let settled = false;
    let indicatorsGoneAt = t0;
    while (Date.now() - t0 < SETTLE_TIMEOUT_MS) {
      const now = Date.now();
      const open = [...started.entries()].filter(([req, at]) => !LONG_LIVED.test(req.url()) && now - at < 10_000);
      const loading = await page
        .locator(LOADING)
        .filter({ visible: true })
        .count()
        .catch(() => 0);
      if (loading) indicatorsGoneAt = Date.now();
      if (!open.length && !loading && now - lastActivity >= QUIET_MS) {
        settled = true;
        break;
      }
      await page.waitForTimeout(50);
    }
    // Settled: the data was shown when the last API answer arrived or the last indicator left.
    const shownAt = settled ? Math.max(lastActivity, indicatorsGoneAt) : Date.now();
    const dataShownMs = Math.max(firstContentMs ?? 0, shownAt - t0);
    const slowest = calls.reduce<ApiCall | null>((a, c) => (!a || c.ms > a.ms ? c : a), null);
    return {
      firstContentMs,
      dataShownMs,
      settled,
      apiRequests: calls.length,
      apiBytes: calls.reduce((sum, c) => sum + c.bytes, 0),
      slowest,
      calls,
    };
  } finally {
    page.off('request', onRequest);
    page.off('requestfinished', onDone);
    page.off('requestfailed', onDone);
  }
}

/** The dock's button for a section (aria-label is its label, or "label, badge"). */
async function dockButton(page: Page, label: string) {
  const dock = page.locator('[aria-label="Dock"]');
  const exact = dock.locator(`[aria-label="${label}"], [aria-label^="${label}, "]`).first();
  return (await exact.isVisible().catch(() => false)) ? exact : null;
}

async function settleQuietly(page: Page): Promise<void> {
  await page.waitForLoadState('networkidle', { timeout: SETTLE_TIMEOUT_MS }).catch(() => undefined);
}

async function visitPage(
  browser: Browser,
  feature: string,
  kind: 'default' | 'detail',
  route: string,
  railLabel: string | undefined,
): Promise<PageResult> {
  const result: PageResult = { feature, kind, route };
  const context = await newContext(browser);
  const page = await context.newPage();
  try {
    result.cold = await measure(page, async () => {
      await page.goto(`${WEB}${route}`, { waitUntil: 'commit' });
    }, true);
    if (scenario.auth === false) return result;
    // Away, through the dock, then back: the second visit in the same tab.
    const away = await dockButton(page, feature === 'home' ? 'Search' : 'Home');
    if (!away) throw new Error('No dock on this page: is the session signed in?');
    await away.click();
    await page.waitForURL((url) => url.pathname !== new URL(`${WEB}${route}`).pathname, { timeout: SETTLE_TIMEOUT_MS });
    await settleQuietly(page);
    const back = kind === 'default' && railLabel ? await dockButton(page, railLabel) : null;
    result.warm = await measure(page, async () => {
      if (back) await back.click();
      else await page.goBack({ waitUntil: 'commit' });
      await page.waitForURL((url) => url.pathname === new URL(`${WEB}${route}`).pathname, { timeout: SETTLE_TIMEOUT_MS });
    }, false);
    result.warm.mode = back ? 'rail' : 'back';
  } catch (error) {
    result.error = String(error).split('\n')[0];
  } finally {
    await context.close();
  }
  return result;
}

const RAIL_LABELS: Record<string, string> = {
  home: 'Home',
  search: 'Search',
  apps: 'Apps',
  files: 'Files',
  chat: 'Chat',
  maps: 'Maps',
  ontology: 'Ontology',
  graph: 'Knowledge Graph',
  datasets: 'Datasets',
  slides: 'Slides',
  documents: 'Documents',
  sheets: 'Sheets',
  tasks: 'Tasks',
  orchestrations: 'Orchestrations',
  code: 'Code',
  marketplace: 'Marketplace',
};

const features = Object.entries(scenario.features).filter(
  ([name, spec]) => spec.page && (!ONLY.length || ONLY.includes(name)),
);

test.describe.configure({ mode: 'serial' });

test.beforeAll(() => {
  if (!WEB || !API) throw new Error('Set NEXUS_WEB_URL and NEXUS_API_URL');
});

test('page loads', async ({ browser }) => {
  const probe = await newContext(browser);
  const ws = await workspaceId(probe);
  const pages: Array<{ feature: string; kind: 'default' | 'detail'; route: string; rail?: string }> = [];
  for (const [name, spec] of features) {
    pages.push({ feature: name, kind: 'default', route: fill(spec.page!, { ws }), rail: spec.rail ?? RAIL_LABELS[name] });
    if (!spec.detail_page) continue;
    const source = (spec.list ?? []).find((c) => c.ids);
    if (!source) continue;
    const response = await probe.request.get(`${API}${fill(source.path, { ws })}`).catch(() => null);
    const ids = response?.ok() ? pickIds(await response.json().catch(() => null), source.ids!) : [];
    if (ids.length) pages.push({ feature: name, kind: 'detail', route: fill(spec.detail_page, { ws, id: ids[0] }) });
  }
  if (WARMUP) {
    const page = await probe.newPage();
    for (const p of pages) {
      await page.goto(`${WEB}${p.route}`, { waitUntil: 'load' }).catch(() => undefined);
      await settleQuietly(page);
    }
  }
  await probe.close();
  for (const p of pages) {
    const result = await visitPage(browser, p.feature, p.kind, p.route, p.rail);
    results.push(result);
    console.log(`${p.feature} ${p.kind}: cold ${result.cold?.dataShownMs ?? '-'} ms, warm ${result.warm?.dataShownMs ?? '-'} ms${result.error ? ` (${result.error})` : ''}`);
  }
});

function cell(visit: Visit | undefined, key: 'firstContentMs' | 'dataShownMs'): string {
  if (!visit) return '-';
  const value = visit[key];
  if (value === null) return 'n/a';
  return `${Math.round(value)}${key === 'dataShownMs' && !visit.settled ? '+' : ''}`;
}

function report(rows: PageResult[]): string {
  const lines = [
    `# Nexus page loads, ${new Date().toISOString().slice(0, 16).replace('T', ' ')} UTC`,
    '',
    `- Web \`${WEB}\`, API \`${API}\`; cold = new browser context and \`goto\`; warm = second visit in the same tab (dock, or Back).`,
    `- "Data shown": no API request in flight for ${QUIET_MS} ms and no loading indicator; \`+\` = still loading after ${SETTLE_TIMEOUT_MS} ms.`,
    '',
    '| Page | Route | Cold first content ms | Cold data shown ms | Cold API req | Cold API KB | Warm via | Warm first content ms | Warm data shown ms | Warm API req | Warm API KB | Slowest API call (cold) |',
    '|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---|',
  ];
  for (const r of rows) {
    const slow = r.cold?.slowest ? `\`${r.cold.slowest.path.split('?')[0]}\` ${r.cold.slowest.ms} ms` : '-';
    lines.push(
      `| ${r.feature} (${r.kind}) | \`${r.route}\` | ${cell(r.cold, 'firstContentMs')} | ${cell(r.cold, 'dataShownMs')} | ` +
        `${r.cold?.apiRequests ?? '-'} | ${r.cold ? (r.cold.apiBytes / 1024).toFixed(1) : '-'} | ${r.warm?.mode ?? '-'} | ` +
        `${cell(r.warm, 'firstContentMs')} | ${cell(r.warm, 'dataShownMs')} | ${r.warm?.apiRequests ?? '-'} | ` +
        `${r.warm ? (r.warm.apiBytes / 1024).toFixed(1) : '-'} | ${slow}${r.error ? ` (error: ${r.error})` : ''} |`,
    );
  }
  return lines.join('\n') + '\n';
}

test.afterAll(() => {
  if (!results.length) return;
  mkdirSync(OUT, { recursive: true });
  const stamp = new Date().toISOString().replace(/[-:]/g, '').slice(0, 15);
  writeFileSync(path.join(OUT, `pages-${stamp}.json`), JSON.stringify({ web: WEB, api: API, results }, null, 1));
  const markdown = report(results);
  writeFileSync(path.join(OUT, `pages-${stamp}.md`), markdown);
  console.log(markdown);
});
