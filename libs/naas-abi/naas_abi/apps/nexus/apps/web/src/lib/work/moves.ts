/**
 * Moves shown at once: a move the person makes shows on the board before the route answers,
 * and goes away when it answers.
 *
 * The board keeps the tasks as read (`TaskMap`, merged by version); a pending move is a layer
 * on top of them (`applyPending`). The answer of the route is merged into the tasks and the
 * layer drops the move (`settleMove`); a refusal drops the move only, so the task shows where
 * it was read. A move never changes the tasks read: a refused move leaves nothing to undo.
 */
import { msg, translate, type Message } from '@/i18n/message';
import { WorkApiError, errorMessage, isWorkError, type WorkApi } from './api';
import { columnOf, rankAt, type TaskMap } from './board-model';
import { authorLabel, historyInOrder, personName } from './task-panel';
import type { Task, TaskDetail, TaskEvent, WorkflowDefinition } from './types';

export interface PendingMove {
  taskId: number;
  stage: string;
  /** Its rank where the move puts it, as the work service would give it. */
  rank: number;
  /** The `before` the route gets. */
  before: number | null;
  /** Which move of the task it is: a later move of the same task replaces it. */
  seq: number;
}

export type PendingMoves = ReadonlyMap<number, PendingMove>;

/** The move of `taskId` to `stage`, before the task `before` (or last); null for a task the board does not have. */
export function planMove(tasks: TaskMap, taskId: number, stage: string, before: number | null, seq: number): PendingMove | null {
  const task = tasks.get(taskId);
  if (!task) return null;
  return { taskId, stage, before, seq, rank: rankAt(tasks.values(), task, stage, before) };
}

/** The tasks as the board shows them: each pending move applied to its task. The same map when none is pending. */
export function applyPending(tasks: TaskMap, pending: PendingMoves): TaskMap {
  if (pending.size === 0) return tasks;
  const next = new Map(tasks);
  for (const move of pending.values()) {
    const task = next.get(move.taskId);
    if (task) next.set(move.taskId, { ...task, stage: move.stage, rank: move.rank });
  }
  return next;
}

/** `pending` with `move` (it replaces an earlier move of the same task). */
export function addMove(pending: PendingMoves, move: PendingMove): PendingMoves {
  const next = new Map(pending);
  next.set(move.taskId, move);
  return next;
}

/** `pending` without the move `seq` of the task, once its route answered (a later move of the task stays). */
export function settleMove(pending: PendingMoves, taskId: number, seq: number): PendingMoves {
  if (pending.get(taskId)?.seq !== seq) return pending;
  const next = new Map(pending);
  next.delete(taskId);
  return next;
}

/** What a refused move says, in a toast: its title and its detail. */
export interface MoveRefusal {
  title: string;
  detail?: string;
}

/**
 * "#12 changed by … before your move", for the newest change, whoever made it: "you", the
 * person's name, Work or the agent. A person the reader may not see (no name) is not named:
 * never another line's author.
 */
function changedBy(id: number, event: TaskEvent | undefined, definition: WorkflowDefinition | null): Message {
  if (!event) return msg('work.moves.changed', { id });
  if (event.by_you) return msg('work.moves.changedByYou', { id });
  const name = personName(event);
  if (name) return msg('work.moves.changedBy', { id, name });
  if (event.author === 'you' || !event.author) return msg('work.moves.changed', { id });
  return msg('work.moves.changedBy', { id, name: authorLabel(event, definition) });
}

/**
 * What to tell the person when the route refuses a move. A 409 (`conflict`) says which change
 * won: the task as read again after it (`current`), in its column now.
 */
export function moveRefusal(
  error: unknown,
  task: Pick<Task, 'id'>,
  current: Pick<TaskDetail, 'task' | 'history'> | null = null,
  definition: WorkflowDefinition | null = null,
): MoveRefusal {
  if (isWorkError(error, 'conflict')) {
    if (!current) return { title: translate(msg('work.moves.changedSinceRead', { id: task.id })), detail: translate(msg('work.moves.notMade')) };
    const where = columnOf(definition, current.task.stage)?.label ?? current.task.stage;
    const [last] = historyInOrder(current.history);
    return {
      title: translate(changedBy(task.id, last, definition)),
      detail: translate(msg('work.moves.changeKept', { where })),
    };
  }
  if (isWorkError(error, 'forbidden')) return { title: translate(msg('work.moves.mayNotMove', { id: task.id })), detail: errorMessage(error) };
  return { title: translate(msg('work.moves.notMoved', { id: task.id })), detail: errorMessage(error) };
}

/** What `runMove` acts through: the routes, and the board's state. */
export interface MoveDeps {
  api: { moveTask: WorkApi['moveTask']; task: WorkApi['task'] };
  /** Show the move at once. */
  show: (move: PendingMove) => void;
  /** Drop the move from what shows (after the answer, good or not). */
  settle: (move: PendingMove) => void;
  /** Merge tasks read or written into the board (by version). */
  apply: (tasks: Task[]) => void;
  /** Tell the person why the move was not made. */
  refuse: (refusal: MoveRefusal) => void;
  /** The workflow of a task (to name its column). */
  definitionOf: (task: Task) => WorkflowDefinition | null;
}

/**
 * A move shown at once: it shows, the route is called, and the move goes away when the route
 * answers. The answer (the task at its new version) is merged before; after a refusal, the
 * task shows where it was. A 409 reads the task again, merges it, and says which change won.
 * Returns the moved task, or null when the move was not made.
 */
export async function runMove(deps: MoveDeps, task: Task, move: PendingMove): Promise<Task | null> {
  deps.show(move);
  try {
    const moved = await deps.api.moveTask(task.id, move.stage, move.before);
    deps.apply([moved]);
    return moved;
  } catch (error) {
    let current: TaskDetail | null = null;
    if (isWorkError(error, 'conflict')) {
      try {
        current = await deps.api.task(task.id);
        deps.apply([current.task]);
      } catch {
        current = null;
      }
    }
    deps.refuse(moveRefusal(error, task, current, deps.definitionOf(current?.task ?? task)));
    return null;
  } finally {
    deps.settle(move);
  }
}
