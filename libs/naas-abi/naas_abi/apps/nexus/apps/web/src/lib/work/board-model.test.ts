import { describe, expect, it } from 'vitest';

import {
  DEFAULT_BOARD_QUERY,
  boardQueryString,
  filterTasks,
  hasBoardQuery,
  matchesSearch,
  mergeTask,
  mergeTasks,
  needsYou,
  parseBoardQuery,
  removeTask,
  replaceTasks,
  taskActions,
  tasksByColumn,
  workflowIndex,
  workflowOfTask,
  type BoardFilters,
  type FilterContext,
  type TaskMap,
} from './board-model';
import { may, type Task, type Workflow, type WorkflowAgent, type WorkflowColumn, type WorkflowDefinition } from './types';

function task(id: number, extra: Partial<Task> = {}): Task {
  return {
    id,
    project_id: 1,
    workspace_id: 'ws',
    title: `Task ${id}`,
    description: '',
    stage: 'incoming',
    rank: id,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    workflow_id: null,
    parent_id: null,
    subtask_ids: [],
    agents: [],
    archived_at: null,
    owner_id: null,
    summary: '',
    links: [],
    idempotency_key: null,
    version: 1,
    allowed: null,
    ...extra,
  };
}

function agent(id: string, start: WorkflowAgent['start'] = 'on_entry'): WorkflowAgent {
  return { id, label: id, role: 'builds', start, recipe: { provider: 'p', model: null, effort: null, prompt: '' } };
}

function column(id: string, extra: Partial<WorkflowColumn> = {}): WorkflowColumn {
  return {
    id,
    label: id[0].toUpperCase() + id.slice(1).replace('_', ' '),
    agents: [],
    lands: false,
    final: false,
    split: false,
    landing_refusal_limit: 0,
    pull_request: false,
    incoming: false,
    ...extra,
  };
}

const edge = (from: string, to: string, by: 'agents' | 'you' = 'agents') => ({
  from,
  to,
  by,
  note: false,
  approves: false,
  limit: null,
});

/** The Standard workflow's shape: the gates of you are Incoming → Scoping, Ready → In progress, QA → Done. */
const STANDARD: WorkflowDefinition = {
  columns: [
    column('incoming', { incoming: true }),
    column('scoping', { agents: [agent('planner')] }),
    column('ready'),
    column('in_progress', { agents: [agent('builder')] }),
    column('review', { agents: [agent('reviewer')] }),
    column('qa', { agents: [agent('tester')] }),
    column('manual', { agents: [agent('helper', 'by_hand')] }),
    column('done', { final: true }),
  ],
  edges: [
    edge('incoming', 'scoping', 'you'),
    edge('scoping', 'ready'),
    edge('ready', 'in_progress', 'you'),
    edge('in_progress', 'review'),
    edge('review', 'qa'),
    edge('qa', 'done', 'you'),
    edge('manual', 'done'),
  ],
};

function workflow(id: number, extra: Partial<Workflow> = {}): Workflow {
  return {
    id,
    workspace_id: 'ws',
    name: `Workflow ${id}`,
    default: false,
    definition: STANDARD,
    owner_id: null,
    version: 1,
    allowed: [],
    ...extra,
  };
}

const map = (...tasks: Task[]): TaskMap => new Map(tasks.map((t) => [t.id, t]));

