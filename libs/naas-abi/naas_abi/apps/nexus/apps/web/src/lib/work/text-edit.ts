/**
 * An edit of a task's text field (its title, its description): the save sends the edit count
 * the editor started from (`Task.edits[field]`). When someone saved the field since, the work
 * service refuses it (409): the edit is stale. The editor keeps its draft and reads the stored
 * text, then the person chooses:
 *
 * - keep mine: save the draft again, from the stored count (over their text);
 * - take theirs: drop the draft, and show the stored text.
 */
import { isWorkError, type WorkApi } from './api';
import type { Task, TaskDetail } from './types';

export type TextField = 'title' | 'description';

/** The edit count of `field` that an edit of it starts from. */
export function editBase(task: Pick<Task, 'edits'>, field: TextField): number {
  return task.edits[field] ?? 0;
}

export type TextSave =
  | { kind: 'saved'; task: Task }
  /**
   * Someone saved the field since `base`: `read` is the task's read after the refusal (its
   * history names who saved it), and `stored` its task.
   */
  | { kind: 'stale'; stored: Task; read: TaskDetail; base: number };

/**
 * Save `text` into `field`, from the edit count `base`. A stale edit reads the stored task (its
 * text and its count) and resolves `stale`; any other refusal rejects.
 */
export async function saveText(
  api: Pick<WorkApi, 'updateTask' | 'task'>,
  taskId: number,
  field: TextField,
  text: string,
  base: number,
): Promise<TextSave> {
  try {
    const task = await api.updateTask(taskId, { [field]: text, versions: { [field]: base } });
    return { kind: 'saved', task };
  } catch (error) {
    if (!isWorkError(error, 'conflict')) throw error;
    const read = await api.task(taskId);
    // The refusal's count, if the read is older than the refusal.
    const stored = Math.max(editBase(read.task, field), error.edits?.[field] ?? 0);
    return { kind: 'stale', stored: read.task, read, base: stored };
  }
}

/**
 * "Keep mine": save the draft again over the text that was saved since, from its count. It can
 * be stale again (a third person saved meanwhile).
 */
export function keepMine(
  api: Pick<WorkApi, 'updateTask' | 'task'>,
  taskId: number,
  field: TextField,
  draft: string,
  stale: Extract<TextSave, { kind: 'stale' }>,
): Promise<TextSave> {
  return saveText(api, taskId, field, draft, stale.base);
}

/** "Take theirs": the stored text, and the count a new edit starts from. */
export function takeTheirs(field: TextField, stale: Extract<TextSave, { kind: 'stale' }>): { text: string; base: number } {
  return { text: stale.stored[field], base: stale.base };
}
