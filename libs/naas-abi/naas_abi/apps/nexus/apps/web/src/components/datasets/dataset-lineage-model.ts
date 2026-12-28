/**
 * Lineage, namespace → module → jobs (#1684): which module publishes a dataset namespace, and
 * that module's Orchestrations jobs. Nothing records which job wrote which table, so this is
 * the namespace's module and every job of it.
 *
 * **How a namespace names its module.** There is no registry of who writes a namespace; the
 * conventions the platform follows are:
 *
 * - a remote module writes in `m_<slug>_<digest>` (`naas_abi_core.services.iam.modules.
 *   dataset_namespace`): `<slug>` is its module id in lower case, every other character an
 *   underscore (`acme.crm` → `acme_crm`), `<digest>` 12 hex characters of its project and id;
 * - an engine module picks its own name: by convention its id's slug (`acme.crm` →
 *   `acme_crm`) or the slug of its id's last part (`intelligence.proposal_intelligence` →
 *   `proposal_intelligence`).
 *
 * The match is tried in that order against the modules that have jobs; a namespace that
 * matches none (or several, equally) has no module: a normal outcome, shown as such.
 */
import type { JobTrigger, JobView, RunSummary } from '@/app/settings/system/orchestrations/jobs-types';
import { msg, type Text } from '@/i18n/message';
import { systemViewPath } from '@/app/settings/system/system-tabs';
import { scheduleIntervals, triggerIntervalMs } from './dataset-freshness';
import type { DatasetsScope } from './datasets-types';

