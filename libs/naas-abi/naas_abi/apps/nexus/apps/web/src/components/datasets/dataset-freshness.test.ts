import { describe, expect, it } from 'vitest';
import type { JobView } from '@/app/settings/system/orchestrations/jobs-types';
import {
  cronIntervalMs,
  cronOccurrences,
  freshness,
  namespaceFreshness,
  namespaceFreshnessLabel,
  parseGoDuration,
  scheduleIntervals,
  triggerIntervalMs,
} from './dataset-freshness';
import { moduleForNamespace, namespaceLineage, namespaceSlug, orchestrationsJobHref } from './dataset-lineage-model';

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
// A Tuesday.
const NOW = Date.parse('2026-12-01T12:00:00Z');
const ago = (ms: number) => new Date(NOW - ms).toISOString();

describe('freshness', () => {
  it('is fresh within 2 × the shortest interval', () => {
    expect(freshness(ago(30 * MIN), [HOUR], NOW)).toBe('fresh');
    expect(freshness(ago(2 * HOUR), [HOUR], NOW)).toBe('fresh');
    expect(freshness(ago(90 * MIN), [DAY, HOUR], NOW)).toBe('fresh');
  });

  it('is stale past 2 × the shortest interval', () => {
    expect(freshness(ago(2 * HOUR + 1), [HOUR], NOW)).toBe('stale');
    expect(freshness(ago(3 * HOUR), [DAY, HOUR], NOW)).toBe('stale');
  });

  it('is unknown without a last change or a schedule', () => {
    expect(freshness(null, [HOUR], NOW)).toBe('unknown');
    expect(freshness(undefined, [HOUR], NOW)).toBe('unknown');
    expect(freshness('not a date', [HOUR], NOW)).toBe('unknown');
    expect(freshness(ago(HOUR), [], NOW)).toBe('unknown');
    expect(freshness(ago(HOUR), null, NOW)).toBe('unknown');
    expect(freshness(ago(HOUR), [0, Number.NaN], NOW)).toBe('unknown');
  });
});

describe('schedule intervals', () => {
  it('reads an every as a Go duration', () => {
    expect(parseGoDuration('10m')).toBe(10 * MIN);
    expect(parseGoDuration('1h30m')).toBe(90 * MIN);
    expect(parseGoDuration('90s')).toBe(90_000);
    expect(parseGoDuration('0s')).toBeNull();
    expect(parseGoDuration('ten minutes')).toBeNull();
    expect(triggerIntervalMs({ kind: 'every', spec: '2h' }, NOW)).toBe(2 * HOUR);
  });

  it('turns a cron into the gap between its occurrences', () => {
    // 6 fields, seconds first, as the engine's.
    expect(cronIntervalMs('0 */15 * * * *', NOW)).toBe(15 * MIN);
    expect(cronIntervalMs('0 0 * * * *', NOW)).toBe(HOUR);
    expect(cronIntervalMs('@daily', NOW)).toBe(DAY);
    // 5 fields: minute first.
    expect(cronIntervalMs('30 9 * * *', NOW)).toBe(DAY);
    expect(triggerIntervalMs({ kind: 'cron', spec: '0 0 6 * * *' }, NOW)).toBe(DAY);
  });

  it('takes the longest gap, so a weekday cron is not stale after a weekend', () => {
    expect(cronIntervalMs('0 30 9 * * mon-fri', NOW)).toBe(3 * DAY);
    expect(cronIntervalMs('0 0 9,17 * * *', NOW)).toBe(16 * HOUR);
  });

  it('lists the next occurrences after a time', () => {
    expect(cronOccurrences('0 0 * * * *', NOW, 2).map((t) => new Date(t).toISOString())).toEqual([
      '2026-12-01T13:00:00.000Z',
      '2026-12-01T14:00:00.000Z',
    ]);
    expect(cronOccurrences('not a cron', NOW, 2)).toEqual([]);
  });

  it('leaves events and bad specs out', () => {
    expect(triggerIntervalMs({ kind: 'event', spec: 'evt.abc.>' }, NOW)).toBeNull();
    expect(triggerIntervalMs({ kind: 'cron', spec: '61 * * * * *' }, NOW)).toBeNull();
    expect(
      scheduleIntervals(
        [
          { triggers: [{ kind: 'every', spec: '10m' }, { kind: 'event', spec: 'x' }] },
          { triggers: [{ kind: 'cron', spec: '@hourly' }] },
        ],
        NOW,
      ),
    ).toEqual([10 * MIN, HOUR]);
  });
});

