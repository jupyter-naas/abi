// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ltrText } from '@/i18n/bidi';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { JobView } from '@/app/settings/system/orchestrations/jobs-types';
import { DatasetTablePage } from './dataset-table-page';
import { DatasetsDashboard } from './datasets-dashboard';
import { useLineageTab } from './dataset-lineage';
import { testTranslator } from '@/i18n/testing';

const LINEAGE_NOTE = testTranslator('en')('datasets.lineage.note');
import {
  jobNextAt,
  namespaceLineage,
  orchestrationsJobHref,
  orchestrationsModuleHref,
  readableModule,
  triggersSummary,
  type NamespaceLineage,
} from './dataset-lineage-model';
import { useModuleBadges } from './dataset-module-badge';
import { useFreshnessBadges } from './use-freshness-badges';
import type { NamespaceJobs } from './use-namespace-jobs';
import type { DatasetsApi } from './datasets-api';
import type { DatasetInfo } from './datasets-types';

const nav = vi.hoisted(() => ({ search: '', pushed: [] as string[] }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: (to: string) => nav.pushed.push(to), replace: () => undefined }),
  usePathname: () => '/workspace/ws-1/datasets/acme_crm/accounts',
  useSearchParams: () => new URLSearchParams(nav.search),
}));

const NOW = Date.parse('2026-12-01T12:00:00Z');

const INFO: DatasetInfo = {
  namespace: 'acme_crm',
  name: 'accounts',
  columns: [{ name: 'id', type: 'bigint' }],
  partitions: [],
  primary_key: ['id'],
  snapshot_id: 1,
  location: '',
};

function fakeApi(): DatasetsApi {
  return {
    scope: 'workspace',
    list: vi.fn(async () => []),
    describe: vi.fn(async () => INFO),
    preview: vi.fn(async () => ({ columns: ['id'], rows: [], truncated: false, limit: 0 })),
    query: vi.fn(async () => ({ columns: [], rows: [], truncated: false, limit: 0 })),
    history: vi.fn(async () => []),
  };
}

const trigger = (kind: string, spec: string, summary: string, next_at: string | null = null) => ({
  kind,
  spec,
  time_zone: 'UTC',
  input: null,
  summary,
  next_at,
});

function job(module_id: string, name: string, extra: Partial<JobView> = {}): JobView {
  return {
    key: `${module_id}/${name}`,
    module_id,
    name,
    kind: 'job',
    description: '',
    triggers: [],
    last_run: null,
    paused: false,
    ...extra,
  } as unknown as JobView;
}

const SYNC = job('acme.crm', 'sync', {
  triggers: [trigger('every', '1h', 'Every 1 hour', '2026-12-01T13:00:00Z')],
  last_run: {
    key: 'acme.crm/sync:1',
    module_id: 'acme.crm',
    job: 'sync',
    run_id: 'sync:1',
    status: 'SUCCEEDED',
    attempt: 1,
    max_attempts: 1,
    trigger: { kind: 'schedule', scheduler: '' },
    fired_at: null,
    started_at: '2026-12-01T10:00:00Z',
    finished_at: null,
    duration_ms: 1500,
    instance: '',
    error: '',
    trace_id: '',
    skip_reason: '',
  },
} as Partial<JobView>);
const BACKFILL = job('acme.crm', 'backfill', { kind: 'workflow', paused: true } as Partial<JobView>);

const link = (key: string) => orchestrationsJobHref('workspace', 'ws-1', key);

/** The page's jobs as `useNamespaceJobs` gives them. */
function jobsOf(jobs: JobView[] | null, loading = false, error: string | null = null): NamespaceJobs {
  return {
    jobs,
    loading,
    error,
    lineageFor: (ns) => namespaceLineage(ns, jobs ?? [], link, NOW),
  };
}

