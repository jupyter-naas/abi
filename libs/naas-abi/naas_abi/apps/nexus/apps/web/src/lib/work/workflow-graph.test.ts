// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import type { Recipe, Workflow, WorkflowColumn } from './types';
import {
  addAgent,
  addColumn,
  arrowSelection,
  columnMarks,
  connect,
  definitionOf,
  edgeFlags,
  edgeTargets,
  flagsColumn,
  graphOf,
  isBackward,
  isFixedId,
  moveColumn,
  numberProblem,
  profileOfRecipe,
  relabelColumn,
  removeAgent,
  removeColumn,
  removeEdge,
  removeSelected,
  retarget,
  sameGraph,
  selectionExists,
  selectionOfElement,
  slugFor,
  updateAgent,
  updateColumn,
  updateEdge,
  type WorkflowGraph,
} from './workflow-graph';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const RECIPE: Recipe = { provider: 'claude-code', model: null, effort: null, prompt: '' };
const LIMITS = { columns: 6, agents_per_column: 2 };

function column(id: string, label: string, changes: Partial<WorkflowColumn> = {}): WorkflowColumn {
  return {
    id,
    label,
    agents: [],
    lands: false,
    final: false,
    split: false,
    landing_refusal_limit: 3,
    pull_request: false,
    incoming: false,
    ...changes,
  };
}

const WORKFLOW: Workflow = {
  id: 4,
  workspace_id: 'ws',
  name: 'Standard',
  default: true,
  owner_id: null,
  version: 7,
  allowed: ['GetWorkflow', 'UpdateWorkflow'],
  definition: {
    id: 4,
    name: 'Standard',
    columns: [
      column('todo', 'To do'),
      column('build', 'Build', {
        agents: [{ id: 'builder', label: 'Builder', role: 'builds', start: 'on_entry', recipe: { ...RECIPE, effort: 'high' } }],
      }),
      column('review', 'Review', {
        agents: [{ id: 'reviewer', label: 'Reviewer', role: 'reviews', start: 'on_entry', recipe: RECIPE }],
      }),
      column('done', 'Done', { lands: true, final: true }),
    ],
    edges: [
      { from: 'todo', to: 'build', by: 'you', note: false, approves: false, limit: null },
      { from: 'build', to: 'review', by: 'agents', note: true, approves: false, limit: null },
      { from: 'review', to: 'build', by: 'agents', note: true, approves: false, limit: 3 },
      { from: 'review', to: 'done', by: 'you', note: false, approves: true, limit: null },
    ],
    send_back_limit: 5,
    subtasks: null,
    go: 'build',
    final_review: 'review',
    start: null,
    default: true,
    owner_id: null,
    version: 7,
  },
};

const GRAPH = graphOf(WORKFLOW);
const ids = (graph: WorkflowGraph) => graph.columns.map((c) => c.id);
const ok = <T>(value: T | string): T => {
  if (typeof value === 'string') throw new Error(value);
  return value;
};

describe('graphOf and definitionOf', () => {
  it('read a workflow and give the definition that a save sends, trimmed', () => {
    expect(GRAPH).toMatchObject({ name: 'Standard', send_back_limit: 5, go: 'build', final_review: 'review', default: true });
    const sent = definitionOf(updateColumn({ ...GRAPH, name: ' Standard ' }, 'done', { label: ' Done ' }), 4);
    expect(sent).toMatchObject({ id: 4, name: 'Standard' });
    expect(sent.columns[3].label).toBe('Done');
    // The owner and the version are the API's: a save never sends them in the definition.
    expect(sent).not.toHaveProperty('owner_id');
    expect(sent).not.toHaveProperty('version');
  });

  it('fill what an old definition leaves out', () => {
    const bare = graphOf({ ...WORKFLOW, definition: { columns: [column('todo', 'To do')], edges: [] } });
    expect(bare).toMatchObject({ name: 'Standard', send_back_limit: 5, subtasks: null, go: null, default: true });
  });

  it('know two drafts are the same', () => {
    expect(sameGraph(GRAPH, graphOf(WORKFLOW))).toBe(true);
    expect(sameGraph(GRAPH, { ...GRAPH, send_back_limit: 2 })).toBe(false);
  });
});

