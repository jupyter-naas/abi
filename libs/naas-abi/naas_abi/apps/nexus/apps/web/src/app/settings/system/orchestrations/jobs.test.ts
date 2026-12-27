// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ltrText } from '@/i18n/bidi';
import { MEDIA } from '@/lib/breakpoints';
import { stubMatchMedia } from '@/lib/testing/match-media';
import { act } from 'react';
import type { Result } from '../data/data-api';
import type { TracesApi } from '../traces/traces-api';
import { TRACE_ID, trace } from '../traces/traces-fixtures';
import { badgeVariant, mount, type Mounted } from '../system-render';
import type { JobsApi } from './jobs-api';
import { INGEST_SCHEMA, job, run, step, workflowJob } from './jobs-fixtures.testkit';
import type { Failure } from '../data/data-api';
import type { JobsOverview, JobView, RunDetail, RunStep, RunSummary } from './jobs-types';
import { JobsTab } from './jobs';
import { nextRunAt } from './jobs-table';

// Toasts go to the app's one stack (ui/toast): the test checks what was announced.
const toast = vi.hoisted(() => Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }));
vi.mock('@/components/ui/toast', () => ({ toast }));

let search = '';
const replace = vi.fn();
const push = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace, push }),
  usePathname: () => '/settings/system/jobs',
  useSearchParams: () => new URLSearchParams(search),
}));

const ok = <T,>(data: T): Promise<Result<T>> => Promise.resolve({ ok: true, data });

function fakeApi() {
  const healthy = job();
  const failing = job({
    key: 'ops.billing/sync',
    module_id: 'ops.billing',
    name: 'sync',
    triggers: [{ kind: 'cron', spec: '0 0 6 * * *', time_zone: 'UTC', summary: 'Every day at 06:00 UTC', next_at: '2026-10-03T06:00:00Z' }],
    last_run: run({ key: 'ops.billing/sync:4', module_id: 'ops.billing', job: 'sync', run_id: 'sync:4', status: 'FAILED', error: 'ValueError: boom' }),
    recent: [run({ key: 'ops.billing/sync:4', module_id: 'ops.billing', job: 'sync', run_id: 'sync:4', status: 'FAILED', error: 'ValueError: boom' })],
  });
  const overview: JobsOverview = { project: 'zen', jobs: [healthy, failing], sources: {} };
  const details: Record<string, RunDetail> = {
    'ops.billing/sync:4': {
      ...failing.recent[0],
      trace_id: TRACE_ID,
      payload: { full: true },
      result: null,
      logs: ['fetching', 'boom'],
      trace_url: `http://jaeger/trace/${TRACE_ID}`,
      workflow: null,
    },
  };
  const api: JobsApi = {
    overview: vi.fn(() => ok(overview)),
    runs: vi.fn(() => ok({ runs: [healthy.recent[0], failing.recent[0]], next: null })),
    run: vi.fn((moduleId: string, runId: string) => {
      const found = details[`${moduleId}/${runId}`];
      return found ? ok(found) : Promise.resolve({ ok: false as const, status: 404, reason: 'not found' });
    }),
    trigger: vi.fn((moduleId: string, name: string) => ok({ run_id: `${name}:9`, key: `${moduleId}/${name}:9` })),
    cancel: vi.fn(() => ok({ ok: true })),
    failures: vi.fn(() => ok({ since: '', count: 0, more: false, runs: [] })),
  };
  return { api, details };
}

