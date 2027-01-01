/** Fixtures for the Work tests: a task, a workflow like Standard, runs, notes, a schedule. */
import type {
  KeptSandbox,
  Landing,
  Note,
  Project,
  Run,
  Schedule,
  Task,
  TaskDetail,
  TaskEvent,
  Workflow,
  WorkflowAgent,
  WorkflowColumn,
  WorkflowDefinition,
  WorkflowEdge,
} from './types';

export function fakeTask(id: number, extra: Partial<Task> = {}): Task {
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
    edits: {},
    allowed: null,
    ...extra,
  };
}

export function fakeProject(id: number, extra: Partial<Project> = {}): Project {
  return {
    id,
    workspace_id: 'ws',
    name: `Project ${id}`,
    instructions: '',
    setup: '',
    use_workspace: false,
    use_organisation: false,
    workflow_id: null,
    pull_requests: false,
    issues: false,
    default_branch: null,
    repository: null,
    version: 1,
    allowed: [],
    ...extra,
  };
}

export function fakeAgent(id: string, start: WorkflowAgent['start'] = 'on_entry', label = id): WorkflowAgent {
  return { id, label, role: 'builds', start, recipe: { provider: 'claude-code', model: null, effort: null, prompt: '' } };
}

function column(id: string, label: string, extra: Partial<WorkflowColumn> = {}): WorkflowColumn {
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
    ...extra,
  };
}

function edge(from: string, to: string, extra: Partial<WorkflowEdge> = {}): WorkflowEdge {
  return { from, to, by: 'agents', note: false, approves: false, limit: null, ...extra };
}

/** A small workflow like Standard: Incoming → Scoping → Review → QA → Done, with its gates. */
export const FAKE_DEFINITION: WorkflowDefinition = {
  columns: [
    column('incoming', 'Incoming', { incoming: true }),
    column('scoping', 'Scoping', { agents: [fakeAgent('scoping', 'on_entry', 'Scoping agent')] }),
    column('review', 'Review', { agents: [fakeAgent('review', 'on_entry', 'Reviewer'), fakeAgent('helper', 'by_hand', 'Helper')] }),
    column('qa', 'QA', { agents: [fakeAgent('qa', 'on_entry', 'QA agent')] }),
    column('done', 'Done', { final: true }),
  ],
  edges: [
    edge('incoming', 'scoping', { by: 'you' }),
    edge('scoping', 'review'),
    // An agent's approval: not a person's gate.
    edge('review', 'qa', { approves: true }),
    edge('qa', 'done', { by: 'you' }),
  ],
};

export function fakeWorkflow(extra: Partial<Workflow> = {}): Workflow {
  return {
    id: 1,
    workspace_id: 'ws',
    name: 'Standard',
    default: true,
    definition: FAKE_DEFINITION,
    owner_id: null,
    version: 1,
    allowed: [],
    ...extra,
  };
}

export function fakeRun(id: string, extra: Partial<Run> = {}): Run {
  return {
    id,
    task_id: 7,
    agent: 'scoping',
    column: 'scoping',
    status: 'exited',
    started_at: '2026-12-01T10:00:00Z',
    session_id: `session-${id}`,
    ended_at: null,
    error: null,
    asked_at: null,
    ahead: null,
    ...extra,
  };
}

export function fakeNote(id: number, extra: Partial<Note> = {}): Note {
  return {
    id,
    task_id: 7,
    author: 'you',
    kind: 'note',
    body: `Note ${id}`,
    created_at: '2026-12-01T10:00:00Z',
    by_id: 'u1',
    by_name: 'Ada',
    by_you: false,
    ...extra,
  };
}

export function fakeEvent(id: string, extra: Partial<TaskEvent> = {}): TaskEvent {
  return {
    id,
    task_id: 7,
    kind: 'moved',
    author: 'you',
    at: '2026-12-01T10:00:00Z',
    by_id: 'u1',
    by_name: 'Ada',
    by_you: false,
    source: 'incoming',
    target: 'scoping',
    field: null,
    ...extra,
  };
}

export function fakeDetail(task: Task, extra: Partial<Omit<TaskDetail, 'task'>> = {}): TaskDetail {
  return { task, notes: [], files: [], links: [], history: [], runs: [], ...extra };
}

export function fakeKept(extra: Partial<KeptSandbox> = {}): KeptSandbox {
  return { run_id: 'r1', agent: 'build', why: 'unpushed', left: false, taking: false, refused: null, only_copy: null, ...extra };
}

