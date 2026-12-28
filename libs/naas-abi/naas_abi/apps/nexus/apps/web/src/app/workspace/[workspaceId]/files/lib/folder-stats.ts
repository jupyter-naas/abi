/**
 * A folder's size and file count (#1786 S3), computed by the API on demand and
 * cached there for 5 minutes (`/api/files/stats`).
 *
 * The rows of the open folder load their sizes lazily: a row asks when it comes into
 * view, a batcher per view sends at most 20 folders a call and one call at a time,
 * and the answers are kept per path here for as long as the API keeps them. A write
 * the page makes (upload, new folder, rename, delete, extract, save) drops the
 * written path, its ancestors and its descendants, so the rows that show them ask
 * again. The details of a folder offer "Calculate size" while its size is unknown or
 * was cut short ("more than 10,000 files").
 *
 * No React here: the API calls, the sentences, the cache and the batcher, each
 * tested on its own.
 */

import { authFetch } from '@/stores/auth';
import { msg, type Message, type Text } from '@/i18n/message';
import { formatDownloadBytes } from './download-errors';

export const STATS_API = '/api/files/stats';
/** The API's limit on the folders of one batch. */
export const MAX_STATS_BATCH = 20;
/** As long as the API keeps an answer (`files.stats.ttl_seconds`). */
export const FOLDER_STATS_TTL_MS = 5 * 60 * 1000;

/** A folder's size, as `GET /api/files/stats/{path}` answers it. */
export interface FolderStats {
  file_count: number;
  total_bytes: number;
  /** The count stopped at the API's limit: "more than". */
  truncated: boolean;
  computed_at: string;
}

/** The view a folder is asked in: the `scope` of the Files API and the workspace. */
export interface StatsContext {
  scope: string;
  workspaceId: string | null;
}

export type FolderStatsResult =
  | { ok: true; stats: FolderStats }
  | { ok: false; status: number; message: Text };

export type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

const defaultFetch: Fetcher = (url, init) => authFetch(url, init);

// -- the sentences -----------------------------------------------------------------------

// Messages of the catalog (`files.folderStats`), translated where they are shown.

export function formatFileCount(stats: FolderStats): Message {
  return msg('files.folderStats.files', { count: stats.file_count, more: stats.truncated ? 'yes' : 'no' });
}

export function formatFolderSize(stats: FolderStats): Message {
  return msg('files.folderStats.size', { size: formatDownloadBytes(stats.total_bytes), more: stats.truncated ? 'yes' : 'no' });
}

/** A row's label: "1.2 GB · 3,410 files", or "more than 10,000 files" when cut short. */
export function formatFolderStats(stats: FolderStats): Message {
  if (stats.truncated) return formatFileCount(stats);
  return msg('files.folderStats.summary', { size: formatDownloadBytes(stats.total_bytes), count: stats.file_count });
}

// -- the API -----------------------------------------------------------------------------

function viewParams(context: StatsContext): URLSearchParams {
  const params = new URLSearchParams();
  // My Files is the person's own: no workspace, as the other Files calls.
  if (context.scope !== 'my_drive' && context.workspaceId) params.set('workspace_id', context.workspaceId);
  params.set('scope', context.scope);
  return params;
}

export function statsUrl(path: string, context: StatsContext, refresh = false): string {
  const params = viewParams(context);
  if (refresh) params.set('refresh', 'true');
  return `${STATS_API}/${encodeURIComponent(path)}?${params.toString()}`;
}

async function failureOf(response: Response): Promise<{ ok: false; status: number; message: Text }> {
  let message: Text = msg('files.folderStats.failed', { status: response.status });
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === 'string' && body.detail) message = body.detail;
  } catch {
    // Not JSON: the status says it.
  }
  return { ok: false, status: response.status, message };
}

