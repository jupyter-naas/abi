/**
 * A pure model of the board: the tasks by id, merged by version, the board's query (in the
 * URL), its filters, and "Needs you". No React; the views read it.
 *
 * Merge rule: a task read or heard later replaces the one kept only when its `version` is
 * newer. A board read can start before a live change and end after it: the older copy it
 * brings never replaces the newer one. A write's answer has `allowed: null`: the merged task
 * keeps the `allowed` of the copy kept.
 */
import type { Project, Task, Workflow, WorkflowColumn, WorkflowDefinition } from './types';

// -- the query ---------------------------------------------------------------------

export type BoardView = 'columns' | 'list';
export const BOARD_VIEWS: readonly BoardView[] = ['columns', 'list'];

export interface BoardFilters {
  /** One project's tasks, or all. */
  project: number | null;
  /** Only the tasks the caller made. */
  mine: boolean;
  /** Only the tasks that wait for a person ("Needs you"). */
  needs: boolean;
  /** Hide the tasks in a final column (Done). */
  hideDone: boolean;
  /** The archived tasks in place of the others (List only). */
  archived: boolean;
  /** Search: words of the title, or a task's number. */
  q: string;
}

export interface BoardQuery extends BoardFilters {
  view: BoardView;
  /** The task open in the side panel. */
  task: number | null;
  /** Open the New task dialog (the section's "New task"; the board removes it once open). */
  newTask: boolean;
}

export const DEFAULT_BOARD_QUERY: BoardQuery = {
  view: 'columns',
  project: null,
  mine: false,
  needs: false,
  hideDone: false,
  archived: false,
  q: '',
  task: null,
  newTask: false,
};

function positiveInt(value: string | null): number | null {
  if (!value || !/^[1-9][0-9]{0,15}$/.test(value)) return null;
  return Number(value);
}

/**
 * The board's query from the URL: `view`, `project`, `mine=1`, `needs=1`, `done=0`,
 * `archived=1`, `q`, `task`, `new=1`.
 */
export function parseBoardQuery(search: URLSearchParams | string | null | undefined): BoardQuery {
  const params = typeof search === 'string' || !search ? new URLSearchParams(search ?? '') : search;
  const view = params.get('view');
  const parsedView: BoardView = view === 'list' ? 'list' : 'columns';
  return {
    view: parsedView,
    project: positiveInt(params.get('project')),
    mine: params.get('mine') === '1',
    needs: params.get('needs') === '1',
    hideDone: params.get('done') === '0',
    // The archived tasks show in the List view only.
    archived: parsedView === 'list' && params.get('archived') === '1',
    q: (params.get('q') ?? '').slice(0, 200),
    task: positiveInt(params.get('task')),
    newTask: params.get('new') === '1',
  };
}

/** The query string of `query` (no "?"): only what differs from the default, in a fixed order. */
export function boardQueryString(query: Partial<BoardQuery>): string {
  const q = { ...DEFAULT_BOARD_QUERY, ...query };
  const params = new URLSearchParams();
  if (q.view !== 'columns') params.set('view', q.view);
  if (q.project !== null) params.set('project', String(q.project));
  if (q.mine) params.set('mine', '1');
  if (q.needs) params.set('needs', '1');
  if (q.hideDone) params.set('done', '0');
  if (q.archived && q.view === 'list') params.set('archived', '1');
  if (q.q) params.set('q', q.q);
  if (q.task !== null) params.set('task', String(q.task));
  if (q.newTask) params.set('new', '1');
  return params.toString();
}

/** The URL's keys of the board's query. */
export const BOARD_QUERY_KEYS: readonly string[] = ['view', 'project', 'mine', 'needs', 'done', 'archived', 'q', 'task', 'new'];

/** Whether the URL names any part of the board's query: on a phone, `/work` with none is the section list. */
export function hasBoardQuery(search: URLSearchParams | string | null | undefined): boolean {
  const params = typeof search === 'string' || !search ? new URLSearchParams(search ?? '') : search;
  return BOARD_QUERY_KEYS.some((key) => params.has(key));
}

