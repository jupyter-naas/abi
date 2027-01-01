/**
 * The steps of an agent between two texts, as one part of the page: what it did in one sentence
 * ("Read 3 files, ran 1 command."), the steps that failed, and the tests that its last test command
 * counted. The steps themselves stay in the part, one click away.
 */
import { formatter } from '@/i18n/format';
import { msg, translate, type Message } from '@/i18n/message';
import { fileDiff } from './diff';
import type { AgentRequest, DiffChange, PermissionRequest, SessionView, TimelineItem, ToolStep, TurnView } from './reducer';

/** One item on its own, or the steps that fold into one sentence. */
export type Block = { type: 'item'; item: TimelineItem } | { type: 'steps'; seq: number; items: TimelineItem[]; fromTerminal: boolean };

const isOpen = (request: AgentRequest | undefined) => !!request && !request.answer && !request.closed;

/** The steps that a request waits for: the request says what they are, so they do not show a second time. */
export function askingSteps(view: SessionView): ReadonlySet<string> {
  return new Set(
    view.openRequests.flatMap((id) => {
      const toolCallId = view.requests[id]?.toolCallId;
      return toolCallId ? [toolCallId] : [];
    }),
  );
}

/** What folds: a step, and what belongs to one (the agent's thinking, its plan, the answer to a permission). */
function folds(item: TimelineItem, view: SessionView): boolean {
  if (item.type === 'tool' || item.type === 'plan') return true;
  if (item.type === 'text') return item.role === 'thought';
  return item.type === 'request' && view.requests[item.requestId]?.kind === 'permission';
}

const terminal = (item: TimelineItem) => 'fromTerminal' in item && item.fromTerminal;

/**
 * A turn as the page shows it. An open request is not here: it stands at the end of the text, above the
 * message box, until it is answered. Thinking or a plan with no step beside it stays on its own.
 */
export function blocksOf(turn: TurnView, view: SessionView, asking: ReadonlySet<string>): Block[] {
  const blocks: Block[] = [];
  let group: TimelineItem[] = [];
  const close = () => {
    if (group.some((item) => item.type === 'tool' || item.type === 'request')) {
      // A plan moves to the end when a new one comes: it names no group.
      blocks.push({ type: 'steps', seq: (group.find((item) => item.type !== 'plan') ?? group[0]).seq, items: group, fromTerminal: terminal(group[0]) });
    } else {
      blocks.push(...group.map((item) => ({ type: 'item' as const, item })));
    }
    group = [];
  };
  for (const item of turn.items) {
    if (item.type === 'request' && isOpen(view.requests[item.requestId])) continue;
    if (item.type === 'tool' && asking.has(item.toolCallId)) continue;
    if (!folds(item, view)) {
      close();
      blocks.push({ type: 'item', item });
      continue;
    }
    if (group.length > 0 && terminal(group[0]) !== terminal(item)) close();
    group.push(item);
  }
  close();
  return blocks;
}

// -- what one step did -------------------------------------------------------------------

export interface TestCount {
  failed: number;
  passed: number;
}