/** One folder. Never throws: a failure is a result with its sentence. */
export async function fetchFolderStats(
  path: string,
  context: StatsContext,
  options: { refresh?: boolean; fetcher?: Fetcher } = {},
): Promise<FolderStatsResult> {
  const fetcher = options.fetcher ?? defaultFetch;
  try {
    const response = await fetcher(statsUrl(path, context, options.refresh));
    if (!response.ok) return failureOf(response);
    const body = (await response.json()) as FolderStats & { path?: string };
    return {
      ok: true,
      stats: {
        file_count: body.file_count,
        total_bytes: body.total_bytes,
        truncated: body.truncated,
        computed_at: body.computed_at,
      },
    };
  } catch {
    return { ok: false, status: 0, message: msg('files.folderStats.connectionFailed') };
  }
}

interface BatchItem {
  path: string;
  stats: FolderStats | null;
  error: { status: number; detail: string } | null;
}

/** Up to 20 folders of one view, each answered on its own. Throws when the call fails. */
export async function fetchFolderStatsBatch(
  paths: string[],
  context: StatsContext,
  fetcher: Fetcher = defaultFetch,
): Promise<Map<string, FolderStatsResult>> {
  const body: Record<string, unknown> = { paths, workspace_id: context.workspaceId, scope: context.scope };
  if (context.scope === 'my_drive' || !context.workspaceId) delete body.workspace_id;
  const response = await fetcher(STATS_API, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`folder sizes: ${response.status}`);
  const { results } = (await response.json()) as { results?: BatchItem[] };
  const found = new Map<string, FolderStatsResult>();
  for (const item of results ?? []) {
    found.set(
      item.path,
      item.stats
        ? { ok: true, stats: item.stats }
        : { ok: false, status: item.error?.status ?? 500, message: item.error?.detail ?? msg('files.folderStats.unavailable') },
    );
  }
  return found;
}

// -- the cache ---------------------------------------------------------------------------

/** What is known of a folder: its size, or why it is not known (`stats` null). */
export interface FolderStatsEntry {
  stats: FolderStats | null;
  error: Text | null;
  at: number;
}

export interface FolderStatsCache {
  get(context: StatsContext, path: string): FolderStatsEntry | undefined;
  set(context: StatsContext, path: string, result: FolderStatsResult): void;
  /** Drops `path`, its ancestors and its descendants, in every view. */
  invalidate(...paths: string[]): void;
  subscribe(listener: () => void): () => void;
}

function trimmed(path: string): string {
  return path.replace(/^\/+|\/+$/g, '');
}

/** Whether a write at `written` changes the size of the folder at `folder`. */
export function changesFolder(written: string, folder: string): boolean {
  const w = trimmed(written);
  const f = trimmed(folder);
  return f === '' || w === f || w.startsWith(`${f}/`) || f.startsWith(`${w}/`);
}