describe('columns', () => {
  it('add a column after the one selected, or before the first final one, up to the limit', () => {
    const after = ok(addColumn(GRAPH, LIMITS, 'build'));
    expect(after.id).toBe('new_stage');
    expect(ids(after.graph)).toEqual(['todo', 'build', 'new_stage', 'review', 'done']);
    const again = ok(addColumn(after.graph, LIMITS));
    expect(again.id).toBe('new_stage_2');
    expect(again.graph.columns[4].label).toBe('New stage 2');
    expect(addColumn(again.graph, LIMITS)).toBe('A workflow has at most 6 stages.');
  });

  it('move a column left or right, within the ends, and the edges change direction with it', () => {
    expect(ids(moveColumn(GRAPH, 'review', -1))).toEqual(['todo', 'review', 'build', 'done']);
    expect(moveColumn(GRAPH, 'todo', -1)).toBe(GRAPH);
    expect(ids(moveColumn(GRAPH, 'todo', 9))).toEqual(['build', 'review', 'done', 'todo']);
    const back = { from: 'review', to: 'build' };
    expect(isBackward(GRAPH, back)).toBe(true);
    expect(isBackward(moveColumn(GRAPH, 'review', -1), back)).toBe(false);
  });

  it('remove a column with its edges and the settings that name it, never the last one', () => {
    const graph = ok(removeColumn(GRAPH, 'build'));
    expect(ids(graph)).toEqual(['todo', 'review', 'done']);
    expect(graph.edges).toEqual([{ from: 'review', to: 'done', by: 'you', note: false, approves: true, limit: null }]);
    expect(graph.go).toBeNull();
    expect(graph.final_review).toBe('review');
    expect(removeColumn({ ...GRAPH, columns: [GRAPH.columns[0]], edges: [] }, 'todo')).toBe(
      'A workflow needs at least one stage.',
    );
  });

  it('carry a new id to the edges and settings that name the column', () => {
    const graph = updateColumn(GRAPH, 'build', { id: 'make' });
    expect(graph.edges.map((e) => `${e.from}>${e.to}`)).toEqual(['todo>make', 'make>review', 'review>make', 'review>done']);
    expect(graph.go).toBe('make');
  });

  it('let a new column’s id follow its label until it is saved', () => {
    const added = ok(addColumn(GRAPH, LIMITS, 'build'));
    const relabelled = relabelColumn(added.graph, added.id, 'Security check', GRAPH);
    expect(relabelled.id).toBe('security_check');
    expect(isFixedId(GRAPH, relabelled.id)).toBe(false);
    // A saved column keeps its id.
    expect(relabelColumn(GRAPH, 'build', 'Make', GRAPH).id).toBe('build');
    expect(isFixedId(GRAPH, 'build')).toBe(true);
  });

  it('make ids from labels', () => {
    expect(slugFor('In progress!')).toBe('in_progress');
    expect(slugFor('2nd review')).toBe('c_2nd_review');
    expect(slugFor('Été')).toBe('ete');
    expect(slugFor('***')).toBe('column');
  });

  it('show their marks', () => {
    expect(columnMarks(GRAPH, GRAPH.columns[1])).toEqual(['Subtasks start']);
    expect(columnMarks(GRAPH, GRAPH.columns[3])).toEqual(['The work lands', 'Can be archived']);
  });
});

describe('edges', () => {
  it('connect two columns once, never a column to itself', () => {
    const graph = ok(connect(GRAPH, 'done', 'todo'));
    expect(graph.edges.at(-1)).toEqual({ from: 'done', to: 'todo', by: 'agents', note: false, approves: false, limit: null });
    expect(connect(GRAPH, 'build', 'build')).toBe('A link cannot go from Build to the same stage.');
    expect(connect(GRAPH, 'build', 'review')).toBe('Build → Review is already there: select it to change it.');
    expect(connect(GRAPH, 'build', 'gone')).toBe('A link joins two stages of the workflow.');
    expect(edgeTargets(GRAPH, 'review').map((c) => c.id)).toEqual(['todo']);
  });

  it('change and remove an edge', () => {
    const changed = updateEdge(GRAPH, 'build', 'review', { by: 'you', limit: 2, note: false });
    expect(edgeFlags(changed.edges[1])).toEqual(['by you', 'at most 2']);
    expect(edgeFlags(GRAPH.edges[3])).toEqual(['by you', 'approves']);
    expect(removeEdge(GRAPH, 'build', 'review').edges).toHaveLength(3);
  });
});

