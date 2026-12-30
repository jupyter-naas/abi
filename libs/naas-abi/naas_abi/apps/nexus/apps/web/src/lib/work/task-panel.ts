/**
 * A pure model of the task panel: what it shows of a task's notes, files, links, history and
 * runs, and which of its actions apply. No React; the panel's parts read it.
 */
import { formatter } from '@/i18n/format';
import { msg, translate, type Message } from '@/i18n/message';
import type {
  Note,
  Run,
  Task,
  TaskEvent,
  TaskLink,
  WorkflowAgent,
  WorkflowDefinition,
  WorkflowEdge,
  WorkAction,
} from './types';
import { columnOf, landsOnMove, moveLacks } from './board-model';
import { may } from './types';

// -- limits (the work service's own, checked again here before a write) ----------------

/** The largest file a task takes. */
export const MAX_FILE_BYTES = 25 * 1024 * 1024;
/** What all of a task's files may hold together. */
export const MAX_TASK_BYTES = 100 * 1024 * 1024;
/** The most tasks a task comes after. */
export const MAX_COMES_AFTER = 10;

const KB = 1024;
const MB = 1024 * KB;

/** "512 B", "3.4 KB", "25 MB". */
export function formatSize(bytes: number): string {
  if (bytes < KB) return translate(msg('work.size.bytes', { value: bytes }));
  const size = bytes < MB ? bytes / KB : bytes / MB;
  const value = formatter().number(size, { maximumFractionDigits: size < 10 ? 1 : 0 });
  return translate(bytes < MB ? msg('work.size.kilobytes', { value }) : msg('work.size.megabytes', { value }));
}

/**
 * Why these files may not be added to a task that holds `held` bytes already, or null: a file
 * over 25 MB, or files that take the task over 100 MB. Checked before a byte is sent.
 */
export function fileRefusal(files: readonly { name: string; size: number }[], held: number): string | null {
  const big = files.find((file) => file.size > MAX_FILE_BYTES);
  if (big) return translate(msg('work.files.tooBig', { name: big.name, size: formatSize(big.size), max: formatSize(MAX_FILE_BYTES) }));
  const total = held + files.reduce((sum, file) => sum + file.size, 0);
  if (total > MAX_TASK_BYTES) {
    return translate(msg('work.files.taskFull', { size: formatSize(total), max: formatSize(MAX_TASK_BYTES) }));
  }
  return null;
}

// -- the column and its actions ------------------------------------------------------------

/**
 * The task writes that the work service refuses on an archived task ("unarchive it first").
 * `allowed` comes from IAM, which does not know the archived state. An archived task still takes
 * Unarchive (`ArchiveTask`), Delete, and Stop (a run that is still live).
 */
const REFUSED_WHEN_ARCHIVED: ReadonlySet<string> = new Set<WorkAction>([
  'UpdateTask',
  'MoveTask',
  'ApproveStage',
  'AddNote',
  'AddFile',
  'LinkTasks',
  'StartRun',
  'LandTask',
]);

/** The caller's actions that apply to `task` as it is now: an archived task takes few writes. */
export function panelActions(
  allowed: readonly string[] | null | undefined,
  task: Pick<Task, 'archived_at'>,
): readonly string[] | null {
  if (!allowed) return null;
  if (task.archived_at === null) return allowed;
  return allowed.filter((action) => !REFUSED_WHEN_ARCHIVED.has(action));
}

/**
 * The approving edges out of `stage`: the ones that wait for a person (`by: you`, a gate), as
 * the approve route reads them (QA → Done on Standard). An agents' edge marked `approves`
 * records the agent's approval: it is not a person's to take.
 */
export function approvingEdges(definition: WorkflowDefinition | null | undefined, stage: string): WorkflowEdge[] {
  return definition?.edges.filter((edge) => edge.from === stage && edge.by === 'you') ?? [];
}

/**
 * The approving edges out of the task's column that the caller may take: Approve shows for these.
 * An approval that lands the task needs `MoveTask` and `LandTask` (the right to merge into its
 * repository), any other one `ApproveStage`.
 */