/** A module id as a namespace writes it: lower case, every other character an underscore. */
export function namespaceSlug(moduleId: string): string {
  return moduleId
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

const REMOTE = /^m_(?:(.+)_)?[0-9a-f]{12}$/;

/** The one module of `moduleIds` that `match` keeps, or null for none or several. */
function only(moduleIds: readonly string[], match: (id: string) => boolean): string | null {
  const found = moduleIds.filter(match);
  return found.length === 1 ? found[0] : null;
}

/** The module (of `moduleIds`) that publishes `namespace`, or null when none clearly does. */
export function moduleForNamespace(namespace: string, moduleIds: Iterable<string>): string | null {
  const ids = [...new Set(moduleIds)];
  const remote = REMOTE.exec(namespace);
  if (remote) {
    const slug = remote[1] ?? '';
    const found = only(ids, (id) => namespaceSlug(id) === slug);
    if (found) return found;
  }
  const whole = only(ids, (id) => namespaceSlug(id) === namespace);
  if (whole) return whole;
  return only(ids, (id) => {
    const last = id.split('.').pop() ?? id;
    return last !== id && namespaceSlug(last) === namespace;
  });
}

/** Where a job opens in Orchestrations: the workspace's page, or Platform Settings'. */
export function orchestrationsJobHref(scope: DatasetsScope, workspaceId: string | null | undefined, jobKey: string): string {
  const query = new URLSearchParams({ view: 'jobs', job: jobKey }).toString();
  const base =
    scope === 'workspace' && workspaceId
      ? `/workspace/${encodeURIComponent(workspaceId)}/orchestrations`
      : systemViewPath('orchestrations');
  return `${base}?${query}`;
}

export interface DatasetJobTrigger {
  kind: string;
  spec: string;
  timeZone: string;
  /** "Every 10 minutes", as Orchestrations says it. */
  summary: string;
  nextAt: string | null;
  /** Cron and every: its interval in milliseconds (`dataset-freshness`); null otherwise. */
  intervalMs: number | null;
}

export interface DatasetJobRun {
  runId: string;
  status: string;
  startedAt: string | null;
  durationMs: number | null;
}

/** A job of the module that publishes a namespace, as the Datasets pages show it. */
export interface DatasetJob {
  /** `<module_id>/<name>`, Orchestrations' key. */
  key: string;
  moduleId: string;
  name: string;
  kind: 'job' | 'workflow';
  description: string;
  triggers: DatasetJobTrigger[];
  /** Its schedules are paused. */
  paused: boolean;
  lastRun: DatasetJobRun | null;
  /** The job in Orchestrations. */
  href: string;
}

export interface NamespaceLineage {
  namespace: string;
  /** The module that publishes it, null when none clearly does. */
  moduleId: string | null;
  /** That module's jobs, A–Z; empty without a module. */
  jobs: DatasetJob[];
  /** The intervals of their schedules (ms), for `freshness`; empty without one. */
  intervalsMs: number[];
}

function toRun(run: RunSummary | null): DatasetJobRun | null {
  if (!run) return null;
  return { runId: run.run_id, status: run.status, startedAt: run.started_at, durationMs: run.duration_ms };
}

function toTrigger(trigger: JobTrigger, now: number): DatasetJobTrigger {
  return {
    kind: trigger.kind,
    spec: trigger.spec,
    timeZone: trigger.time_zone,
    summary: trigger.summary,
    nextAt: trigger.next_at,
    intervalMs: triggerIntervalMs(trigger, now),
  };
}

/** An Orchestrations job as a `DatasetJob`, `href` its link. */
export function toDatasetJob(job: JobView, href: string, now: number): DatasetJob {
  return {
    key: job.key,
    moduleId: job.module_id,
    name: job.name,
    kind: job.kind,
    description: job.description,
    triggers: job.triggers.map((trigger) => toTrigger(trigger, now)),
    paused: Boolean(job.paused),
    lastRun: toRun(job.last_run),
    href,
  };
}

/**
 * The lineage of `namespace` among `jobs` (the Orchestrations overview): its module, that
 * module's jobs (`link` gives each its Orchestrations link) and their schedule intervals.
 */
export function namespaceLineage(
  namespace: string,
  jobs: readonly JobView[],
  link: (jobKey: string) => string,
  now: number,
): NamespaceLineage {
  const moduleId = moduleForNamespace(
    namespace,
    jobs.map((job) => job.module_id),
  );
  if (!moduleId) return { namespace, moduleId: null, jobs: [], intervalsMs: [] };
  const own = jobs
    .filter((job) => job.module_id === moduleId)
    .sort((a, b) => a.name.localeCompare(b.name) || a.key.localeCompare(b.key));
  return {
    namespace,
    moduleId,
    jobs: own.map((job) => toDatasetJob(job, link(job.key), now)),
    intervalsMs: scheduleIntervals(own, now),
  };
}

/** Where a module's jobs open in Orchestrations: the Jobs view filtered on it (`?module=`). */
export function orchestrationsModuleHref(scope: DatasetsScope, workspaceId: string | null | undefined, moduleId: string): string {
  const query = new URLSearchParams({ view: 'jobs', module: moduleId }).toString();
  const base =
    scope === 'workspace' && workspaceId
      ? `/workspace/${encodeURIComponent(workspaceId)}/orchestrations`
      : systemViewPath('orchestrations');
  return `${base}?${query}`;
}

/**
 * A module id as people read it: a remote module's `m_<slug>_<digest>` reads `<slug>` (the
 * whole id in its tooltip, `full`); any other id reads as it is (`full` null).
 */
export function readableModule(moduleId: string): { label: string; full: string | null } {
  const remote = REMOTE.exec(moduleId);
  if (remote && remote[1]) return { label: remote[1], full: moduleId };
  return { label: moduleId, full: null };
}

const SCHEDULED_KINDS = ['cron', 'every'];

/** A job that runs on a schedule (a cron or every trigger). */
export function isScheduledJob(job: Pick<DatasetJob, 'triggers'>): boolean {
  return job.triggers.some((trigger) => SCHEDULED_KINDS.includes(trigger.kind));
}

/** How a job starts, in one line: its triggers' summaries ("Every 1 hour · …"), "Manual" without one. */
export function triggersSummary(job: Pick<DatasetJob, 'triggers'>): Text {
  const summaries = job.triggers.map((trigger) => trigger.summary || trigger.spec || trigger.kind).filter(Boolean);
  return summaries.length > 0 ? summaries.join(' · ') : msg('datasets.lineage.manual');
}

/** When a job runs next (the soonest of its triggers), null when paused or unknown. */
export function jobNextAt(job: Pick<DatasetJob, 'triggers' | 'paused'>): string | null {
  if (job.paused) return null;
  let soonest: { iso: string; at: number } | null = null;
  for (const trigger of job.triggers) {
    const at = trigger.nextAt ? Date.parse(trigger.nextAt) : NaN;
    if (!Number.isNaN(at) && (!soonest || at < soonest.at)) soonest = { iso: trigger.nextAt!, at };
  }
  return soonest?.iso ?? null;
}