describe('another target for a link', () => {
  it('keeps its conditions and its place in the list', () => {
    const { graph, lost } = ok(retarget(GRAPH, 'review', 'build', 'todo'));
    expect(lost).toBe(false);
    expect(graph.edges[2]).toEqual({ ...GRAPH.edges[2], to: 'todo' });
    expect(graph.edges.filter((_, n) => n !== 2)).toEqual(GRAPH.edges.filter((_, n) => n !== 2));
  });

  it('loses its approval when it goes back now, and says so', () => {
    const free = removeEdge(GRAPH, 'review', 'build');
    const { graph, lost } = ok(retarget(free, 'review', 'done', 'build'));
    expect(lost).toBe(true);
    expect(graph.edges.at(-1)).toMatchObject({ from: 'review', to: 'build', by: 'you', approves: false });
    // One that still goes on keeps it.
    expect(ok(retarget(updateEdge(GRAPH, 'build', 'review', { approves: true }), 'build', 'review', 'done'))).toMatchObject({ lost: false });
  });

  it('never goes where a link is, or to its own stage', () => {
    expect(retarget(GRAPH, 'review', 'done', 'build')).toBe('Review → Build is already there: select it to change it.');
    expect(retarget(GRAPH, 'review', 'done', 'review')).toBe('A link cannot go from Review to the same stage.');
    expect(ok(retarget(GRAPH, 'review', 'done', 'done')).graph).toBe(GRAPH);
  });
});

describe('agents', () => {
  it('add an agent up to the limit, with an id of its own and the recipe given', () => {
    const graph = ok(addAgent(GRAPH, 'review', LIMITS, RECIPE));
    expect(graph.columns[2].agents[1]).toEqual({
      id: 'review',
      label: 'Review 2',
      role: 'reviews',
      start: 'on_entry',
      recipe: RECIPE,
    });
    expect(addAgent(graph, 'review', LIMITS, RECIPE)).toBe('A stage has at most 2 agents.');
    expect(addAgent(GRAPH, 'done', LIMITS, RECIPE)).toMatchObject({
      columns: expect.arrayContaining([expect.objectContaining({ id: 'done', agents: [expect.objectContaining({ role: 'lands', start: 'on_landing_refusal' })] })]),
    });
  });

  it('change and remove an agent', () => {
    const graph = updateAgent(GRAPH, 'build', 0, { recipe: { ...RECIPE, prompt: 'Be short.' } });
    expect(graph.columns[1].agents[0].recipe.prompt).toBe('Be short.');
    expect(removeAgent(graph, 'build', 0).columns[1].agents).toEqual([]);
  });
});

describe('numberProblem', () => {
  it('finds no problem in a draft of whole numbers', () => {
    expect(numberProblem(GRAPH)).toBeNull();
  });

  it('names a cleared send-back limit, on the workflow', () => {
    expect(numberProblem({ ...GRAPH, send_back_limit: Number.NaN })).toEqual({
      at: { kind: 'workflow' },
      message: 'The send-back limit is not a number. Type a whole number from 1 to 20.',
    });
    expect(numberProblem({ ...GRAPH, send_back_limit: 21 })).not.toBeNull();
  });

  it('names a cleared limit of an edge, which a save would send as no limit', () => {
    const cleared = updateEdge(GRAPH, 'review', 'build', { limit: Number.NaN });
    expect(numberProblem(cleared)).toEqual({
      at: { kind: 'edge', from: 'review', to: 'build' },
      message: 'The limit of Review → Build is not a number. Type a whole number from 1 to 20. Empty the field for no limit.',
    });
    // JSON sends NaN as null: no limit. The draft must not go as it is.
    expect(JSON.parse(JSON.stringify(definitionOf(cleared, 4))).edges[2].limit).toBeNull();
    expect(numberProblem(updateEdge(GRAPH, 'review', 'build', { limit: null }))).toBeNull();
  });

  it('names the landing refusal limit of the column that lands, and sends the default for one that does not', () => {
    expect(numberProblem(updateColumn(GRAPH, 'done', { landing_refusal_limit: Number.NaN }))).toMatchObject({
      at: { kind: 'column', id: 'done' },
    });
    const hidden = updateColumn(GRAPH, 'build', { landing_refusal_limit: Number.NaN });
    expect(numberProblem(hidden)).toBeNull();
    expect(definitionOf(hidden, 4).columns[1].landing_refusal_limit).toBe(3);
  });
});

describe('profileOfRecipe', () => {
  const profiles = [{ id: 'claude-code' }, { id: 'codex' }];

  it('gives a profile by its id, and the mapped profile of an agent provider', () => {
    expect(profileOfRecipe('codex', profiles, { claude: 'claude-code' })).toBe('codex');
    expect(profileOfRecipe('claude', profiles, { claude: 'claude-code' })).toBe('claude-code');
  });

  it('keeps a provider that is neither as it is', () => {
    expect(profileOfRecipe('gone', profiles, { claude: 'claude-code' })).toBe('gone');
    expect(profileOfRecipe('claude', profiles)).toBe('claude');
    expect(profileOfRecipe('toString', profiles, {})).toBe('toString');
  });
});