describe('the board query', () => {
  it('reads the defaults from nothing', () => {
    expect(parseBoardQuery('')).toEqual(DEFAULT_BOARD_QUERY);
    expect(parseBoardQuery(null)).toEqual(DEFAULT_BOARD_QUERY);
  });

  it('reads each key', () => {
    expect(parseBoardQuery('view=list&project=3&mine=1&needs=1&done=0&archived=1&q=fix&task=12&new=1')).toEqual({
      view: 'list',
      project: 3,
      mine: true,
      needs: true,
      hideDone: true,
      archived: true,
      q: 'fix',
      task: 12,
      newTask: true,
    });
  });

  it('keeps archived for the List view only, and drops bad values', () => {
    expect(parseBoardQuery('archived=1').archived).toBe(false);
    expect(parseBoardQuery('view=table&project=-1&task=x').view).toBe('columns');
    expect(parseBoardQuery('project=0').project).toBeNull();
    expect(parseBoardQuery(`q=${'a'.repeat(300)}`).q).toHaveLength(200);
  });

  it('writes only what differs from the default, and reads back the same', () => {
    expect(boardQueryString({})).toBe('');
    const query = { ...DEFAULT_BOARD_QUERY, view: 'list' as const, project: 2, mine: true, q: 'a b', newTask: true };
    const text = boardQueryString(query);
    expect(text).toBe('view=list&project=2&mine=1&q=a+b&new=1');
    expect(parseBoardQuery(text)).toEqual(query);
  });

  it('knows a query the board reads', () => {
    expect(hasBoardQuery('')).toBe(false);
    expect(hasBoardQuery('utm=1')).toBe(false);
    expect(hasBoardQuery('view=columns')).toBe(true);
    expect(hasBoardQuery(new URLSearchParams('new=1'))).toBe(true);
  });
});

describe('merging by version', () => {
  it('never lets an older version replace a newer one', () => {
    const newer = task(1, { version: 5, title: 'new' });
    const older = task(1, { version: 4, title: 'old' });
    expect(mergeTask(newer, older)).toBe(newer);
    expect(mergeTask(older, newer)).toBe(newer);
    expect(mergeTasks(map(newer), [older]).get(1)?.title).toBe('new');
  });

  it("keeps a task's own allowed through a board read of the same or a newer version", () => {
    const own = task(1, { version: 2, allowed: ['GetTask', 'MoveTask'] });
    expect(mergeTask(own, task(1, { version: 2 }))).toBe(own);
    expect(mergeTask(own, task(1, { version: 3 })).allowed).toEqual(['GetTask', 'MoveTask']);
    expect(mergeTask(task(1, { version: 2 }), own).allowed).toEqual(['GetTask', 'MoveTask']);
  });

  it('gives the same map when nothing changed', () => {
    const kept = map(task(1, { version: 2 }));
    expect(mergeTasks(kept, [task(1, { version: 1 })])).toBe(kept);
  });

  it('drops what a whole read does not bring, unless it changed after the read began', () => {
    const since = map(task(1), task(2), task(3));
    // Task 3 changed while the read ran: its newer copy stays.
    const now = map(task(1), task(2), task(3, { version: 2 }));
    const next = replaceTasks(now, [task(1, { version: 2 })], since);
    expect([...next.keys()]).toEqual([1, 3]);
    expect(next.get(1)?.version).toBe(2);
    // A task heard during the read (not in `since`) stays too.
    expect([...replaceTasks(map(task(4)), [], new Map()).keys()]).toEqual([4]);
  });

  it('keeps a newer copy than a late deletion', () => {
    const kept = map(task(1, { version: 4 }));
    expect(removeTask(kept, 1, 3)).toBe(kept);
    expect(removeTask(kept, 1, 4).size).toBe(0);
    expect(removeTask(kept, 1).size).toBe(0);
    expect(removeTask(kept, 9)).toBe(kept);
  });
});

describe('what the caller may do', () => {
  it("uses the task's own allowed, else its project's on the board", () => {
    const byProject = { '1': ['GetTask', 'MoveTask'] };
    expect(taskActions(task(1, { allowed: ['GetTask'] }), byProject)).toEqual(['GetTask']);
    expect(taskActions(task(1), byProject)).toEqual(['GetTask', 'MoveTask']);
    expect(taskActions(task(1, { project_id: 2 }), byProject)).toBeNull();
    expect(may(taskActions(task(1), byProject), 'MoveTask')).toBe(true);
    expect(may(null, 'MoveTask')).toBe(false);
  });
});

