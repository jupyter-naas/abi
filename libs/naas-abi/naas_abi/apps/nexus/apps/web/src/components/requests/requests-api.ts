/**
 * The Requests page's one data client: a frame's figures and its requests, newest first, across
 * actors. A page passes it (`api`) or the page makes the one of its `scope`; tests pass a fake.
 */
import { authFetch } from '@/stores/auth';
import { query, type Failure, type Fetch, type Result } from '@/app/settings/system/data/data-api';
import type { LiveRequestsStream } from './requests-live';
import type { RequestsPage, RequestsScope, RequestsSummary } from './requests-types';

export const REQUESTS_API = '/api/admin/requests';
/** Requests read per page of the Requests tab. */
export const REQUESTS_PAGE = 100;

export interface RequestsQuery {
  since?: string;
  until?: string;
  actor?: string;
  q?: string;
  /** The cursor of an older page (`next`). */
  before?: string | null;
  limit?: number;
}

export interface RequestsApi {
  summary(frame: { since: string; until: string; actor?: string }): Promise<Result<RequestsSummary>>;
  /** Newest first. */
  requests(q: RequestsQuery): Promise<Result<RequestsPage>>;
  /** The requests recorded from now on (`requests-live`); the API's stream when left out. */
  live?: LiveRequestsStream;
}

async function call<T>(fetcher: Fetch, path: string): Promise<Result<T>> {
  let res: Response;
  try {
    res = await fetcher(`${REQUESTS_API}${path}`);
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
  return failure;
}

/** The query of a requests read: the API's parameter names, empty ones left out. */
export function requestsPath(q: RequestsQuery): string {
  return `/recent${query({
    limit: q.limit ?? REQUESTS_PAGE,
    since: q.since ?? null,
    until: q.until ?? null,
    actor: q.actor || null,
    q: q.q || null,
    before: q.before || null,
  })}`;
}

export function createRequestsApi(_scope: RequestsScope = 'platform', fetcher: Fetch = authFetch): RequestsApi {
  return {
    summary: ({ since, until, actor }) => call(fetcher, `/summary${query({ since, until, actor: actor || null })}`),
    requests: async (q) => {
      const read = await call<RequestsPage>(fetcher, requestsPath(q));
      if (!read.ok) return read;
      const page = read.data;
      return { ok: true, data: { requests: Array.isArray(page?.requests) ? page.requests : [], next: page?.next ?? null } };
    },
  };
}