function Page({ jobs }: { jobs: Pick<NamespaceJobs, 'jobs' | 'loading' | 'lineageFor'> }) {
  const lineage = useLineageTab(jobs, 'acme_crm', { scope: 'workspace', workspaceId: 'ws-1' });
  return createElement(DatasetTablePage, { api: fakeApi(), namespace: 'acme_crm', name: 'accounts', extraTabs: [lineage] });
}

describe('lineage helpers', () => {
  it("reads a remote module's m_<slug>_<hex> as its slug, the whole id aside", () => {
    expect(readableModule('m_acme_crm_0123456789ab')).toEqual({ label: 'acme_crm', full: 'm_acme_crm_0123456789ab' });
    expect(readableModule('acme.crm')).toEqual({ label: 'acme.crm', full: null });
    expect(readableModule('m_0123456789ab')).toEqual({ label: 'm_0123456789ab', full: null });
  });

  it("links a module's jobs in Orchestrations, filtered on it", () => {
    expect(orchestrationsModuleHref('workspace', 'ws-1', 'acme.crm')).toBe('/workspace/ws-1/orchestrations?view=jobs&module=acme.crm');
    expect(orchestrationsModuleHref('platform', null, 'acme.crm')).toMatch(/orchestrations\?view=jobs&module=acme\.crm$/);
  });

  it('sums up the triggers and the next run', () => {
    const [sync] = namespaceLineage('acme_crm', [SYNC], link, NOW).jobs;
    expect(triggersSummary(sync)).toBe('Every 1 hour');
    expect(triggersSummary({ triggers: [] })).toEqual({ key: 'datasets.lineage.manual' });
    expect(jobNextAt(sync)).toBe('2026-12-01T13:00:00Z');
    expect(jobNextAt({ ...sync, paused: true })).toBeNull();
  });
});

describe('the Lineage tab', () => {
  let view: Mounted | null = null;
  const tab = () => [...(view?.host.querySelectorAll('[role="tab"]') ?? [])].find((n) => n.textContent?.startsWith('Lineage')) ?? null;
  const open = async (jobs: Pick<NamespaceJobs, 'jobs' | 'loading' | 'lineageFor'>) => {
    view = await mount(Page, { jobs });
    await view.flush();
    return view;
  };

  beforeEach(() => {
    nav.search = 'tab=lineage';
    nav.pushed = [];
    // The last run reads "N h ago" against the clock: the fixtures' clock, not today's.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW);
  });
  afterEach(async () => {
    await view?.unmount();
    view = null;
    vi.useRealTimers();
  });

  it("lists the module's jobs: kind, triggers, paused, last run and link; the count on the tab", async () => {
    await open(jobsOf([SYNC, BACKFILL, job('ops.reports', 'daily')]));
    expect(tab()?.getAttribute('aria-selected')).toBe('true');
    expect(tab()?.textContent).toContain('2');
    const host = view!.host;
    expect(host.querySelector('.dataset-lineage-title')?.textContent).toBe('Published by acme.crm');
    expect(host.textContent).toContain(LINEAGE_NOTE);
    const rows = [...host.querySelectorAll('[data-job]')];
    expect(rows.map((r) => r.getAttribute('data-job'))).toEqual(['acme.crm/backfill', 'acme.crm/sync']);
    const [backfill, sync] = rows;
    expect(backfill.querySelector('[aria-label="Workflow"]')).not.toBeNull();
    expect(backfill.querySelector('[data-triggers]')?.textContent).toBe('ManualPaused');
    expect(backfill.querySelector('[data-last-run]')?.textContent).toBe('Never ran');
    expect(sync.querySelector('[aria-label="Scheduled job"]')).not.toBeNull();
    expect(sync.querySelector('[data-triggers]')?.textContent).toBe('Every 1 hour');
    expect(sync.querySelector('[data-last-run]')?.textContent).toMatch(new RegExp(`^Succeeded.*hr\\. ago${ltrText('1.5 s')}$`));
    expect(sync.querySelector('[data-next-run]')?.textContent).toMatch(/^Next /);
    const name = sync.querySelector('a.dataset-lineage-job-name');
    expect(name?.getAttribute('href')).toBe('/workspace/ws-1/orchestrations?view=jobs&job=acme.crm%2Fsync');
    await view!.click(name);
    expect(nav.pushed).toEqual(['/workspace/ws-1/orchestrations?view=jobs&job=acme.crm%2Fsync']);
    expect(host.querySelector('a.dataset-lineage-open')?.getAttribute('href')).toBe(
      '/workspace/ws-1/orchestrations?view=jobs&module=acme.crm',
    );
  });

  it('says when no module publishes the namespace', async () => {
    await open(jobsOf([job('ops.reports', 'daily')]));
    expect(view!.host.textContent).toContain('No module publishes this namespace');
    expect(tab()?.textContent).toContain('0');
  });

  it('says when the module has no jobs', async () => {
    const lineage: NamespaceLineage = { namespace: 'acme_crm', moduleId: 'm_acme_crm_0123456789ab', jobs: [], intervalsMs: [] };
    await open({ jobs: [], loading: false, lineageFor: () => lineage });
    expect(view!.host.textContent).toContain('acme_crm has no jobs');
    expect(view!.host.querySelector('[data-module="m_acme_crm_0123456789ab"]')?.getAttribute('title')).toBe(
      'm_acme_crm_0123456789ab',
    );
  });

  it("says Orchestrations isn't available when the jobs can't be read, with no count", async () => {
    await open(jobsOf(null, false, 'Forbidden'));
    expect(view!.host.textContent).toContain("Orchestrations isn't available here");
    expect(tab()?.textContent).toBe('Lineage');
  });
});