describe('Delete', () => {
  it('removes the selected element and selects what is next to it', () => {
    expect(removeSelected(GRAPH, { kind: 'edge', from: 'build', to: 'review' })).toMatchObject({
      selection: { kind: 'column', id: 'build' },
    });
    const column = ok(removeSelected(GRAPH, { kind: 'column', id: 'review' }));
    expect(ids(column.graph)).toEqual(['todo', 'build', 'done']);
    expect(column.selection).toEqual({ kind: 'column', id: 'done' });
    const last = ok(removeSelected(GRAPH, { kind: 'column', id: 'done' }));
    expect(last.selection).toEqual({ kind: 'column', id: 'review' });
    const agent = ok(removeSelected(GRAPH, { kind: 'agent', column: 'build', index: 0 }));
    expect(agent.graph.columns[1].agents).toEqual([]);
    expect(removeSelected(GRAPH, { kind: 'workflow' })).toBe('Select a stage, an agent or a link to remove it.');
  });
});

describe('a refusal’s element', () => {
  it('names the element to flag in the draft that was sent', () => {
    expect(selectionOfElement(GRAPH, 'workflow')).toEqual({ kind: 'workflow' });
    expect(selectionOfElement(GRAPH, 'column:review')).toEqual({ kind: 'column', id: 'review' });
    expect(selectionOfElement(GRAPH, 'agent:reviewer')).toEqual({ kind: 'agent', column: 'review', index: 0 });
    expect(selectionOfElement(GRAPH, 'edge:review:build')).toEqual({ kind: 'edge', from: 'review', to: 'build' });
  });

  it('names nothing for an element the draft does not have, or none', () => {
    expect(selectionOfElement(GRAPH, 'column:gone')).toBeNull();
    expect(selectionOfElement(GRAPH, 'agent:gone')).toBeNull();
    expect(selectionOfElement(GRAPH, 'edge:done:todo')).toBeNull();
    expect(selectionOfElement(GRAPH, 'something')).toBeNull();
    expect(selectionOfElement(GRAPH, null)).toBeNull();
  });

  it('flags the column of a refused agent', () => {
    const flagged = selectionOfElement(GRAPH, 'agent:reviewer');
    expect(flagsColumn(flagged, 'review')).toBe(true);
    expect(flagsColumn(flagged, 'build')).toBe(false);
    expect(flagsColumn({ kind: 'edge', from: 'review', to: 'build' }, 'review')).toBe(false);
  });

  it('knows when an element is gone from the draft', () => {
    expect(selectionExists(GRAPH, { kind: 'agent', column: 'build', index: 0 })).toBe(true);
    expect(selectionExists(GRAPH, { kind: 'agent', column: 'build', index: 1 })).toBe(false);
    expect(selectionExists(ok(removeColumn(GRAPH, 'build')), { kind: 'column', id: 'build' })).toBe(false);
  });
});

describe('the arrows', () => {
  it('select the next or previous column with ← and →, within the ends', () => {
    expect(arrowSelection(GRAPH, { kind: 'workflow' }, 'ArrowRight')).toEqual({ kind: 'column', id: 'todo' });
    expect(arrowSelection(GRAPH, { kind: 'column', id: 'todo' }, 'ArrowRight')).toEqual({ kind: 'column', id: 'build' });
    expect(arrowSelection(GRAPH, { kind: 'column', id: 'todo' }, 'ArrowLeft')).toEqual({ kind: 'column', id: 'todo' });
    expect(arrowSelection(GRAPH, { kind: 'edge', from: 'review', to: 'done' }, 'ArrowLeft')).toEqual({ kind: 'column', id: 'build' });
    expect(arrowSelection(GRAPH, { kind: 'agent', column: 'review', index: 0 }, 'ArrowRight')).toEqual({ kind: 'column', id: 'done' });
  });

  it('go through the edges that leave a column with ↓ and ↑, then back to the column', () => {
    const review = { kind: 'column', id: 'review' } as const;
    const first = arrowSelection(GRAPH, review, 'ArrowDown');
    expect(first).toEqual({ kind: 'edge', from: 'review', to: 'build' });
    const second = arrowSelection(GRAPH, first, 'ArrowDown');
    expect(second).toEqual({ kind: 'edge', from: 'review', to: 'done' });
    expect(arrowSelection(GRAPH, second, 'ArrowDown')).toEqual(second);
    expect(arrowSelection(GRAPH, first, 'ArrowUp')).toEqual(review);
    expect(arrowSelection(GRAPH, { kind: 'column', id: 'done' }, 'ArrowDown')).toEqual({ kind: 'column', id: 'done' });
  });
});
