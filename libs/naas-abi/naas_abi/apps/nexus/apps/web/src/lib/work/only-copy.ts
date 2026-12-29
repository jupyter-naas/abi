/**
 * What goes with a task that is archived or deleted: a task of a project that names no repository
 * finishes with nothing on a branch (`Landing.nothing`), so its sandbox and its files hold the only
 * copy of its work. A parent takes its subtasks along. The dialogs of Archive and Delete say it
 * before the person confirms.
 */
import { msg, translate } from '@/i18n/message';
import { isWorkError, type WorkApi } from './api';
import { nothingToLand } from './landing';
import type { Task } from './types';

/** A landing that does not answer within this time counts as not read: the dialog never waits for ever. */
export const ONLY_COPY_READ_MS = 10_000;

export interface OnlyCopies {
  /** The task holds the only copy of its own work. */
  own: boolean;
  /** How many of its subtasks hold the only copy of theirs. */
  subtasks: number;
  /** A landing was not read, of the task or of a subtask: nobody knows for that one. */
  unread: boolean;
}

/** Whether there is something to say before the task goes. */
export function warns(copies: OnlyCopies): boolean {
  return copies.own || copies.subtasks > 0 || copies.unread;
}

/** The landings of the task and of its subtasks, read now. It never fails: `unread` says what it could not read. */
export async function readOnlyCopies(
  api: Pick<WorkApi, 'landing'>,
  task: Pick<Task, 'id' | 'subtask_ids'>,
  timeoutMs = ONLY_COPY_READ_MS,
): Promise<OnlyCopies> {
  const late = new AbortController();
  const timer = setTimeout(() => late.abort(), timeoutMs);
  const holds = async (id: number, subtask: boolean): Promise<boolean | null> => {
    const stopped = new Promise<null>((resolve) => late.signal.addEventListener('abort', () => resolve(null), { once: true }));
    try {
      const state = await Promise.race([api.landing(id, late.signal), stopped]);
      return state === null ? null : nothingToLand(state.landing);
    } catch (error) {
      // A subtask deleted meanwhile takes nothing along.
      return subtask && isWorkError(error, 'not_found') ? false : null;
    }
  };
  try {
    const [own, ...subtasks] = await Promise.all([holds(task.id, false), ...task.subtask_ids.map((id) => holds(id, true))]);
    return {
      own: own === true,
      subtasks: subtasks.filter((held) => held === true).length,
      unread: [own, ...subtasks].includes(null),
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
  if (copies.subtasks > 0) lines.push(translate(msg('work.onlyCopy.subtasks', { count: copies.subtasks })));
  if (copies.unread) lines.push(translate(msg('work.onlyCopy.unread')));
  return lines;
}