export function approvableEdges(
  allowed: readonly string[] | null | undefined,
  definition: WorkflowDefinition | null | undefined,
  task: Pick<Task, 'stage'> & Partial<Pick<Task, 'lands'>>,
): WorkflowEdge[] {
  return approvingEdges(definition, task.stage).filter((edge) =>
    landsOnMove(definition, task, edge.to)
      ? may(allowed, 'MoveTask') && moveLacks(allowed, definition, task, edge.to) === null
      : may(allowed, 'ApproveStage'),
  );
}

/** The agents of `stage` that start by hand (Start). */
export function manualAgents(definition: WorkflowDefinition | null | undefined, stage: string): WorkflowAgent[] {
  return columnOf(definition, stage)?.agents.filter((agent) => agent.start === 'by_hand') ?? [];
}

export function columnLabel(definition: WorkflowDefinition | null | undefined, stage: string | null): string {
  if (stage === null) return '?';
  return columnOf(definition, stage)?.label ?? stage;
}

// -- who did it ------------------------------------------------------------------------------

/** The name of an agent of the workflow, by its id. */
export function agentLabel(definition: WorkflowDefinition | null | undefined, agentId: string): string {
  if (!agentId) return translate(msg('work.author.agent'));
  for (const column of definition?.columns ?? []) {
    const agent = column.agents.find((a) => a.id === agentId);
    if (agent) return agent.label || agent.id;
  }
  return agentId;
}

/** The name the route gave for who did it, or null: an id given as the name is not a name. */
export function personName(item: Pick<Note | TaskEvent, 'by_name' | 'by_id'>): string | null {
  return item.by_name && item.by_name !== item.by_id ? item.by_name : null;
}

/**
 * Who wrote a note or made a change: "You", the person, "A person" (one the reader may not see),
 * "Work", or the agent of the workflow. Never a principal id.
 */
export function authorLabel(
  item: Pick<Note | TaskEvent, 'author' | 'by_name' | 'by_id' | 'by_you'>,
  definition: WorkflowDefinition | null | undefined,
): string {
  if (item.by_you) return translate(msg('work.author.you'));
  const name = personName(item);
  if (name) return name;
  if (item.author === 'you') return item.by_id ? translate(msg('work.author.person')) : translate(msg('work.author.someone'));
  if (item.author === 'work') return translate(msg('work.author.work'));
  return agentLabel(definition, item.author);
}

/** What a line of the history says after who did it. */
export function historyText(event: TaskEvent, definition: WorkflowDefinition | null | undefined): string {
  switch (event.kind) {
    case 'moved':
      return translate(msg('work.history.moved', { from: columnLabel(definition, event.source), to: columnLabel(definition, event.target) }));
    case 'edited':
      return translate(event.field ? msg('work.history.edited', { field: event.field }) : msg('work.history.editedTask'));
    case 'archived':
      return translate(msg('work.history.archived'));
    case 'unarchived':
      return translate(msg('work.history.unarchived'));
    case 'landing':
      return translate(msg('work.history.landing'));
    case 'discarded':
      return translate(msg('work.history.discarded'));
    case 'hold_lifted':
      return translate(msg('work.history.holdLifted'));
    case 'landing_on':
      return translate(msg('work.history.landingOn'));
    case 'landing_off':
      return translate(msg('work.history.landingOff'));
    default:
      return event.kind.replace(/_/g, ' ');
  }
}

const at = (iso: string) => {
  const time = Date.parse(iso);
  return Number.isNaN(time) ? 0 : time;
};

/** Notes, newest last. */
export function notesInOrder(notes: readonly Note[]): Note[] {
  return [...notes].sort((a, b) => at(a.created_at) - at(b.created_at) || a.id - b.id);
}

/**
 * History, newest first. Two events of the same time keep the order the work service wrote
 * them in (it gives them oldest first): the later one is the newer.
 */
export function historyInOrder(events: readonly TaskEvent[]): TaskEvent[] {
  return events
    .map((event, index) => ({ event, index }))
    .sort((a, b) => at(b.event.at) - at(a.event.at) || b.index - a.index)
    .map(({ event }) => event);
}

// -- runs ------------------------------------------------------------------------------------

export type RunTone = 'neutral' | 'info' | 'success' | 'warning' | 'destructive';

const LIVE = new Set(['waiting', 'starting', 'running', 'needs_you']);

/** A run whose agent session is live, or starts by itself: waiting for a free place, starting, running, or stopped at a request. */
export function isLiveRun(run: Pick<Run, 'status'>): boolean {
  return LIVE.has(run.status);
}

