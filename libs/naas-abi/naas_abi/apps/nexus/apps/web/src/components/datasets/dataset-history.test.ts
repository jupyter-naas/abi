// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { DataApi } from '@/app/settings/system/data/data-api';
import { DatasetsApiError, createPlatformDatasetsApi, createWorkspaceDatasetsApi, type DatasetsApi } from './datasets-api';
import { DatasetsDashboard, type DatasetsDashboardProps } from './datasets-dashboard';
import { useHistoryTab } from './dataset-history';
import { DatasetTablePage } from './dataset-table-page';
import { historyRows, historyUpdatedAt } from './dataset-table-model';
import { VOLUME_NOTE, tableSubtitle } from './datasets-model';
import { useFreshnessBadges } from './use-freshness-badges';
import { useNamespaceJobs, type NamespaceJobs } from './use-namespace-jobs';
import type { JobsApi } from '@/app/settings/system/orchestrations/jobs-api';
import type { JobView } from '@/app/settings/system/orchestrations/jobs-types';
import type { NamespaceLineage } from './dataset-lineage-model';
import type { DatasetInfo, DatasetSnapshot } from './datasets-types';

const nav = vi.hoisted(() => ({ search: '', replaced: [] as string[] }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: (to: string) => nav.replaced.push(to) }),
  usePathname: () => '/workspace/ws/datasets/clockify/entries',
  useSearchParams: () => new URLSearchParams(nav.search),
}));

const INFO: DatasetInfo = {
  namespace: 'clockify',
  name: 'entries',
  columns: [{ name: 'id', type: 'bigint' }],
  partitions: [],
  primary_key: ['id'],
  snapshot_id: 9,
  location: '',
};

const SNAPSHOTS: DatasetSnapshot[] = [
  { snapshot_id: 3, created_at: '2026-11-28T08:00:00Z' },
  { snapshot_id: 6, created_at: '2026-11-30T08:00:00Z' },
  { snapshot_id: 9, created_at: '2026-12-01T08:00:00Z' },
];

function fakeApi(overrides: Partial<DatasetsApi> = {}): DatasetsApi {
  return {
    scope: 'workspace',
    list: vi.fn(async () => []),
    describe: vi.fn(async () => INFO),
    preview: vi.fn(async () => ({ columns: ['id'], rows: [{ id: 1 }], truncated: false, limit: 1 })),
    query: vi.fn(async () => ({ columns: [], rows: [], truncated: false, limit: 0 })),
    history: vi.fn(async () => SNAPSHOTS),
    ...overrides,
  };
}

/** What both pages do: the table page with the History tab and its last change. */
function Page({ api, intervals = null }: { api: DatasetsApi; intervals?: number[] | null }) {
  const history = useHistoryTab(api, 'clockify', 'entries');
  return createElement(DatasetTablePage, {
    api,
    namespace: 'clockify',
    name: 'entries',
    extraTabs: history.tab ? [history.tab] : [],
    stats: history.updatedAt ? { updatedAt: history.updatedAt } : undefined,
    scheduleIntervals: intervals,
  });
}

describe('history helpers', () => {
  it('lists the snapshots newest first, the newest the latest', () => {
    expect(historyRows(SNAPSHOTS).map((r) => [r.snapshot_id, r.latest])).toEqual([
      [9, true],
      [6, false],
      [3, false],
    ]);
    expect(historyUpdatedAt(SNAPSHOTS)).toBe('2026-12-01T08:00:00Z');
    expect(historyUpdatedAt([])).toBeNull();
  });

  it('reads the workspace history; Platform has none (501)', async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ snapshots: SNAPSHOTS }), { status: 200 }));
    const api = createWorkspaceDatasetsApi('ws-1', fetcher);
    expect(await api.history('clockify', 'entries')).toEqual(SNAPSHOTS);
    expect(fetcher).toHaveBeenCalledWith('/api/datasets/clockify/entries/history?workspace_id=ws-1', { signal: undefined });
    await expect(createPlatformDatasetsApi({} as DataApi).history('clockify', 'entries')).rejects.toMatchObject({ status: 501 });
  });
});

