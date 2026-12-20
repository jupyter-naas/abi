/**
 * Follow a workspace's board changes (`GET /api/work/workspaces/{id}/changes`, SSE).
 *
 * `EventSource` cannot send the auth header, so this reads the stream with `fetch` and
 * `withAuth` (raw `fetch`, not `authFetch`: a stream that stays open must not keep the
 * network indicator busy), as the agent session follower does.
 *
 * The stream has no replay and no `id:`: changes made while it was closed are lost. So
 * after each connect (the first one too) and after each `event: reset`, the caller reads
 * the whole board again (`onSync`). Never use a gap in a sequence to decide it.
 *
 * A dropped stream (the network, a 5xx, a 429, the end the server gives every 10 minutes)
 * connects again after 1 s, then twice as long after each failed try, up to 30 s. A try
 * counts as good only when the stream gave a message or stayed open `STEADY_MS`: a 200 that
 * closes at once is a failure too, so it never makes a connect (and full reads) each second.
 * A 404 or a 403 stops it: the feature is off for the caller, or the workspace is gone.
 */
import { getApiUrl } from '@/lib/config';
import { withAuth } from '@/stores/auth';
import { parseSseFrames } from '@/lib/agent-sessions/stream';
import { WORK_API, WorkApiError, errorFromBody } from './api';
import type { BoardChange } from './types';

export const CHANGED_EVENT = 'work.changed';
export const RESET_EVENT = 'reset';

export const FIRST_RETRY_MS = 1_000;
export const MAX_RETRY_MS = 30_000;
/** A stream open this long (or that gave a message) was a good try: the wait starts again at 1 s. */
export const STEADY_MS = 5_000;

/** The wait before the next try, after `failures` failed tries in a row. */
export function retryDelay(failures: number): number {
  return Math.min(MAX_RETRY_MS, FIRST_RETRY_MS * 2 ** Math.max(0, failures - 1));
}

export type ChangesState = 'connecting' | 'open' | 'reconnecting' | 'ended';

/** Why the board must be read again: a connect (the first, or after a drop), or a reset. */
export type SyncReason = 'connect' | 'reset';

export interface ChangesDeps {
  fetch: (url: string, init: RequestInit) => Promise<Response>;
  withAuth: (init: RequestInit) => Promise<RequestInit>;
  apiUrl: () => string;
  /** Waits `ms`, or less when `signal` aborts. */
  sleep: (ms: number, signal: AbortSignal) => Promise<void>;
  /** The time in ms (`Date.now`). */
  now?: () => number;
}

function abortableSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done() {
      clearTimeout(timer);
      signal.removeEventListener('abort', done);
      resolve();
    }
    signal.addEventListener('abort', done);
  });
}

const DEFAULT_DEPS: ChangesDeps = {
  fetch: (url, init) => fetch(url, init),
  withAuth,
  apiUrl: getApiUrl,
  sleep: abortableSleep,
  now: () => Date.now(),
};

/** A change's data, checked: null for anything else (never stop the page for it). */
export function readChange(data: string): BoardChange | null {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return null;
  }
  if (!value || typeof value !== 'object') return null;
  const change = value as Partial<BoardChange>;
  if (typeof change.workspace !== 'string' || !Array.isArray(change.documents)) return null;
  const project = typeof change.project === 'number' ? change.project : null;
  const documents = change.documents.filter(
    (d): d is BoardChange['documents'][number] =>
      Boolean(d) && typeof d === 'object' && typeof d.collection === 'string' && typeof d.id === 'string',
  );
  return {
    workspace: change.workspace,
    project,
    documents,
    ...(change.all ? { all: true } : {}),
    ...(typeof change.organisation === 'string' ? { organisation: change.organisation } : {}),
  };
}

/** The collections of a project's tasks: a document's id is its task's, or starts with it (`<task>:...`). */
export const TASK_COLLECTIONS: ReadonlySet<string> = new Set([
  'task_cards',
  'task_bodies',
  'task_events',
  'task_links',
  'task_landings',
  'pull_requests',
  'run_briefs',
  'runs',
]);
export const PROJECTS_COLLECTION = 'projects';
export const WORKFLOW_COLLECTIONS: ReadonlySet<string> = new Set(['workflows', 'workspace_workflows']);
/** A schedule's document: its id is `<project>:<schedule>`. */
export const SCHEDULES_COLLECTION = 'schedules';

/**
 * A schedule's document that a change names. A schedule has one document, in its project; a move
 * writes the new project's document, then deletes the old one, so a delete does not always mean
 * that the schedule is gone. The document's own version is the store's, not the schedule's
 * (`Schedule.version`): a move starts it again at 1, so the two are never compared.
 */
export interface ScheduleHeard {
  /** The project of the document (its id is `<project>:<schedule>`). */
  project: number;
  deleted: boolean;
}

