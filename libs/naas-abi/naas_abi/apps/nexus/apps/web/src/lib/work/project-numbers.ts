/**
 * The numbers of each project on the Projects page, from the board's tasks: how many are open, how
 * many need the reader, and when one of them changed last. The same facts as the board
 * (`needsYou`), so the two pages never say two numbers. No React.
 */
import { isFinalStage, needsYou, type FilterContext } from './board-model';
import type { Task } from './types';

export interface ProjectNumbers {
  /** Its tasks that are not archived and not in a final column; a subtask is a task. */
  open: number;
  /** Its tasks that wait for the reader. */
  needs: number;
  /** When a task of it changed last (the archived ones apart); null: it has no task. */
  changed: string | null;
}

export const NO_TASK: ProjectNumbers = { open: 0, needs: 0, changed: null };

/** By project id; a project with no task is not in it (`NO_TASK`). */
export function projectNumbers(
  tasks: Iterable<Task>,
  { workflowOf, factsOf }: Required<Pick<FilterContext, 'workflowOf' | 'factsOf'>>,
): Map<number, ProjectNumbers> {
  const numbers = new Map<number, ProjectNumbers>();
  for (const task of tasks) {
    if (task.archived_at !== null) continue;
    let own = numbers.get(task.project_id);
    if (!own) numbers.set(task.project_id, (own = { ...NO_TASK }));
    const definition = workflowOf(task)?.definition;
    if (!isFinalStage(definition, task.stage)) own.open += 1;
    if (needsYou(task, definition, factsOf(task))) own.needs += 1;
    if (own.changed === null || Date.parse(task.updated_at) > Date.parse(own.changed)) own.changed = task.updated_at;
  }
  return numbers;
}