describe('the History tab', () => {
  let view: Mounted | null = null;
  const tab = (label: string) =>
    [...(view?.host.querySelectorAll('[role="tab"]') ?? [])].find((node) => node.textContent?.startsWith(label)) ?? null;
  const kpi = (label: string) =>
    [...(view?.host.querySelectorAll('.dataset-table-stats > div') ?? [])].find((node) => node.textContent?.startsWith(label)) ?? null;
  const open = async (api: DatasetsApi, intervals: number[] | null = null) => {
    view = await mount(Page, { api, intervals });
    await view.flush();
    return view;
  };

  beforeEach(() => {
    nav.search = '';
    nav.replaced = [];
  });
  afterEach(async () => {
    await view?.unmount();
    view = null;
  });

  it('lists the snapshots newest first, the latest marked and highlighted', async () => {
    nav.search = 'tab=history';
    await open(fakeApi());
    expect(tab('History')?.getAttribute('aria-selected')).toBe('true');
    const rows = [...(view?.host.querySelectorAll('.dataset-history-row') ?? [])];
    expect(rows.map((row) => row.getAttribute('data-snapshot'))).toEqual(['9', '6', '3']);
    expect(rows[0].textContent).toContain('Latest');
    expect(rows[0].getAttribute('aria-current')).toBe('true');
    expect(rows[1].getAttribute('aria-current')).toBeNull();
  });

  it('opens the data as of a snapshot, and highlights the one in the URL', async () => {
    nav.search = 'tab=history';
    await open(fakeApi());
    const older = view?.host.querySelector('[data-snapshot="6"] button') ?? null;
    expect(older?.textContent).toBe('View data as of this snapshot');
    await view?.click(older);
    expect(nav.replaced.at(-1)).toBe('/workspace/ws/datasets/clockify/entries?snapshot=6');

    await view?.unmount();
    nav.search = 'tab=history&snapshot=3';
    await open(fakeApi());
    expect(view?.host.querySelector('[data-snapshot="3"]')?.getAttribute('aria-current')).toBe('true');
    expect(view?.host.querySelector('[data-snapshot="9"]')?.getAttribute('aria-current')).toBeNull();
  });

  it('has no History tab where the scope has no history (Platform: 501)', async () => {
    nav.search = 'tab=history';
    const api = fakeApi({
      scope: 'platform',
      history: vi.fn(async () => {
        throw new DatasetsApiError('No history here', 501);
      }),
    });
    await open(api);
    expect(tab('History')).toBeNull();
    expect(tab('Data')?.getAttribute('aria-selected')).toBe('true');
  });

  it("takes Updated from the history's last snapshot, with the freshness badge", async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-01T09:00:00Z'));
    try {
      await open(fakeApi(), [3_600_000]);
      expect(kpi('Updated')?.querySelector('p:nth-child(2)')?.textContent).toBe('1 h ago');
      expect(kpi('Updated')?.querySelector('[data-freshness]')?.textContent).toBe('Fresh');
      await view?.unmount();
      await open(fakeApi(), [60_000]);
      expect(kpi('Updated')?.querySelector('[data-freshness]')?.textContent).toBe('Stale');
      await view?.unmount();
      await open(fakeApi(), null);
      expect(kpi('Updated')?.querySelector('[data-freshness]')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('says what the Volume leaves out', async () => {
    await open(fakeApi());
    expect(kpi('Volume')?.querySelector('[data-volume-note]')?.getAttribute('title')).toBe(VOLUME_NOTE);
  });
});

describe('the dashboard', () => {
  let view: Mounted | null = null;
  afterEach(async () => {
    await view?.unmount();
    view = null;
  });

  const NOW = Date.parse('2026-12-01T12:00:00Z');
  const table = (namespace: string, name: string, updated: string | null): DatasetInfo => ({
    ...INFO,
    namespace,
    name,
    rows: 10,
    size_bytes: 2_000_000,
    updated_at: updated,
  });
  const TABLES = [
    table('crm', 'accounts', '2026-12-01T11:30:00Z'),
    table('crm', 'contacts', '2026-11-30T12:00:00Z'),
    table('hr', 'people', '2026-12-01T11:00:00Z'),
    table('misc', 'notes', '2026-12-01T11:00:00Z'),
  ];
  const lineage = (namespace: string): NamespaceLineage => ({
    namespace,
    moduleId: namespace === 'misc' ? null : namespace,
    jobs: [],
    intervalsMs: namespace === 'misc' ? [] : [3_600_000],
  });

  function Dashboard(props: Partial<DatasetsDashboardProps>) {
    const badges = useFreshnessBadges(lineage, NOW);
    return createElement(DatasetsDashboard, {
      scope: 'workspace',
      tables: TABLES,
      onOpenNamespace: () => undefined,
      onOpenTable: () => undefined,
      ...badges,
      ...props,
    });
  }

  it('wires the Volume KPI from size_bytes, with its caveat', async () => {
    view = await mount(Dashboard, {});
    const volume = [...view.host.querySelectorAll('.datasets-kpis > div')].find((n) => n.textContent?.startsWith('Volume'));
    expect(volume?.querySelector('p:nth-child(2)')?.textContent).toBe('8.0 Mo');
    expect(volume?.querySelector('[data-volume-note]')?.textContent).toBe(VOLUME_NOTE);
  });

  it('badges a namespace "N stale" or Fresh, none without a schedule', async () => {
    view = await mount(Dashboard, {});
    const badge = (ns: string) => view?.host.querySelector(`[data-namespace="${ns}"] [data-freshness]`)?.textContent ?? null;
    expect(badge('crm')).toBe('1 stale');
    expect(badge('hr')).toBe('Fresh');
    expect(badge('misc')).toBeNull();
  });

  it('badges a table Fresh or Stale and says when it changed', async () => {
    view = await mount(Dashboard, { namespace: 'crm' });
    const card = (name: string) => view?.host.querySelector(`[data-table="crm.${name}"]`);
    expect(card('accounts')?.querySelector('[data-freshness]')?.textContent).toBe('Fresh');
    expect(card('contacts')?.querySelector('[data-freshness]')?.textContent).toBe('Stale');
    expect(card('accounts')?.querySelector('.datasets-card-subtitle')?.getAttribute('title')).toMatch(/^Updated 1 Dec 2026/);
  });

  it('reads "rows · cols · updated …" on a table card', () => {
    expect(tableSubtitle(table('crm', 'a', '2026-12-01T10:00:00Z'), NOW)).toBe('10 rows · 1 col · updated 2 h ago');
    expect(tableSubtitle(table('crm', 'a', null), NOW)).toBe('10 rows · 1 col');
  });
});

describe('useNamespaceJobs', () => {
  let view: Mounted | null = null;
  afterEach(async () => {
    await view?.unmount();
    view = null;
  });

  const sync = {
    key: 'acme.crm/sync',
    module_id: 'acme.crm',
    name: 'sync',
    kind: 'job',
    description: '',
    triggers: [{ kind: 'every', spec: '30m', time_zone: '', input: null, summary: 'Every 30 minutes', next_at: null }],
    last_run: null,
  } as unknown as JobView;

  async function read(api: JobsApi | null): Promise<NamespaceJobs> {
    const seen: { current: NamespaceJobs | null } = { current: null };
    function Probe() {
      seen.current = useNamespaceJobs({ scope: 'workspace', workspaceId: 'ws-1', api, now: Date.parse('2026-12-01T12:00:00Z') });
      return null;
    }
    view = await mount(Probe, {});
    await view.flush();
    return seen.current!;
  }

  it('reads the jobs once and gives a namespace its module, jobs and links', async () => {
    const overview = vi.fn(async () => ({ ok: true as const, data: { project: 'p', jobs: [sync], sources: {} } }));
    const jobs = await read({ overview } as unknown as JobsApi);
    expect(overview).toHaveBeenCalledTimes(1);
    const lineage = jobs.lineageFor('acme_crm');
    expect(lineage.moduleId).toBe('acme.crm');
    expect(lineage.intervalsMs).toEqual([30 * 60_000]);
    expect(lineage.jobs[0].href).toBe('/workspace/ws-1/orchestrations?view=jobs&job=acme.crm%2Fsync');
    expect(jobs.lineageFor('acme_crm')).toBe(lineage);
  });

  it('has no module anywhere when the jobs cannot be read', async () => {
    const overview = vi.fn(async () => ({ ok: false as const, status: 403, reason: 'Forbidden' }));
    const jobs = await read({ overview } as unknown as JobsApi);
    expect(jobs.error).toBe('Forbidden');
    expect(jobs.lineageFor('acme_crm')).toEqual({ namespace: 'acme_crm', moduleId: null, jobs: [], intervalsMs: [] });
  });
});