const RUN_LABELS: Record<string, Message> = {
  waiting: msg('work.runs.status.waiting'),
  starting: msg('work.runs.status.starting'),
  running: msg('work.runs.status.running'),
  needs_you: msg('work.runs.status.needs_you'),
  failed: msg('work.runs.status.failed'),
  stopped: msg('work.runs.status.stopped'),
  exited: msg('work.runs.status.exited'),
};

const RUN_TONES: Record<string, RunTone> = {
  waiting: 'neutral',
  starting: 'info',
  running: 'info',
  needs_you: 'warning',
  failed: 'destructive',
  stopped: 'neutral',
  exited: 'neutral',
};

export function runStateLabel(status: string): string {
  return translate(RUN_LABELS[status] ?? status);
}

export function runStateTone(status: string): RunTone {
  return RUN_TONES[status] ?? 'neutral';
}

export interface RunGroup {
  /** The column's id. */
  column: string;
  label: string;
  /** Newest first. */
  runs: Run[];
}

/** The runs of a task by column, newest first; the column of the newest run first. */
export function groupRuns(runs: readonly Run[], definition: WorkflowDefinition | null | undefined): RunGroup[] {
  const sorted = [...runs].sort((a, b) => at(b.started_at) - at(a.started_at) || b.id.localeCompare(a.id));
  const groups = new Map<string, RunGroup>();
  for (const run of sorted) {
    let group = groups.get(run.column);
    if (!group) {
      group = { column: run.column, label: columnLabel(definition, run.column), runs: [] };
      groups.set(run.column, group);
    }
    group.runs.push(run);
  }
  return [...groups.values()];
}

/** One word of the runs' state for the header: the live ones, else the last one's. */
export function runsSummary(runs: readonly Run[]): { label: string; tone: RunTone } | null {
  if (runs.length === 0) return null;
  const live = runs.filter(isLiveRun);
  if (live.some((run) => run.status === 'needs_you')) return { label: translate(msg('work.runs.status.needs_you')), tone: 'warning' };
  const working = live.filter((run) => run.status !== 'waiting');
  if (live.length > 0 && working.length === 0) return { label: runStateLabel('waiting'), tone: runStateTone('waiting') };
  if (working.length > 0) return { label: translate(msg('work.runs.live', { count: working.length })), tone: 'info' };
  const [last] = [...runs].sort((a, b) => at(b.started_at) - at(a.started_at));
  return { label: translate(msg('work.runs.last', { status: runStateLabel(last.status).toLocaleLowerCase() })), tone: runStateTone(last.status) };
}

// -- the workspace's tasks -----------------------------------------------------------------

/**
 * The board's tasks, when they are all the workspace's top-level tasks on the board: the panel
 * searches them ("comes after") and shows their columns (subtasks, links). A board read with a
 * filter (a project, or the archived tasks) holds only some: null, and the panel reads the
 * workspace's itself.
 */
export function workspaceTasks<T>(tasks: T, read: { project: number | null; archived: boolean }): T | null {
  return read.project === null && !read.archived ? tasks : null;
}

// -- "comes after" -------------------------------------------------------------------------

/**
 * The tasks `task` may come after, that `q` finds (`matchesSearch`'s rules: words of the title,
 * or a number): top-level tasks of the workspace other than itself and the ones it comes after
 * already, at most `limit`.
 */
export function afterCandidates(
  tasks: Iterable<Task>,
  task: Pick<Task, 'id'>,
  links: readonly Pick<TaskLink, 'other_id'>[],
  q: string,
  limit = 20,
): Task[] {
  const taken = new Set([task.id, ...links.map((link) => link.other_id)]);
  const text = q.trim().toLowerCase();
  const number = /^#?(\d+)$/.exec(text);
  const found: Task[] = [];
  for (const other of tasks) {
    if (taken.has(other.id) || other.parent_id !== null || other.archived_at !== null) continue;
    if (text) {
      const byNumber = number !== null && Number(number[1]) === other.id;
      const title = other.title.toLowerCase();
      if (!byNumber && !text.split(/\s+/).every((word) => title.includes(word))) continue;
    }
    found.push(other);
  }
  return found.sort((a, b) => b.id - a.id).slice(0, limit);
}
