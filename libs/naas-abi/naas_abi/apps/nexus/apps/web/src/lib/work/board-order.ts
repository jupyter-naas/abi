/**
 * The board's order of tasks, for `[` and `]` in the task panel (previous and next task).
 *
 * The board saves its visible order (`rememberBoardOrder`) in the tab's session storage, so a
 * task opened at full size steps through the board it came from. With none saved, the panel
 * steps through its project's tasks in the board's own order: column, then rank.
 */
import type { Task, WorkflowDefinition } from './types';
import { byRank } from './board-model';

const KEY = (workspaceId: string) => `work.board.order.${workspaceId}`;
/** A board of more tasks keeps the first ones only: session storage is small. */
export const MAX_REMEMBERED = 5000;

type Storage = Pick<globalThis.Storage, 'getItem' | 'setItem'>;

function sessionStore(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage;
  } catch {
    return null;
  }
}

/** Save the board's visible order of task ids. */
export function rememberBoardOrder(workspaceId: string, ids: readonly number[], storage: Storage | null = sessionStore()): void {
  try {
    storage?.setItem(KEY(workspaceId), JSON.stringify(ids.slice(0, MAX_REMEMBERED)));
  } catch {
    // Full or refused: the panel falls back on the project's order.
  }
}

/** The order the board saved last in this tab, or null. */
export function readBoardOrder(workspaceId: string, storage: Storage | null = sessionStore()): number[] | null {
  try {
    const text = storage?.getItem(KEY(workspaceId));
    if (!text) return null;
    const value: unknown = JSON.parse(text);
    if (!Array.isArray(value)) return null;
    return value.filter((id): id is number => typeof id === 'number' && Number.isInteger(id) && id > 0);
  } catch {
    return null;
  }
}

/** The tasks before and after `id` in `order`; null at an end, or when `id` is not in it. */
export function neighbours(order: readonly number[] | null, id: number): { previous: number | null; next: number | null } {
  const at = order ? order.indexOf(id) : -1;
  if (at < 0 || !order) return { previous: null, next: null };
  return { previous: at > 0 ? order[at - 1] : null, next: at < order.length - 1 ? order[at + 1] : null };
}

/** The board's order of `tasks`: their workflow's column order, then rank. Archived tasks are left out. */
export function columnOrder(tasks: Iterable<Task>, definitionOf: (task: Task) => WorkflowDefinition | null | undefined): number[] {
  const index = (task: Task) => {
    const at = definitionOf(task)?.columns.findIndex((column) => column.id === task.stage) ?? -1;
    return at < 0 ? Number.MAX_SAFE_INTEGER : at;
  };
  return [...tasks]
    .filter((task) => task.archived_at === null)
    .sort((a, b) => index(a) - index(b) || byRank(a, b))
    .map((task) => task.id);
}
