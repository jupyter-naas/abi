// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import {
  DEFAULT_BOARD_QUERY,
  beforeIn,
  boardColumns,
  boardQueryString,
  columnDrop,
  countedSubtasks,
  dropMove,
  filterTasks,
  firstSentence,
  listRows,
  listWindow,
  hasBoardQuery,
  matchesSearch,
  mergeTask,
  mergedColumns,
  mergeTasks,
  moveLacks,
  needsYou,
  parseBoardQuery,
  queryToRemember,
  rankAt,
  removeTask,
  reorder,
  replaceTasks,
  rowOrder,
  placeWait,
  runsHere,
  shownWorkflows,
  stageSteps,
  stepInColumn,
  taskActions,
  taskLine,
  tasksByColumn,
  withRemembered,
  workflowIndex,
  workflowOfTask,
  type BoardFilters,
  type FilterContext,
  type TaskMap,
} from './board-model';
import { may, type Run, type Task, type TaskState, type Workflow, type WorkflowAgent, type WorkflowColumn, type WorkflowDefinition } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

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

function agent(id: string, role: WorkflowAgent['role'] = 'builds', start: WorkflowAgent['start'] = 'on_entry'): WorkflowAgent {
  return { id, label: id, role, start, recipe: { provider: 'p', model: null, effort: null, prompt: '' } };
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

/**
 * The Standard workflow's shape: the edges of you are Incoming → Scoping, Ready → In progress
 * (before the build: it approves nothing) and QA → Done (after it: an approval).
 */
const STANDARD: WorkflowDefinition = {
  columns: [
    column('incoming', { incoming: true }),
    column('scoping', { agents: [agent('planner', 'plans')] }),
    column('ready'),
    column('in_progress', { agents: [agent('builder')] }),
    column('review', { agents: [agent('reviewer', 'reviews')] }),
    column('qa', { agents: [agent('tester', 'reviews')] }),
    column('manual', { agents: [agent('helper', 'helps', 'by_hand')] }),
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
    expect(parseBoardQuery('view=list&project=3&mine=1&needs=1&done=0&archived=1&q=fix&filter=stage.is_not.done&filter=owner.is.me&task=12&new=1')).toEqual({
      view: 'list',
      project: 3,
      mine: true,
      needs: true,
      hideDone: true,
      archived: true,
      q: 'fix',
      more: [
        { property: 'stage', operator: 'is_not', value: 'done' },
        { property: 'owner', operator: 'is', value: 'me' },
      ],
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

function run(agentId: string, column: string, status: string): Run {
  return {
    id: `${agentId}-${column}`,
    task_id: 1,
    agent: agentId,
    column,
    status,
    started_at: '2026-12-01T00:00:00Z',
    session_id: null,
    ended_at: null,
    error: null,
    asked_at: null,
  };
}

function state(extra: Partial<TaskState> = {}): TaskState {
  return { task_id: 1, held: null, after: [], after_hold: null, runs: [], ...extra };
}

describe('needsYou', () => {
  it('asks for an approval at an edge of you after the build, when the caller may approve', () => {
    expect(needsYou(task(1, { stage: 'qa' }), STANDARD)).toEqual({ kind: 'approve', text: 'Waits for your approval' });
    expect(needsYou(task(1, { stage: 'qa' }), STANDARD, { allowed: ['MoveTask', 'ApproveStage'] })?.kind).toBe('approve');
    expect(needsYou(task(1, { stage: 'qa' }), STANDARD, { allowed: ['MoveTask'] })).toBeNull();
  });

  it('asks who may land for the approval of the column before Done, when Done lands', () => {
    const landing: WorkflowDefinition = {
      ...STANDARD,
      columns: STANDARD.columns.map((c) => (c.id === 'done' ? { ...c, lands: true } : c)),
    };
    const kind = (allowed: string[], lands: boolean) =>
      needsYou({ ...task(1, { stage: 'qa' }), lands }, landing, { allowed })?.kind ?? null;
    expect(kind(['MoveTask', 'LandTask'], true)).toBe('approve');
    expect(kind(['MoveTask', 'ApproveStage'], true)).toBeNull();
    expect(kind(['LandTask'], true)).toBeNull(); // no button either: the way there is a move
    expect(kind(['MoveTask', 'ApproveStage'], false)).toBe('approve');
    expect(kind(['MoveTask', 'LandTask'], false)).toBeNull();

    const lacks = (allowed: string[], stage: string, lands = true) => moveLacks(allowed, landing, { stage, lands }, 'done');
    expect(lacks(['LandTask'], 'qa')).toBeNull();
    expect(lacks(['ApproveStage'], 'qa')).toBe('LandTask');
    // From before the build it goes over no other gate of a person; with its landing off it is one.
    expect(lacks(['LandTask'], 'review')).toBeNull();
    expect(lacks(['LandTask'], 'qa', false)).toBe('ApproveStage');
  });

  it('asks for no right to merge where the task lands nothing, over an edge of agents into Done', () => {
    const agents: WorkflowDefinition = {
      ...STANDARD,
      columns: STANDARD.columns.map((c) => (c.id === 'done' ? { ...c, lands: true } : c)),
      edges: STANDARD.edges.map((e) => (e.to === 'done' ? { ...e, by: 'agents' as const } : e)),
    };
    // `lands` is false in a project that names no repository.
    expect(moveLacks(['MoveTask'], agents, { stage: 'qa', lands: false }, 'done')).toBeNull();
    expect(moveLacks(['MoveTask'], agents, { stage: 'qa', lands: true }, 'done')).toBe('LandTask');
  });

  it('waits for you in a column with no agent, or at an edge of you before the build', () => {
    expect(needsYou(task(1, { stage: 'ready' }), STANDARD)).toEqual({ kind: 'gate', text: 'Waits for your move' });
    expect(needsYou(task(1, { stage: 'ready' }), STANDARD, { allowed: ['MoveTask'] })?.kind).toBe('gate');
    expect(needsYou(task(1, { stage: 'ready' }), STANDARD, { allowed: [] })).toBeNull();
    expect(needsYou(task(1, { stage: 'ready' }), STANDARD, { allowed: null })).toBeNull();
  });

  it('asks you to start an agent that starts by hand, until one works', () => {
    expect(needsYou(task(1, { stage: 'manual' }), STANDARD)).toEqual({ kind: 'by_hand', text: 'Start its agent in Manual' });
    expect(needsYou(task(1, { stage: 'manual' }), STANDARD, { allowed: ['MoveTask'] })).toBeNull();
    for (const status of ['waiting', 'starting', 'running', 'needs_you']) {
      expect(needsYou(task(1, { stage: 'manual' }), STANDARD, { state: state({ runs: [run('helper', 'manual', status)] }) })).toBeNull();
    }
    for (const status of ['failed', 'stopped', 'exited']) {
      expect(needsYou(task(1, { stage: 'manual' }), STANDARD, { state: state({ runs: [run('helper', 'manual', status)] }) })?.kind).toBe(
        'by_hand',
      );
    }
    // A run of another column is not one of this column.
    expect(needsYou(task(1, { stage: 'manual' }), STANDARD, { state: state({ runs: [run('helper', 'qa', 'running')] }) })?.kind).toBe('by_hand');
  });

  it('says why the work service holds the task, in one line', () => {
    const held = state({ held: 'The edge limit of Review → In progress is reached. Move it or start an agent.' });
    expect(needsYou(task(1, { stage: 'in_progress' }), STANDARD, { state: held })).toEqual({
      kind: 'held',
      text: 'The edge limit of Review → In progress is reached.',
    });
    expect(needsYou(task(1, { stage: 'in_progress' }), STANDARD, { state: held, allowed: ['StartRun'] })?.kind).toBe('held');
    expect(needsYou(task(1, { stage: 'in_progress' }), STANDARD, { state: held, allowed: ['MoveTask'] })?.kind).toBe('held');
    // A Viewer can lift nothing: it is not a reason for them.
    expect(needsYou(task(1, { stage: 'in_progress' }), STANDARD, { state: held, allowed: ['GetTask'] })).toBeNull();
  });

  it("names the caller's agent that waits for the caller's answer first", () => {
    const waiting = new Set(['session-1']);
    const asking = task(1, { stage: 'in_progress', agents: ['session-1'] });
    expect(needsYou(asking, STANDARD, { waiting, state: state({ held: 'Held.' }) })).toEqual({
      kind: 'answer',
      text: 'Waits for your answer',
    });
    expect(needsYou(task(1, { stage: 'in_progress', agents: ['session-2'] }), STANDARD, { waiting })).toBeNull();
  });

  it('not while an agent of its column works, or while the tasks it comes after hold its build', () => {
    expect(needsYou(task(1, { stage: 'qa' }), STANDARD, { state: state({ runs: [run('tester', 'qa', 'running')] }) })).toBeNull();
    expect(needsYou(task(1, { stage: 'ready' }), STANDARD, { state: state({ after: [7], after_hold: 'starts' }) })).toBeNull();
    expect(needsYou(task(1, { stage: 'ready' }), STANDARD, { state: state({ after: [7], after_hold: 'lands' }) })?.kind).toBe('gate');
  });

  it('never in an incoming column, a final one, an unknown one, or for an archived task', () => {
    expect(needsYou(task(1, { stage: 'incoming' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'done' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'nowhere' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'qa', archived_at: '2026-12-02T00:00:00Z' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'qa' }), null)).toBeNull();
  });

  it('not while its agents move it on their own', () => {
    expect(needsYou(task(1, { stage: 'in_progress' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'scoping' }), STANDARD)).toBeNull();
    expect(needsYou(task(1, { stage: 'review' }), STANDARD)).toBeNull();
  });

  it('keeps the first sentence of a long reason', () => {
    expect(firstSentence('One. Two.')).toBe('One.');
    expect(firstSentence('No stop')).toBe('No stop');
    expect(firstSentence('Version 1.2 is out')).toBe('Version 1.2 is out');
  });
});

describe('filters', () => {
  const context: FilterContext = { me: 'u1', workflowOf: () => workflow(1) };
  const none: BoardFilters = { project: null, mine: false, needs: false, hideDone: false, archived: false, q: '', more: [] };
  const tasks = [
    task(1, { project_id: 1, owner_id: 'u1', stage: 'qa', title: 'Fix the login page', rank: 3 }),
    task(2, { project_id: 2, owner_id: 'u2', stage: 'done', title: 'Write the docs', rank: 1 }),
    task(3, { project_id: 1, owner_id: 'u1', stage: 'ready', title: 'Login rate limit', rank: 2 }),
    task(4, { project_id: 1, archived_at: '2026-12-02T00:00:00Z', title: 'Old', rank: 0 }),
  ];
  const ids = (filters: Partial<BoardFilters>, ctx = context) =>
    filterTasks(tasks, { ...none, ...filters }, ctx).map((t) => t.id);

  it('filters by what the Filter menu adds: a stage, an agent, the owner, a project left out', () => {
    expect(ids({ more: [{ property: 'stage', operator: 'is', value: 'ready' }] })).toEqual([3]);
    expect(ids({ more: [{ property: 'stage', operator: 'is_not', value: 'ready' }] })).toEqual([2, 1]);
    expect(ids({ more: [{ property: 'project', operator: 'is_not', value: '1' }] })).toEqual([2]);
    expect(ids({ more: [{ property: 'owner', operator: 'is_not', value: 'me' }] })).toEqual([2]);
    const factsOf = (t: Task) => ({ state: state({ runs: t.id === 1 ? [run('tester', 'qa', 'running')] : [] }) });
    expect(ids({ more: [{ property: 'agent', operator: 'is', value: 'tester' }] }, { ...context, factsOf })).toEqual([1]);
  });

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

  it('filters Needs you, with what the board knows of each task', () => {
    expect(ids({ needs: true })).toEqual([3, 1]);
    const facts = (t: Task) => (t.id === 1 ? { allowed: ['MoveTask'] } : { allowed: [] });
    expect(ids({ needs: true }, { ...context, factsOf: facts })).toEqual([]);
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

/** A second workflow: Incoming → Design → In progress → Done. */
const SHORT: WorkflowDefinition = {
  columns: [column('incoming', { incoming: true }), column('design'), column('in_progress', { agents: [agent('builder')] }), column('done', { final: true })],
  edges: [edge('incoming', 'design', 'you'), edge('design', 'in_progress', 'you'), edge('in_progress', 'done')],
};

describe('the merged columns', () => {
  const standard = workflow(1, { default: true });
  const short = workflow(2, { name: 'Short', definition: SHORT });

  it('keeps the columns of the default workflow, and puts the others after the column before them', () => {
    const merged = mergedColumns([short, standard]);
    expect(merged.map((c) => c.label)).toEqual(['Incoming', 'Design', 'Scoping', 'Ready', 'In progress', 'Review', 'Qa', 'Manual', 'Done']);
    expect(merged.find((c) => c.key === 'in progress')?.ids).toEqual(new Map([[1, 'in_progress'], [2, 'in_progress']]));
    expect(merged.find((c) => c.key === 'design')?.ids).toEqual(new Map([[2, 'design']]));
    expect(merged.find((c) => c.key === 'done')?.final).toBe(true);
    expect(mergedColumns([])).toEqual([]);
  });

  it('shows only the workflow of the one project filtered', () => {
    const projects = [
      { id: 1, workflow_id: 1 },
      { id: 2, workflow_id: 2 },
    ];
    const index = workflowIndex([standard, short]);
    const of = (t: Task) => (t.project_id === 2 ? short : standard);
    expect(shownWorkflows([], projects, null, index, of).map((w) => w.id)).toEqual([1, 2]);
    expect(shownWorkflows([], projects, 2, index, of).map((w) => w.id)).toEqual([2]);
    expect(mergedColumns(shownWorkflows([], projects, 2, index, of)).map((c) => c.label)).toEqual(['Incoming', 'Design', 'In progress', 'Done']);
  });

  it('puts each task in its merged column: by rank, the final one newest first, an unknown stage at the end', () => {
    const of = (t: Task) => (t.project_id === 2 ? short : standard);
    const columns = boardColumns(
      [
        task(1, { stage: 'in_progress', rank: 2 }),
        task(2, { project_id: 2, stage: 'in_progress', rank: 1 }),
        task(3, { stage: 'done', updated_at: '2026-12-01T00:00:00Z' }),
        task(4, { project_id: 2, stage: 'done', updated_at: '2026-12-03T00:00:00Z' }),
        task(5, { stage: 'lost' }),
      ],
      [standard, short],
      of,
    );
    const ids = (key: string) => columns.find((c) => c.key === key)?.tasks.map((t) => t.id);
    expect(ids('in progress')).toEqual([2, 1]);
    expect(ids('done')).toEqual([4, 3]);
    expect(columns[columns.length - 1]).toMatchObject({ key: 'lost', label: 'lost', final: false });
    expect(ids('lost')).toEqual([5]);
  });

  it('refuses a drop on a column the workflow of the task does not have, and says why', () => {
    const design = mergedColumns([standard, short]).find((c) => c.key === 'design')!;
    const ready = mergedColumns([standard, short]).find((c) => c.key === 'ready')!;
    expect(columnDrop(task(5, { stage: 'scoping' }), design, standard)).toEqual({
      refused: '#5 follows Workflow 1, which has no Design column.',
    });
    expect(columnDrop(task(5, { stage: 'scoping' }), ready, standard)).toEqual({ stage: 'ready' });
    expect(columnDrop(task(5, { stage: 'ready' }), ready, standard)).toBeNull();
    expect(columnDrop(task(5, { project_id: 2, stage: 'design' }), design, short)).toBeNull();
  });
});

describe('the order in a column', () => {
  const column = [task(1, { rank: 1 }), task(2, { project_id: 2, rank: 1 }), task(3, { rank: 2 }), task(4, { rank: 3 })];

  it('gives the next task of the same project as before', () => {
    expect(beforeIn(column, 1)).toBe(3);
    expect(beforeIn(column, 4)).toBeNull();
    expect(beforeIn(column, 2)).toBeNull();
    expect(beforeIn(column, 99)).toBeNull();
  });

  it('moves a task to the place of another', () => {
    expect(reorder(column, 4, 1).map((t) => t.id)).toEqual([4, 1, 2, 3]);
    expect(reorder(column, 1, 4).map((t) => t.id)).toEqual([2, 3, 4, 1]);
    expect(reorder(column, 1, 1).map((t) => t.id)).toEqual([1, 2, 3, 4]);
  });

  it('steps a task up or down among the tasks of its project (Alt+↑, Alt+↓)', () => {
    expect(stepInColumn(column, 3, -1)).toEqual({ before: 1 });
    expect(stepInColumn(column, 3, 1)).toEqual({ before: null });
    expect(stepInColumn(column, 1, 1)).toEqual({ before: 4 });
    expect(stepInColumn(column, 1, -1)).toBeNull();
    expect(stepInColumn(column, 4, 1)).toBeNull();
    expect(stepInColumn(column, 99, 1)).toBeNull();
  });

  it('gives the rank the work service gives a task moved before another, or last', () => {
    const tasks = [task(1, { stage: 'ready', rank: 1 }), task(2, { stage: 'ready', rank: 2 }), task(3, { stage: 'ready', rank: 3 }), task(8, { project_id: 2, stage: 'ready', rank: 9 })];
    const moving = task(9, { stage: 'qa' });
    expect(rankAt(tasks, moving, 'ready', 2)).toBe(1.5);
    expect(rankAt(tasks, moving, 'ready', 1)).toBe(0);
    expect(rankAt(tasks, moving, 'ready', null)).toBe(4);
    expect(rankAt(tasks, moving, 'ready', 99)).toBe(4);
    expect(rankAt(tasks, moving, 'qa', null)).toBe(1);
  });
});

describe('a drop', () => {
  const standard = workflow(1, { default: true });
  const short = workflow(2, { name: 'Short', definition: SHORT });
  const tasks = [
    task(1, { stage: 'ready', rank: 1 }),
    task(2, { stage: 'ready', rank: 2 }),
    task(3, { stage: 'ready', rank: 3 }),
    task(4, { stage: 'qa', rank: 1 }),
    task(5, { stage: 'qa', rank: 2 }),
    task(6, { stage: 'done' }),
  ];
  const columns = boardColumns(tasks, [standard, short], () => standard);
  const col = (key: string) => columns.find((c) => c.key === key)!;
  const t = (id: number) => tasks.find((x) => x.id === id)!;

  it('reorders in its column', () => {
    expect(dropMove(t(3), col('ready'), 1, standard)).toEqual({ stage: 'ready', before: 1 });
    expect(dropMove(t(1), col('ready'), 3, standard)).toEqual({ stage: 'ready', before: null });
    expect(dropMove(t(1), col('ready'), 1, standard)).toBeNull();
    expect(dropMove(t(1), col('ready'), null, standard)).toBeNull();
  });

  it('moves to another column, before the card it is dropped on, or last', () => {
    expect(dropMove(t(1), col('qa'), 5, standard)).toEqual({ stage: 'qa', before: 5 });
    expect(dropMove(t(1), col('qa'), null, standard)).toEqual({ stage: 'qa', before: null });
    expect(dropMove(t(5), col('done'), 6, standard)).toEqual({ stage: 'done', before: null });
  });

  it('is refused on a column its workflow does not have', () => {
    expect(dropMove(t(1), col('design'), null, standard)).toEqual({ refused: '#1 follows Workflow 1, which has no Design column.' });
  });
});

describe('a merged column of two workflows', () => {
  // Workflow 3 names its QA column `testing`: the board shows one "Qa" column for both.
  const standard = workflow(1, { default: true });
  const other = workflow(3, {
    name: 'Other',
    definition: { ...STANDARD, columns: STANDARD.columns.map((c) => (c.id === 'qa' ? column('testing', { label: 'Qa' }) : c)) },
  });
  const tasks = [
    task(11, { stage: 'qa', rank: 1 }),
    task(12, { stage: 'testing', rank: 2, workflow_id: 3 }),
    task(13, { stage: 'qa', rank: 3 }),
    task(14, { stage: 'ready', rank: 1 }),
  ];
  const workflowOf = (t: Task) => (t.workflow_id === 3 ? other : standard);
  const columns = boardColumns(tasks, [standard, other], workflowOf);
  const qa = columns.find((c) => c.key === 'qa')!;
  const t = (id: number) => tasks.find((x) => x.id === id)!;

  it('shows the tasks of both stages', () => {
    expect(qa.tasks.map((x) => x.id)).toEqual([11, 12, 13]);
  });

  it('gives a before of the same stage only', () => {
    expect(beforeIn(qa.tasks, 11)).toBe(13);
    expect(beforeIn(qa.tasks, 12)).toBeNull();
    expect(stepInColumn(qa.tasks, 13, -1)).toEqual({ before: 11 });
    expect(stepInColumn(qa.tasks, 11, 1)).toEqual({ before: null });
    expect(stepInColumn(qa.tasks, 12, -1)).toBeNull();
    expect(stepInColumn(qa.tasks, 12, 1)).toBeNull();
  });

  it('drops a task of another column before a task of the stage it goes to', () => {
    // Dropped over 12 (of `testing`): it goes to `qa`, before the next `qa` task.
    expect(dropMove(t(14), qa, 12, standard)).toEqual({ stage: 'qa', before: 13 });
    expect(dropMove(t(11), qa, 13, standard)).toEqual({ stage: 'qa', before: null });
  });
});

describe('the marks of a card', () => {
  it('say how many starts are ahead of one that waits for a free place', () => {
    expect(placeWait({ status: 'waiting', ahead: 2 })).toBe('2 agents are ahead. It starts by itself.');
    expect(placeWait({ status: 'waiting', ahead: 1 })).toBe('1 agent is ahead. It starts by itself.');
    expect(placeWait({ status: 'waiting', ahead: 0 })).toBe('It is next. It starts by itself.');
    expect(placeWait({ status: 'waiting', ahead: null })).toBeNull();
    expect(placeWait({ status: 'running', ahead: null })).toBeNull();
  });
});

describe('the line of a card', () => {
  const line = (stage: string, extra: Partial<TaskState> = {}, needs: Parameters<typeof taskLine>[3] = null) =>
    taskLine(task(1, { stage }), STANDARD, state(extra), needs);

  it('says what waits for the reader first, in amber', () => {
    const asks = { kind: 'answer', text: 'Waits for your answer' } as const;
    expect(line('qa', { runs: [run('tester', 'qa', 'failed')] }, asks)).toMatchObject({ sign: 'need', text: 'Waits for your answer' });
  });

  it('says what its agent does: at work, failed, waits for its owner or for a place', () => {
    expect(line('qa', { runs: [run('tester', 'qa', 'running')] }).sign).toBe('run');
    expect(line('qa', { runs: [run('tester', 'qa', 'failed')] })).toMatchObject({ sign: 'fail', text: 'tester failed' });
    expect(line('qa', { runs: [run('tester', 'qa', 'needs_you')] })).toMatchObject({ sign: 'wait', text: 'tester waits for its owner' });
    expect(line('qa', { runs: [run('tester', 'qa', 'waiting')] })).toMatchObject({ sign: 'wait', text: 'Waits for a free place' });
    // A run of a column it left says nothing of it now.
    expect(line('qa', { runs: [run('helper', 'manual', 'failed')] })).toMatchObject({ sign: 'wait', text: null });
  });

  it('keeps the tasks it comes after beside what else it says', () => {
    expect(line('ready', { after: [7, 8], after_hold: 'starts' })).toMatchObject({ sign: 'wait', text: 'After #7, #8' });
    expect(line('qa', { after: [7], after_hold: 'lands', runs: [run('tester', 'qa', 'failed')] }).text).toBe('tester failed · After #7');
  });

  it('is done in a final column, and held for a reader who can lift nothing', () => {
    expect(line('done')).toMatchObject({ sign: 'done', text: null });
    expect(line('qa', { held: 'The limit is reached. Move it.' })).toMatchObject({ sign: 'wait', text: 'Held: The limit is reached.' });
  });
});

describe('the line of stages', () => {
  it('marks the stages behind as done, its own with its sign, and leaves the backlog out', () => {
    const steps = stageSteps(STANDARD, 'in_progress', 'need');
    expect(steps.map((step) => step.id)).not.toContain('incoming');
    expect(steps.find((step) => step.id === 'ready')?.state).toBe('done');
    expect(steps.find((step) => step.id === 'in_progress')?.state).toBe('need');
    expect(steps.find((step) => step.id === 'qa')?.state).toBe('wait');
    expect(stageSteps(STANDARD, 'incoming', 'wait')[0].id).toBe('incoming');
    expect(stageSteps(STANDARD, 'gone', 'wait')).toEqual([]);
  });
});

describe('the subtasks that a task counts', () => {
  const tasks: TaskMap = new Map([task(2), task(3, { archived_at: '2026-12-01T00:00:00Z' })].map((item) => [item.id, item]));

  it('are those on the board: not an archived one, nor one the caller does not see', () => {
    expect(countedSubtasks(task(1, { subtask_ids: [2, 3, 4] }), tasks).map((item) => item.id)).toEqual([2]);
    expect(countedSubtasks(task(1, { subtask_ids: [2] }), null)).toEqual([]);
  });

  it('are its archived ones too once the task is archived with them', () => {
    expect(countedSubtasks(task(1, { subtask_ids: [2, 3], archived_at: '2026-12-01T00:00:00Z' }), tasks).map((item) => item.id)).toEqual([2, 3]);
  });
});

describe('the List view rows', () => {
  const standard = workflow(1, { default: true });
  const tasks = [
    task(1, { stage: 'ready', rank: 1, subtask_ids: [2, 3] }),
    task(3, { stage: 'ready', rank: 2, parent_id: 1 }),
    task(2, { stage: 'qa', rank: 1, parent_id: 1 }),
    task(4, { stage: 'qa', rank: 2, parent_id: 99 }),
  ];
  const columns = boardColumns(tasks, [standard], () => standard);

  it('groups by column and puts the subtasks under their parent, by number', () => {
    const rows = listRows(columns, new Set());
    expect(
      rows.map((r) => (r.kind === 'group' ? `${r.label}:${r.count}` : `${r.depth ? '  ' : ''}#${r.task.id}${r.children ? `(${r.children})` : ''}`)),
    ).toEqual(['Ready:1', '#1(2)', '  #2', '  #3', 'Qa:1', '#4']);
    expect(rowOrder(rows)).toEqual([1, 2, 3, 4]);
  });

  it("gives a subtask row its own column, where a drop on it goes", () => {
    const rows = listRows(columns, new Set());
    const group = (id: number) => {
      const row = rows.find((r) => r.kind === 'task' && r.task.id === id);
      return row?.kind === 'task' ? row.group : null;
    };
    expect(group(1)).toBe('ready');
    expect(group(3)).toBe('ready');
    // #2 sits under #1 (in Ready), but it is in QA.
    expect(group(2)).toBe('qa');
    expect(group(4)).toBe('qa');
  });

  it('folds a parent', () => {
    const rows = listRows(columns, new Set([1]));
    expect(rowOrder(rows)).toEqual([1, 4]);
    expect(rows[1]).toMatchObject({ kind: 'task', folded: true, children: 2 });
  });

  it('puts in the page only the rows in sight, and a few more', () => {
    expect(listWindow(1000, 40, 400, 800, 8)).toEqual({ start: 2, end: 38 });
    expect(listWindow(1000, 40, 0, 800, 8)).toEqual({ start: 0, end: 28 });
    expect(listWindow(5, 40, 0, 800, 8)).toEqual({ start: 0, end: 5 });
    expect(listWindow(0, 40, 0, 800, 8)).toEqual({ start: 0, end: 0 });
  });
});

describe('a folded group of the List', () => {
  it('keeps its head and its count, and no row', () => {
    const columns = boardColumns([task(1, { stage: 'qa' }), task(2, { stage: 'ready' })], [workflow(1)], () => workflow(1));
    const rows = listRows(columns, new Set(), new Set(['qa']));
    expect(rows.find((row) => row.kind === 'group' && row.key === 'qa')).toMatchObject({ count: 1, folded: true });
    expect(rowOrder(rows)).toEqual([2]);
  });
});

describe('the filters remembered', () => {
  it('keeps the filters and the view, not the open task', () => {
    const query = parseBoardQuery('view=list&project=2&mine=1&task=5&new=1');
    expect(parseBoardQuery(queryToRemember(query))).toEqual({ ...query, task: null, newTask: false });
  });

  it('gives them back to a board opened with no filter in its URL', () => {
    expect(withRemembered('', 'project=2&mine=1&view=list&archived=1')).toEqual({
      ...DEFAULT_BOARD_QUERY,
      project: 2,
      mine: true,
      view: 'list',
      archived: true,
    });
    expect(withRemembered('task=5', 'project=2')).toEqual({ ...DEFAULT_BOARD_QUERY, project: 2, task: 5 });
    expect(withRemembered('view=columns', 'view=list&archived=1&q=x')).toEqual({ ...DEFAULT_BOARD_QUERY, q: 'x' });
  });

  it('lets a URL with filters win, and does nothing with nothing to give', () => {
    expect(withRemembered('project=3', 'project=2')).toBeNull();
    expect(withRemembered('', null)).toBeNull();
    expect(withRemembered('', '')).toBeNull();
    expect(withRemembered('view=list', 'view=list')).toBeNull();
  });
});

describe("one project's read", () => {
  it("drops only that project's tasks that the read does not bring", () => {
    const before = map(task(1), task(2, { project_id: 2 }));
    expect([...replaceTasks(before, [], before, 1).keys()]).toEqual([2]);
    expect([...replaceTasks(before, [], before).keys()]).toEqual([]);
  });
});

describe("a card's runs", () => {
  it('are those of the column the task is in', () => {
    const runs = [run('build', 'in_progress', 'working'), run('review', 'review', 'done')];
    const shown = runsHere({ stage: 'review' }, { runs });
    expect(shown.map((r) => r.agent)).toEqual(['review']);
    expect(runsHere({ stage: 'qa' }, { runs })).toEqual([]);
    expect(runsHere({ stage: 'qa' }, null)).toEqual([]);
  });
});