// -- the tasks, merged by version ----------------------------------------------------

export type TaskMap = ReadonlyMap<number, Task>;

/** The copy to keep of one task: the newer version; at the same version, the one kept (with an `allowed` if either has one). */
export function mergeTask(kept: Task | undefined, incoming: Task): Task {
  if (!kept) return incoming;
  if (incoming.version > kept.version) {
    return incoming.allowed === null && kept.allowed !== null ? { ...incoming, allowed: kept.allowed } : incoming;
  }
  if (incoming.version === kept.version && kept.allowed === null && incoming.allowed !== null) {
    return { ...kept, allowed: incoming.allowed };
  }
  return kept;
}

/** `tasks` merged into `map`, one by one (`mergeTask`). The same map when nothing changed. */
export function mergeTasks(map: TaskMap, tasks: readonly Task[]): TaskMap {
  let next: Map<number, Task> | null = null;
  for (const task of tasks) {
    const current = (next ?? map).get(task.id);
    const merged = mergeTask(current, task);
    if (merged === current) continue;
    next ??= new Map(map);
    next.set(task.id, merged);
  }
  return next ?? map;
}

/**
 * A whole read of the board (the tasks the caller may see now). A task the read does not
 * bring is gone from the board (deleted, moved out of the caller's sight, archived), unless
 * the kept copy is newer than the read: it changed after the read began (`since`: the kept
 * versions when the read began).
 */
export function replaceTasks(map: TaskMap, read: readonly Task[], since: TaskMap = map): TaskMap {
  const next = new Map<number, Task>();
  for (const task of read) next.set(task.id, mergeTask(map.get(task.id), task));
  for (const [id, task] of map) {
    if (next.has(id)) continue;
    const before = since.get(id);
    if (!before || task.version > before.version) next.set(id, task);
  }
  return next;
}

/** `map` without the task, unless the kept copy is newer than `version` (a deletion heard late). */
export function removeTask(map: TaskMap, id: number, version: number | null = null): TaskMap {
  const kept = map.get(id);
  if (!kept) return map;
  if (version !== null && kept.version > version) return map;
  const next = new Map(map);
  next.delete(id);
  return next;
}

/**
 * The caller's actions on a task: its own (from its read), else its project's on the board,
 * else none known (null: show no write action).
 */
export function taskActions(
  task: Pick<Task, 'allowed' | 'project_id'>,
  byProject: Readonly<Record<string, readonly string[]>> | null | undefined,
): readonly string[] | null {
  return task.allowed ?? byProject?.[String(task.project_id)] ?? null;
}

/** Rank order: lower rank first, then the older task. */
export function byRank(a: Task, b: Task): number {
  return a.rank - b.rank || a.id - b.id;
}

/** The tasks of each column of `columns`, in rank order; a task of no column is left out. */
export function tasksByColumn(tasks: Iterable<Task>, columns: readonly WorkflowColumn[]): Map<string, Task[]> {
  const found = new Map<string, Task[]>(columns.map((column) => [column.id, []]));
  for (const task of tasks) found.get(task.stage)?.push(task);
  for (const list of found.values()) list.sort(byRank);
  return found;
}

// -- the workflow of a task ----------------------------------------------------------

export interface WorkflowIndex {
  byId: ReadonlyMap<number, Workflow>;
  /** The workspace's default workflow. */
  fallback: Workflow | null;
}

export function workflowIndex(workflows: readonly Workflow[]): WorkflowIndex {
  return {
    byId: new Map(workflows.map((w) => [w.id, w])),
    fallback: workflows.find((w) => w.default) ?? null,
  };
}

