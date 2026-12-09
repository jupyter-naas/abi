import { describe, expect, it } from 'vitest';

import type { Workflow } from './types';
import { draftOf, edited, isDirty, readArrived, versionToSend } from './workflow-draft';
import { graphOf } from './workflow-graph';

const WORKFLOW: Workflow = {
  id: 9,
  workspace_id: 'ws',
  name: 'Flow',
  default: false,
  owner_id: 'u1',
  version: 3,
  allowed: ['UpdateWorkflow'],
  definition: { name: 'Flow', columns: [], edges: [] },
};
const NEWER: Workflow = { ...WORKFLOW, name: 'Flow 2', version: 4, definition: { ...WORKFLOW.definition, name: 'Flow 2' } };

describe('the workflow draft', () => {
  it('follows a newer read while it has no change', () => {
    const state = readArrived(draftOf(WORKFLOW), NEWER);
    expect(isDirty(state)).toBe(false);
    expect(state.draft.name).toBe('Flow 2');
    expect(versionToSend(state)).toBe(4);
  });

  it('keeps a draft with changes, and the version it started from, after a newer read', () => {
    const changed = edited(draftOf(WORKFLOW), { ...graphOf(WORKFLOW), name: 'Mine' });
    const state = readArrived(changed, NEWER);
    expect(state).toBe(changed);
    expect(isDirty(state)).toBe(true);
    expect(state.draft.name).toBe('Mine');
    expect(versionToSend(state)).toBe(3);
  });

  it('takes no older read', () => {
    const state = draftOf(NEWER);
    expect(readArrived(state, WORKFLOW)).toBe(state);
  });

  it('has no change when the draft is the read again', () => {
    const state = edited(draftOf(WORKFLOW), { ...graphOf(WORKFLOW), name: 'Mine' });
    expect(isDirty(edited(state, graphOf(WORKFLOW)))).toBe(false);
  });
});
