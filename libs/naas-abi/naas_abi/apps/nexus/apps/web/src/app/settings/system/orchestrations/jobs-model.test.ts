import { testText } from '@/i18n/testing';
import { describe, expect, it } from 'vitest';
import { ltrText } from '@/i18n/bidi';

// Labels are messages of the catalog: compared in English.
const en = testText();
import {
  autoPauseReason,
  decodeJobsLocation,
  encodeJobsLocation,
  filterJobs,
  formatMs,
  health,
  isWorkflow,
  jobKind,
  jobModules,
  moduleLabel,
  pauseLabel,
  runDuration,
  sortJobs,
  splitKey,
  startDelay,
  statusLabel,
  statusTone,
  stepBars,
  triggerClass,
  truncatedResult,
} from './jobs-model';
import { rowMatchesColumnFilter } from '@/components/settings/users-table/users-table-filter';
import { STATUS_FILTERS } from './runs-list';
import { runCellValues } from './runs-table';
import { job, run, step, workflowJob } from './jobs-fixtures.testkit';

describe('jobs model', () => {
  it("tells an automatic pause from a person's, and says why in one line", () => {
    const pause = {
      automatic: true,
      at: '2026-12-11T10:00:00Z',
      reason: 'RuntimeError: 402 Payment Required',
      failures: 5,
      since: '2026-12-11T09:00:00Z',
      probe_at: null,
    };
    expect(en(pauseLabel(job()))).toBeNull();
    expect(en(pauseLabel(job({ paused: true })))).toBe('Paused');
    expect(en(pauseLabel(job({ paused: true, pause: { ...pause, automatic: false } })))).toBe('Paused');
    expect(en(pauseLabel(job({ paused: true, pause })))).toBe('Paused automatically');
    expect(en(autoPauseReason(pause, 'UTC'))).toBe('5 failed runs since Dec 11, 2026, 09:00:00 AM: RuntimeError: 402 Payment Required');
    expect(en(autoPauseReason({ ...pause, failures: 1, since: null, reason: '' }))).toBe('1 failed run');
  });

  it('filters runs by the duration as it reads: "equals" and "starts with" match', () => {
    const cells = runCellValues(run({ duration_ms: 820 }), 'duration', String);
    expect(cells).toEqual(['820 ms']);
    const matches = (operator: 'eq' | 'startsWith', value: string) =>
      rowMatchesColumnFilter(cells, { conditions: [{ operator, value }] } as Parameters<typeof rowMatchesColumnFilter>[1]);
    expect(matches('eq', '820 ms')).toBe(true);
    expect(matches('startsWith', '82')).toBe(true);
    expect(matches('startsWith', '4')).toBe(false);
  });

  it('formats durations and delays', () => {
    expect(formatMs(820)).toBe(ltrText('820 ms'));
    expect(formatMs(4200)).toBe(ltrText('4.2 s'));
    expect(formatMs(185_000)).toBe(ltrText('3 min 05 s'));
    expect(formatMs(4_320_000)).toBe(ltrText('1 h 12 min'));
    expect(formatMs(null)).toBe('—');
    expect(startDelay(run())).toBe(2000);
    const live = run({ status: 'RUNNING', finished_at: null, duration_ms: null });
    expect(runDuration(live, Date.parse('2026-10-02T10:00:12+00:00'))).toBe(10_000);
  });

  it('measures health over finished runs', () => {
    const h = health([run(), run({ status: 'FAILED', duration_ms: 1000 }), run({ status: 'RUNNING', duration_ms: null })]);
    expect(h).toMatchObject({ total: 2, succeeded: 1, failed: 1, rate: 0.5, averageMs: 2000 });
    expect(health([]).rate).toBeNull();
  });

  it('puts failing then running jobs first, then the next tick', () => {
    const later = job({ key: 'a/later', name: 'later', next_at: '2026-10-02T12:00:00Z' });
    const soon = job({ key: 'b/soon', name: 'soon', next_at: '2026-10-02T10:01:00Z' });
    const failing = job({ key: 'c/failing', last_run: run({ status: 'FAILED' }) });
    const busy = job({ key: 'd/busy', running: 1 });
    expect(sortJobs([later, soon, failing, busy]).map((j) => j.key)).toEqual(['c/failing', 'd/busy', 'b/soon', 'a/later']);
    expect(filterJobs([later, soon], 'SOON').map((j) => j.key)).toEqual(['b/soon']);
  });

  it('round-trips the location and splits keys', () => {
    const location = {
      view: 'runs' as const,
      job: 'ops.reports/digest',
      run: 'ops.reports/digest:7',
      statuses: ['FAILED', 'TIMED_OUT'],
      module: 'ops.reports',
      type: 'automation' as const,
    };
    expect(decodeJobsLocation(encodeJobsLocation(location, new URLSearchParams('tab=jobs')))).toEqual(location);
    expect(splitKey('ops.reports/digest:7')).toEqual(['ops.reports', 'digest:7']);
    expect(moduleLabel('operations.projects.nats_probe.researcher')).toBe('researcher');
    expect([statusTone('SUCCEEDED'), statusTone('FAILED'), statusTone('RETRYING')]).toEqual(['success', 'destructive', 'warning']);
  });

  it('treats skipped runs as nothing to do, never as failures', () => {
    expect(en(statusLabel('SKIPPED'))).toBe('Skipped');
    expect(statusTone('SKIPPED')).toBe('neutral');
    const h = health([run(), run({ status: 'SKIPPED', duration_ms: 5 }), run({ status: 'FAILED', duration_ms: 1000 })]);
    expect(h).toMatchObject({ total: 2, succeeded: 1, failed: 1, rate: 0.5, averageMs: 2000 });
    expect(STATUS_FILTERS.find((f) => f.id === 'skipped')?.statuses).toEqual(['SKIPPED']);
  });
});