/** The workflow a task follows: its own, else its project's, else the workspace's default. */
export function workflowOfTask(
  task: Pick<Task, 'workflow_id' | 'project_id'>,
  index: WorkflowIndex,
  projects: ReadonlyMap<number, Pick<Project, 'workflow_id'>>,
): Workflow | null {
  const own = task.workflow_id !== null ? index.byId.get(task.workflow_id) : undefined;
  if (own) return own;
  const projectWorkflow = projects.get(task.project_id)?.workflow_id;
  const ofProject = projectWorkflow != null ? index.byId.get(projectWorkflow) : undefined;
  return ofProject ?? index.fallback;
}

export function columnOf(definition: WorkflowDefinition | null | undefined, stage: string): WorkflowColumn | null {
  return definition?.columns.find((column) => column.id === stage) ?? null;
}

/** Whether `stage` is a final column of the workflow (Done on Standard). */
export function isFinalStage(definition: WorkflowDefinition | null | undefined, stage: string): boolean {
  return columnOf(definition, stage)?.final ?? false;
}

// -- "Needs you" -----------------------------------------------------------------------

export type NeedsYouKind = 'gate' | 'by_hand';

export interface NeedsYou {
  kind: NeedsYouKind;
  /** One line for the card: "Waiting for you in QA." */
  text: string;
}

/**
 * Why the task waits for a person, from what the board has (the task and its workflow), or
 * null. Never in a final column, never for an archived task, never in a column with no agent
 * (Incoming, Ready: they wait for whoever takes them next). In a column with agents:
 *
 * - `gate`: an edge out of it is taken by you only (QA → Done on Standard): its agents do
 *   their part, then the move is a person's;
 * - `by_hand`: each of its agents starts only by hand.
 *
 * A wait that needs a run's state (an agent asking a permission or a question) is not on the
 * board's read: the task panel shows it.
 */
export function needsYou(task: Pick<Task, 'stage' | 'archived_at'>, definition: WorkflowDefinition | null | undefined): NeedsYou | null {
  if (task.archived_at !== null) return null;
  const column = columnOf(definition, task.stage);
  if (!column || column.final || column.agents.length === 0) return null;
  if (definition?.edges.some((edge) => edge.from === column.id && edge.by === 'you')) {
    return { kind: 'gate', text: `Waiting for you in ${column.label}.` };
  }
  if (column.agents.every((agent) => agent.start === 'by_hand')) {
    return { kind: 'by_hand', text: `Start its agent in ${column.label}.` };
  }
  return null;
}

// -- filters -----------------------------------------------------------------------------

export interface FilterContext {
  /** The signed-in person's id (for Mine). */
  me: string | null;
  /** The workflow of a task (for Needs you and hide Done). */
  workflowOf: (task: Task) => Workflow | null;
}

/** Whether `q` finds the task: each word in its title (any case), or its number ("12", "#12"). */
export function matchesSearch(task: Pick<Task, 'id' | 'title'>, q: string): boolean {
  const text = q.trim().toLowerCase();
  if (!text) return true;
  const number = /^#?(\d+)$/.exec(text);
  if (number && Number(number[1]) === task.id) return true;
  const title = task.title.toLowerCase();
  return text.split(/\s+/).every((word) => title.includes(word));
}

/** Whether the task shows with `filters`. */
export function passesFilters(task: Task, filters: BoardFilters, context: FilterContext): boolean {
  if (filters.archived ? task.archived_at === null : task.archived_at !== null) return false;
  if (filters.project !== null && task.project_id !== filters.project) return false;
  if (filters.mine && (context.me === null || task.owner_id !== context.me)) return false;
  if (!matchesSearch(task, filters.q)) return false;
  if (filters.hideDone || filters.needs) {
    const definition = context.workflowOf(task)?.definition;
    if (filters.hideDone && isFinalStage(definition, task.stage)) return false;
    if (filters.needs && needsYou(task, definition) === null) return false;
  }
  return true;
}

/** The tasks that show with `filters`, in rank order. */
export function filterTasks(tasks: Iterable<Task>, filters: BoardFilters, context: FilterContext): Task[] {
  const found: Task[] = [];
  for (const task of tasks) if (passesFilters(task, filters, context)) found.push(task);
  return found.sort(byRank);
}