export function createFolderStatsCache(
  options: { ttlMs?: number; now?: () => number } = {},
): FolderStatsCache {
  const ttl = options.ttlMs ?? FOLDER_STATS_TTL_MS;
  const now = options.now ?? (() => Date.now());
  const entries = new Map<string, { path: string; entry: FolderStatsEntry }>();
  const listeners = new Set<() => void>();
  const key = (context: StatsContext, path: string) =>
    `${context.scope}\n${context.workspaceId ?? ''}\n${trimmed(path)}`;
  const notify = () => {
    for (const listener of [...listeners]) listener();
  };

  return {
    get(context, path) {
      const id = key(context, path);
      const found = entries.get(id);
      if (!found) return undefined;
      if (now() - found.entry.at >= ttl) {
        entries.delete(id);
        return undefined;
      }
      return found.entry;
    },
    set(context, path, result) {
      const entry: FolderStatsEntry = result.ok
        ? { stats: result.stats, error: null, at: now() }
        : { stats: null, error: result.message, at: now() };
      entries.set(key(context, path), { path: trimmed(path), entry });
      notify();
    },
    invalidate(...paths) {
      let dropped = false;
      for (const [id, { path }] of entries) {
        if (paths.some((written) => changesFolder(written, path))) {
          entries.delete(id);
          dropped = true;
        }
      }
      if (dropped) notify();
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

/** The page's cache: what the rows, the details and the files store's writes share. */
export const folderStatsCache = createFolderStatsCache();

/** Called by every write of the Files page with the paths it wrote. */
export function invalidateFolderStats(...paths: (string | null | undefined)[]): void {
  const written = paths.filter((path): path is string => typeof path === 'string');
  if (written.length > 0) folderStatsCache.invalidate(...written);
}

// -- the rows of a view ------------------------------------------------------------------

export interface FolderStatsBatcher {
  /** A row in view wants its size: asked with the next batch unless known or asked. */
  request(path: string): void;
  inFlight(): boolean;
  /** The view was left: nothing more is asked. */
  dispose(): void;
}

/** How long the rows that come into view together are gathered before a call. */
export const GATHER_MS = 30;

/**
 * Sends the folders the rows of one view ask for, at most `maxBatch` a call and
 * one call at a time; what comes back goes into `cache`. The rows of a page come
 * into view together: a call waits `GATHER_MS` for them (`schedule`). A failed call
 * is kept as a failure of each of its folders (the details' "Calculate size" asks
 * again).
 */
export function createFolderStatsBatcher(options: {
  context: StatsContext;
  cache: FolderStatsCache;
  fetchBatch?: (paths: string[], context: StatsContext) => Promise<Map<string, FolderStatsResult>>;
  maxBatch?: number;
  schedule?: (run: () => void) => void;
}): FolderStatsBatcher {
  const { context, cache } = options;
  const fetchBatch = options.fetchBatch ?? ((paths, ctx) => fetchFolderStatsBatch(paths, ctx));
  const maxBatch = Math.min(options.maxBatch ?? MAX_STATS_BATCH, MAX_STATS_BATCH);
  const schedule = options.schedule ?? ((run) => void setTimeout(run, GATHER_MS));
  const queue: string[] = [];
  const asking = new Set<string>();
  let busy = false;
  let scheduled = false;
  let disposed = false;

  const pump = async () => {
    if (busy || disposed || queue.length === 0) return;
    busy = true;
    const paths = queue.splice(0, maxBatch);
    try {
      const results = await fetchBatch(paths, context);
      if (!disposed) {
        for (const path of paths) {
          cache.set(context, path, results.get(path) ?? { ok: false, status: 500, message: msg('files.folderStats.unavailable') });
        }
      }
    } catch {
      if (!disposed) {
        for (const path of paths) {
          cache.set(context, path, { ok: false, status: 0, message: msg('files.folderStats.loadFailed') });
        }
      }
    } finally {
      for (const path of paths) asking.delete(path);
      busy = false;
    }
    void pump();
  };

  return {
    request(path) {
      if (disposed || asking.has(path) || cache.get(context, path)) return;
      asking.add(path);
      queue.push(path);
      if (busy || scheduled) return; // the call under way takes it next
      scheduled = true;
      schedule(() => {
        scheduled = false;
        void pump();
      });
    },
    inFlight: () => busy,
    dispose() {
      disposed = true;
      queue.length = 0;
    },
  };
}

// -- the details of a folder ---------------------------------------------------------------

export interface FolderDetailsView {
  size: Text;
  files: Text;
  /** "Calculate size" while the size is unknown, failed, or was cut short. */
  action: 'calculate' | null;
  /** The action lists the folder again rather than read the API's cache. */
  refresh: boolean;
  error?: Text;
}

export function folderDetailsView(entry: FolderStatsEntry | undefined): FolderDetailsView {
  if (!entry) return { size: '—', files: '—', action: 'calculate', refresh: false };
  if (!entry.stats) {
    return { size: '—', files: '—', action: 'calculate', refresh: true, error: entry.error ?? undefined };
  }
  return {
    size: formatFolderSize(entry.stats),
    files: formatFileCount(entry.stats),
    action: entry.stats.truncated ? 'calculate' : null,
    refresh: entry.stats.truncated,
  };
}

/** "Calculate size": asks the folder alone and keeps the answer (or the failure). */
export async function calculateFolderSize(
  path: string,
  context: StatsContext,
  options: { cache?: FolderStatsCache; refresh?: boolean; fetcher?: Fetcher } = {},
): Promise<FolderStatsResult> {
  const cache = options.cache ?? folderStatsCache;
  const result = await fetchFolderStats(path, context, { refresh: options.refresh, fetcher: options.fetcher });
  cache.set(context, path, result);
  return result;
}