describe('columns and workflows', () => {
  it('puts each task in its column, in rank order', () => {
    const columns = tasksByColumn(
      [task(1, { stage: 'qa', rank: 5 }), task(2, { stage: 'qa', rank: 1 }), task(3, { stage: 'gone' })],
      STANDARD.columns,
    );
    expect(columns.get('qa')?.map((t) => t.id)).toEqual([2, 1]);
    expect(columns.get('incoming')).toEqual([]);
    expect([...columns.values()].flat()).toHaveLength(2);
  });

  it("finds the task's workflow: its own, its project's, then the default", () => {
    const index = workflowIndex([workflow(1, { default: true }), workflow(2), workflow(3)]);
    const projects = new Map([[1, { workflow_id: 2 }], [2, { workflow_id: null }]]);
    expect(workflowOfTask(task(1, { workflow_id: 3 }), index, projects)?.id).toBe(3);
    expect(workflowOfTask(task(1), index, projects)?.id).toBe(2);
    expect(workflowOfTask(task(1, { project_id: 2 }), index, projects)?.id).toBe(1);
    expect(workflowOfTask(task(1, { workflow_id: 99, project_id: 9 }), index, projects)?.id).toBe(1);
    expect(workflowOfTask(task(1), workflowIndex([]), projects)).toBeNull();
  });
});

describe('needsYou', () => {
  it('waits for you at a gate of you out of a column with agents', () => {
    expect(needsYou(task(1, { stage: 'qa' }), STANDARD)).toEqual({ kind: 'gate', text: 'Waiting for you in Qa.' });
  });

  it('asks you to start an agent that starts by hand', () => {
    expect(needsYou(task(1, { stage: 'manual' }), STANDARD)?.kind).toBe('by_hand');
  });

  it('never in a column with no agent, a final one, an unknown one, or for an archived task', () => {
    expect(needsYou(task(1, { stage: 'incoming' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'ready' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'done' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'nowhere' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'qa', archived_at: '2026-12-02T00:00:00Z' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'qa' }), null)).toBeNull();
  });

  it('not while its agents work on their own', () => {
    expect(needsYou(task(1, { stage: 'in_progress' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'scoping' }), STANDARD)).toBeNull();
  });
});

describe('filters', () => {
  const context: FilterContext = { me: 'u1', workflowOf: () => workflow(1) };
  const none: BoardFilters = { project: null, mine: false, needs: false, hideDone: false, archived: false, q: '' };
  const tasks = [
    task(1, { project_id: 1, owner_id: 'u1', stage: 'qa', title: 'Fix the login page', rank: 3 }),
    task(2, { project_id: 2, owner_id: 'u2', stage: 'done', title: 'Write the docs', rank: 1 }),
    task(3, { project_id: 1, owner_id: 'u1', stage: 'ready', title: 'Login rate limit', rank: 2 }),
    task(4, { project_id: 1, archived_at: '2026-12-02T00:00:00Z', title: 'Old', rank: 0 }),
  ];
  const ids = (filters: Partial<BoardFilters>, ctx = context) =>
    filterTasks(tasks, { ...none, ...filters }, ctx).map((t) => t.id);

  it('shows the tasks not archived, in rank order', () => {
    expect(ids({})).toEqual([2, 3, 1]);
  });

  it("filters one project's tasks", () => {
    expect(ids({ project: 1 })).toEqual([3, 1]);
  });

  it('filters Mine', () => {
    expect(ids({ mine: true })).toEqual([3, 1]);
    expect(ids({ mine: true }, { ...context, me: null })).toEqual([]);
  });

  it('filters Needs you', () => {
    expect(ids({ needs: true })).toEqual([1]);
  });

  it('hides Done', () => {
    expect(ids({ hideDone: true })).toEqual([3, 1]);
  });

  it('shows the archived tasks in place of the others', () => {
    expect(ids({ archived: true })).toEqual([4]);
  });

  it('searches the words of the title, any case, or a number', () => {
    expect(ids({ q: 'login' })).toEqual([3, 1]);
    expect(ids({ q: 'LOGIN page' })).toEqual([1]);
    expect(ids({ q: '#2' })).toEqual([2]);
    expect(ids({ q: '3' })).toEqual([3]);
    expect(matchesSearch(task(12, { title: 'Version 3' }), '3')).toBe(true);
    expect(matchesSearch(task(12), '   ')).toBe(true);
  });

  it('combines the filters', () => {
    expect(ids({ project: 1, mine: true, hideDone: true, q: 'rate' })).toEqual([3]);
  });
});
