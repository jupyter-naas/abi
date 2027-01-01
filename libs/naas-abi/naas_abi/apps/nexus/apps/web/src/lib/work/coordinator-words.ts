/**
 * What a coordinator, the Master and their requests say on the panel: a sign and its words, in the
 * language of the page; and the text of a chat in blocks.
 */
import { formatter, parseDate } from '@/i18n/format';
import { msg, translate } from '@/i18n/message';
import type { SignState } from '@/components/ui/state-sign';
import { happeningOf, happensWords, signOf, type Happens } from '@/lib/agent-sessions/list-model';
import { coordinatorState, requestOpen, type Coordinator, type CoordinatorRequest, type LogEntry, type MasterRequest, type MasterState } from './coordinators';

export interface Now {
  sign: SignState;
  words: string;
  /** Why it failed, or what an off one still keeps. */
  reason: string | null;
}

/**
 * What a coordinator (or the agent of a thread) does now. `asks`: a request waits that this person may
 * answer. `session`: its agent session as this person reads it; with none, a live one says "Live" alone,
 * for that its session exists does not say that its agent works.
 */
export function coordinatorNow(
  c: Parameters<typeof coordinatorState>[0],
  { asks = false, session = null }: { asks?: boolean; session?: Happens | null } = {},
): Now {
  const state = coordinatorState(c);
  const happening = state.state === 'live' && session ? happeningOf(session) : null;
  const sign = happening && signOf(happening);
  if (asks || sign === 'need') return { sign: 'need', words: translate(msg('work.coordinators.state.asks')), reason: null };
  if (state.state === 'refused') return { sign: 'fail', words: state.label, reason: state.reason };
  if (sign === 'fail' && session) return { sign, words: happensWords(session), reason: null };
  if (state.state === 'starting' || happening === 'starting') return { sign: 'run', words: translate(msg('work.coordinators.state.starting')), reason: null };
  if (sign === 'run') return { sign, words: translate(msg('work.coordinators.state.works')), reason: null };
  // At rest: it is ready for the next word.
  if (happening) return { sign: 'wait', words: translate(msg('work.coordinators.state.ready')), reason: null };
  return { sign: 'wait', words: state.label, reason: state.reason };
}

/** What the Master does now. */
export function masterNow(master: MasterState, known: { asks?: boolean; session?: Happens | null } = {}): Now {
  const now = coordinatorNow({ ...master, enabled: true }, known);
  const resting = !master.live && !master.starting && !master.error && now.sign === 'wait';
  return resting ? { ...now, words: translate(msg('work.coordinators.state.stopped')) } : now;
}

// -- a coordinator's request ----------------------------------------------------------------

/** The service's own words for each step: a move says its stage there and nowhere else. */
const SERVICE_WORDS: Record<string, string> = {
  land: 'land it',
  'lift-hold': 'lift its hold',
  'landing:on': 'turn landing on',
  'landing:off': 'turn landing off',
};
const MOVE = 'move it to ';
const THEN = ', then ';

/** The stage of each move, read from the service's sentence; null when it does not read as the steps. */
function stagesOf(steps: readonly string[], says: string): (string | null)[] | null {
  let rest = says;
  const stages: (string | null)[] = [];
  for (const [index, step] of steps.entries()) {
    const move = step.startsWith('move:');
    const words = move ? MOVE : SERVICE_WORDS[step];
    if (!words || !rest.startsWith(words)) return null;
    rest = rest.slice(words.length);
    const next = steps[index + 1];
    const end = next === undefined ? rest.length : rest.indexOf(THEN + (next.startsWith('move:') ? MOVE : SERVICE_WORDS[next]));
    if (end < 0 || (!move && end > 0)) return null;
    stages.push(move ? rest.slice(0, end) : null);
    rest = rest.slice(end + (next === undefined ? 0 : THEN.length));
  }
  return rest ? null : stages;
}

type Asked = Pick<CoordinatorRequest, 'kind' | 'steps' | 'says' | 'task_id'>;

/** Each step that a request asks for, as the platform says it: never in the words of the agent. */
export function requestSteps(request: Asked): string[] {
  if (request.kind === 'master') return [translate(msg('work.coordinators.master.ofItsOwn'))];
  const stages = request.task_id === null ? null : stagesOf(request.steps, request.says);
  const id = String(request.task_id);
  if (!stages) return [request.says.charAt(0).toUpperCase() + request.says.slice(1)];
  return request.steps.map((step, index) => {
    if (step === 'land') return translate(msg('work.coordinators.requests.does.land', { id }));
    if (step === 'lift-hold') return translate(msg('work.coordinators.requests.does.liftHold', { id }));
    if (step === 'landing:on') return translate(msg('work.coordinators.requests.does.landingOn', { id }));
    if (step === 'landing:off') return translate(msg('work.coordinators.requests.does.landingOff', { id }));
    return translate(msg('work.coordinators.requests.does.move', { id, stage: stages[index] ?? '' }));
  });
}

