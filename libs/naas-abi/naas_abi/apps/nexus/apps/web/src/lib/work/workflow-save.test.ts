// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

import { WorkApiError } from './api';
import type { Workflow } from './types';
import { graphOf } from './workflow-graph';
import { CONFLICT_MESSAGE, saveWorkflow } from './workflow-save';
import { registerTestCatalog, testText } from '@/i18n/testing';

registerTestCatalog();

const RECIPE = { provider: 'claude-code', model: null, effort: null, prompt: '' };

const WORKFLOW: Workflow = {
  id: 9,
  workspace_id: 'ws',
  name: 'Flow',
  default: false,
  owner_id: 'u1',
  version: 3,
  allowed: ['UpdateWorkflow'],
  definition: {
    name: 'Flow',
    columns: [
      {
        id: 'build',
        label: 'Build',
        agents: [{ id: 'builder', label: 'Builder', role: 'builds', start: 'on_entry', recipe: RECIPE }],
        lands: false,
        final: false,
        split: false,
        landing_refusal_limit: 3,
        pull_request: false,
        incoming: false,
      },
      {
        id: 'done',
        label: 'Done',
        agents: [],
        lands: false,
        final: true,
        split: false,
        landing_refusal_limit: 3,
        pull_request: false,
        incoming: false,
      },
    ],
    edges: [{ from: 'build', to: 'done', by: 'agents', note: false, approves: false, limit: null }],
  },
};
const GRAPH = graphOf(WORKFLOW);

function apiThat(answer: () => Promise<Workflow>) {
  return { updateWorkflow: vi.fn(answer) };
}

describe('saveWorkflow', () => {
  it('sends the draft with the version it read, and gives the stored workflow', async () => {
    const stored = { ...WORKFLOW, version: 4 };
    const api = apiThat(async () => stored);

    expect(await saveWorkflow(api, 'ws', 9, GRAPH, 3)).toEqual({ kind: 'saved', workflow: stored });
    const [workspace, id, definition, version] = api.updateWorkflow.mock.calls[0] as unknown as [string, number, { id: number; name: string }, number];
    expect([workspace, id, version]).toEqual(['ws', 9, 3]);
    expect(definition).toMatchObject({ id: 9, name: 'Flow' });
  });

  it('says that someone else saved on a 409', async () => {
    const api = apiThat(async () => {
      throw new WorkApiError('conflict', 409, 'Flow was saved since you read it', { version: 5 });
    });

    expect(await saveWorkflow(api, 'ws', 9, GRAPH, 3)).toEqual({ kind: 'conflict', message: testText()(CONFLICT_MESSAGE), version: 5 });
  });

  it('flags the element that a 422 names, in the draft that was sent', async () => {
    const refuse = (element: string | null) =>
      apiThat(async () => {
        throw new WorkApiError('invalid', 422, 'This workspace does not offer opus', { code: 'INVALID', element });
      });

    expect(await saveWorkflow(refuse('agent:builder'), 'ws', 9, GRAPH, 3)).toEqual({
      kind: 'invalid',
      message: 'This workspace does not offer opus',
      at: { kind: 'agent', column: 'build', index: 0 },
    });
    expect(await saveWorkflow(refuse('edge:build:done'), 'ws', 9, GRAPH, 3)).toMatchObject({
      at: { kind: 'edge', from: 'build', to: 'done' },
    });
    expect(await saveWorkflow(refuse(null), 'ws', 9, GRAPH, 3)).toMatchObject({ kind: 'invalid', at: null });
  });

  it('gives any other refusal in words', async () => {
    const api = apiThat(async () => {
      throw new WorkApiError('forbidden', 403, 'You may not do this');
    });
    expect(await saveWorkflow(api, 'ws', 9, GRAPH, 3)).toEqual({ kind: 'failed', message: 'You may not do this' });
    const offline = apiThat(async () => {
      throw new TypeError('fetch failed');
    });
    expect(await saveWorkflow(offline, 'ws', 9, GRAPH, 3)).toMatchObject({ kind: 'failed' });
  });
});