/** The schedule actions of a Workspace Admin. */
export const ADMIN_SCHEDULE = ['GetSchedule', 'UpdateSchedule', 'DeleteSchedule'];

export function fakeSchedule(id: number, extra: Partial<Schedule> = {}): Schedule {
  return {
    id,
    project_id: 1,
    workspace_id: 'ws',
    title: `Schedule ${id}`,
    cron: '0 9 * * 1-5',
    timezone: 'UTC',
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    description: '',
    workflow_id: null,
    stage: null,
    links: [],
    target: null,
    lands: true,
    new_branch: false,
    new_from: null,
    choice: null,
    paused: false,
    paused_reason: null,
    owner_id: 'principal-ada',
    owner_name: 'Ada',
    owner_is_you: false,
    next_run: '2026-12-08T09:00:00Z',
    last_run: null,
    latest_task: null,
    files: [],
    version: 1,
    allowed: ['GetSchedule'],
    ...extra,
  };
}

export function fakeLanding(id: number, extra: Partial<Landing> = {}): Landing {
  return {
    task_id: id,
    status: 'landing',
    branch: `work/${id}-task`,
    started_at: '2026-12-01T10:00:00Z',
    base: null,
    commit: null,
    error: null,
    ended_at: null,
    git_refused: false,
    pull_request: null,
    pull_number: null,
    waiting: null,
    branch_note: null,
    version: 1,
    ...extra,
  };
}

const standardAgent = (id: string, label: string, role: WorkflowAgent['role'], start: WorkflowAgent['start'] = 'on_entry'): WorkflowAgent => ({
  id,
  label,
  role,
  start,
  recipe: { provider: 'claude', model: null, effort: null, prompt: '' },
});

const STANDARD_COLUMNS: WorkflowColumn[] = [
  column('incoming', 'Incoming', { incoming: true }),
  column('scoping', 'Scoping', { agents: [standardAgent('scoping', 'Scoping', 'plans')], split: true }),
  column('ready', 'Ready'),
  column('in_progress', 'In progress', { agents: [standardAgent('build', 'Build', 'builds')] }),
  column('review', 'Review', { agents: [standardAgent('review', 'Review', 'reviews')] }),
  column('security', 'Security', { agents: [standardAgent('security', 'Security', 'reviews')] }),
  column('qa', 'QA', { agents: [standardAgent('qa', 'QA helper', 'helps')], pull_request: true }),
  column('done', 'Done', { agents: [standardAgent('landing', 'Landing', 'lands', 'on_landing_refusal')], lands: true, final: true }),
];

/** Standard as the API gives it: the core work service's `workflows/domain/standard.py`. */
export const FAKE_STANDARD: WorkflowDefinition = {
  id: 1,
  name: 'Standard',
  columns: STANDARD_COLUMNS,
  edges: [
    edge('incoming', 'scoping', { by: 'you' }),
    edge('scoping', 'ready'),
    edge('ready', 'in_progress', { by: 'you' }),
    edge('in_progress', 'review'),
    edge('review', 'security'),
    edge('review', 'in_progress', { note: true }),
    edge('security', 'qa', { approves: true }),
    edge('security', 'in_progress', { note: true }),
    edge('qa', 'in_progress', { note: true }),
    edge('qa', 'done', { by: 'you' }),
    edge('done', 'in_progress'),
  ],
  send_back_limit: 5,
  subtasks: 2,
  go: 'in_progress',
  final_review: 'review',
  start: null,
  default: true,
  owner_id: null,
  version: 1,
};

/** The workflow of Standard's subtasks. */
export const FAKE_STANDARD_SUBTASKS: WorkflowDefinition = {
  id: 2,
  name: 'Standard · subtasks',
  columns: STANDARD_COLUMNS.filter(({ id }) => !['incoming', 'scoping', 'qa'].includes(id)),
  edges: [
    edge('ready', 'in_progress', { by: 'you' }),
    edge('in_progress', 'review'),
    edge('review', 'security'),
    edge('review', 'in_progress', { note: true }),
    edge('security', 'done', { approves: true }),
    edge('security', 'in_progress', { note: true }),
    edge('done', 'in_progress'),
  ],
  send_back_limit: 5,
  subtasks: null,
  go: null,
  final_review: null,
  start: 'in_progress',
  default: false,
  owner_id: null,
  version: 1,
};