let mounted: Mounted | null = null;
beforeEach(() => {
  // Most tests look at the Jobs tab; the page itself opens on the Overview (#1706).
  search = 'view=jobs';
  replace.mockClear();
  push.mockClear();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

const q = (selector: string) => document.querySelector(selector);
const text = () => document.body.textContent ?? '';
const button = (label: string, root: ParentNode = document) =>
  ([...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === label) as HTMLButtonElement | undefined) ?? null;

const tracesApi: TracesApi = {
  services: vi.fn(),
  operations: vi.fn(),
  search: vi.fn(),
  trace: vi.fn(() => Promise.resolve({ ok: true as const, data: trace() })),
};

async function open(api: JobsApi) {
  mounted = await mount(JobsTab, { api, tracesApi });
  await mounted.flush();
  await mounted.flush();
}

describe('JobsTab', () => {
  it('titles the page with one count and no summary band, project badge or Refresh', async () => {
    const { api } = fakeApi();
    mounted = await mount(JobsTab, { api, tracesApi, title: 'Orchestrations', description: 'Jobs and workflows' });
    await mounted.flush();
    await mounted.flush();

    expect(q('h2')?.textContent).toBe('Orchestrations · Jobs');
    expect(text()).toContain('2 orchestrations');
    expect(text()).not.toContain('zen');
    expect(q('[aria-label="Refresh"]')).toBeNull();
    expect(q('.data-crumbs')).toBeNull();
  });

  it('does not ask for the overview again until the last one answered, and aborts it on close', async () => {
    vi.useFakeTimers();
    try {
      const { api } = fakeApi();
      const signals: AbortSignal[] = [];
      let answer: (value: Result<JobsOverview>) => void = () => undefined;
      api.overview = vi.fn((signal?: AbortSignal) => {
        if (signal) signals.push(signal);
        return new Promise<Result<JobsOverview>>((resolve) => {
          answer = resolve;
        });
      });
      mounted = await mount(JobsTab, { api, tracesApi });

      await act(async () => void (await vi.advanceTimersByTimeAsync(60_000)));
      expect(api.overview).toHaveBeenCalledTimes(1);

      await act(async () => answer({ ok: true, data: { project: 'zen', jobs: [], sources: {} } }));
      await act(async () => void (await vi.advanceTimersByTimeAsync(5000)));
      expect(api.overview).toHaveBeenCalledTimes(2);

      await mounted.unmount();
      mounted = null;
      expect(signals[1].aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('lists jobs with schedules, the most recently run first, with its date', async () => {
    const { api } = fakeApi();
    await open(api);

    const rows = [...document.querySelectorAll('[data-job]')].map((r) => r.getAttribute('data-job'));
    const lastRuns = rows.map((key) => q(`[data-job="${key}"] .jobs-last-run`)?.getAttribute('title') ?? '');
    expect(lastRuns.map((t) => Date.parse(t) || 0)).toEqual([...lastRuns.map((t) => Date.parse(t) || 0)].sort((a, b) => b - a));
    expect(rows.sort()).toEqual(['ops.billing/sync', 'ops.reports/digest']);
    const heads = [...document.querySelectorAll('table[aria-label="Orchestrations"] thead th')].map((th) => th.textContent);
    expect(heads).toContain('Last run');
    expect(text()).toContain('Every day at 06:00 UTC');
    expect(text()).toContain('Every 10 minutes');
    // No Module nor Status column; its failed run shows in its recent runs.
    const columns = [...document.querySelectorAll('table[aria-label="Orchestrations"] thead th')].map((th) => th.textContent);
    expect(columns).not.toContain('Module');
    expect(columns).not.toContain('Status');
    // Schedules/Sensors: what starts it on its own, in words (its spec on hover).
    expect(columns).toContain('Schedules/Sensors');
    expect(columns).not.toContain('Type');
    expect(q('[data-job="ops.reports/digest"] [data-triggers]')?.textContent).toBe('Every 10 minutes');
    // Next run: an automation's next tick, as a date and time.
    expect(columns).toContain('Next run');
    expect(q('[data-job="ops.reports/digest"] [data-next-run]')?.textContent).toMatch(/\d{2}:\d{2}/);
    expect(q('[data-job="ops.billing/sync"] .jobs-strip-failed')).not.toBeNull();
    // The Type says how it starts, without a countdown.
    expect(q('[data-job="ops.billing/sync"]')?.textContent).not.toMatch(/\bin \d|due now/);
    // Idle says nothing.
    expect(q('[data-job="ops.reports/digest"]')?.textContent).not.toContain('idle');
  });

  it('narrows the table with the module and type pickers, kept in the URL', async () => {
    const { api } = fakeApi();
    await open(api);
    const rows = () => [...document.querySelectorAll('[data-job]')].map((r) => r.getAttribute('data-job'));

    await mounted!.select(q('select[aria-label="Module"]'), 'ops.billing');
    expect(rows()).toEqual(['ops.billing/sync']);
    expect(text()).toContain('1 of 2 orchestrations');
    expect(replace).toHaveBeenLastCalledWith(expect.stringContaining('module=ops.billing'), expect.anything());

    await mounted!.select(q('select[aria-label="Module"]'), '');
    await mounted!.select(q('select[aria-label="Type"]'), 'manual');
    expect(rows()).toEqual([]);
    expect(text()).toContain('No orchestrations match');
    await mounted!.select(q('select[aria-label="Type"]'), 'automation');
    expect(rows()).toHaveLength(2);
  });

  it('reads the runs of the frame from its end, with the module picked', async () => {
    search = 'view=runs&module=ops.billing&type=automation';
    const { api } = fakeApi();
    await open(api);

    const [filters] = (api.runs as ReturnType<typeof vi.fn>).mock.calls.at(-1) ?? [];
    expect(filters).toMatchObject({ module: 'ops.billing', limit: 200 });
    expect(Date.parse(filters.before)).toBeGreaterThan(Date.now());
  });

  it('opens a job with its triggers, health and runs', async () => {
    const { api } = fakeApi();
    await open(api);
    // The table shows the name alone: the description is the page's.
    expect(q('[data-job="ops.reports/digest"]')?.textContent).not.toContain('Counts runs.');

    await mounted!.click(q('[data-job="ops.billing/sync"]'));
    await mounted!.flush();

    expect(q('.job-detail')?.textContent).toContain('0 0 6 * * *');
    expect(q('.job-detail')?.textContent).toContain('ValueError');
    expect(api.runs).toHaveBeenLastCalledWith(expect.objectContaining({ module: 'ops.billing', job: 'sync' }), expect.any(AbortSignal));
    // The module on its line, the description below it (not after it).
    expect(q('[data-job-module]')?.textContent).toBe('ops.billing');
    expect(q('[data-job-description]')?.textContent).toBe('Counts runs.');
    expect(q('[data-job-module]')?.textContent).not.toContain('·');
  });

  it('opens a run from the strip with its timeline, error, logs, payload and trace', async () => {
    const { api } = fakeApi();
    await open(api);

    await mounted!.click(q('[aria-label="Failed run sync:4"]'));
    await mounted!.flush();

    const panel = () => q('[aria-label="Selected run"]');
    expect(panel()?.textContent).toContain('Triggered');
    expect(panel()?.textContent).toContain('ValueError: boom');
    expect(panel()?.textContent).toContain('boom');
    await mounted!.click(button('Payload', panel() ?? document));
    expect(panel()?.textContent).toContain('full');
    await mounted!.click(button('Trace', panel() ?? document));
    await mounted!.flush();
    expect(tracesApi.trace).toHaveBeenCalledWith(TRACE_ID);
    expect(panel()?.querySelectorAll('[role="treeitem"]')).toHaveLength(4);
    expect(panel()?.querySelector('.trace-header a')?.getAttribute('href')).toBe(`http://jaeger/trace/${TRACE_ID}`);
    await mounted!.click(button('Open in Traces', panel() ?? document));
    expect(push).toHaveBeenCalledWith(`/settings/system/traces?trace=${TRACE_ID}`);
  });

  it('runs a job now and follows the run from queued to started', async () => {
    const { api, details } = fakeApi();
    await open(api);

    await mounted!.click(q('[aria-label="Run digest now"]'));
    await mounted!.click(button('Run', q('[role="dialog"]') ?? document));
    await mounted!.flush();

    expect(api.trigger).toHaveBeenCalledWith('ops.reports', 'digest', {});
    expect(q('[aria-label="Selected run"]')?.textContent).toContain('Queued');
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Started digest' }));

    details['ops.reports/digest:9'] = {
      ...run({ key: 'ops.reports/digest:9', run_id: 'digest:9', status: 'RUNNING', finished_at: null, duration_ms: null }),
      payload: {},
      result: null,
      logs: [],
      trace_url: null,
      workflow: null,
    };
    await new Promise((r) => setTimeout(r, 1700));
    await mounted!.flush();
    expect(q('[aria-label="Selected run"]')?.textContent).toContain('Running');
  });

  it('shows on the Overview the figures, the timeline, what runs next and the last runs', async () => {
    search = 'view=overview';
    const { api } = fakeApi();
    const recent = new Date(Date.now() - 60_000).toISOString();
    api.runs = vi.fn(() =>
      ok({ runs: [{ ...job().recent[0], fired_at: recent, started_at: recent, finished_at: recent }], next: null }),
    );
    mounted = await mount(JobsTab, { api, tracesApi, pickers: false, dashboard: true });
    await mounted.flush();
    await mounted.flush();

    const overview = q('[data-overview]') as HTMLElement;
    const order = ['[aria-label="Runs frame"]', '[aria-label="Figures"]', '[aria-label="Timeline"]', '[data-last-runs]', '[data-up-next]'];
    const found = order.map((s) => overview.querySelector(s));
    expect(found.every(Boolean)).toBe(true);
    // In that order on the page.
    for (let i = 1; i < found.length; i++) {
      expect(found[i - 1]!.compareDocumentPosition(found[i]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(q('[data-up-next]')?.textContent).toContain('Up next');
    const labels = [...overview.querySelectorAll('[aria-label="Figures"] p.uppercase')].map((n) => n.textContent);
    expect(labels).toEqual(['Succeeded', 'Failing', 'Success rate', 'Run time']);
    expect(overview.querySelector('[aria-label="Figures"]')?.textContent).not.toContain('Next run');
    expect(overview.querySelector('[aria-label="Figures"]')?.textContent).toContain('in the last 24 h');
    expect(q('[data-last-runs] [data-last-run]')).not.toBeNull();
    expect(q('table[aria-label="Runs"]')).toBeNull();
  });

  it("lists on the Runs tab the last 7 days, whatever the Overview's frame", async () => {
    const { api } = fakeApi();
    const ago = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
    const at = (h: number) => ({ fired_at: ago(h), started_at: ago(h), finished_at: ago(h) });
    api.runs = vi.fn(() =>
      ok({
        runs: [
          { ...job().recent[0], key: 'ops.reports/digest:9', run_id: 'digest:9', ...at(2) },
          { ...job().recent[0], key: 'ops.reports/digest:8', run_id: 'digest:8', ...at(72) },
          { ...job().recent[0], key: 'ops.reports/digest:1', run_id: 'digest:1', ...at(8 * 24) },
        ],
        next: null,
      }),
    );
    search = 'view=runs';
    await open(api);
    await mounted!.flush();

    const listed = () => [...document.querySelectorAll('[data-run]')].map((r) => r.getAttribute('data-run'));
    expect(listed()).toEqual(['ops.reports/digest:9', 'ops.reports/digest:8']);
    expect(text()).toContain('last 7 days');
    // Each name wears its orchestration's icon, as in Jobs.
    expect(q('[data-run="ops.reports/digest:9"] [data-run-icon] svg')).not.toBeNull();

    await mounted!.click(button('Overview'));
    await mounted!.flush();
    // The Overview's 24 h frame keeps the newest alone.
    expect([...document.querySelectorAll('[data-last-run]')].map((r) => r.getAttribute('data-last-run'))).toEqual(['ops.reports/digest:9']);
  });

  it('draws the ticks that had nothing to do on the timeline alone, in light grey', async () => {
    const { api } = fakeApi();
    const ago = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
    const at = (h: number) => ({ fired_at: ago(h), started_at: ago(h), finished_at: ago(h) });
    api.runs = vi.fn(() =>
      ok({
        runs: [
          { ...job().recent[0], key: 'ops.reports/digest:9', run_id: 'digest:9', ...at(1) },
          { ...job().recent[0], key: 'ops.reports/digest:8', run_id: 'digest:8', status: 'SKIPPED', ...at(2) },
        ],
        next: null,
      }),
    );
    search = 'view=overview';
    await open(api);
    await mounted!.flush();

    expect(api.runs).toHaveBeenLastCalledWith(expect.objectContaining({ includeSkipped: true }), expect.any(AbortSignal));
    expect(q('[data-gantt-run="ops.reports/digest:8"]')?.className).toContain('jobs-strip-skipped');
    expect([...document.querySelectorAll('[data-last-run]')].map((r) => r.getAttribute('data-last-run'))).toEqual(['ops.reports/digest:9']);

    await mounted!.click(button('Runs'));
    await mounted!.flush();
    expect([...document.querySelectorAll('[data-run]')].map((r) => r.getAttribute('data-run'))).toEqual(['ops.reports/digest:9']);
  });

  it('opens on the Overview when the URL names no tab (#1706)', async () => {
    search = '';
    const { api } = fakeApi();
    await open(api);
    const selected = document.querySelector('[role="tablist"][aria-label="Orchestrations views"] [aria-selected="true"]');
    expect(selected?.textContent).toBe('Overview');
    expect(q('[data-overview]')).not.toBeNull();
  });

  it('puts the title, naming the page and its tab, above the tabs (#2322)', async () => {
    search = '';
    const { api } = fakeApi();
    await open(api);
    const title = q('h2') as HTMLElement;
    const tabs = q('[role="tablist"][aria-label="Orchestrations views"]') as HTMLElement;
    expect(title.textContent).toBe('Orchestrations · Overview');
    expect(title.compareDocumentPosition(tabs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('has no Export on a phone, and the tab alone as its title (#2322)', async () => {
    const { api } = fakeApi();
    await open(api);
    expect(button('Export')).not.toBeNull();
    await mounted?.unmount();

    stubMatchMedia([MEDIA.mobile]);
    await open(api);
    expect(button('Export')).toBeNull();
    expect(q('h2')?.textContent).toBe('Jobs');
    expect(q('[data-job="ops.billing/sync"]')).not.toBeNull();
  });

  it('turns Run into Stop while an orchestration runs, and stops it once confirmed', async () => {
    const { api } = fakeApi();
    const running = run({ key: 'ops.reports/digest:7', run_id: 'digest:7', status: 'RUNNING' });
    const busy = job({ recent: [running], last_run: running });
    api.overview = vi.fn(() => ok({ project: 'zen', jobs: [busy], sources: {} }));
    await open(api);

    const row = q('[data-job="ops.reports/digest"]') as HTMLElement;
    expect(button('Run', row)).toBeNull();
    await mounted!.click(q('[data-stop="ops.reports/digest"]') as HTMLButtonElement);
    await mounted!.click(button('Cancel run', q('[role="dialog"]') ?? document));
    expect(api.cancel).toHaveBeenCalledWith('ops.reports', 'digest:7');
  });

  it('cancels a running run', async () => {
    const { api, details } = fakeApi();
    details['ops.billing/sync:4'] = { ...details['ops.billing/sync:4'], status: 'RUNNING', finished_at: null, duration_ms: null };
    search = 'run=ops.billing%2Fsync%3A4';
    await open(api);

    await mounted!.click(button('Cancel', q('[aria-label="Selected run"]') ?? document));
    await mounted!.click(button('Cancel run', q('[role="dialog"]') ?? document));
    await mounted!.flush();

    expect(api.cancel).toHaveBeenCalledWith('ops.billing', 'sync:4');
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: expect.stringContaining('Cancellation sent') }));
  });

  it('lists the runs of the frame as a table that searches, sorts and filters, the status last', async () => {
    const { api } = fakeApi();
    const recent = new Date(Date.now() - 60_000).toISOString();
    const fresh = (r: RunSummary) => ({ ...r, fired_at: recent, started_at: recent, finished_at: recent });
    api.runs = vi.fn(() =>
      ok({ runs: [fresh(job().recent[0]), fresh(run({ key: 'ops.billing/sync:4', module_id: 'ops.billing', job: 'sync', run_id: 'sync:4', status: 'FAILED' }))], next: null }),
    );
    await open(api);

    await mounted!.click(button('Runs'));
    await mounted!.flush();
    await mounted!.flush();
    expect(document.querySelectorAll('[data-run]')).toHaveLength(2);
    expect(q('select[aria-label="Status"]')).toBeNull();
    const heads = [...document.querySelectorAll('table[aria-label="Runs"] thead th')].map((th) => th.textContent);
    expect(heads[heads.length - 1]).toBe('Status');
    // No Module nor Run id; the trigger is the run's Type, in words; Started a date and time.
    expect(heads).toEqual(['Orchestration', 'Type', 'Started', 'Duration', 'Attempt', 'Status']);
    // A narrow screen scrolls it sideways, the hidden end faded, the name column staying put.
    const runsTable = q('table[aria-label="Runs"]');
    expect(runsTable?.classList.contains('runs-table-by-job')).toBe(true);
    expect(runsTable?.parentElement?.className).toContain('scroll-fade scroll-fade-end');
    // The title's badge counts the rows the table shows.
    expect(q('h2')?.parentElement?.textContent).toContain('2 runs');
    const row = q('[data-run="ops.billing/sync:4"]') as HTMLElement;
    expect(row.querySelector('td:nth-child(2) svg')).toBeNull();
    expect(row.querySelector('.runs-when')?.textContent).toMatch(/\d{2}:\d{2}/);
    // Title, subtitle, search and table alone: the frame's bar and timeline are the Overview's.
    expect(q('[role="toolbar"][aria-label="Runs frame"]')).toBeNull();
    expect(q('[aria-label="Timeline"]')).toBeNull();
    expect(q('[aria-label="Figures"]')).toBeNull();
    await mounted!.type(q('input[placeholder="Search runs..."]'), 'sync');
    expect([...document.querySelectorAll('[data-run]')].map((r) => r.getAttribute('data-run'))).toEqual(['ops.billing/sync:4']);
  });
});


describe('JobsTab failure notification', () => {
  it('lists runs that failed since the admin last looked, and marks them seen', async () => {
    const { api } = fakeApi();
    const onFailuresSeen = vi.fn();
    const failed = run({ key: 'ops.billing/sync:4', module_id: 'ops.billing', job: 'sync', run_id: 'sync:4', status: 'FAILED' });
    mounted = await mount(JobsTab, {
      api,
      tracesApi,
      failures: { since: '2026-10-01T09:00:00+00:00', count: 2, more: false, runs: [failed, failed] },
      onFailuresSeen,
    });
    await mounted.flush();

    const banner = document.querySelector('[data-failures]');
    expect(banner?.textContent).toContain('2 runs failed');
    expect(banner?.textContent).toContain('sync');

    // One action: it shows them, and that marks them seen.
    expect(button('Mark as seen', banner ?? document)).toBeNull();
    await mounted.click(button('Show 2 failed runs', banner ?? document));
    expect(api.runs).toHaveBeenLastCalledWith(expect.objectContaining({ statuses: ['FAILED', 'TIMED_OUT'] }), expect.any(AbortSignal));
    expect(onFailuresSeen).toHaveBeenCalled();
  });

  it('shows no banner without failures', async () => {
    const { api } = fakeApi();
    mounted = await mount(JobsTab, { api, tracesApi, failures: { since: '', count: 0, more: false, runs: [] } });
    await mounted.flush();

    expect(document.querySelector('[data-failures]')).toBeNull();
  });
});


// --- workflows -------------------------------------------------------------------------

const FLOW_RUN = run({ key: 'ops.flows/ingest:5', module_id: 'ops.flows', job: 'ingest', run_id: 'ingest:5' });

function flowsApi(options: { jobs?: JobView[]; steps?: RunStep[]; result?: unknown; refuse?: Failure } = {}) {
  const jobs = options.jobs ?? [job(), workflowJob()];
  const steps = options.steps ?? [
    step({ key: 'fetch', attempt: 2 }),
    step({
      key: 'map[0]',
      kind: 'call',
      child: { module_id: 'ops.flows', workflow: 'map_item', run_id: 'map_item:1', key: 'ops.flows/map_item:1' },
    }),
    step({ key: 'map[1]', kind: 'call', status: 'FAILED', error: 'ChildRunFailed: map_item:2 FAILED', child: null }),
  ];
  const details: Record<string, RunDetail> = {
    [FLOW_RUN.key]: {
      ...FLOW_RUN,
      payload: { filter: 'news' },
      result: options.result ?? { count: 2 },
      logs: [],
      trace_url: null,
      workflow: { steps, truncated: false },
    },
    'ops.flows/map_item:1': {
      ...run({ key: 'ops.flows/map_item:1', module_id: 'ops.flows', job: 'map_item', run_id: 'map_item:1' }),
      payload: {},
      result: { ok: true },
      logs: [],
      trace_url: null,
      workflow: { steps: [], truncated: false },
    },
  };
  const overview: JobsOverview = { project: 'zen', jobs, sources: {} };
  const api: JobsApi = {
    overview: vi.fn(() => ok(overview)),
    runs: vi.fn(() => ok({ runs: [FLOW_RUN], next: null })),
    run: vi.fn((moduleId: string, runId: string) => {
      const found = details[`${moduleId}/${runId}`];
      return found ? ok(found) : Promise.resolve({ ok: false as const, status: 404, reason: 'not found' });
    }),
    trigger: vi.fn((moduleId: string, name: string) =>
      options.refuse ? Promise.resolve(options.refuse) : ok({ run_id: `${name}:9`, key: `${moduleId}/${name}:9` }),
    ),
    cancel: vi.fn(() => ok({ ok: true })),
    failures: vi.fn(() => ok({ since: '', count: 0, more: false, runs: [] })),
  };
  return { api, details };
}

const dialog = () => q('[role="dialog"]') as HTMLElement;
const field = (label: string) => dialog().querySelector(`[aria-label="${label}"]`);

describe('JobsTab workflows', () => {
  it('shows what each one is as a neutral badge, never a success tone', async () => {
    const { api } = flowsApi({ jobs: [job(), workflowJob(), workflowJob({ key: 'ops.flows/pipeline.sales', name: 'pipeline.sales' })] });
    await open(api);

    // Orchestration, Kind, Type...: Module and Status are not columns.
    const kind = (key: string) => q(`[data-job="${key}"] td:nth-child(2) span span`);
    expect(kind('ops.flows/ingest')?.textContent).toBe('workflow');
    expect(badgeVariant(kind('ops.flows/ingest'))).toBe('neutral');
    expect(kind('ops.flows/pipeline.sales')?.textContent).toBe('pipeline');
    expect(kind('ops.reports/digest')?.textContent).toBe('orchestration');
    // A job started by hand, or a paused automation, never ticks: its Next run is empty.
    expect(nextRunAt(job({ triggers: [] }))).toBeNull();
    expect(nextRunAt(job({ paused: true }))).toBeNull();
    expect(nextRunAt(job())).not.toBeNull();
  });

  it('launches a workflow from a form made of its input schema', async () => {
    const { api } = flowsApi();
    await open(api);

    await mounted!.click(q('[aria-label="Run ingest now"]'));
    expect(dialog().textContent).toContain('durable run');
    // Defaults come from the schema; the required field is marked.
    expect((field('Limit') as HTMLInputElement).value).toBe('10');
    expect((field('Dry run') as HTMLInputElement).checked).toBe(false);
    expect((field('Mode') as HTMLSelectElement).value).toBe('fast');
    expect(dialog().textContent).toContain('Keyword to search for');
    expect(dialog().querySelector('[data-field="/filter"]')?.textContent).toContain('*');

    await mounted!.type(field('Filter'), 'news');
    await mounted!.type(field('Limit'), '25');
    await mounted!.click(field('Dry run'));
    await mounted!.click(button('Add tags', dialog()));
    await mounted!.type(field('Tags 1'), 'news');
    await mounted!.type(field('Days'), '7');
    await mounted!.click(button('Run', dialog()));
    await mounted!.flush();

    expect(api.trigger).toHaveBeenCalledWith('ops.flows', 'ingest', {
      filter: 'news',
      limit: 25,
      dry_run: true,
      mode: 'fast',
      tags: ['news'],
      window: { days: 7 },
    });
    expect(q('[aria-label="Selected run"]')?.textContent).toContain('Queued');
  });

  it('checks the input before sending and shows what to fix', async () => {
    const { api } = flowsApi();
    await open(api);
    await mounted!.click(q('[aria-label="Run ingest now"]'));

    // Nothing is shown before an attempt.
    expect(dialog().querySelector('.data-field-error')).toBeNull();
    await mounted!.type(field('Limit'), '0');
    await mounted!.click(button('Run', dialog()));
    await mounted!.flush();

    expect(api.trigger).not.toHaveBeenCalled();
    expect(dialog().querySelector('[data-field="/filter"]')?.textContent).toContain('Required.');
    expect(dialog().querySelector('[data-field="/limit"]')?.textContent).toContain('At least 1.');

    await mounted!.type(field('Limit'), '2.5x');
    expect(dialog().querySelector('[data-field="/limit"]')?.textContent).toContain('Enter a number.');
    await mounted!.type(field('Limit'), '3');
    await mounted!.type(field('Filter'), 'news');
    expect(dialog().querySelector('.data-field-error')).toBeNull();
    await mounted!.click(button('Run', dialog()));
    await mounted!.flush();
    expect(api.trigger).toHaveBeenCalledTimes(1);
  });

  it('shows the faults the API refused the input for, under their fields', async () => {
    const refuse: Failure = {
      ok: false,
      status: 422,
      reason: "The input does not match the workflow's input schema",
      errors: [{ path: '/filter', message: "'x' is not allowed here" }],
    };
    const { api } = flowsApi({ refuse });
    await open(api);
    await mounted!.click(q('[aria-label="Run ingest now"]'));
    await mounted!.type(field('Filter'), 'x');

    await mounted!.click(button('Run', dialog()));
    await mounted!.flush();

    expect(api.trigger).toHaveBeenCalledTimes(1);
    expect(dialog().textContent).toContain("The input does not match the workflow's input schema");
    expect(dialog().querySelector('[data-field="/filter"]')?.textContent).toContain("'x' is not allowed here");

    await mounted!.type(field('Filter'), 'xy'); // an edit clears the refusal
    expect(dialog().textContent).not.toContain("is not allowed here");
  });

  it('goes between the form and the JSON it stands for', async () => {
    const { api } = flowsApi();
    await open(api);
    await mounted!.click(q('[aria-label="Run ingest now"]'));
    await mounted!.type(field('Filter'), 'news');

    await mounted!.click(button('JSON', dialog()));
    expect(dialog().querySelector('.sf')).toBeNull();
    expect(button('Form', dialog())?.getAttribute('aria-selected')).toBe('false');

    await mounted!.click(button('Form', dialog()));
    expect((field('Filter') as HTMLInputElement).value).toBe('news');
  });

  it('falls back to the JSON editor when the schema has no form, and still checks it', async () => {
    const union = workflowJob({
      key: 'ops.flows/union',
      name: 'union',
      input_schema: {
        type: 'object',
        properties: { target: { anyOf: [{ type: 'string' }, { type: 'integer' }] } },
        required: ['target'],
      },
    });
    const { api } = flowsApi({ jobs: [union] });
    await open(api);

    await mounted!.click(q('[aria-label="Run union now"]'));

    expect(dialog().textContent).toContain('no generated form');
    expect(dialog().querySelector('[aria-label="Input editor"]')).toBeNull();
    expect(dialog().querySelector('.sf')).toBeNull();
    await mounted!.click(button('Run', dialog())); // the default {} lacks the required target
    await mounted!.flush();
    expect(api.trigger).not.toHaveBeenCalled();
    expect(dialog().querySelector('[aria-label="Problems with the input"]')?.textContent).toContain('target');
  });

  it('keeps the plain trigger dialog for a job: payload editor, no form', async () => {
    const { api } = flowsApi();
    await open(api);

    await mounted!.click(q('[aria-label="Run digest now"]'));

    expect(dialog().textContent).toContain('ctx.payload');
    expect(dialog().querySelector('[aria-label="Input editor"]')).toBeNull();
    await mounted!.click(button('Run', dialog()));
    await mounted!.flush();
    expect(api.trigger).toHaveBeenCalledWith('ops.reports', 'digest', {});
  });

  it('re-runs a workflow with the earlier input in the form', async () => {
    const { api } = flowsApi();
    search = 'run=ops.flows%2Fingest%3A5';
    await open(api);

    await mounted!.click(button('Re-run', q('[aria-label="Selected run"]') as HTMLElement));

    expect(dialog().textContent).toContain('Run ingest again');
    expect((field('Filter') as HTMLInputElement).value).toBe('news');
  });

  it('shows a workflow run as a step timeline with attempts, errors and links to child runs', async () => {
    const { api } = flowsApi();
    search = 'run=ops.flows%2Fingest%3A5';
    await open(api);

    const panel = () => q('[aria-label="Selected run"]') as HTMLElement;
    expect([...panel().querySelectorAll('[data-step]')].map((r) => r.getAttribute('data-step'))).toEqual([
      'fetch',
      'map[0]',
      'map[1]',
    ]);
    expect(button('Steps3', panel())).not.toBeNull();
    expect(panel().querySelector('[data-step="fetch"]')?.textContent).toContain('attempt 2');
    expect(panel().querySelector('[data-step="fetch"]')?.textContent).toContain(`+${ltrText('0 ms')} · ${ltrText('1.0 s')}`);
    expect(panel().querySelector('[data-step="map[0]"]')?.textContent).toContain('call');
    expect(panel().querySelector('[data-step="map[1]"]')?.textContent).toContain('ChildRunFailed: map_item:2 FAILED');
    expect(panel().querySelector('[data-step="map[1]"]')?.textContent).toContain('Failed');
    expect(button('Payload', panel())).toBeNull(); // a workflow's payload is its input
    expect(button('Input', panel())).not.toBeNull();

    // A child link opens the child run.
    const link = [...panel().querySelectorAll('[data-step="map[0]"] button')].find((b) => b.textContent?.includes('map_item'));
    await mounted!.click(link ?? null);
    await mounted!.flush();
    expect(api.run).toHaveBeenCalledWith('ops.flows', 'map_item:1');
    expect(replace).toHaveBeenLastCalledWith(expect.stringContaining('run=ops.flows%2Fmap_item%3A1'), expect.anything());
  });

  it('says so when a workflow run has no steps yet', async () => {
    const { api } = flowsApi({ steps: [] });
    search = 'run=ops.flows%2Fingest%3A5';
    await open(api);

    expect(q('[aria-label="Selected run"]')?.textContent).toContain('No steps yet');
  });

  it('shows the start of a result the API cut, and what to do about it', async () => {
    const { api } = flowsApi({ result: { truncated: true, bytes: 40_000, preview: '{"rows": ["aaa' } });
    search = 'run=ops.flows%2Fingest%3A5';
    await open(api);

    const panel = () => q('[aria-label="Selected run"]') as HTMLElement;
    await mounted!.click(button('Result', panel()));

    expect(panel().textContent).toContain('The result is 39 KB');
    expect(panel().textContent).toContain('object storage');
    expect(panel().textContent).toContain('{"rows": ["aaa');
  });

  it('gives a plain job run no steps tab', async () => {
    const { api, details } = fakeApi();
    details['ops.billing/sync:4'] = { ...details['ops.billing/sync:4'], workflow: null };
    search = 'run=ops.billing%2Fsync%3A4';
    await open(api);

    const panel = q('[aria-label="Selected run"]') as HTMLElement;
    expect([...panel.querySelectorAll('[role="tab"]')].map((t) => t.textContent)).toEqual(['Logs2', 'Payload', 'Output', 'Trace']);
    expect(panel.textContent).toContain('boom'); // the logs, as before
  });
});

describe('JobsTab in a workspace', () => {
  function workspaceApi() {
    const readable = job({ can_run: true, can_read_runs: true, type: 'job' });
    const readOnly = job({
      key: 'ops.billing/sync',
      module_id: 'ops.billing',
      name: 'sync',
      can_run: false,
      can_read_runs: false,
      type: 'job',
      last_run: run({ key: 'ops.billing/sync:4', module_id: 'ops.billing', job: 'sync', run_id: 'sync:4', status: 'FAILED' }),
      recent: [run({ key: 'ops.billing/sync:4', module_id: 'ops.billing', job: 'sync', run_id: 'sync:4', status: 'FAILED' })],
    });
    const restricted: RunDetail = {
      ...readOnly.recent[0],
      payload: null,
      result: null,
      logs: [],
      trace_url: null,
      workflow: null,
      restricted: true,
    };
    const api: JobsApi = {
      overview: vi.fn(() => ok({ project: 'zen', jobs: [readable, readOnly], sources: {} })),
      runs: vi.fn(() => ok({ runs: [], next: null })),
      run: vi.fn(() => ok(restricted)),
      trigger: vi.fn(() => ok({ run_id: 'digest:9', key: 'ops.reports/digest:9' })),
      cancel: vi.fn(() => ok({ ok: true })),
      failures: vi.fn(() => ok({ since: '', count: 0, more: false, runs: [] })),
    };
    return api;
  }

  it('leaves the pickers to the sidebar: the Orchestrations and Runs tabs a title, a search and a table', async () => {
    mounted = await mount(JobsTab, { api: workspaceApi(), tracesApi, pickers: false, dashboard: true, showTrace: false });
    await mounted.flush();
    await mounted.flush();

    const views = '[role="tablist"][aria-label="Orchestrations views"]';
    const tabs = [...document.querySelectorAll(`${views} [role="tab"]`)].map((tab) => tab.textContent);
    expect(tabs).toEqual(['Overview', 'Runs', 'Jobs']);
    expect(q('h2')?.textContent).toBe('Orchestrations · Jobs');
    expect(q('[aria-label="Figures"]')).toBeNull();
    expect(q('[data-job="ops.reports/digest"]')).not.toBeNull();
    expect(q('select[aria-label="Module"]')).toBeNull();
    expect(q('[aria-label="Timeline"]')).toBeNull();

    await mounted.click(button('Runs'));
    await mounted.flush();
    expect(q('h2')?.textContent).toBe('Orchestrations · Runs');
    expect(q('[aria-label="Figures"]')).toBeNull();
    expect(q('[aria-label="Timeline"]')).toBeNull();
    expect(replace).toHaveBeenLastCalledWith(expect.stringContaining('view=runs'), expect.anything());

    await mounted.click(button('Overview'));
    await mounted.flush();
    expect(q('[aria-label="Timeline"]')).not.toBeNull();
    expect(q('[role="tablist"][aria-label="Timeline window"] [aria-selected="true"]')?.textContent).toBe('24 h');
    // Its type buttons are the sidebar's Type facet, kept in the URL.
    const kinds = q('[aria-label="Runs kind"]') as HTMLElement;
    expect([...kinds.querySelectorAll('[role="tab"]')].map((b) => b.textContent)).toEqual(['All jobs', 'Automations', 'Manual']);
    await mounted.click(button('Manual', kinds));
    expect(replace).toHaveBeenLastCalledWith(expect.stringContaining('type=manual'), expect.anything());
  });

  it("pauses an automation's schedule from its switch, when the person may", async () => {
    const api = workspaceApi();
    const overview = await api.overview();
    if (overview.ok) {
      overview.data.jobs[0] = { ...overview.data.jobs[0], can_pause: true };
      overview.data.jobs[1] = { ...overview.data.jobs[1], can_pause: false, triggers: [{ ...overview.data.jobs[0].triggers[0] }] };
    }
    api.overview = vi.fn(() => ok(overview.ok ? overview.data : { project: 'zen', jobs: [], sources: {} }));
    api.pause = vi.fn(() => ok({ paused: true }));
    mounted = await mount(JobsTab, { api, tracesApi, pickers: false, dashboard: true });
    await mounted.flush();
    await mounted.flush();

    const mine = q('[data-schedule-switch="ops.reports/digest"]') as HTMLButtonElement;
    const theirs = q('[data-schedule-switch="ops.billing/sync"]') as HTMLButtonElement;
    expect(mine.getAttribute('aria-checked')).toBe('true');
    expect(theirs.disabled).toBe(true);
    await mounted.click(mine);
    await mounted.flush();
    expect(api.pause).toHaveBeenCalledWith('ops.reports', 'digest', true);
    expect(mine.getAttribute('aria-checked')).toBe('false');
  });

  it('shows a schedule paused automatically as one badge, with why on hover, and resumes it from its switch', async () => {
    const api = workspaceApi();
    const overview = await api.overview();
    if (overview.ok) {
      overview.data.jobs[0] = {
        ...overview.data.jobs[0],
        can_pause: true,
        paused: true,
        pause: {
          automatic: true,
          at: '2026-12-11T10:00:00Z',
          reason: 'RuntimeError: 402 Payment Required',
          failures: 5,
          since: '2026-12-11T09:00:00Z',
          probe_at: null,
        },
      };
    }
    api.overview = vi.fn(() => ok(overview.ok ? overview.data : { project: 'zen', jobs: [], sources: {} }));
    api.pause = vi.fn(() => ok({ paused: false }));
    mounted = await mount(JobsTab, { api, tracesApi, pickers: false, dashboard: true });
    await mounted.flush();
    await mounted.flush();

    const row = q('[data-job="ops.reports/digest"]') as HTMLElement;
    const badge = row.querySelector('[data-auto-paused]') as HTMLElement;
    expect(badge.textContent).toBe('Paused automatically');
    expect(badgeVariant(badge.querySelector('.data-pill') as HTMLElement)).toBe('warning');
    // A person's pause stays a plain label.
    expect(q('[data-job="ops.billing/sync"] [data-auto-paused]')).toBeNull();

    const toggle = q('[data-schedule-switch="ops.reports/digest"]') as HTMLButtonElement;
    expect(toggle.getAttribute('aria-checked')).toBe('false');
    await mounted.click(toggle);
    await mounted.flush();
    expect(api.pause).toHaveBeenCalledWith('ops.reports', 'digest', false);
    expect(toggle.getAttribute('aria-checked')).toBe('true');
    expect(row.querySelector('[data-auto-paused]')).toBeNull();
  });

  it('offers Run now only on what the person may start, and says a restricted run is not theirs to read', async () => {
    search = 'job=ops.billing%2Fsync&run=ops.billing%2Fsync%3A4';
    mounted = await mount(JobsTab, { api: workspaceApi(), tracesApi, pickers: false, showTrace: false });
    await mounted.flush();
    await mounted.flush();

    expect(button('Run now')).toBeNull();
    expect(q('[aria-label="Selected run"]')?.textContent).toContain('shown to whoever started it');
    expect(button('Re-run')).toBeNull();
    expect(button('Trace')).toBeNull();
  });

  it('runs what the person may start', async () => {
    mounted = await mount(JobsTab, { api: workspaceApi(), tracesApi, pickers: false });
    await mounted.flush();
    await mounted.flush();
    expect(q('[data-job="ops.reports/digest"] [aria-label="Run digest now"]')).not.toBeNull();
    expect(q('[data-job="ops.billing/sync"] [aria-label="Run sync now"]')).toBeNull();
  });
});