/** What a change asks the page to read again. */
export interface ChangeReads {
  /** The workspace's projects. */
  projects: boolean;
  /** The workspace's workflows. */
  workflows: boolean;
  /** The project read again as a whole (`all`), or null. */
  project: number | null;
  /** The tasks it names, each with its newest version heard (null: deleted, or not given). */
  tasks: Map<number, { version: number | null; deleted: boolean }>;
  /** The schedules it names, each with its documents in the order of the change. */
  schedules: Map<number, ScheduleHeard[]>;
}

/** What `change` names: the reads that bring the board up to date. */
export function readsOf(change: BoardChange): ChangeReads {
  const reads: ChangeReads = { projects: false, workflows: false, project: null, tasks: new Map(), schedules: new Map() };
  if (change.all && change.project !== null) reads.project = change.project;
  for (const document of change.documents) {
    if (document.collection === PROJECTS_COLLECTION) {
      reads.projects = true;
    } else if (WORKFLOW_COLLECTIONS.has(document.collection)) {
      reads.workflows = true;
    } else if (document.collection === SCHEDULES_COLLECTION) {
      const [project, id, ...rest] = document.id.split(':');
      if (rest.length > 0 || !/^[1-9][0-9]{0,18}$/.test(project) || !/^[1-9][0-9]{0,18}$/.test(id ?? '')) continue;
      const heard = reads.schedules.get(Number(id)) ?? [];
      heard.push({ project: Number(project), deleted: document.deleted === true });
      reads.schedules.set(Number(id), heard);
    } else if (TASK_COLLECTIONS.has(document.collection) && change.project !== null) {
      const [head, ...tail] = document.id.split(':');
      // A run with its own id names no task.
      if (document.collection === 'runs' && tail.length === 0) continue;
      if (!/^[1-9][0-9]{0,18}$/.test(head)) continue;
      const id = Number(head);
      const kept = reads.tasks.get(id);
      // Only the task's card says its version and its deletion; its other documents ask a read.
      const own = document.collection === 'task_cards';
      const version = own && typeof document.version === 'number' ? document.version : null;
      reads.tasks.set(id, {
        version: version ?? kept?.version ?? null,
        deleted: (own && document.deleted === true) || (kept?.deleted ?? false),
      });
    }
  }
  return reads;
}

/** A refusal that a new try does not change. */
function isFinal(error: unknown): boolean {
  return error instanceof WorkApiError && (error.kind === 'not_found' || error.kind === 'forbidden');
}

/**
 * Follow the workspace's changes until `signal` aborts. `onSync` asks for a full read of the
 * board (after each connect, and each `reset`); `onChange` gets each change. Resolves when
 * `signal` aborts; rejects with a `WorkApiError` on a 404 or a 403 (no new try).
 */
export async function followChanges({
  workspaceId,
  signal,
  onChange,
  onSync,
  onState,
  deps = DEFAULT_DEPS,
}: {
  workspaceId: string;
  signal: AbortSignal;
  onChange: (change: BoardChange) => void;
  onSync: (reason: SyncReason) => void;
  onState?: (state: ChangesState) => void;
  deps?: ChangesDeps;
}): Promise<void> {
  const now = deps.now ?? (() => Date.now());
  let failures = 0;
  let first = true;
  while (!signal.aborted) {
    onState?.(first ? 'connecting' : 'reconnecting');
    first = false;
    let openedAt: number | null = null;
    let heard = false;
    try {
      const url = `${deps.apiUrl()}${WORK_API}/workspaces/${encodeURIComponent(workspaceId)}/changes`;
      const res = await deps.fetch(
        url,
        await deps.withAuth({ headers: { Accept: 'text/event-stream' }, signal, cache: 'no-store' }),
      );
      if (!res.ok || !res.body) {
        const body = await res.json().catch(() => null);
        throw errorFromBody(res.status, body, res.headers?.get?.('Retry-After') ?? null);
      }
      // Open: what changed while it was closed is not sent. Read it all again.
      openedAt = now();
      onState?.('open');
      onSync('connect');
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const { frames, rest } = parseSseFrames(buffer);
          buffer = rest;
          for (const frame of frames) {
            heard = true;
            if (frame.event === RESET_EVENT) {
              onSync('reset');
            } else if (frame.event === CHANGED_EVENT) {
              const change = readChange(frame.data);
              if (change) onChange(change);
            }
          }
        }
      } finally {
        reader.releaseLock?.();
      }
    } catch (error) {
      if (signal.aborted) break;
      if (isFinal(error)) {
        onState?.('ended');
        throw error;
      }
    }
    if (signal.aborted) break;
    // A good try (a message, or open long enough) starts the waits again at 1 s.
    if (heard || (openedAt !== null && now() - openedAt >= STEADY_MS)) failures = 0;
    failures += 1;
    onState?.('reconnecting');
    await deps.sleep(retryDelay(failures), signal);
  }
  onState?.('ended');
}
