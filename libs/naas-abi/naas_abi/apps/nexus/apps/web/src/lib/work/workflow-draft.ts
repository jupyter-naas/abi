/**
 * The workflow editor's draft, and the read it started from (`base`): the graph that tells
 * whether the draft has changes, and the version that a save sends. Only a reset sets the base:
 * the first read, a newer read while the draft has no change, a save, a Discard, a conflict.
 * A newer read does not change a draft with changes: its save sends the version the draft
 * started from, and the API answers 409 when someone else saved since.
 */
import type { Workflow } from './types';
import { graphOf, sameGraph, type WorkflowGraph } from './workflow-graph';

export interface WorkflowDraft {
  /** The read that the draft started from. */
  base: { graph: WorkflowGraph; version: number };
  draft: WorkflowGraph;
}

/** A draft with no change, on `workflow`. */
export function draftOf(workflow: Workflow): WorkflowDraft {
  const graph = graphOf(workflow);
  return { base: { graph, version: workflow.version }, draft: graph };
}

export function isDirty(state: WorkflowDraft): boolean {
  return !sameGraph(state.draft, state.base.graph);
}

/** A read of the workflow: the draft follows a newer one while it has no change of its own. */
export function readArrived(state: WorkflowDraft, workflow: Workflow): WorkflowDraft {
  if (isDirty(state) || workflow.version < state.base.version) return state;
  return draftOf(workflow);
}

export function edited(state: WorkflowDraft, draft: WorkflowGraph): WorkflowDraft {
  return { ...state, draft };
}

/** The version that a save of the draft sends. */
export function versionToSend(state: WorkflowDraft): number {
  return state.base.version;
}
