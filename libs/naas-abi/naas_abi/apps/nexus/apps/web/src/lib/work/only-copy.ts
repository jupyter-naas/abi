/**
 * What goes with a task that is archived or deleted: its sandboxes, with the work that is nowhere
 * else. A task of a project that names no repository finishes with nothing on a branch
 * (`Landing.nothing`): its sandbox and its files hold the only copy. Any other sandbox is looked
 * into now, for work that is not on the forge. A parent takes its subtasks along; an archive leaves
 * those whose work is not settled on the board. The dialogs of Archive and Delete say it before the
 * person confirms.
 */
import { msg, translate } from '@/i18n/message';
import { isWorkError, type WorkApi } from './api';
import { nothingToLand } from './landing';
import type { Task } from './types';

/** What does not answer within this time counts as not read: the dialog never waits for ever. The server itself answers within some 20 s, the time a stopped sandbox may need to start. */
export const ONLY_COPY_READ_MS = 30_000;

/** What the person is about to do. */
export type Going = 'archive' | 'delete';

export interface OnlyCopies {
  /** The task holds the only copy of its own work. */
  own: boolean;
  /** A sandbox of the task holds work that is not on the forge. */
  unpushed: boolean;
  /** How many of its subtasks hold the only copy of theirs. */
  subtasks: number;
  /** A landing or a sandbox was not read, of the task or of a subtask: nobody knows for that one. */
  unread: boolean;
}

/** Whether work that is nowhere else goes. */
export function loses(copies: OnlyCopies): boolean {
  return copies.own || copies.unpushed || copies.subtasks > 0;
}

/** Whether there is something to say before the task goes. */
export function warns(copies: OnlyCopies): boolean {
  return loses(copies) || copies.unread;
}

/** What one task holds that is nowhere else; `unread`: some of it was not read. */
interface Held {
  own: boolean;
  unpushed: boolean;
  unread: boolean;
}

/** The landings that settle a task's work. */
const SETTLED: ReadonlySet<string> = new Set(['landed', 'discarded']);

const NOTHING_HELD: Held = { own: false, unpushed: false, unread: false };

/** The task and its subtasks, read now. It never fails: `unread` says what it could not read. */
export async function readOnlyCopies(
  api: Pick<WorkApi, 'landing' | 'checkSandboxes'>,
  task: Pick<Task, 'id' | 'subtask_ids'>,
  going: Going,
  timeoutMs = ONLY_COPY_READ_MS,
): Promise<OnlyCopies> {
  const late = new AbortController();
  const timer = setTimeout(() => late.abort(), timeoutMs);
  const stopped = new Promise<null>((resolve) => late.signal.addEventListener('abort', () => resolve(null), { once: true }));
  /** The answer; `gone`: no such task; null: not read, or not in time. */
  const ask = <T>(read: Promise<T>): Promise<T | 'gone' | null> =>
    Promise.race([read.catch((error: unknown) => (isWorkError(error, 'not_found') ? ('gone' as const) : null)), stopped]);
  const holds = async (id: number, subtask: boolean): Promise<Held> => {
    const [state, sandboxes] = await Promise.all([ask(api.landing(id, late.signal)), ask(api.checkSandboxes(id, late.signal))]);
    // A subtask deleted meanwhile takes nothing along.
    if (subtask && (state === 'gone' || sandboxes === 'gone')) return NOTHING_HELD;
    const landing = state !== null && state !== 'gone' ? state.landing : undefined;
    // An archive leaves a subtask whose work is not settled on the board.
    if (subtask && going === 'archive' && landing && !SETTLED.has(landing.status)) return NOTHING_HELD;
    const own = nothingToLand(landing);
    const looked = sandboxes !== null && sandboxes !== 'gone' ? sandboxes.items : null;
    return {
      own,
      unpushed: !own && (looked ?? []).some((kept) => kept.only_copy === true),
      unread: landing === undefined || looked === null || looked.some((kept) => kept.only_copy === null),
    };
  };
  try {
    const [own, ...subtasks] = await Promise.all([holds(task.id, false), ...task.subtask_ids.map((id) => holds(id, true))]);
    return {
      own: own.own,
      unpushed: own.unpushed,
      subtasks: subtasks.filter((held) => held.own || held.unpushed).length,
      unread: [own, ...subtasks].some((held) => held.unread),
    };
  } finally {
    clearTimeout(timer);
  }
}

/** The lines the dialog adds; `null`: still being read. Empty when nothing is lost. */
export function onlyCopyLines(copies: OnlyCopies | null): string[] {
  if (copies === null) return [translate(msg('work.onlyCopy.checking'))];
  const lines: string[] = [];
  if (copies.own) lines.push(translate(msg('work.onlyCopy.own')));
  if (copies.unpushed) lines.push(translate(msg('work.onlyCopy.unpushed')));
  if (copies.subtasks > 0) lines.push(translate(msg('work.onlyCopy.subtasks', { count: copies.subtasks })));
  if (copies.unread) lines.push(translate(msg('work.onlyCopy.unread')));
  return lines;
}
