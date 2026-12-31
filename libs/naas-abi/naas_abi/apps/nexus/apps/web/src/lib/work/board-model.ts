/**
 * A pure model of the board: the tasks by id, merged by version, the board's query (in the
 * URL), its filters, and "Needs you". No React; the views read it.
 *
 * Merge rule: a task read or heard later replaces the one kept only when its `version` is
 * newer. A board read can start before a live change and end after it: the older copy it
 * brings never replaces the newer one. A write's answer has `allowed: null`: the merged task
 * keeps the `allowed` of the copy kept.
 */
import { msg, translate, type Message } from '@/i18n/message';
import type { Project, Run, Task, TaskState, Workflow, WorkflowColumn, WorkflowDefinition } from './types';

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
  /** What the bar's Filter menu adds: by stage, agent, owner, or a project that is not shown. */
  more: readonly MoreFilter[];
}

/** The properties the Filter menu reads beyond the filters above, and what it can ask of them. */
export const MORE_FILTER_PROPERTIES = ['project', 'stage', 'owner', 'agent'] as const;
export type MoreFilterProperty = (typeof MORE_FILTER_PROPERTIES)[number];
export interface MoreFilter {
  property: MoreFilterProperty;
  operator: 'is' | 'is_not';
  /** A project's id, a column's key, an agent's label, or `me`. */
  value: string;
}
/** The one owner the board can name: it reads the ids of the others, not their names. */
export const OWNER_ME = 'me';
/** At most this many in the address. */
const MAX_MORE_FILTERS = 20;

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
  more: [],
  task: null,
  newTask: false,
};

/** `filter=stage.is_not.review`, or null for a text that is none. */
function parseMoreFilter(text: string): MoreFilter | null {
  const [, property, operator, value] = /^([a-z]+)\.(is|is_not)\.(.{1,200})$/.exec(text) ?? [];
  if (!value || !(MORE_FILTER_PROPERTIES as readonly string[]).includes(property)) return null;
  return { property: property as MoreFilterProperty, operator: operator as MoreFilter['operator'], value };
}

/** All the `filter`s of an address that are one, each once. */
function parseMoreFilters(texts: readonly string[]): MoreFilter[] {
  return [...new Set(texts)].slice(0, MAX_MORE_FILTERS).flatMap((text) => parseMoreFilter(text) ?? []);
}

function positiveInt(value: string | null): number | null {
  if (!value || !/^[1-9][0-9]{0,15}$/.test(value)) return null;
  return Number(value);
}