describe('the module badge', () => {
  let view: Mounted | null = null;
  afterEach(async () => {
    await view?.unmount();
    view = null;
  });

  const TABLES: DatasetInfo[] = [
    { ...INFO, namespace: 'm_acme_crm_0123456789ab', updated_at: '2026-12-01T11:30:00Z' },
    { ...INFO, namespace: 'misc', updated_at: '2026-12-01T11:30:00Z' },
  ];
  const lineage = (namespace: string): NamespaceLineage =>
    namespace === 'misc'
      ? { namespace, moduleId: null, jobs: [], intervalsMs: [] }
      : { namespace, moduleId: 'acme.crm', jobs: [], intervalsMs: [3_600_000] };

  function Dashboard({ onOpenNamespace }: { onOpenNamespace: (ns: string) => void }) {
    const { namespaceBadges: freshness, tableBadges } = useFreshnessBadges(lineage, NOW);
    const namespaceBadges = useModuleBadges(freshness, lineage, { scope: 'workspace', workspaceId: 'ws-1' });
    return createElement(DatasetsDashboard, {
      scope: 'workspace',
      tables: TABLES,
      onOpenNamespace,
      onOpenTable: () => undefined,
      namespaceBadges,
      tableBadges,
    });
  }

  it('sits after the freshness badge and opens the module jobs, not the namespace', async () => {
    nav.pushed = [];
    const onOpenNamespace = vi.fn();
    view = await mount(Dashboard, { onOpenNamespace });
    const card = view.host.querySelector('[data-namespace="m_acme_crm_0123456789ab"]');
    const badges = [...(card?.querySelector('.data-card-badges')?.children ?? [])];
    expect(badges.map((b) => b.textContent)).toEqual(['Fresh', 'acme.crm']);
    const badge = card?.querySelector('[data-module-badge]') ?? null;
    expect(badge?.getAttribute('href')).toBe('/workspace/ws-1/orchestrations?view=jobs&module=acme.crm');
    await view.click(badge);
    expect(nav.pushed).toEqual(['/workspace/ws-1/orchestrations?view=jobs&module=acme.crm']);
    expect(onOpenNamespace).not.toHaveBeenCalled();
    // No module: no badge (and no freshness without a schedule).
    expect(view.host.querySelector('[data-namespace="misc"] [data-module-badge]')).toBeNull();
  });
});
