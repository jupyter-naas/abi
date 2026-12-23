/** Pure helpers for the Jobs tab. */
import { useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { ltrText } from '@/i18n/bidi';
import { formatter } from '@/i18n/format';
import { msg, type Message, type MessageKey, type Text } from '@/i18n/message';
import { absoluteTime } from '../data/data-model';
import type { Tone } from '../data/data-ui';
import type { JobPause, JobView, RunStep, RunSummary } from './jobs-types';

export const ACTIVE = ['RUNNING', 'RETRYING'];
export const FAILED = ['FAILED', 'TIMED_OUT'];

/** The run statuses the catalog names (`common.runStatus`): jobs' and agents'. */
export const RUN_STATUSES = [
  'ACCEPTED',
  'QUEUED',
  'RUNNING',
  'RETRYING',
  'CANCELLING',
  'SUCCEEDED',
  'SKIPPED',
  'FAILED',
  'CANCELLED',
  'TIMED_OUT',
];

/** The catalog key of a run status, or null for one the web app does not know yet. */
export function runStatusKey(status: string): MessageKey | null {
  return RUN_STATUSES.includes(status) ? (`common.runStatus.${status}` as MessageKey) : null;
}

/** A run status's name; one the web app does not know yet reads as the API spells it, capitalized. */
export function statusLabel(status: string): Text {
  const key = runStatusKey(status);
  return key ? msg(key) : status.charAt(0) + status.slice(1).toLowerCase();
}

/**
 * A run status's name, in a component. It lives in `common`, so the workspace sidebar and Datasets ›
 * Lineage show it translated too; one the catalog lacks reads as the API spells it, capitalized.
 */
export function useRunStatusText(): (status: string) => string {
  const t = useTranslations();
  return useCallback(
    (status: string) => {
      const key = runStatusKey(status);
      return key && t.has(key) ? t(key) : status.charAt(0) + status.slice(1).toLowerCase();
    },
    [t],
  );
}

/** A paused schedule's state, one label: whether a person or its failures paused it. */
export function pauseLabel(job: Pick<JobView, 'paused' | 'pause'>): Message | null {
  if (!job.paused) return null;
  return job.pause?.automatic
    ? msg('settings.platform.system.orchestrations.pausedAutomatically')
    : msg('settings.platform.system.orchestrations.paused');
}

/** Why an automatic pause happened, in one line:
 *  "5 failed runs since Dec 11, 2026, 09:00: RuntimeError: 402 Payment Required". */
export function autoPauseReason(pause: JobPause, timeZone?: string): Message {
  return msg('settings.platform.system.orchestrations.pauseReason', {
    failures: pause.failures,
    since: pause.since ? absoluteTime(pause.since, timeZone) : 'none',
    reason: pause.reason || 'none',
  });
}

export function statusTone(status: string): Tone {
  if (status === 'SUCCEEDED') return 'success';
  if (status === 'RUNNING' || status === 'QUEUED') return 'info';
  if (status === 'RETRYING' || status === 'TIMED_OUT') return 'warning';
  if (status === 'FAILED') return 'destructive';
  return 'neutral';
}

export const isActive = (status: string) => ACTIVE.includes(status);

export function triggerLabel(kind: string): Text {
  if (kind === 'schedule' || kind === 'manual' || kind === 'event') {
    return msg(`settings.platform.system.orchestrations.trigger.${kind}`);
  }
  return kind || msg('settings.platform.system.orchestrations.trigger.unknown');
}

/**
 * Milliseconds as "820 ms", "4.2 s", "3 min 05 s", "1 h 12 min" (the decimal mark of the page's language).
 * The units are always Latin: isolated left to right, or a right-to-left page reads "ms 820" (#2241, D3).
 */
export function formatMs(ms: number | null | undefined): string {
  const text = durationText(ms);
  return text === '—' ? text : ltrText(text);
}

/** `formatMs` without its isolate, for a text that is compared (a column's filter), not shown. */
export function durationText(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return '—';
  if (ms < 1000) return `${Math.max(0, Math.round(ms))} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s < 10 ? formatter().number(s, { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : Math.round(s)} s`;
  const m = Math.floor(s / 60);
  const rest = Math.round(s % 60);
  if (m < 60) return rest ? `${m} min ${String(rest).padStart(2, '0')} s` : `${m} min`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min`;
}

const ms = (iso: string | null | undefined) => (iso ? Date.parse(iso) : NaN);

/** How long the run took, or has been running for (``now`` for live runs). */
export function runDuration(run: RunSummary, now: number = Date.now()): number | null {
  if (run.duration_ms !== null && run.duration_ms !== undefined) return run.duration_ms;
  const start = ms(run.started_at);
  if (Number.isNaN(start)) return null;
  const end = run.finished_at ? ms(run.finished_at) : isActive(run.status) ? now : NaN;
  return Number.isNaN(end) ? null : Math.max(0, end - start);
}

/** Time between the trigger firing and a host starting the run. */
export function startDelay(run: RunSummary): number | null {
  const fired = ms(run.fired_at);
  const start = ms(run.started_at);
  if (Number.isNaN(fired) || Number.isNaN(start)) return null;
  return Math.max(0, start - fired);
}

export interface Health {
  total: number;
  succeeded: number;
  failed: number;
  rate: number | null;
  averageMs: number | null;
}

/** Success rate and average duration over the finished runs given (runs that
 * had nothing to do, SKIPPED, count for neither). */
export function health(runs: RunSummary[]): Health {
  const finished = runs.filter((r) => !isActive(r.status) && r.status !== 'SKIPPED');
  const succeeded = finished.filter((r) => r.status === 'SUCCEEDED').length;
  const failed = finished.filter((r) => FAILED.includes(r.status)).length;
  const durations = finished.map((r) => r.duration_ms).filter((d): d is number => typeof d === 'number');
  return {
    total: finished.length,
    succeeded,
    failed,
    rate: finished.length ? succeeded / finished.length : null,
    averageMs: durations.length ? durations.reduce((a, b) => a + b, 0) / durations.length : null,
  };
}

/** How much a job needs looking at: a failing last run (0), running (1), the rest (2). */
export function attentionRank(job: JobView): number {
  return job.last_run && FAILED.includes(job.last_run.status) ? 0 : job.running > 0 ? 1 : 2;
}

/** The "needs attention first" order as one sortable number: the rank, then the next tick. */
export function attentionValue(job: JobView): number {
  const next = job.next_at ? Date.parse(job.next_at) : NaN;
  // Ticks are milliseconds since 1970 (13 digits); no tick sorts last within its rank.
  return attentionRank(job) * 1e14 + (Number.isNaN(next) ? 1e14 - 1 : next);
}

/** Jobs needing attention first: failing last run, then running, then by next tick. */
export function sortJobs(jobs: JobView[]): JobView[] {
  return [...jobs].sort((a, b) => attentionValue(a) - attentionValue(b) || a.key.localeCompare(b.key));
}

export const isWorkflow = (job: Pick<JobView, 'kind'>) => job.kind === 'workflow';

/** What an orchestration is: a plain job, a workflow, or a pipeline (a workflow named `pipeline.<slug>`). */
export type JobKind = 'job' | 'workflow' | 'pipeline';

/** What the Kind column and a job's page say of it: a plain job is an "orchestration". */
export const KIND_LABELS: Record<JobKind, Message> = {
  job: msg('settings.platform.system.orchestrations.kind.job'),
  workflow: msg('settings.platform.system.orchestrations.kind.workflow'),
  pipeline: msg('settings.platform.system.orchestrations.kind.pipeline'),
};

export function jobKind(job: Pick<JobView, 'kind' | 'name'>): JobKind {
  if (!isWorkflow(job)) return 'job';
  return job.name.startsWith('pipeline.') ? 'pipeline' : 'workflow';
}

/**
 * How an orchestration starts, its "type": an automation has a schedule (a `cron` or `every`
 * trigger), an event one only listens to events, a manual one has no trigger (Run now, the
 * API, another job).
 */
export type TriggerClass = 'automation' | 'event' | 'manual';
export type TypeFilter = 'all' | TriggerClass;

const SCHEDULED = ['cron', 'every'];

export function triggerClass(job: Pick<JobView, 'triggers'>): TriggerClass {
  if (job.triggers.some((t) => SCHEDULED.includes(t.kind))) return 'automation';
  return job.triggers.length ? 'event' : 'manual';
}

export const TYPE_LABELS: Record<TriggerClass, Message> = {
  automation: msg('settings.platform.system.orchestrations.type.automation'),
  event: msg('settings.platform.system.orchestrations.type.event'),
  manual: msg('settings.platform.system.orchestrations.type.manual'),
};

// Events is not offered as a filter for now: jobs started by another job read "manual"
// (#1678: record a job-triggered run as such). A `?type=event` link still reads.
export const TYPE_FILTERS: { value: TypeFilter; label: Message }[] = [
  { value: 'all', label: msg('settings.platform.system.orchestrations.typeFilter.all') },
  { value: 'automation', label: msg('settings.platform.system.orchestrations.typeFilter.automation') },
  { value: 'manual', label: msg('settings.platform.system.orchestrations.typeFilter.manual') },
];

/** The run trigger (`RunSummary.trigger.kind`, the runs API's `trigger`) a type stands for. */
export const RUN_TRIGGER_OF: Record<TriggerClass, string> = {
  automation: 'schedule',
  event: 'event',
  manual: 'manual',
};

function isTypeFilter(value: string | null): value is TypeFilter {
  return value === 'all' || value === 'automation' || value === 'event' || value === 'manual';
}

export interface JobFacets {
  module: string | null;
  type: TypeFilter;
}

/** The jobs the module and type pickers and the search keep. */
export function filterJobs(jobs: JobView[], text: string, facets: JobFacets = { module: null, type: 'all' }): JobView[] {
  const needle = text.trim().toLowerCase();
  return jobs.filter(
    (j) =>
      (!facets.module || j.module_id === facets.module) &&
      (facets.type === 'all' || triggerClass(j) === facets.type) &&
      (!needle ||
        j.name.toLowerCase().includes(needle) ||
        j.module_id.toLowerCase().includes(needle) ||
        j.description.toLowerCase().includes(needle)),
  );
}

/** The modules that declare jobs, sorted by their label, for the Module picker. */
export function jobModules(jobs: JobView[]): { value: string; label: string }[] {
  const ids = [...new Set(jobs.map((j) => j.module_id))];
  return ids
    .map((id) => ({ value: id, label: moduleLabel(id) }))
    .sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }) || a.value.localeCompare(b.value));
}

/** The last segment of a dotted module id, for compact labels. */
export function moduleLabel(moduleId: string): string {
  const parts = moduleId.split('.');
  return parts[parts.length - 1] || moduleId;
}

/** The page's tabs: Orchestrations, Runs. An old link's `view=overview` opens Orchestrations. */
export type JobsView = 'overview' | 'jobs' | 'runs';
const VIEWS: readonly JobsView[] = ['overview', 'jobs', 'runs'];

export interface JobsLocation extends JobFacets {
  view: JobsView;
  job: string | null;
  run: string | null;
  statuses: string[];
}

/** The URL of a location: its tab always named (`?view=jobs`, `runs`, `overview`), so a link
 *  says where it opens. `_defaultView`: the tab a link without `view` opens (`decodeJobsLocation`). */
export function encodeJobsLocation(
  location: JobsLocation,
  params: URLSearchParams,
  _defaultView: JobsView = 'overview',
): URLSearchParams {
  const next = new URLSearchParams(params.toString());
  // `kind` was the job/workflow filter before the type picker: dropped from old links.
  for (const key of ['view', 'job', 'run', 'status', 'kind', 'module', 'type']) next.delete(key);
  next.set('view', location.view);
  if (location.module) next.set('module', location.module);
  if (location.type !== 'all') next.set('type', location.type);
  if (location.job) next.set('job', location.job);
  if (location.run) next.set('run', location.run);
  if (location.statuses.length) next.set('status', location.statuses.join(','));
  return next;
}

export function decodeJobsLocation(params: URLSearchParams, defaultView: JobsView = 'overview'): JobsLocation {
  const asked = params.get('view');
  const view = VIEWS.find((v) => v === asked) ?? defaultView;
  const statuses = (params.get('status') ?? '').split(',').filter(Boolean);
  const type = params.get('type');
  return {
    view,
    job: params.get('job'),
    run: params.get('run'),
    statuses,
    module: params.get('module') || null,
    type: isTypeFilter(type) ? type : 'all',
  };
}

/** "<module_id>/<rest>" split on the first "/" (module ids have no "/"). */
export function splitKey(key: string): [string, string] {
  const at = key.indexOf('/');
  return at < 0 ? [key, ''] : [key.slice(0, at), key.slice(at + 1)];
}

export interface StepBar {
  step: RunStep;
  /** Milliseconds from the first step's start; null before it has a start time. */
  offsetMs: number | null;
  /** Its duration, or how long it has been running. */
  durationMs: number | null;
  /** Position and width within the whole timeline, in percent (for the bar). */
  left: number;
  width: number;
}

/** The steps laid out on one time axis: where each starts and how long it takes. */
export function stepBars(steps: RunStep[], now: number = Date.now()): StepBar[] {
  const starts = steps.map((s) => ms(s.started_at)).filter((t) => !Number.isNaN(t));
  const origin = starts.length ? Math.min(...starts) : NaN;
  const measured = steps.map((step) => {
    const start = ms(step.started_at);
    const end = step.finished_at ? ms(step.finished_at) : step.status === 'RUNNING' ? now : NaN;
    const duration =
      step.duration_ms !== null && step.duration_ms !== undefined
        ? step.duration_ms
        : Number.isNaN(start) || Number.isNaN(end)
          ? null
          : Math.max(0, end - start);
    return { step, offset: Number.isNaN(start) || Number.isNaN(origin) ? null : start - origin, duration };
  });
  const total = Math.max(1, ...measured.map((m) => (m.offset ?? 0) + (m.duration ?? 0)));
  return measured.map(({ step, offset, duration }) => ({
    step,
    offsetMs: offset,
    durationMs: duration,
    left: offset === null ? 0 : (offset / total) * 100,
    // Never invisible: a step shorter than a pixel still shows as a mark.
    width: Math.max(0.8, duration === null ? 0 : (duration / total) * 100),
  }));
}

export type TruncatedResult = { bytes?: number; preview: string };

/**
 * A result cut for display: the API's ``{truncated: true, bytes, preview}``, or the
 * job host's own marker for a result over what a run record keeps,
 * ``{truncated: true, preview}`` (no byte count).
 */
export function truncatedResult(value: unknown): TruncatedResult | null {
  if (!value || typeof value !== 'object') return null;
  const v = value as Record<string, unknown>;
  if (v.truncated !== true || typeof v.preview !== 'string') return null;
  return typeof v.bytes === 'number' ? { bytes: v.bytes, preview: v.preview } : { preview: v.preview };
}
