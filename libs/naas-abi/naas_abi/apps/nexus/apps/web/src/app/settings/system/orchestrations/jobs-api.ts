import { authFetch } from '@/stores/auth';
import { query, type Failure, type Fetch, type Result } from '../data/data-api';
import type { JobFailures, JobsOverview, RunDetail, RunsPage } from './jobs-types';

export const JOBS_API = '/api/admin/system/jobs';

/** The same routes in a workspace, narrowed to what the person may see there. */
export function workspaceJobsApi(workspaceId: string): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/orchestrations`;
}

export interface RunFilters {
  module?: string | null;
  job?: string | null;
  statuses?: string[];
  trigger?: string | null;
  before?: string | null;
  limit?: number;
  /** Without statuses: the ticks that had nothing to do (SKIPPED) too (the timeline's). */
  includeSkipped?: boolean;
}

export interface JobsApi {
  /** Reads take an optional ``signal``: a poll aborts the request it no longer needs. */
  overview(signal?: AbortSignal): Promise<Result<JobsOverview>>;
  runs(filters?: RunFilters, signal?: AbortSignal): Promise<Result<RunsPage>>;
  run(moduleId: string, runId: string, signal?: AbortSignal): Promise<Result<RunDetail>>;
  trigger(moduleId: string, job: string, payload: Record<string, unknown>): Promise<Result<{ run_id: string; key: string }>>;
  cancel(moduleId: string, runId: string): Promise<Result<{ ok: boolean }>>;
  /** Pause (or resume) a job's schedules: their ticks are recorded skipped, not run. */
  pause(moduleId: string, job: string, paused: boolean): Promise<Result<{ paused: boolean }>>;
  /** Runs that failed since ``since`` (ISO); the last day without one. */
  failures(since?: string | null, signal?: AbortSignal): Promise<Result<JobFailures>>;
}

async function callAt<T>(fetcher: Fetch, path: string, init?: RequestInit, base: string = JOBS_API): Promise<Result<T>> {
  let res: Response;
  try {
    res = await fetcher(`${base}${path}`, init);
  } catch (error) {
    return { ok: false, status: 0, reason: error instanceof Error ? error.message : String(error) };
  }
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (res.ok) return { ok: true, data: body as T };
  const detail = (body as { detail?: unknown } | null)?.detail;
  const failure: Failure = { ok: false, status: res.status, reason: res.statusText || `HTTP ${res.status}` };
  if (typeof detail === 'string') failure.reason = detail;
  else if (detail && typeof detail === 'object') {
    const d = detail as Record<string, unknown>;
    if (typeof d.reason === 'string') failure.reason = d.reason;
    if (typeof d.source === 'string') failure.source = d.source;
    if (Array.isArray(d.errors)) {
      failure.errors = d.errors
        .filter((e): e is { path: string; message: string } => typeof e?.message === 'string')
        .map((e) => ({ path: typeof e.path === 'string' ? e.path : '', message: e.message }));
    }
  } else if (Array.isArray(detail) && detail.length) {
    // FastAPI's own validation errors (a body that is not an object).
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === 'string') failure.reason = first.msg;
  }
  return failure;
}

const seg = (value: string) => encodeURIComponent(value);

/** The jobs API at `base`: the platform's (`JOBS_API`) or a workspace's (`workspaceJobsApi`). */
export function createJobsApi(fetcher: Fetch = authFetch, base: string = JOBS_API): JobsApi {
  const call = <T,>(f: Fetch, path: string, init?: RequestInit) => callAt<T>(f, path, init, base);
  return {
    overview: (signal) => call(fetcher, '', { signal }),
    runs: (f = {}, signal) =>
      call(
        fetcher,
        `/runs${query({
          module: f.module,
          job: f.job,
          status: f.statuses?.length ? f.statuses.join(',') : null,
          trigger: f.trigger,
          before: f.before,
          limit: f.limit,
          include_skipped: f.includeSkipped ? 'true' : null,
        })}`,
        { signal },
      ),
    run: (moduleId, runId, signal) => call(fetcher, `/runs/${seg(moduleId)}/${seg(runId)}`, { signal }),
    trigger: (moduleId, job, payload) =>
      call(fetcher, `/${seg(moduleId)}/${seg(job)}/trigger`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ payload }),
      }),
    cancel: (moduleId, runId) => call(fetcher, `/runs/${seg(moduleId)}/${seg(runId)}/cancel`, { method: 'POST' }),
    pause: (moduleId, job, paused) =>
      call(fetcher, `/${seg(moduleId)}/${seg(job)}/pause`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paused }),
      }),
    failures: (since, signal) => call(fetcher, `/failures${query({ since })}`, { signal }),
  };
}
