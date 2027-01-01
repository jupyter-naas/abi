/**
 * The schedules page's rules, apart from React: the form's draft and what it sends (a create's
 * body, a change's fields and `clear`), the words for a run's outcome, the files' limits, and
 * the list kept up to date by the workspace's changes.
 *
 * A schedule is a template of a task of its project, and the times to make one from it: a
 * 5-field cron expression (minute, hour, day of the month, month, day of the week) in an IANA
 * zone. Each due time makes one task, owned by the schedule's owner; while the task of the last
 * run is open, the next due time is skipped.
 */
import { baseLocale } from '@/i18n/resolve';
import { registeredLocale } from '@/i18n/registry';
import { msg, translate } from '@/i18n/message';
import type { SignState } from '@/components/ui/state-sign';
import { dayName } from './schedule-times';
import { formatSize, MAX_FILE_BYTES, MAX_TASK_BYTES } from './task-panel';
import type {
  ClearableScheduleField,
  NewScheduleInput,
  Project,
  Schedule,
  ScheduleChanges,
  ScheduleChoice,
  ScheduleRun,
  Workflow,
  WorkflowColumn,
} from './types';

/** The due times the form's preview shows. */
export const PREVIEW_COUNT = 3;
/** The wait after the last key in a text field before the preview is read; a choice has none. */
export const PREVIEW_DELAY_MS = 400;

/** The zone of this browser, else UTC. */
export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

// -- the form -----------------------------------------------------------------------------

/** What the form holds: text as typed. An empty text is "none" (the project's, the first, ...). */
export interface ScheduleDraft {
  projectId: number | null;
  title: string;
  description: string;
  cron: string;
  timezone: string;
  /** '' : the project's workflow. */
  workflowId: string;
  /** '' : the workflow's first column. */
  stage: string;
  /** One link a line. */
  links: string;
  /** '' : the project's default branch. */
  target: string;
  lands: boolean;
  newBranch: boolean;
  /** '' : the project's default branch. */
  newFrom: string;
  /** '' : the workflow's own start agent. */
  provider: string;
  model: string;
  effort: string;
}

export function emptyDraft(projectId: number | null, timezone: string = browserTimezone()): ScheduleDraft {
  return {
    projectId,
    title: '',
    description: '',
    cron: '0 9 * * 1-5',
    timezone,
    workflowId: '',
    stage: '',
    links: '',
    target: '',
    lands: true,
    newBranch: false,
    newFrom: '',
    provider: '',
    model: '',
    effort: '',
  };
}

/**
 * The draft after a 409 or a save, on the stored schedule (`stored`): the fields the person changed
 * (those that differ from `before`: the copy the form started from, or the draft that the save sent)
 * keep the person's values; each other
 * field takes the stored value, so a save does not send back an old value over another person's
 * change.
 */
export function rebaseDraft(before: ScheduleDraft, stored: Schedule, draft: ScheduleDraft): ScheduleDraft {
  const after = draftOf(stored);
  const rebased = { ...after };
  for (const key of Object.keys(draft) as (keyof ScheduleDraft)[]) {
    if (draft[key] !== before[key]) (rebased as Record<keyof ScheduleDraft, unknown>)[key] = draft[key];
  }
  return rebased;
}

/** Whether the person and someone else changed one field to two values: only then a 409 has to say so. */
export function draftCollides(read: Schedule, stored: Schedule, draft: ScheduleDraft): boolean {
  const before = draftOf(read);
  const after = draftOf(stored);
  return (Object.keys(draft) as (keyof ScheduleDraft)[]).some(
    (key) => draft[key] !== before[key] && after[key] !== before[key] && after[key] !== draft[key],
  );
}

export function draftOf(schedule: Schedule): ScheduleDraft {
  return {
    projectId: schedule.project_id,
    title: schedule.title,
    description: schedule.description,
    cron: schedule.cron,
    timezone: schedule.timezone,
    workflowId: schedule.workflow_id === null ? '' : String(schedule.workflow_id),
    stage: schedule.stage ?? '',
    links: schedule.links.join('\n'),
    target: schedule.target ?? '',
    lands: schedule.lands,
    newBranch: schedule.new_branch,
    newFrom: schedule.new_from ?? '',
    provider: schedule.choice?.provider ?? '',
    model: schedule.choice?.model ?? '',
    effort: schedule.choice?.effort ?? '',
  };
}