describe('workflows in the jobs model', () => {
  it('tells a job, a workflow and a pipeline apart', () => {
    expect([job(), workflowJob(), workflowJob({ name: 'pipeline.sales' })].map(jobKind)).toEqual(['job', 'workflow', 'pipeline']);
    expect([job(), workflowJob()].map(isWorkflow)).toEqual([false, true]);
  });

  it('types an orchestration by how it starts: a schedule, events only, or nothing', () => {
    const on = (kinds: string[]) => job({ triggers: kinds.map((kind) => ({ ...job().triggers[0], kind })) });

    expect(triggerClass(on(['cron']))).toBe('automation');
    expect(triggerClass(on(['every']))).toBe('automation');
    // A schedule makes it an automation, whatever else it listens to.
    expect(triggerClass(on(['event', 'cron']))).toBe('automation');
    expect(triggerClass(on(['event']))).toBe('event');
    expect(triggerClass(on([]))).toBe('manual');
  });

  it('filters by module, by type, then by text', () => {
    const plain = job();
    const flow = workflowJob();
    const manual = job({ key: 'ops.reports/rebuild', name: 'rebuild', triggers: [] });
    const all = [plain, flow, manual];
    const keys = (list: typeof all) => list.map((j) => j.key);

    expect(keys(filterJobs(all, '', { module: 'ops.flows', type: 'all' }))).toEqual(['ops.flows/ingest']);
    expect(keys(filterJobs(all, '', { module: null, type: 'automation' }))).toEqual(['ops.reports/digest', 'ops.flows/ingest']);
    expect(keys(filterJobs(all, '', { module: null, type: 'manual' }))).toEqual(['ops.reports/rebuild']);
    expect(keys(filterJobs(all, '', { module: 'ops.reports', type: 'manual' }))).toEqual(['ops.reports/rebuild']);
    expect(keys(filterJobs(all, 'INGEST', { module: null, type: 'all' }))).toEqual(['ops.flows/ingest']);
    expect(filterJobs(all, 'ingest', { module: 'ops.reports', type: 'all' })).toEqual([]);
    expect(filterJobs(all, '')).toHaveLength(3);
  });

  it('lists the modules that declare jobs once, by label', () => {
    expect(jobModules([job(), workflowJob(), job({ key: 'ops.reports/x', name: 'x' })])).toEqual([
      { value: 'ops.flows', label: 'flows' },
      { value: 'ops.reports', label: 'reports' },
    ]);
  });

  it('keeps the pickers in the URL only when they narrow, and drops the old kind filter', () => {
    const base = { view: 'jobs' as const, job: null, run: null, statuses: [], module: null, type: 'all' as const };

    // The tab is always named (`?view=jobs`).
    expect(encodeJobsLocation(base, new URLSearchParams('x=1&kind=workflow')).toString()).toBe('x=1&view=jobs');
    expect(encodeJobsLocation({ ...base, module: 'ops.flows', type: 'event' }, new URLSearchParams()).toString()).toBe(
      'view=jobs&module=ops.flows&type=event'
    );
    expect(decodeJobsLocation(new URLSearchParams('type=automation')).type).toBe('automation');
    expect(decodeJobsLocation(new URLSearchParams('type=nonsense&module=')).type).toBe('all');
    expect(decodeJobsLocation(new URLSearchParams('module=')).module).toBeNull();
  });

  it('lays the steps out on one time axis', () => {
    const bars = stepBars([
      step({ key: 'a', started_at: '2026-10-02T10:00:00+00:00', finished_at: '2026-10-02T10:00:02+00:00', duration_ms: 2000 }),
      step({ key: 'b', started_at: '2026-10-02T10:00:02+00:00', finished_at: '2026-10-02T10:00:08+00:00', duration_ms: 6000 }),
      step({ key: 'c', started_at: '2026-10-02T10:00:08+00:00', finished_at: '2026-10-02T10:00:10+00:00', duration_ms: 2000 }),
    ]);

    expect(bars.map((b) => [b.step.key, b.offsetMs, b.durationMs])).toEqual([
      ['a', 0, 2000],
      ['b', 2000, 6000],
      ['c', 8000, 2000],
    ]);
    expect(bars.map((b) => Math.round(b.left))).toEqual([0, 20, 80]);
    expect(bars.map((b) => Math.round(b.width))).toEqual([20, 60, 20]);
  });

  it('times a running step against now, and draws a very short one as a mark', () => {
    const now = Date.parse('2026-10-02T10:00:05+00:00');
    const bars = stepBars(
      [
        step({ key: 'done', started_at: '2026-10-02T10:00:00+00:00', finished_at: '2026-10-02T10:00:00.010+00:00', duration_ms: 10 }),
        step({ key: 'live', status: 'RUNNING', started_at: '2026-10-02T10:00:01+00:00', finished_at: null, duration_ms: null }),
        step({ key: 'later', status: 'RUNNING', started_at: null, finished_at: null, duration_ms: null }),
      ],
      now,
    );

    expect(bars[0].width).toBeGreaterThanOrEqual(0.8);
    expect([bars[1].offsetMs, bars[1].durationMs]).toEqual([1000, 4000]);
    expect([bars[2].offsetMs, bars[2].durationMs]).toEqual([null, null]);
    expect(stepBars([])).toEqual([]);
  });

  it('recognises a result cut for display', () => {
    expect(truncatedResult({ truncated: true, bytes: 20000, preview: '{"rows"' })).toEqual({ bytes: 20000, preview: '{"rows"' });
    // the job host's own marker has no byte count
    expect(truncatedResult({ truncated: true, preview: '{"rows"' })).toEqual({ preview: '{"rows"' });
    expect(truncatedResult({ truncated: true })).toBeNull();
    expect(truncatedResult({ truncated: false, preview: 'x' })).toBeNull();
    expect(truncatedResult({ count: 3 })).toBeNull();
    expect(truncatedResult(null)).toBeNull();
    expect(truncatedResult('text')).toBeNull();
  });
});