/** What a request asks for, in one line. */
export function requestTitle(request: Asked): string {
  const steps = requestSteps(request);
  if (steps.length === 1) return steps[0];
  return translate(msg('work.coordinators.requests.does.several', { count: steps.length, id: String(request.task_id) }));
}

const ENDS: Record<string, { sign: SignState; words: () => string }> = {
  approved: { sign: 'done', words: () => translate(msg('work.coordinators.requests.ended.approved')) },
  declined: { sign: 'wait', words: () => translate(msg('work.coordinators.requests.ended.declined')) },
  failed: { sign: 'fail', words: () => translate(msg('work.coordinators.requests.ended.failed')) },
  stale: { sign: 'wait', words: () => translate(msg('work.coordinators.requests.ended.stale')) },
  replaced: { sign: 'wait', words: () => translate(msg('work.coordinators.requests.ended.replaced')) },
};

/** How an answered request ended. */
export function requestEnd(state: string): { sign: SignState; words: string } {
  const end = ENDS[state];
  return end ? { sign: end.sign, words: end.words() } : { sign: 'wait', words: state };
}

// -- a write request of the Master --------------------------------------------------------

export const isPending = (request: Pick<MasterRequest, 'state'>): boolean => request.state === 'pending';

/** How an answered write request ended: an approved one runs, then it is done or it failed. */
export function masterEnd(request: Pick<MasterRequest, 'state' | 'status' | 'code' | 'error' | 'finished_at'>): SignState {
  if (request.state !== 'approved') return 'wait';
  if (request.finished_at === null) return 'run';
  const failed = request.error !== null || (request.status !== null && request.status >= 400) || (request.code !== null && request.code !== 0);
  return failed ? 'fail' : 'done';
}

/** The requests in the order of a list: those that the person may answer first, then the newest. */
export function inOrder(requests: readonly CoordinatorRequest[]): CoordinatorRequest[] {
  return [...requests].sort((a, b) => Number(b.may_approve) - Number(a.may_approve) || b.id - a.id);
}

/** The open requests of a coordinator's own person. */
export function requestsOf(coordinator: Pick<Coordinator, 'key'>, requests: readonly CoordinatorRequest[]): CoordinatorRequest[] {
  return inOrder(requests.filter((r) => r.yours && requestOpen(r) && r.coordinator === coordinator.key));
}

// -- the text of a chat ------------------------------------------------------------------------

export type LogBlock =
  | { kind: 'day'; id: string; text: string }
  | { kind: 'new'; id: string }
  /** What it did between two texts. */
  | { kind: 'did'; id: string; entries: LogEntry[] }
  | { kind: 'entry'; id: string; entry: LogEntry };

interface AskedEntry {
  request_id?: number;
  state?: string;
}
const askedIn = (entry: LogEntry): AskedEntry | null => (entry.kind === 'request' ? ((entry.details?.request as AskedEntry | undefined) ?? null) : null);

/** The requests that the entries name. */
export function requestsIn(entries: readonly LogEntry[]): Set<number> {
  return new Set(entries.flatMap((entry) => askedIn(entry)?.request_id ?? []));
}

/**
 * The entries as the chat shows them: each day once, the "New" line above `unreadAt`, what it did in one
 * block, and each request on one line, the one that says how it ended. `shown`: the requests whose card
 * is on the page, which need no line.
 */
export function logBlocks(entries: readonly LogEntry[], unreadAt: number | null, shown: ReadonlySet<number> = new Set()): LogBlock[] {
  const ended = new Set(entries.flatMap((entry) => (askedIn(entry)?.state !== 'open' ? (askedIn(entry)?.request_id ?? []) : [])));
  const blocks: LogBlock[] = [];
  let day = '';
  for (const entry of entries) {
    const on = dayOf(entry.at);
    if (on && on !== day) blocks.push({ kind: 'day', id: `day-${entry.id}`, text: on });
    day = on || day;
    // The line stays above its place, also when the entry itself is not shown.
    if (entry.id === unreadAt) blocks.push({ kind: 'new', id: 'new' });
    const asked = askedIn(entry);
    if (asked?.state === 'open' && asked.request_id !== undefined && (ended.has(asked.request_id) || shown.has(asked.request_id))) continue;
    const last = blocks.at(-1);
    if (entry.kind !== 'woke' && entry.kind !== 'action') blocks.push({ kind: 'entry', id: `entry-${entry.id}`, entry });
    else if (last?.kind === 'did') last.entries.push(entry);
    else blocks.push({ kind: 'did', id: `did-${entry.id}`, entries: [entry] });
  }
  return blocks;
}

function dayOf(at: string): string {
  const date = parseDate(at);
  return date ? formatter().dateTime(date, { weekday: 'short', day: 'numeric', month: 'short' }) : '';
}