/** The links of a text: one a line, trimmed, no empty line. */
export function linesOf(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

function idOf(text: string): number | null {
  return /^[1-9][0-9]{0,15}$/.test(text.trim()) ? Number(text.trim()) : null;
}

function textOrNull(text: string): string | null {
  const trimmed = text.trim();
  return trimmed ? trimmed : null;
}

function choiceOf(draft: ScheduleDraft): ScheduleChoice | null {
  const provider = textOrNull(draft.provider);
  if (!provider) return null;
  return { provider, model: textOrNull(draft.model), effort: textOrNull(draft.effort) };
}

/** Why the form cannot be sent yet, by field; empty when it can. */
export function draftProblems(draft: ScheduleDraft): Partial<Record<'project' | 'title' | 'cron' | 'timezone', string>> {
  const problems: Partial<Record<'project' | 'title' | 'cron' | 'timezone', string>> = {};
  if (draft.projectId === null) problems.project = translate(msg('work.schedules.problems.project'));
  if (!draft.title.trim()) problems.title = translate(msg('work.schedules.problems.title'));
  if (!draft.cron.trim()) problems.cron = translate(msg('work.schedules.problems.cron'));
  if (!draft.timezone.trim()) problems.timezone = translate(msg('work.schedules.problems.timezone'));
  return problems;
}

/** The body of a create. */
export function createInput(draft: ScheduleDraft): NewScheduleInput {
  const input: NewScheduleInput = {
    title: draft.title.trim(),
    cron: draft.cron.trim(),
    timezone: draft.timezone.trim(),
    description: draft.description,
    links: linesOf(draft.links),
    lands: draft.lands,
    new_branch: draft.newBranch,
  };
  const workflowId = idOf(draft.workflowId);
  if (workflowId !== null) input.workflow_id = workflowId;
  const stage = textOrNull(draft.stage);
  if (stage) input.stage = stage;
  // A new branch for each task is where its work lands: the service refuses a target beside it.
  const target = draft.newBranch ? null : textOrNull(draft.target);
  if (target) input.target = target;
  const newFrom = textOrNull(draft.newFrom);
  if (newFrom && draft.newBranch) input.new_from = newFrom;
  const choice = choiceOf(draft);
  if (choice) input.choice = choice;
  return input;
}

function sameChoice(a: ScheduleChoice | null, b: ScheduleChoice | null): boolean {
  if (a === null || b === null) return a === b;
  return a.provider === b.provider && (a.model ?? null) === (b.model ?? null) && (a.effort ?? null) === (b.effort ?? null);
}

/**
 * The fields of `draft` that differ from `schedule`, with `clear` for those emptied, and the
 * version read (a schedule changed since is refused with a 409). A new project is a move. Null
 * when nothing changed. A move chooses the workflow again (the project's) and a new workflow its
 * start column (the first), unless the same change names them: then the draft's workflow and
 * column go also when they are the stored ones.
 */
export function changesOf(schedule: Schedule, draft: ScheduleDraft): ScheduleChanges | null {
  const changes: ScheduleChanges = {};
  const clear: ClearableScheduleField[] = [];
  const title = draft.title.trim();
  if (title !== schedule.title) changes.title = title;
  if (draft.description !== schedule.description) changes.description = draft.description;
  const cron = draft.cron.trim();
  if (cron !== schedule.cron) changes.cron = cron;
  const timezone = draft.timezone.trim();
  if (timezone !== schedule.timezone) changes.timezone = timezone;
  const moved = draft.projectId !== null && draft.projectId !== schedule.project_id;
  if (moved) changes.project_id = draft.projectId as number;
  const workflowId = idOf(draft.workflowId);
  if (moved && workflowId !== null) changes.workflow_id = workflowId;
  else if (workflowId !== schedule.workflow_id) {
    if (workflowId === null) clear.push('workflow_id');
    else changes.workflow_id = workflowId;
  }
  const rechosen = moved || workflowId !== schedule.workflow_id;
  const stage = textOrNull(draft.stage);
  if (rechosen && stage !== null) changes.stage = stage;
  else if (stage !== schedule.stage) {
    if (stage === null) clear.push('stage');
    else changes.stage = stage;
  }
  const links = linesOf(draft.links);
  if (links.join('\n') !== schedule.links.join('\n')) changes.links = links;
  const target = draft.newBranch ? null : textOrNull(draft.target);
  if (target !== schedule.target) {
    if (target === null) clear.push('target');
    else changes.target = target;
  }
  if (draft.lands !== schedule.lands) changes.lands = draft.lands;
  if (draft.newBranch !== schedule.new_branch) changes.new_branch = draft.newBranch;
  const newFrom = draft.newBranch ? textOrNull(draft.newFrom) : null;
  if (newFrom !== schedule.new_from) {
    if (newFrom === null) clear.push('new_from');
    else changes.new_from = newFrom;
  }
  const choice = choiceOf(draft);
  if (!sameChoice(choice, schedule.choice)) {
    if (choice === null) clear.push('choice');
    else changes.choice = choice;
  }
  if (clear.length > 0) changes.clear = clear;
  if (Object.keys(changes).length === 0) return null;
  return { ...changes, version: schedule.version };
}

/** The form's input that a refusal's `field` names (the route's names, and the body's). */
export type DraftField = 'project' | 'title' | 'description' | 'cron' | 'timezone' | 'stage' | 'links' | 'target' | 'newFrom' | 'choice' | 'workflow';

const FIELD_OF: Record<string, DraftField> = {
  title: 'title',
  description: 'description',
  cron: 'cron',
  timezone: 'timezone',
  stage: 'stage',
  links: 'links',
  target: 'target',
  new_from: 'newFrom',
  choice: 'choice',
  workflow_id: 'workflow',
  project_id: 'project',
};

/** The form's input a refusal names; null for one it does not (the form's notice says it). */
export function draftFieldOf(field: string | null): DraftField | null {
  return field ? (FIELD_OF[field] ?? null) : null;
}

/** The workflow a schedule of `projectId` follows: the one chosen, else the project's, else the default. */
export function workflowOfDraft(
  draft: Pick<ScheduleDraft, 'projectId' | 'workflowId'>,
  projects: readonly Project[],
  workflows: readonly Workflow[],
): Workflow | null {
  const chosen = idOf(draft.workflowId);
  const own = chosen !== null ? workflows.find((w) => w.id === chosen) : undefined;
  if (own) return own;
  const projectWorkflow = projects.find((p) => p.id === draft.projectId)?.workflow_id ?? null;
  const ofProject = projectWorkflow !== null ? workflows.find((w) => w.id === projectWorkflow) : undefined;
  return ofProject ?? workflows.find((w) => w.default) ?? null;
}

/** The columns a run's task can start in. */
export function startColumns(workflow: Workflow | null): WorkflowColumn[] {
  return (workflow?.definition.columns ?? []).filter((column) => !column.final);
}

/**
 * The words of the stage a schedule takes when it names none: the board's rule, the first
 * column that is not Incoming (Incoming takes only tasks from sources), named when the workflow is known.
 */
export function defaultStartLabel(workflow: Workflow | null): string {
  const columns = workflow?.definition.columns ?? [];
  const first = columns.find((column) => !column.incoming) ?? columns[0];
  return translate(first ? msg('work.schedules.start.first', { label: first.label }) : msg('work.schedules.start.notIncoming'));
}

// -- the list -----------------------------------------------------------------------------

/** A run's outcome, for a person. */
export interface RunWords {
  /** The sign beside the words; null for an outcome that is none of the five. */
  sign: SignState | null;
  label: string;
  /** The task it made, or the open one it skipped for. */
  taskId: number | null;
}

/** `task`: the words of the run's task ("#4 · Review"). */
export function runWords(run: ScheduleRun | null, task: (id: number) => string = (id) => `#${id}`): RunWords | null {
  if (!run) return null;
  const { outcome, task_id: taskId } = run;
  if (outcome.startsWith('created')) {
    const made = taskId === null ? msg('work.schedules.run.created') : msg('work.schedules.run.made', { task: task(taskId) });
    return { sign: 'done', label: translate(made), taskId };
  }
  if (outcome.startsWith('skipped')) return { sign: 'wait', label: translate(msg('work.schedules.run.skipped')), taskId };
  if (outcome.startsWith('failed')) {
    const reason = outcome.replace(/^failed:?\s*/, '');
    return { sign: 'fail', label: translate(reason ? msg('work.schedules.run.failedFor', { reason }) : msg('work.schedules.run.failed')), taskId };
  }
  if (outcome === 'caught up') return { sign: null, label: translate(msg('work.schedules.run.caughtUp')), taskId };
  return { sign: null, label: outcome, taskId };
}

/** Why the work service paused it, for a person: null when it did not. */
export function pausedWords(schedule: Pick<Schedule, 'paused' | 'paused_reason'>): string | null {
  return schedule.paused && schedule.paused_reason ? translate(msg('work.schedules.pausedOwner')) : null;
}

/** The day of `date` in the zone, counted from a fixed one; its clock, `HH:MM`. Throws for a zone that is none. */
function inZone(date: Date, timeZone: string): { day: number; clock: string } {
  const options: Intl.DateTimeFormatOptions = { timeZone, year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' };
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', options).formatToParts(date).map((part) => [part.type, part.value]));
  return { day: Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day)) / 86_400_000, clock: `${parts.hour}:${parts.minute}` };
}