describe('namespace freshness', () => {
  const tables = [{ updated_at: ago(30 * MIN) }, { updated_at: ago(5 * HOUR) }, { updated_at: null }];

  it('counts the fresh, stale and unknown tables', () => {
    expect(namespaceFreshness(tables, [HOUR], NOW)).toEqual({ fresh: 1, stale: 1, unknown: 1 });
    expect(namespaceFreshness(tables, [], NOW)).toEqual({ fresh: 0, stale: 0, unknown: 3 });
  });

  it('says "N stale", "Fresh" when every known table is, nothing when none is known', () => {
    expect(namespaceFreshnessLabel({ fresh: 1, stale: 2, unknown: 1 })).toEqual({ label: { key: 'datasets.freshness.staleCount', values: { count: 2 } }, stale: true });
    expect(namespaceFreshnessLabel({ fresh: 3, stale: 0, unknown: 1 })).toEqual({ label: { key: 'datasets.freshness.fresh' }, stale: false });
    expect(namespaceFreshnessLabel({ fresh: 0, stale: 0, unknown: 4 })).toBeNull();
  });
});

const job = (moduleId: string, name: string, triggers: JobView['triggers'] = [], extra: Partial<JobView> = {}): JobView => ({
  key: `${moduleId}/${name}`,
  module_id: moduleId,
  name,
  description: '',
  location: 'engine',
  instances: 1,
  kind: 'job',
  input_schema: null,
  output_schema: null,
  triggers,
  next_at: null,
  max_concurrency: 1,
  max_attempts: 1,
  timeout_seconds: null,
  queued: null,
  in_flight: null,
  running: 0,
  last_run: null,
  recent: [],
  last_skipped: null,
  ...extra,
});

const trigger = (kind: string, spec: string) => ({ kind, spec, time_zone: '', input: null, summary: `${kind} ${spec}`, next_at: null });

describe('namespace → module', () => {
  const modules = ['acme.crm', 'intelligence.proposal_intelligence', 'ops.clockify', 'other.clockify'];

  it('slugs a module id as a namespace writes it', () => {
    expect(namespaceSlug('Acme.CRM')).toBe('acme_crm');
    expect(namespaceSlug('.a--b.')).toBe('a_b');
  });

  it("matches a remote module's m_<slug>_<digest>", () => {
    expect(moduleForNamespace('m_acme_crm_0123456789ab', modules)).toBe('acme.crm');
  });

  it("matches an engine module's slug or its last part's", () => {
    expect(moduleForNamespace('acme_crm', modules)).toBe('acme.crm');
    expect(moduleForNamespace('proposal_intelligence', modules)).toBe('intelligence.proposal_intelligence');
  });

  it('has no module when none matches, or several do', () => {
    expect(moduleForNamespace('people_directory', modules)).toBeNull();
    expect(moduleForNamespace('clockify', modules)).toBeNull();
    expect(moduleForNamespace('anything', [])).toBeNull();
  });

  it("gives the module's jobs, their schedule and their link", () => {
    const jobs = [
      job('acme.crm', 'sync', [trigger('every', '30m')], {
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
          started_at: '2026-12-01T11:30:00Z',
          finished_at: null,
          duration_ms: 1200,
          instance: '',
          error: '',
          trace_id: '',
          skip_reason: '',
        },
      }),
      job('acme.crm', 'backfill', [trigger('cron', '0 0 3 * * *'), trigger('event', 'x')]),
      job('ops.reports', 'daily', [trigger('every', '1m')]),
    ];
    const lineage = namespaceLineage('acme_crm', jobs, (key) => `/jobs?job=${key}`, NOW);
    expect(lineage.moduleId).toBe('acme.crm');
    expect(lineage.jobs.map((j) => j.name)).toEqual(['backfill', 'sync']);
    expect(lineage.intervalsMs).toEqual([DAY, 30 * MIN]);
    expect(lineage.jobs[1]).toMatchObject({
      key: 'acme.crm/sync',
      kind: 'job',
      href: '/jobs?job=acme.crm/sync',
      lastRun: { runId: 'sync:1', status: 'SUCCEEDED', startedAt: '2026-12-01T11:30:00Z', durationMs: 1200 },
      triggers: [{ kind: 'every', spec: '30m', intervalMs: 30 * MIN }],
    });
    expect(namespaceLineage('unknown', jobs, String, NOW)).toEqual({ namespace: 'unknown', moduleId: null, jobs: [], intervalsMs: [] });
  });

  it('links a job to the workspace Orchestrations, or Platform Settings', () => {
    expect(orchestrationsJobHref('workspace', 'ws-1', 'acme.crm/sync')).toBe('/workspace/ws-1/orchestrations?view=jobs&job=acme.crm%2Fsync');
    expect(orchestrationsJobHref('platform', null, 'acme.crm/sync')).toMatch(/\/orchestrations\?view=jobs&job=acme\.crm%2Fsync$/);
  });
});