/**
 * The board's query from the URL: `view`, `project`, `mine=1`, `needs=1`, `done=0`,
 * `archived=1`, `q`, `filter=<property>.<is|is_not>.<value>` (one or more), `task`, `new=1`.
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
    more: parseMoreFilters(params.getAll('filter')),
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
  for (const filter of q.more) params.append('filter', `${filter.property}.${filter.operator}.${filter.value}`);
  if (q.task !== null) params.set('task', String(q.task));
  if (q.newTask) params.set('new', '1');
  return params.toString();
}

/** The URL's keys of the board's query. */
export const BOARD_QUERY_KEYS: readonly string[] = ['view', 'project', 'mine', 'needs', 'done', 'archived', 'q', 'filter', 'task', 'new'];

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
 * A whole read of the board (the tasks the caller may see now), or of one project's tasks
 * (`project`). A task the read does not bring is gone from the board (deleted, moved out of
 * the caller's sight, archived), unless the kept copy is newer than the read: it changed after
 * the read began (`since`: the kept versions when the read began). A read of one project
 * leaves the other projects' tasks as they are.
 */
export function replaceTasks(map: TaskMap, read: readonly Task[], since: TaskMap = map, project: number | null = null): TaskMap {
  const next = new Map<number, Task>();
  for (const task of read) next.set(task.id, mergeTask(map.get(task.id), task));
  for (const [id, task] of map) {
    if (next.has(id)) continue;
    if (project !== null && task.project_id !== project) {
      next.set(id, task);
      continue;
    }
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

// -- the gates of a workflow -------------------------------------------------------------

/**
 * Whether a move from `source` to `target` approves a stage: it goes forward over an edge of
 * you whose source is at or after the workflow's first column that builds. An edge of you
 * before the build (Ready → In progress on Standard) starts the work: it approves nothing. The
 * route then needs `ApproveStage` too, as the work service decides it. `lands`: the move lands
 * the task, and the right to merge stands for the approval of the column that lands.
 */
export function crossesGate(
  definition: WorkflowDefinition | null | undefined,
  source: string,
  target: string,
  lands = false,
): boolean {
  if (!definition) return false;
  const index = (id: string) => definition.columns.findIndex((column) => column.id === id);
  const start = index(source);
  const end = index(target);
  if (start < 0 || end < 0) return false;
  const builds = definition.columns.findIndex((column) => column.agents.some((agent) => agent.role === 'builds'));
  const firstBuild = builds < 0 ? 0 : builds;
  return definition.edges.some((edge) => {
    if (edge.by !== 'you' || (lands && columnOf(definition, edge.to)?.lands)) return false;
    const from = index(edge.from);
    const to = index(edge.to);
    return from >= 0 && to >= 0 && firstBuild <= from && start <= from && from < to && to <= end;
  });
}

/** Whether a move of the task to `target` lands it: it enters the column that lands, with its landing on. */
export function landsOnMove(
  definition: WorkflowDefinition | null | undefined,
  task: Pick<Task, 'stage'> & Partial<Pick<Task, 'lands'>>,
  target: string,
): boolean {
  return task.stage !== target && task.lands !== false && Boolean(columnOf(definition, target)?.lands);
}

/**
 * What a move of the task to `target` needs beside `MoveTask`: `LandTask` for a move that lands it
 * (`allowed` has it when the caller may merge into its repository), `ApproveStage` for a move
 * over another gate.
 */
export function moveNeeds(
  definition: WorkflowDefinition | null | undefined,
  task: Pick<Task, 'stage'> & Partial<Pick<Task, 'lands'>>,
  target: string,
): ('LandTask' | 'ApproveStage')[] {
  const lands = landsOnMove(definition, task, target);
  return [...(lands ? (['LandTask'] as const) : []), ...(crossesGate(definition, task.stage, target, lands) ? (['ApproveStage'] as const) : [])];
}

/** The right that a move of the task to `target` needs and the caller lacks; null: none. */
export function moveLacks(
  allowed: readonly string[] | null | undefined,
  definition: WorkflowDefinition | null | undefined,
  task: Pick<Task, 'stage'> & Partial<Pick<Task, 'lands'>>,
  target: string,
): 'LandTask' | 'ApproveStage' | null {
  return moveNeeds(definition, task, target).find((action) => !allowed?.includes(action)) ?? null;
}

/**
 * Whether the caller may take the task to `target`, as the work service decides: a way that lands it needs
 * `MoveTask` and `LandTask` (the right to merge into its repository), any other approval `ApproveStage`,
 * and a way that approves nothing `MoveTask`.
 */
export function mayTake(
  allowed: readonly string[] | null | undefined,
  definition: WorkflowDefinition | null | undefined,
  task: Pick<Task, 'stage'> & Partial<Pick<Task, 'lands'>>,
  target: string,
): boolean {
  if (moveLacks(allowed, definition, task, target) !== null) return false;
  return Boolean(allowed?.includes('MoveTask')) || (crossesGate(definition, task.stage, target) && !landsOnMove(definition, task, target));
}

// -- "Needs you" -----------------------------------------------------------------------

export type NeedsYouKind = 'answer' | 'held' | 'by_hand' | 'approve' | 'gate';

export interface NeedsYou {
  kind: NeedsYouKind;
  /** One line for the card: "Waiting for you in QA." */
  text: string;
}

/** What "Needs you" reads beyond the task and its workflow. A part left out is not known. */
export interface NeedsYouFacts {
  /** The card's state from the board (held, runs, comes after). */
  state?: TaskState | null;
  /**
   * The caller's actions on the task. Left out: not known, and the person is taken to be able
   * to act; null: none.
   */
  allowed?: readonly string[] | null;
  /** The caller's agent sessions that wait for the caller's answer. */
  waiting?: ReadonlySet<string>;
}

/** A run that works now, or starts by itself: it waits for a free place, is starting, running, or waits for its owner's answer. */
export const LIVE_RUN_STATUSES: readonly string[] = ['waiting', 'starting', 'running', 'needs_you'];

export function isLiveRun(run: Pick<Run, 'status'>): boolean {
  return LIVE_RUN_STATUSES.includes(run.status);
}

/** The first sentence of a long reason: the card has one line, its title the whole text. */
export function firstSentence(text: string): string {
  const at = text.indexOf('. ');
  return at < 0 ? text : text.slice(0, at + 1);
}

function mayDo(allowed: readonly string[] | null | undefined, action: string): boolean {
  return allowed === undefined || Boolean(allowed && allowed.includes(action));
}

/** The runs a card shows: those of the column the task is in (a run of a column it left is not its work now). */
export function runsHere(task: Pick<Task, 'stage'>, state: Pick<TaskState, 'runs'> | null | undefined): TaskState['runs'] {
  return (state?.runs ?? []).filter((run) => run.column === task.stage);
}

/**
 * Why the task waits for the caller, or null; the first reason that applies wins. Only what
 * the board reads (the task, its workflow, its card's state, the caller's waiting sessions):
 *
 * - `answer`: an agent session of the caller on the task waits for the caller's answer;
 * - `held`: the work service stopped starting its agents (a limit, agents that disagree,
 *   refused landings) until a person moves it or starts one of its agents (`MoveTask` or
 *   `StartRun`);
 * - never for an archived task, in a final column, while an agent of its column works, or
 *   while the tasks it comes after hold its build (it starts by itself once they land);
 * - `by_hand`: each agent of its column starts by hand, and none is started;
 * - `approve`: an edge of you out of its column approves the stage, and the caller may approve
 *   (a move that lands the task: may land it);
 * - `gate`: the next move is a person's: an edge of you out of its column, or a column with no
 *   agent (Ready on Standard). Not in an incoming column (the backlog: it waits for whoever
 *   takes it next).
 *
 * A reason that the caller cannot act on (no `StartRun`, `ApproveStage`, `LandTask` or `MoveTask`) is not
 * one.
 */
export function needsYou(
  task: Pick<Task, 'stage' | 'archived_at'> & Partial<Pick<Task, 'agents' | 'lands'>>,
  definition: WorkflowDefinition | null | undefined,
  facts: NeedsYouFacts = {},
): NeedsYou | null {
  if (task.archived_at !== null) return null;
  const { state, allowed, waiting } = facts;
  if (waiting && (task.agents ?? []).some((session) => waiting.has(session))) {
    return { kind: 'answer', text: translate(msg('work.needs.answer')) };
  }
  if (state?.held) {
    // A person lifts a hold by moving the task or by starting one of its agents.
    return mayDo(allowed, 'MoveTask') || mayDo(allowed, 'StartRun') ? { kind: 'held', text: firstSentence(state.held) } : null;
  }
  const column = columnOf(definition, task.stage);
  if (!column || column.final || !definition) return null;
  const live = (state?.runs ?? []).filter((run) => run.column === column.id && isLiveRun(run));
  if (live.length > 0) return null;
  if (state?.after_hold === 'starts') return null;
  if (column.agents.length > 0 && column.agents.every((agent) => agent.start === 'by_hand')) {
    return mayDo(allowed, 'StartRun') ? { kind: 'by_hand', text: translate(msg('work.needs.byHand', { column: column.label })) } : null;
  }
  if (column.incoming) return null;
  const gates = definition.edges.filter((edge) => edge.from === column.id && edge.by === 'you');
  const mayApprove = (target: string) => allowed === undefined || mayTake(allowed, definition, task, target);
  if (gates.some((edge) => crossesGate(definition, column.id, edge.to) && mayApprove(edge.to))) {
    return { kind: 'approve', text: translate(msg('work.needs.approve', { column: column.label })) };
  }
  const yours = gates.some((edge) => !crossesGate(definition, column.id, edge.to)) || column.agents.length === 0;
  if (yours && mayDo(allowed, 'MoveTask')) return { kind: 'gate', text: translate(msg('work.needs.gate', { column: column.label })) };
  return null;
}

// -- filters -----------------------------------------------------------------------------

export interface FilterContext {
  /** The signed-in person's id (for Mine). */
  me: string | null;
  /** The workflow of a task (for Needs you and hide Done). */
  workflowOf: (task: Task) => Workflow | null;
  /** What "Needs you" reads of a task beyond its workflow; left out: nothing more. */
  factsOf?: (task: Task) => NeedsYouFacts;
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

/** Whether the task passes one filter of the Filter menu. */
function passesMore(task: Task, filter: MoreFilter, context: FilterContext): boolean {
  let holds: boolean;
  switch (filter.property) {
    case 'project':
      holds = String(task.project_id) === filter.value;
      break;
    case 'stage':
      holds = columnKeyOf(task, context.workflowOf(task)) === filter.value;
      break;
    case 'owner':
      holds = context.me !== null && task.owner_id === context.me;
      break;
    case 'agent': {
      const definition = context.workflowOf(task)?.definition;
      holds = runsHere(task, context.factsOf?.(task).state).some((run) => agentLabel(definition, run.agent) === filter.value);
      break;
    }
  }
  return filter.operator === 'is' ? holds : !holds;
}

/** Whether the task shows with `filters`. */
export function passesFilters(task: Task, filters: BoardFilters, context: FilterContext): boolean {
  if (filters.archived ? task.archived_at === null : task.archived_at !== null) return false;
  if (filters.project !== null && task.project_id !== filters.project) return false;
  if (filters.mine && (context.me === null || task.owner_id !== context.me)) return false;
  if (!matchesSearch(task, filters.q)) return false;
  if (!filters.more.every((filter) => passesMore(task, filter, context))) return false;
  if (filters.hideDone || filters.needs) {
    const definition = context.workflowOf(task)?.definition;
    if (filters.hideDone && isFinalStage(definition, task.stage)) return false;
    if (filters.needs && needsYou(task, definition, context.factsOf?.(task)) === null) return false;
  }
  return true;
}

/** The tasks that show with `filters`, in rank order. */
export function filterTasks(tasks: Iterable<Task>, filters: BoardFilters, context: FilterContext): Task[] {
  const found: Task[] = [];
  for (const task of tasks) if (passesFilters(task, filters, context)) found.push(task);
  return found.sort(byRank);
}

// -- columns across workflows (the Columns view) -----------------------------------------

/** What columns match by across workflows: the label, trimmed, lower case, with runs of spaces or underscores made one space. */
export function columnKey(label: string): string {
  return label.trim().toLowerCase().replace(/[\s_]+/g, ' ');
}

/** A column of the board: every workflow's column of that name. */
export interface MergedColumn {
  key: string;
  /** As the default workflow spells it, else the first workflow that has it. */
  label: string;
  /** The column's id in each workflow that has it, by workflow id. */
  ids: ReadonlyMap<number, string>;
  /** Final in a workflow that has it (Done): its tasks are newest first, and do not reorder. */
  final: boolean;
}

/**
 * The workflows' columns, merged by name into one order. It starts from the default workflow's
 * columns (else the first's). Each other workflow's columns go after the nearest column before
 * them that is already placed (or first when none is), in that workflow's own order; when two
 * workflows add columns after the same one, the earlier workflow's come first.
 */
export function mergedColumns(workflows: readonly Workflow[]): MergedColumn[] {
  const base = workflows.find((w) => w.default) ?? workflows[0];
  if (!base) return [];
  const merged: { key: string; label: string; ids: Map<number, string>; final: boolean; added: boolean }[] = [];
  for (const workflow of [base, ...workflows.filter((w) => w !== base)]) {
    const columns = workflow.definition?.columns ?? [];
    const own = new Set(columns.map((column) => columnKey(column.label)));
    let last = -1;
    for (const column of columns) {
      const key = columnKey(column.label);
      const placed = merged.findIndex((entry) => entry.key === key);
      if (placed >= 0) {
        if (!merged[placed].ids.has(workflow.id)) merged[placed].ids.set(workflow.id, column.id);
        if (column.final) merged[placed].final = true;
        last = placed;
        continue;
      }
      let at = last + 1;
      // Past what earlier workflows added there, unless this one has it too.
      while (merged[at]?.added && !own.has(merged[at].key)) at++;
      merged.splice(at, 0, {
        key,
        label: column.label.trim(),
        ids: new Map([[workflow.id, column.id]]),
        final: column.final,
        added: workflow !== base,
      });
      last = at;
    }
  }
  return merged.map(({ added: _added, ...entry }) => entry);
}

/** The name of the task's column: its label in its workflow, else the stage's own id (a column its workflow lost). */
export function columnKeyOf(task: Pick<Task, 'stage'>, workflow: Workflow | null): string {
  return columnKey(columnOf(workflow?.definition, task.stage)?.label ?? task.stage);
}

/**
 * A column's order: rank order (lower first), across projects; a final column lists the
 * newest arrival first, as the work service does (its tasks cannot be reordered).
 */
export function columnOrder(tasks: Task[], final: boolean): Task[] {
  if (!final) return tasks.sort(byRank);
  return tasks.sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id);
}

/** A column of the Columns view, with the tasks shown in it. */
export interface BoardColumn extends MergedColumn {
  tasks: Task[];
}

/**
 * The Columns view: one column per name of the merged columns of `workflows` (the workflows of
 * the projects shown, and of their tasks), empty or not, in that order. A task goes in the
 * column of its column's name; a task in a column its workflow no longer has goes in a column
 * of its own at the end.
 */
export function boardColumns(
  shown: readonly Task[],
  workflows: readonly Workflow[],
  workflowOf: (task: Task) => Workflow | null,
): BoardColumn[] {
  const columns: BoardColumn[] = mergedColumns(workflows).map((column) => ({ ...column, tasks: [] }));
  const byKey = new Map(columns.map((column) => [column.key, column]));
  for (const task of shown) {
    const key = columnKeyOf(task, workflowOf(task));
    let column = byKey.get(key);
    if (!column) {
      column = { key, label: task.stage, ids: new Map(), final: false, tasks: [] };
      columns.push(column);
      byKey.set(key, column);
    }
    column.tasks.push(task);
  }
  for (const column of columns) columnOrder(column.tasks, column.final);
  return columns;
}

/**
 * The board's groups by something else than the stage (a project, an owner): nothing is dropped in
 * them, since a move changes a stage only.
 */
export function plainColumns(groups: readonly { key: string; label: string; records: readonly Task[] }[]): BoardColumn[] {
  return groups.map((group) => ({ key: group.key, label: group.label, ids: new Map(), final: true, tasks: [...group.records] }));
}

/**
 * The workflows the Columns view shows: those of the projects shown (one project, or all) and
 * of the tasks shown (a task may follow its own), each once, the default first.
 */
export function shownWorkflows(
  shown: readonly Task[],
  projects: readonly Pick<Project, 'id' | 'workflow_id'>[],
  project: number | null,
  index: WorkflowIndex,
  workflowOf: (task: Task) => Workflow | null,
): Workflow[] {
  const found = new Map<number, Workflow>();
  const add = (workflow: Workflow | null | undefined) => {
    if (workflow) found.set(workflow.id, workflow);
  };
  for (const p of projects) {
    if (project !== null && p.id !== project) continue;
    add(p.workflow_id != null ? (index.byId.get(p.workflow_id) ?? index.fallback) : index.fallback);
  }
  for (const task of shown) add(workflowOf(task));
  if (found.size === 0) add(index.fallback);
  return [...found.values()].sort((a, b) => Number(b.default) - Number(a.default) || a.id - b.id);
}

export type ColumnDrop = { stage: string } | { refused: string } | null;

/**
 * What dropping the task in a column of the Columns view does: it moves to the column of that
 * name in its own workflow, nothing in the column it is in, or it is refused when its workflow
 * has no such column.
 */
export function columnDrop(
  task: Pick<Task, 'id' | 'stage'>,
  column: Pick<MergedColumn, 'key' | 'label' | 'ids'>,
  workflow: Workflow | null,
): ColumnDrop {
  if (columnKeyOf(task, workflow) === column.key) return null;
  const stage = workflow ? column.ids.get(workflow.id) : undefined;
  if (stage === undefined) {
    return { refused: translate(
        workflow?.name
          ? msg('work.board.noSuchColumn', { id: task.id, workflow: workflow.name, column: column.label })
          : msg('work.board.noSuchColumnUnnamed', { id: task.id, column: column.label }),
      ) };
  }
  return { stage };
}

// -- order in a column (rank) ------------------------------------------------------------

/**
 * The `before` of a move that leaves `taskId` where it is in `order` (a column as shown, the
 * task in its new place) in `stage` (by default, the stage it is in): the next task of the same
 * project and the same stage after it, or null (last). The work service orders each project's
 * tasks in a stage: a task of another project is not a place, nor one of another stage that a
 * merged column shows (a task of another workflow).
 */
export function beforeIn(order: readonly Task[], taskId: number, stage?: string): number | null {
  const at = order.findIndex((task) => task.id === taskId);
  if (at < 0) return null;
  const { project_id: project } = order[at];
  const into = stage ?? order[at].stage;
  return order.slice(at + 1).find((task) => task.project_id === project && task.stage === into)?.id ?? null;
}

/** `order` with the task `taskId` moved to the place of `overId` (as a sortable drop does). */
export function reorder(order: readonly Task[], taskId: number, overId: number): Task[] {
  const from = order.findIndex((task) => task.id === taskId);
  const to = order.findIndex((task) => task.id === overId);
  if (from < 0 || to < 0 || from === to) return [...order];
  const next = [...order];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return next;
}

/**
 * Alt+↑ / Alt+↓: the move that takes the task one place up or down among its project's tasks
 * of its stage in `column` (as shown), as `{before}`; null when it is first (up) or last (down)
 * already.
 */
export function stepInColumn(column: readonly Task[], taskId: number, delta: 1 | -1): { before: number | null } | null {
  const task = column.find((t) => t.id === taskId);
  if (!task) return null;
  const siblings = column.filter((t) => t.project_id === task.project_id && t.stage === task.stage);
  const at = siblings.findIndex((t) => t.id === taskId);
  if (delta === -1) return at > 0 ? { before: siblings[at - 1].id } : null;
  if (at >= siblings.length - 1) return null;
  return { before: siblings[at + 2]?.id ?? null };
}

/**
 * The rank the task takes where a move puts it, as the work service gives it: between the task
 * `before` and the one of the same project before that in `stage`, or after the last.
 */
export function rankAt(tasks: Iterable<Task>, moving: Pick<Task, 'id' | 'project_id'>, stage: string, before: number | null): number {
  const column = [...tasks]
    .filter((t) => t.id !== moving.id && t.project_id === moving.project_id && t.stage === stage && t.archived_at === null)
    .sort(byRank);
  if (before === null) return column.length > 0 ? column[column.length - 1].rank + 1 : 1;
  const at = column.findIndex((t) => t.id === before);
  if (at < 0) return column.length > 0 ? column[column.length - 1].rank + 1 : 1;
  const high = column[at].rank;
  const low = at > 0 ? column[at - 1].rank : high - 2;
  return (low + high) / 2;
}

export type DropMove = { stage: string; before: number | null } | { refused: string } | null;

/**
 * What a drag that ends over `target` (a column, or the task `overTask` in it) does to `task`.
 * In its own column it takes the place of `overTask` (a final column does not reorder); in
 * another column it goes to the column of that name in its own workflow, before `overTask`
 * (or last), or it is refused when its workflow has no such column. Null: nothing moves.
 */
export function dropMove(task: Task, target: BoardColumn, overTask: number | null, workflow: Workflow | null): DropMove {
  if (columnKeyOf(task, workflow) === target.key) {
    if (overTask === null || overTask === task.id || target.final) return null;
    const before = beforeIn(reorder(target.tasks, task.id, overTask), task.id);
    return before === beforeIn(target.tasks, task.id) ? null : { stage: task.stage, before };
  }
  const drop = columnDrop(task, target, workflow);
  if (!drop || 'refused' in drop) return drop;
  if (overTask === null || target.final) return { stage: drop.stage, before: null };
  const order = target.tasks.filter((t) => t.id !== task.id);
  const at = order.findIndex((t) => t.id === overTask);
  order.splice(at < 0 ? order.length : at, 0, task);
  return { stage: drop.stage, before: beforeIn(order, task.id, drop.stage) };
}

// -- runs on a card ----------------------------------------------------------------------

const RUN_MARKS: Record<string, Message> = {
  waiting: msg('work.runs.mark.waiting'),
  starting: msg('work.runs.mark.starting'),
  running: msg('work.runs.mark.running'),
  needs_you: msg('work.runs.mark.needsYou'),
  failed: msg('work.runs.mark.failed'),
  stopped: msg('work.runs.mark.stopped'),
  exited: msg('work.runs.mark.exited'),
};

/** How a card names a run's status. */
function runMark(status: string): string {
  return translate(RUN_MARKS[status] ?? status);
}

/** What a run that waits for a free place says of its turn; null for any other run. */
export function placeWait(run: Pick<Run, 'status' | 'ahead'>): string | null {
  if (run.status !== 'waiting' || run.ahead === null || run.ahead === undefined) return null;
  return run.ahead === 0 ? translate(msg('work.runs.next')) : translate(msg('work.runs.ahead', { count: run.ahead }));
}

/** An agent's label in its workflow, else its id. */
export function agentLabel(definition: WorkflowDefinition | null | undefined, agentId: string): string {
  for (const column of definition?.columns ?? []) {
    const found = column.agents.find((agent) => agent.id === agentId);
    if (found) return found.label || found.id;
  }
  return agentId || translate(msg('work.author.agent'));
}

// -- the state of a task, in one sign and one line ---------------------------------------

/** What the sign of a task says: it needs you, an agent works, it failed, it is done, or it waits. */
export type TaskSign = 'need' | 'run' | 'fail' | 'done' | 'wait';
export const TASK_SIGNS: readonly TaskSign[] = ['need', 'run', 'fail', 'wait', 'done'];

export interface TaskLine {
  sign: TaskSign;
  /** What happens now, in a few words; null when the stage says it all. */
  text: string | null;
  /** The whole reason, for the tooltip. */
  title: string | null;
}

const ROLE_WORK: Record<string, Message> = {
  plans: msg('work.line.plans'),
  builds: msg('work.line.builds'),
  reviews: msg('work.line.reviews'),
  helps: msg('work.line.helps'),
  lands: msg('work.line.lands'),
};

function agentOf(definition: WorkflowDefinition | null | undefined, agentId: string) {
  return definition?.columns.flatMap((column) => column.agents).find((agent) => agent.id === agentId) ?? null;
}

/**
 * The one line of a card or a row. The first that applies: why it needs the caller (`needs`), a run
 * that failed, an agent at work, a run that waits (for its owner's answer, for a free place), why it
 * is held, the tasks it comes after, an agent that was stopped. The tasks it comes after show after
 * any other text too.
 */
export function taskLine(
  task: Pick<Task, 'stage'>,
  definition: WorkflowDefinition | null | undefined,
  state: TaskState | null,
  needs: NeedsYou | null,
): TaskLine {
  const after = state?.after ?? [];
  const tasks = after.map((id) => `#${id}`).join(', ');
  const afterText = after.length > 0 ? translate(msg('work.card.after', { tasks })) : null;
  const afterTitle =
    after.length > 0
      ? translate(state?.after_hold === 'lands' ? msg('work.card.landsAfter', { tasks }) : msg('work.card.comesAfter', { tasks }))
      : null;
  const line = (sign: TaskSign, text: string | null, title: string | null = null): TaskLine => ({
    sign,
    text: [text, afterText].filter(Boolean).join(' · ') || null,
    title: [title ?? text, afterTitle].filter(Boolean).join('\n') || null,
  });
  if (needs) return line('need', needs.text, needs.kind === 'held' ? (state?.held ?? null) : null);
  const runs = runsHere(task, state);
  const named = (run: Run) => agentLabel(definition, run.agent);
  const failed = runs.find((run) => run.status === 'failed');
  if (failed) return line('fail', translate(msg('work.line.failed', { agent: named(failed) })), failed.error);
  const working = runs.filter((run) => run.status === 'running' || run.status === 'starting');
  if (working.length > 0) {
    const words = working.map((run) => {
      const role = ROLE_WORK[agentOf(definition, run.agent)?.role ?? ''];
      return translate(role ?? msg('work.line.works', { agent: named(run) }));
    });
    return line('run', [...new Set(words)].join(', '), working.map((run) => `${named(run)}: ${runMark(run.status)}`).join('\n'));
  }
  const asks = runs.find((run) => run.status === 'needs_you');
  if (asks) return line('wait', translate(msg('work.line.waitsForOwner', { agent: named(asks) })));
  const queued = runs.find((run) => run.status === 'waiting');
  if (queued) return line('wait', translate(msg('work.line.waitsForPlace')), placeWait(queued));
  if (state?.held) return line('wait', translate(msg('work.line.held', { reason: firstSentence(state.held) })), state.held);
  if (isFinalStage(definition, task.stage)) return line('done', null);
  const stopped = after.length === 0 ? runs.find((run) => run.status === 'stopped') : undefined;
  return line('wait', stopped ? translate(msg('work.line.stopped', { agent: named(stopped) })) : null);
}

/** Where the task is in its workflow: the place of its column (from 0) and how many there are; null when its workflow lost it. */
export function stageAt(definition: WorkflowDefinition | null | undefined, stage: string): { at: number; total: number } | null {
  const at = definition?.columns.findIndex((column) => column.id === stage) ?? -1;
  return definition && at >= 0 ? { at, total: definition.columns.length } : null;
}

/**
 * The stages of a task for the line of stages: those behind it are done, its own has `sign`, the
 * others wait. The incoming column is the backlog, no step of the work: it shows only for a task in it.
 */
export function stageSteps(
  definition: WorkflowDefinition | null | undefined,
  stage: string,
  sign: TaskSign,
): { id: string; name: string; state: TaskSign }[] {
  const place = stageAt(definition, stage);
  if (!definition || !place) return [];
  return definition.columns.flatMap((column, index) =>
    column.incoming && index !== place.at
      ? []
      : [{ id: column.id, name: column.label, state: index < place.at ? 'done' : index === place.at ? sign : 'wait' }],
  );
}

/**
 * The subtasks that a task counts ("2 of 4 done"), of those in `tasks`: an archived one is off the
 * board and counts no more, unless the task is archived with it.
 */
export function countedSubtasks(task: Pick<Task, 'subtask_ids' | 'archived_at'>, tasks: TaskMap | null): Task[] {
  return task.subtask_ids.flatMap((id) => {
    const subtask = tasks?.get(id);
    return subtask && (subtask.archived_at === null || task.archived_at !== null) ? [subtask] : [];
  });
}

// -- the List view -----------------------------------------------------------------------

export type ListRow =
  | { kind: 'group'; key: string; label: string; count: number; folded: boolean }
  | {
      kind: 'task';
      task: Task;
      /** 1 for a subtask under its parent. */
      depth: 0 | 1;
      /** A parent's subtasks shown. */
      children: number;
      folded: boolean;
      /** The key of its own column (a subtask's can differ from its parent's): where a drop on it goes. */
      group: string;
    };

/**
 * The List view's rows: a header per column that has tasks, then its tasks in the column's
 * order. A subtask whose parent shows sits under it (wherever the parent's column is), by its
 * number; one whose parent does not show is a row of its own. A folded parent hides its
 * subtasks, a folded group (`foldedGroups`, by key) its tasks.
 */
export function listRows(
  columns: readonly BoardColumn[],
  folded: ReadonlySet<number>,
  foldedGroups: ReadonlySet<string> = new Set(),
): ListRow[] {
  const shown = new Set(columns.flatMap((column) => column.tasks.map((task) => task.id)));
  const columnOfTask = new Map(columns.flatMap((column) => column.tasks.map((task) => [task.id, column.key] as const)));
  const families = new Map<number, Task[]>();
  for (const column of columns) {
    for (const task of column.tasks) {
      if (task.parent_id === null || !shown.has(task.parent_id)) continue;
      families.set(task.parent_id, [...(families.get(task.parent_id) ?? []), task]);
    }
  }
  for (const family of families.values()) family.sort((a, b) => a.id - b.id);
  const rows: ListRow[] = [];
  for (const column of columns) {
    const top = column.tasks.filter((task) => task.parent_id === null || !shown.has(task.parent_id));
    if (top.length === 0) continue;
    const groupFolded = foldedGroups.has(column.key);
    rows.push({ kind: 'group', key: column.key, label: column.label, count: top.length, folded: groupFolded });
    if (groupFolded) continue;
    for (const task of top) {
      const family = families.get(task.id) ?? [];
      const isFolded = folded.has(task.id);
      rows.push({ kind: 'task', task, depth: 0, children: family.length, folded: isFolded, group: column.key });
      if (isFolded) continue;
      for (const sub of family) {
        rows.push({ kind: 'task', task: sub, depth: 1, children: 0, folded: false, group: columnOfTask.get(sub.id) ?? column.key });
      }
    }
  }
  return rows;
}

/**
 * The rows to put in the page: those in sight in a list of `count` rows of `rowPx` scrolled to
 * `top` in a view `height` high, and `overscan` more on each side. `end` is past the last.
 */
export function listWindow(count: number, rowPx: number, top: number, height: number, overscan: number): { start: number; end: number } {
  if (count <= 0 || rowPx <= 0) return { start: 0, end: 0 };
  const first = Math.floor(Math.max(0, top) / rowPx);
  const last = Math.ceil((Math.max(0, top) + Math.max(0, height)) / rowPx);
  return { start: Math.max(0, first - overscan), end: Math.min(count, last + overscan) };
}

/** The tasks of `rows`, top to bottom: what j / k walk in the List view. */
export function rowOrder(rows: readonly ListRow[]): number[] {
  return rows.flatMap((row) => (row.kind === 'task' ? [row.task.id] : []));
}

// -- the filters each workspace remembers ------------------------------------------------

/** The local storage key of a workspace's board filters. */
export function rememberedKey(workspaceId: string): string {
  return `nexus.work.board.${workspaceId}`;
}

/** The filters' URL keys: when the URL names none of them, the board opens with the ones remembered. */
export const FILTER_QUERY_KEYS: readonly string[] = ['project', 'mine', 'needs', 'done', 'archived', 'q', 'filter'];

/** What the board remembers of `query`: its view and its filters, never the task open or "New task". */
export function queryToRemember(query: BoardQuery): string {
  return boardQueryString({ ...query, task: null, newTask: false });
}

/**
 * The query to open: the URL's when it names a filter; else the URL's view, task and New task,
 * with the filters remembered (and the view remembered when the URL names none).
 */
export function withRemembered(search: URLSearchParams | string | null | undefined, remembered: string | null): BoardQuery | null {
  const params = typeof search === 'string' || !search ? new URLSearchParams(search ?? '') : search;
  if (!remembered || FILTER_QUERY_KEYS.some((key) => params.has(key))) return null;
  const kept = parseBoardQuery(remembered);
  const url = parseBoardQuery(params);
  const view = params.has('view') ? url.view : kept.view;
  const merged: BoardQuery = { ...kept, view, archived: view === 'list' && kept.archived, task: url.task, newTask: url.newTask };
  return boardQueryString(merged) === boardQueryString(url) ? null : merged;
}