/**
 * A run to come, in the schedule's zone: "Today, 18:00", "Tomorrow, 07:00", the day of the week within
 * six days ("Monday, 06:00"), then the date ("15 Dec, 06:00").
 */
export function dueWords(iso: string, timezone: string, now: number = Date.now(), locale: string = baseLocale(registeredLocale())): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    const { day, clock: time } = inZone(date, timezone);
    const ahead = day - inZone(new Date(now), timezone).day;
    if (ahead === 0) return translate(msg('work.schedules.times.today', { time }));
    if (ahead === 1) return translate(msg('work.schedules.times.tomorrow', { time }));
    const asDate = new Date(day * 86_400_000);
    if (ahead > 1 && ahead < 7) {
      const name = dayName(asDate.getUTCDay());
      return translate(msg('work.schedules.times.on', { day: name.charAt(0).toLocaleUpperCase(locale) + name.slice(1), time }));
    }
    const year = asDate.getUTCFullYear() === new Date(now).getUTCFullYear() ? undefined : 'numeric';
    const text = new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short', year, timeZone: 'UTC' }).format(asDate);
    return translate(msg('work.schedules.times.on', { day: text, time }));
  } catch {
    return formatDue(iso, timezone, locale);
  }
}

/** A due time, in the schedule's zone ("Mon 8 Dec, 09:00"); the text as given when it cannot be read. */
export function formatDue(iso: string, timezone: string, locale: string = baseLocale(registeredLocale())): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const options: Intl.DateTimeFormatOptions = {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: date.getUTCFullYear() === new Date().getUTCFullYear() ? undefined : 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  };
  try {
    return new Intl.DateTimeFormat(locale, { ...options, timeZone: timezone }).format(date);
  } catch {
    return new Intl.DateTimeFormat(locale, { ...options, timeZone: 'UTC' }).format(date) + ' UTC';
  }
}

