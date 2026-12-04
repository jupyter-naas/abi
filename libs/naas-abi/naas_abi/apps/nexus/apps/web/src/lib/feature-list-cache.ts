import {
  defineResource,
  hasFreshResource,
  peekResource,
  readResource,
  resourceEpoch,
  useResourceCache,
  type ReadOptions,
  type ResourcePolicy,
} from '@/lib/resource-cache';

/**
 * Feature lists (Apps, Datasets, Vectors, Files views, the Office galleries, Code repos,
 * Marketplace, Tasks) on the shared resource cache, stale-while-revalidate:
 *
 * - a page or panel shows the list held for its workspace at once (`peekList`), fresh or not;
 * - within the list's TTL it asks nothing more; past it, it reads again in the background
 *   (`readList`) and swaps the answer in, without a spinner or an empty frame;
 * - a successful change made through `authFetch` drops the lists its path concerns (each
 *   policy's `invalidatedBy`); a change made elsewhere (an agent's tool, an event) calls
 *   `invalidateResource` itself;
 * - a session change (sign-out, View as, another user) or an IAM change drops every answer
 *   (`lib/resource-cache.ts`), and stores reset what they derived (`onResourceSessionChange`).
 *
 * Every key holds the workspace id: no list crosses workspaces. See
 * `docs/adr/20261204_feature_list_cache.md`.
 */

const SECOND = 1_000;
const MINUTE = 60 * SECOND;

/**
 * How long each list is reused without asking the API again. Past it, the list held is
 * still shown at once and read again in the background. A refusal (401/403/404) is never
 * kept longer than `RESOURCE_DENIED_TTL_MS` (15 s), whatever is written here.
 */
export const FEATURE_LIST_TTL_MS = {
  /** Installed apps: changed by the Marketplace and app settings (both invalidate); a remote catalog sits behind the read. */
  apps: 2 * MINUTE,
  /** Tables: orchestrations, pipelines and agents write tables outside the page, so a short window. */
  datasets: MINUTE,
  /** Row counts per namespace: each count reads every table of the namespace, the costliest read of the page. */
  datasetRows: MINUTE,
  /** Collections: agents upsert vectors outside the page (counts move). */
  vectors: MINUTE,
  /** The file system views the caller may open: they follow IAM, and an IAM change drops every answer anyway. */
  fileViews: 5 * MINUTE,
  /** Slides, Documents, Sheets items: Abi creates and renames them from the chat (its writes invalidate through their event). */
  officeProjects: 30 * SECOND,
  /** Office seed templates: they ship with the deployment. */
  officeTemplates: 10 * MINUTE,
  /** Code repositories: created and deleted from Code (invalidated); a push does not change the list. */
  codeRepos: 2 * MINUTE,
  /** Marketplace modules and its configuration: installs go through `/api/modules` (invalidated). */
  marketplace: 5 * MINUTE,
  /** Tasks, iterations and the feed: other members edit them; the store applies this tab's changes in place. */
  tasks: MINUTE,
  /** Tasks settings and the assignable members: edited rarely, from settings (invalidated). */
  tasksSettings: 5 * MINUTE,
} as const;

export type WorkspaceListParams = { workspaceId: string };

/** A list read per workspace (`?workspace_id=`): the workspace is its key. */
export function defineWorkspaceList(
  name: string,
  ttlMs: number,
  invalidatedBy: (path: string, params: WorkspaceListParams) => boolean,
): ResourcePolicy<WorkspaceListParams> {
  return defineResource<WorkspaceListParams>({
    name,
    ttlMs,
    key: ({ workspaceId }) => workspaceId,
    backendCache: false,
    invalidatedBy,
  });
}

/**
 * The list held for `params`, parsed, whatever its age; `fresh` while within its TTL. Null
 * when nothing is held (never read, invalidated, another session, a refusal), or when the
 * held body does not parse.
 */
export function peekList<P, T>(
  policy: ResourcePolicy<P>,
  params: P,
  parse: (body: unknown) => T,
): { data: T; fresh: boolean } | null {
  const held = peekResource(policy, params);
  if (!held) return null;
  try {
    return { data: parse(JSON.parse(held.body)), fresh: held.fresh };
  } catch {
    return null;
  }
}

/** Reads begun while no session is confirmed: nothing is kept, but they are still shared. */
const unkept = new Map<string, Promise<Response>>();

/**
 * Read a list through the cache: fresh from memory, else one request for every caller at
 * the same time. Before the session is confirmed nothing is kept, and callers at the same
 * time still share one request.
 */
export function readList<P>(
  policy: ResourcePolicy<P>,
  params: P,
  load: () => Promise<Response>,
  options: ReadOptions = {},
): Promise<Response> {
  resourceEpoch(); // brings the cache's session up to date
  if (options.cache || useResourceCache.getState().session !== null) {
    return readResource(policy, params, load, options);
  }
  const key = `${policy.name}\u0000${policy.key(params)}`;
  let running = unkept.get(key);
  if (!running) {
    running = load();
    unkept.set(key, running);
    const done = () => {
      if (unkept.get(key) === running) unkept.delete(key);
    };
    running.then(done, done);
  }
  return running.then((response) => response.clone());
}

/**
 * A fetcher (as the feature APIs take one) whose every call reads `policy`'s answer for
 * `params` through the cache: for an API object whose list call is the only one made with it.
 */
export function cachedFetch<P>(
  policy: ResourcePolicy<P>,
  params: P,
  base: (url: string, init?: RequestInit) => Promise<Response>,
  options: ReadOptions = {},
): (url: string, init?: RequestInit) => Promise<Response> {
  return (url, init) => readList(policy, params, () => base(url, init), options);
}

/**
 * Warm a list (rail hover): read it unless a fresh answer is held or a read is in flight.
 * Nothing happens before the session is confirmed (nothing would be kept); a failure is
 * left to the page, which reads again.
 */
export function prefetchList<P>(policy: ResourcePolicy<P>, params: P, load: () => Promise<Response>): void {
  resourceEpoch();
  if (useResourceCache.getState().session === null || hasFreshResource(policy, params)) return;
  void readResource(policy, params, load).catch(() => undefined);
}