// The colours of a terminal.
// eslint-disable-next-line no-control-regex
const ANSI = /\u001b\[[0-9;]*m/g;
/** A line where a test program counts its tests, by itself: pytest, vitest, jest, cargo, node, mocha. */
const COUNT_LINE = /^[\s=\-ℹ#]*(?:Tests?:?\s+|test result: \w+\.\s+)?\d+ (?:passed|failed|passing|failing)\b/;

/** The text that a step gave. */
export function stepOutput(step: ToolStep): string {
  const texts = step.content.flatMap((item) => (item.type === 'text' && item.text ? [item.text] : []));
  if (texts.length > 0) return texts.join('\n');
  if (typeof step.output === 'string') return step.output;
  if (typeof step.output !== 'object' || step.output === null) return '';
  const output = step.output as Record<string, unknown>;
  return ['output', 'stdout', 'stderr'].flatMap((key) => (typeof output[key] === 'string' ? [output[key] as string] : [])).join('\n');
}

const counts = new WeakMap<ToolStep, TestCount | null>();

/** The tests that a command counted, from the last such line of its output; null when it has none. */
export function testCount(step: ToolStep): TestCount | null {
  if (step.kind !== 'execute') return null;
  const known = counts.get(step);
  if (known !== undefined) return known;
  const line = stepOutput(step)
    .replace(ANSI, '')
    .split('\n')
    .findLast((each) => each.length < 400 && COUNT_LINE.test(each));
  const of = (words: string) => Number(new RegExp(`(\\d+) (?:${words})\\b`).exec(line ?? '')?.[1] ?? 0);
  const count = line ? { failed: of('failed|failing'), passed: of('passed|passing') } : null;
  counts.set(step, count);
  return count;
}

const changes = new WeakMap<DiffChange, { added: number; removed: number }>();

/** The lines that a change adds and removes; counted once. */
export function changeCount(change: DiffChange): { added: number; removed: number } {
  let count = changes.get(change);
  if (!count) {
    const { added, removed } = fileDiff(change.path, change.oldText, change.newText);
    count = { added, removed };
    changes.set(change, count);
  }
  return count;
}

export interface ChangedFile {
  path: string;
  added: number;
  removed: number;
}

/** The files that the agent changed, in the order of their first change; a step that failed changed none. */
export function changedFiles(tools: SessionView['tools']): ChangedFile[] {
  const files = new Map<string, ChangedFile>();
  for (const step of Object.values(tools)) {
    if (step.status === 'failed') continue;
    for (const change of step.diffs) {
      const { added, removed } = changeCount(change);
      const file = files.get(change.path);
      files.set(change.path, { path: change.path, added: (file?.added ?? 0) + added, removed: (file?.removed ?? 0) + removed });
    }
  }
  return [...files.values()];
}

/** The last two names of a path: a sandbox's folders say nothing. */
export const shortPath = (path: string): string => path.split('/').filter(Boolean).slice(-2).join('/') || path;

// -- one sentence ------------------------------------------------------------------------

type Verb = 'read' | 'changed' | 'deleted' | 'moved' | 'searched' | 'ran' | 'opened' | 'used';

const VERBS: Record<string, Verb> = {
  read: 'read',
  edit: 'changed',
  delete: 'deleted',
  move: 'moved',
  search: 'searched',
  execute: 'ran',
  fetch: 'opened',
};
const ORDER: readonly Verb[] = ['read', 'searched', 'opened', 'changed', 'moved', 'deleted', 'ran', 'used'];

const WORDS: Record<Verb, (count: number) => Message> = {
  read: (count) => msg('agentSessions.steps.read', { count }),
  changed: (count) => msg('agentSessions.steps.changed', { count }),
  deleted: (count) => msg('agentSessions.steps.deleted', { count }),
  moved: (count) => msg('agentSessions.steps.moved', { count }),
  searched: (count) => msg('agentSessions.steps.searched', { count }),
  ran: (count) => msg('agentSessions.steps.ran', { count }),
  opened: (count) => msg('agentSessions.steps.opened', { count }),
  used: (count) => msg('agentSessions.steps.used', { count }),
};

export interface StepsSummary {
  /** "Read 1 file, changed 1 file, ran 1 command." Empty for answers with no step of their own. */
  sentence: string;
  /** The steps that failed, less those a person rejected and the test command counted in `tests`. */
  failed: number;
  tests: TestCount | null;
  /** The answered permissions of these steps. */
  answered: PermissionRequest[];
  /** The step at work now, in a turn that runs. */
  now: ToolStep | null;
}

/** The files a step is about: the paths it names, else one for the step itself. */
function filesOf(step: ToolStep): string[] {
  const paths = [...step.diffs.map((change) => change.path), ...step.locations.map((place) => place.path)];
  return paths.length > 0 ? paths : [step.toolCallId];
}

const OF_FILES: ReadonlySet<Verb> = new Set<Verb>(['read', 'changed', 'deleted', 'moved']);

const rejected = (request: PermissionRequest) =>
  request.answer?.outcome === 'cancelled' || (request.options.find((option) => option.id === request.answer?.optionId)?.kind.startsWith('reject') ?? false);

export function summaryOf(items: readonly TimelineItem[], view: Pick<SessionView, 'tools' | 'requests'>, live = false): StepsSummary {
  const steps = items.flatMap((item) => (item.type === 'tool' && view.tools[item.toolCallId] ? [view.tools[item.toolCallId]] : []));
  const answered = items.flatMap((item) => {
    const request = item.type === 'request' ? view.requests[item.requestId] : undefined;
    return request?.kind === 'permission' ? [request] : [];
  });
  const refused = new Set(answered.filter(rejected).map((request) => request.toolCallId));
  const now = live ? (steps.findLast((step) => step.status === 'pending' || step.status === 'in_progress') ?? null) : null;
  const done = new Map<Verb, Set<string>>();
  for (const step of steps) {
    // A person said no: it did not run. The one at work is not done.
    if (refused.has(step.toolCallId) || step === now) continue;
    const verb = VERBS[step.kind ?? ''] ?? 'used';
    const names = done.get(verb) ?? new Set<string>();
    for (const name of OF_FILES.has(verb) ? filesOf(step) : [step.toolCallId]) names.add(name);
    done.set(verb, names);
  }
  const parts = ORDER.flatMap((verb) => (done.has(verb) ? [translate(WORDS[verb](done.get(verb)!.size))] : []));
  const text = parts.length > 0 ? formatter().list(parts, { type: 'unit' }) : '';
  const counted = steps.findLast((step) => testCount(step) !== null);
  return {
    sentence: text && translate(msg('agentSessions.steps.sentence', { steps: text.charAt(0).toLocaleUpperCase() + text.slice(1) })),
    failed: steps.filter((step) => step.status === 'failed' && !refused.has(step.toolCallId) && testCount(step) === null).length,
    tests: counted ? testCount(counted) : null,
    answered,
    now,
  };
}
