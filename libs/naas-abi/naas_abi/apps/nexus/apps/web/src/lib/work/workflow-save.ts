/**
 * The workflow editor's save: it sends the draft with the version it read, and says what
 * the page does next.
 *
 * - `saved`: the workflow as stored (its new version): the draft starts from it.
 * - `conflict` (409): someone else saved since the read. The page says so and reads the
 *   workflow again; the draft is lost (the message says it).
 * - `invalid` (422): the work rules refuse the draft. `at` is the element that the refusal
 *   names in the draft that was sent (null: the refusal names none): the page selects it and
 *   flags it on the canvas.
 * - `failed`: any other refusal, in words; the draft stays.
 */
import { errorMessage, isWorkError, type WorkApi } from './api';
import type { Workflow } from './types';
import { definitionOf, selectionOfElement, type GraphSelection, type WorkflowGraph } from './workflow-graph';

export type SaveOutcome =
  | { kind: 'saved'; workflow: Workflow }
  | { kind: 'conflict'; message: string; version: number | null }
  | { kind: 'invalid'; message: string; at: GraphSelection | null }
  | { kind: 'failed'; message: string };

export const CONFLICT_MESSAGE =
  'Someone else saved this workflow after you opened it. It is read again: make your changes again, then save.';

export async function saveWorkflow(
  api: Pick<WorkApi, 'updateWorkflow'>,
  workspaceId: string,
  workflowId: number,
  graph: WorkflowGraph,
  version: number,
): Promise<SaveOutcome> {
  try {
    const workflow = await api.updateWorkflow(workspaceId, workflowId, definitionOf(graph, workflowId), version);
    return { kind: 'saved', workflow };
  } catch (error) {
    if (isWorkError(error, 'conflict')) return { kind: 'conflict', message: CONFLICT_MESSAGE, version: error.version };
    if (isWorkError(error, 'invalid')) {
      return { kind: 'invalid', message: error.message, at: selectionOfElement(graph, error.element) };
    }
    return { kind: 'failed', message: errorMessage(error) };
  }
}