/** The owner, for a person. */
export function ownerWords(schedule: Pick<Schedule, 'owner_id' | 'owner_name' | 'owner_is_you'>): string {
  if (schedule.owner_is_you) return translate(msg('work.author.you'));
  if (schedule.owner_name) return schedule.owner_name;
  return schedule.owner_id ? translate(msg('work.author.person')) : translate(msg('work.schedules.noOwner'));
}

/** In the list's order: by project name, then by title. */
export function sortSchedules(list: readonly Schedule[], projects: readonly Project[] | null): Schedule[] {
  const names = new Map((projects ?? []).map((p) => [p.id, p.name]));
  return [...list].sort((a, b) => {
    const byProject = (names.get(a.project_id) ?? '').localeCompare(names.get(b.project_id) ?? '', undefined, {
      sensitivity: 'base',
    });
    if (byProject !== 0) return byProject;
    const byTitle = a.title.localeCompare(b.title, undefined, { sensitivity: 'base' });
    return byTitle !== 0 ? byTitle : a.id - b.id;
  });
}

/** `schedule` in `list`: replaced by id when not older, or added. */
export function upsertSchedule(list: readonly Schedule[], schedule: Schedule): Schedule[] {
  const kept = list.find((s) => s.id === schedule.id);
  if (kept && kept.version > schedule.version) return [...list];
  return [...list.filter((s) => s.id !== schedule.id), schedule];
}

export function removeSchedule(list: readonly Schedule[], id: number): Schedule[] {
  return list.filter((s) => s.id !== id);
}

/**
 * A full read of the list, merged into the kept one. A read can end after a write that it does
 * not hold (it started before), so:
 * - each schedule merges by version: an older copy never replaces a newer one;
 * - a deleted schedule (`gone`) does not come back;
 * - a kept schedule that the read does not have leaves, unless `newer` says that a write gave it
 *   after the read started (one made meanwhile).
 */
export function mergeScheduleList(
  kept: readonly Schedule[] | null,
  read: readonly Schedule[],
  gone: ReadonlySet<number>,
  newer: (id: number) => boolean,
): Schedule[] {
  const inRead = new Set(read.map((s) => s.id));
  let merged = (kept ?? []).filter((s) => !gone.has(s.id) && (inRead.has(s.id) || newer(s.id)));
  for (const schedule of read) if (!gone.has(schedule.id)) merged = upsertSchedule(merged, schedule);
  return merged;
}

/** The tasks the list shows: each schedule's last run's task and its latest task. */
export function shownTaskIds(list: readonly Schedule[]): Set<number> {
  const ids = new Set<number>();
  for (const schedule of list) {
    if (schedule.latest_task !== null) ids.add(schedule.latest_task);
    if (schedule.last_run?.task_id != null) ids.add(schedule.last_run.task_id);
  }
  return ids;
}

/** Why these files may not be added to a schedule that holds `held` bytes, or null. */
export function scheduleFileRefusal(files: readonly { name: string; size: number }[], held: number): string | null {
  const big = files.find((file) => file.size > MAX_FILE_BYTES);
  if (big) return translate(msg('work.files.tooBig', { name: big.name, size: formatSize(big.size), max: formatSize(MAX_FILE_BYTES) }));
  const total = held + files.reduce((sum, file) => sum + file.size, 0);
  if (total > MAX_TASK_BYTES) {
    return translate(msg('work.files.scheduleFull', { size: formatSize(total), max: formatSize(MAX_TASK_BYTES) }));
  }
  return null;
}
