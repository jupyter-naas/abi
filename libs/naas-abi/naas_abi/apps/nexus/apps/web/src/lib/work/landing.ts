/**
 * A pure model of the pull request card of the Changes tab: the words for the landing and the
 * pull request, and which of Land, Retry, Reopen and retry, Discard and Open it again show. No
 * React; the card reads it. The API still decides each one.
 */
import { msg, translate, type Message } from '@/i18n/message';
import { columnOf } from './board-model';
import type { Landing, PullCheck, PullRequest, Task, TaskEvent, TaskLandingState, WorkflowDefinition } from './types';
import { may } from './types';

export type CardTone = 'neutral' | 'info' | 'success' | 'warning' | 'destructive';

const LANDING_WORDS: Record<string, { label: Message; tone: CardTone }> = {
  landing: { label: msg('work.landing.status.landing'), tone: 'info' },
  landed: { label: msg('work.landing.status.landed'), tone: 'success' },
  failed: { label: msg('work.landing.status.failed'), tone: 'destructive' },
  conflict: { label: msg('work.landing.status.conflict'), tone: 'warning' },
  not_landed: { label: msg('work.landing.status.not_landed'), tone: 'neutral' },
  discarding: { label: msg('work.landing.status.discarding'), tone: 'info' },
  discarded: { label: msg('work.landing.status.discarded'), tone: 'neutral' },
};

/** The words in the page's language. */
function said<T extends { label: Message }>(words: T | undefined): (Omit<T, 'label'> & { label: string }) | undefined {
  return words && { ...words, label: translate(words.label) };
}

/** Whether the task finished with nothing to land: its project names no repository, and its work is on no branch. */
export function nothingToLand(landing: Pick<Landing, 'status' | 'nothing'> | null | undefined): boolean {
  return landing?.status === 'landed' && landing.nothing === 'no_repository';
}

/**
 * The landing that failed, while that is what is wrong with the task now. The work service keeps the
 * landing when the task goes back to be worked on, and when the task is in the column that lands again
 * but waits for the tasks it comes after: then it is only what happened last. With no workflow to read,
 * a failure still shows.
 */
export function failedLanding(
  state: Pick<TaskLandingState, 'landing' | 'starting'> | null | undefined,
  definition: WorkflowDefinition | null | undefined,
  stage: string,
  history: readonly Pick<TaskEvent, 'kind' | 'at' | 'source' | 'target'>[],
): Landing | null {
  const landing = state?.landing;
  if (landing?.status !== 'failed' || state?.starting) return null;
  if (definition && !columnOf(definition, stage)?.lands) return null;
  // The history comes oldest first.
  const entered = history.findLast((event) => event.kind === 'moved' && event.target === stage && event.source !== stage);
  return entered && Date.parse(landing.ended_at ?? landing.started_at) < Date.parse(entered.at) ? null : landing;
}

export function landingWords(status: string, nothing: string | null = null): { label: string; tone: CardTone } {
  if (nothingToLand({ status, nothing })) return { label: translate(msg('work.landing.status.nothing')), tone: 'warning' };
  return said(LANDING_WORDS[status]) ?? { label: status.replace(/_/g, ' '), tone: 'neutral' };
}

const PULL_WORDS: Record<string, { label: Message; tone: CardTone }> = {
  open: { label: msg('work.landing.pull.open'), tone: 'info' },
  merged: { label: msg('work.landing.pull.merged'), tone: 'success' },
  closed: { label: msg('work.landing.pull.closed'), tone: 'neutral' },
};

export function pullWords(state: string | null): { label: string; tone: CardTone } {
  if (state === null) return { label: translate(msg('work.landing.pull.unknown')), tone: 'neutral' };
  return said(PULL_WORDS[state]) ?? { label: state, tone: 'neutral' };
}

/** "Can merge", "Has conflicts", or "Not known yet" (the forge has not said). */
export function mergeableWords(mergeable: boolean | null): { label: string; tone: CardTone } {
  if (mergeable === true) return { label: translate(msg('work.landing.mergeable.yes')), tone: 'success' };
  if (mergeable === false) return { label: translate(msg('work.landing.mergeable.no')), tone: 'warning' };
  return { label: translate(msg('work.landing.mergeable.unknown')), tone: 'neutral' };
}

const CHECK_ORDER = ['failing', 'pending', 'passing', 'skipped'];
const CHECK_WORDS: Record<string, { label: Message; tone: CardTone }> = {
  failing: { label: msg('work.landing.checks.failing'), tone: 'destructive' },
  pending: { label: msg('work.landing.checks.pending'), tone: 'info' },
  passing: { label: msg('work.landing.checks.passing'), tone: 'success' },
  skipped: { label: msg('work.landing.checks.skipped'), tone: 'neutral' },
};

export function checkWords(state: string): { label: string; tone: CardTone } {
  return said(CHECK_WORDS[state]) ?? { label: state, tone: 'neutral' };
}

const CHECK_COUNTS: Record<string, (count: number) => Message> = {
  failing: (count) => msg('work.landing.checks.failingCount', { count }),
  pending: (count) => msg('work.landing.checks.pendingCount', { count }),
  passing: (count) => msg('work.landing.checks.passingCount', { count }),
  skipped: (count) => msg('work.landing.checks.skippedCount', { count }),
};