describe('the orchestrations dashboard', () => {
  it('counts what runs, what fails, how the runs went and what runs next', async () => {
    const { dashboardFigures, untilText } = await import('./jobs-dashboard');
    const failing = job({
      key: 'a/failing',
      name: 'failing',
      next_at: '2026-10-02T12:00:00+00:00',
      last_run: run({ status: 'FAILED' }),
      recent: [run({ status: 'FAILED', duration_ms: 1000 }), run()],
    });
    const busy = job({ key: 'b/busy', name: 'busy', running: 2, queued: 1, next_at: '2026-10-02T11:00:00+00:00' });
    const manual = job({ key: 'c/manual', name: 'manual', triggers: [], next_at: null });
    const f = dashboardFigures([failing, busy, manual]);

    expect([f.running, f.queued]).toEqual([2, 1]);
    expect(f.failing.map((j) => j.key)).toEqual(['a/failing']);
    expect(f.rate).toBeCloseTo(0.75);
    expect(f.next?.key).toBe('b/busy');
    expect(f.upNext.map((j) => j.key)).toEqual(['b/busy', 'a/failing']);

    const now = Date.parse('2026-10-02T10:55:30+00:00');
    expect(en(untilText('2026-10-02T11:00:00+00:00', now))).toBe(`in ${ltrText('4 min')}`);
    expect(en(untilText('2026-10-02T10:00:00+00:00', now))).toBe('due now');
    expect(en(untilText(null, now))).toBe('—');
  });
});