/** "2 failing, 1 running, 3 passing": each state the checks are in, the worst first; "No checks" without. */
export function checksSummary(checks: readonly PullCheck[]): string {
  if (checks.length === 0) return translate(msg('work.landing.checks.none'));
  const counts = new Map<string, number>();
  for (const check of checks) counts.set(check.state, (counts.get(check.state) ?? 0) + 1);
  const states = [...counts.keys()].sort((a, b) => rank(a) - rank(b));
  return states
    .map((state) => {
      const count = counts.get(state) ?? 0;
      const words = CHECK_COUNTS[state];
      return words ? translate(words(count)) : `${count} ${state}`;
    })
    .join(', ');
}

function rank(state: string): number {
  const index = CHECK_ORDER.indexOf(state);
  return index < 0 ? CHECK_ORDER.length : index;
}

/** The checks, the worst first, then by name. */
export function checksInOrder(checks: readonly PullCheck[]): PullCheck[] {
  return [...checks].sort((a, b) => rank(a.state) - rank(b.state) || a.name.localeCompare(b.name));
}

/** Whether the pull request link is one to show: http(s) only. */
export function safeLink(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.toString() : null;
  } catch {
    return null;
  }
}

/**
 * Whether the task's landing is on: the landing answer's `lands` says. Only an older API that
 * does not say falls back to the history: the newest "landing on" or "landing off" says;
 * without one, a landing kept for its owner (`not_landed`) says it is off; else it is on. (A
 * change of `lands` with no person, as a coordinator's, writes no history line.)
 */
export function landingIsOn(
  state: Pick<TaskLandingState, 'lands' | 'landing'>,
  history: readonly Pick<TaskEvent, 'kind' | 'at'>[],
): boolean {
  if (typeof state.lands === 'boolean') return state.lands;
  const landing: Pick<Landing, 'status'> | null = state.landing;
  let newest: Pick<TaskEvent, 'kind' | 'at'> | null = null;
  for (const event of history) {
    if (event.kind !== 'landing_on' && event.kind !== 'landing_off') continue;
    // The history comes oldest first: of two at the same time, the later one is the newer.
    if (newest === null || Date.parse(event.at) >= Date.parse(newest.at)) newest = event;
  }
  if (newest) return newest.kind === 'landing_on';
  return landing?.status !== 'not_landed';
}

export interface LandingButtons {
  /** Land it now: in the column that lands, with no landing yet (or one that a conflict sent back). */
  land: boolean;
  /** Its landing failed: land it again. */
  retry: boolean;
  /** Its pull request was closed on the forge without a merge: reopen it, then land. */
  reopen: boolean;
  /** Its landing is off: throw its branch away, and close its pull request. */
  discard: boolean;
  /** Opening its pull request failed: open it again (in the column that opens it). */
  openAgain: boolean;
}

export const NO_BUTTONS: LandingButtons = { land: false, retry: false, reopen: false, discard: false, openAgain: false };

const BUSY = new Set(['landing', 'discarding']);
const FINISHED = new Set(['landed', 'discarded']);
const LANDABLE = new Set(['conflict', 'not_landed']);

/**
 * The landing buttons the caller sees: each needs `LandTask` on the task (`allowed` has it only
 * when the caller may merge into the task's repository; the archived task
 * refuses it: `panelActions` takes it out), and the column and the landing's status that the
 * work service asks for. None shows while a landing or a discard goes on.
 */
export function landingButtons(input: {
  allowed: readonly string[] | null | undefined;
  task: Pick<Task, 'stage' | 'archived_at'>;
  definition: WorkflowDefinition | null | undefined;
  state: TaskLandingState | null;
  history: readonly Pick<TaskEvent, 'kind' | 'at'>[];
}): LandingButtons {
  const { allowed, task, definition, state, history } = input;
  if (!state || !may(allowed, 'LandTask') || task.archived_at !== null) return NO_BUTTONS;
  const column = columnOf(definition, task.stage);
  if (!column) return NO_BUTTONS;
  const landing = state.landing;
  const status = landing?.status ?? null;
  const pull = state.pull_request;
  const merged = pull?.state === 'merged';
  if (state.starting || (status !== null && BUSY.has(status))) return NO_BUTTONS;
  const buttons = { ...NO_BUTTONS };
  if (column.lands && !merged && !(status !== null && FINISHED.has(status))) {
    const on = landingIsOn(state, history);
    const closed = pull !== null && pull.number !== null && pull.state === 'closed';
    const startable = status === null || status === 'failed' || LANDABLE.has(status);
    if (on && startable) {
      if (closed) buttons.reopen = true;
      else if (status === 'failed') buttons.retry = true;
      else buttons.land = true;
    }
    if (!on) buttons.discard = true;
  }
  if (column.pull_request && !column.lands && !state.opening && pull?.failed === true) buttons.openAgain = true;
  return buttons;
}

/** Whether one of the landing buttons shows. */
export function anyButton(buttons: LandingButtons): boolean {
  return buttons.land || buttons.retry || buttons.reopen || buttons.discard || buttons.openAgain;
}

/**
 * Whether the card shows: it has a landing, a pull request, or one that opens or starts now; or
 * a button the caller may use (Land, in the column that lands, before anything started).
 */
export function hasCard(state: TaskLandingState | null, buttons: LandingButtons = NO_BUTTONS): boolean {
  if (!state) return false;
  return Boolean(state.landing || state.pull_request || state.opening || state.starting || anyButton(buttons));
}

/** The pull request's line: "#12 · Open", or why it has none. */
export function pullTitle(pull: PullRequest): string {
  return pull.number === null ? translate(msg('work.landing.pull.none')) : translate(msg('work.landing.pull.title', { number: pull.number }));
}
