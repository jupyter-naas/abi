/**
 * A session's events to what its page shows: `(view, event) => view`, pure.
 *
 * Events come in `seq` order. An event whose `seq` the view has already (a replay after
 * a reconnect, or the events that `session/load` sends again) changes nothing, so no
 * event shows two times. An event kind the page does not know becomes a small generic row.
 *
 * Terminal takeover: `takeover` and `give_back` are small rows; the turns that the owner
 * did in the agent's TUI come between them as events with `source: "terminal"` (and no
 * turn; the service writes them at the give-back): their items have `fromTerminal`.
 */
import { msg, translate } from '@/i18n/message';
import { placementOf, type SessionPlacement } from './run-on';
import { NOTHING_SEEN, readSettings, settingsChange, type SeenSettings } from './settings';
import type { AgentSettings, SessionEvent, SessionState } from './types';

export type ToolStatus = 'pending' | 'in_progress' | 'completed' | 'failed' | string;

export interface ToolContentItem {
  type: 'text' | 'diff' | 'terminal' | string;
  text?: string;
  path?: string;
  terminal_id?: string;
}

export interface ToolLocation {
  path: string;
  line?: number | null;
}

export interface DiffChange {
  seq: number;
  path: string;
  oldText: string | null;
  newText: string;
  truncated: boolean;
}

export interface ToolStep {
  toolCallId: string;
  seq: number;
  title: string;
  kind: string | null;
  status: ToolStatus;
  input: unknown;
  output: unknown;
  content: ToolContentItem[];
  locations: ToolLocation[];
  /** The changes in its latest content. */
  diffs: DiffChange[];
  truncated: boolean;
}

export interface PermissionOption {
  id: string;
  name: string;
  kind: string;
}

export interface PermissionAnswer {
  outcome: 'selected' | 'cancelled' | string;
  optionId: string | null;
  by: string | null;
}

export interface QuestionAnswer {
  action: 'accept' | 'decline' | 'cancel' | string;
  content: Record<string, unknown> | null;
  by: string | null;
}

export interface PermissionRequest {
  kind: 'permission';
  requestId: string;
  seq: number;
  turnId: string | null;
  toolCallId: string | null;
  title: string;
  options: PermissionOption[];
  answer: PermissionAnswer | null;
  /** Ended with no answer event (the turn's end, a close). */
  closed: boolean;
  truncated: boolean;
}

export interface QuestionRequest {
  kind: 'question';
  requestId: string;
  seq: number;
  turnId: string | null;
  toolCallId: string | null;
  message: string;
  schema: QuestionSchema | null;
  url: string | null;
  answer: QuestionAnswer | null;
  closed: boolean;
  truncated: boolean;
}

export interface QuestionSchema {
  type?: string;
  properties?: Record<string, QuestionProperty>;
  required?: string[];
}

export interface QuestionOption {
  const: string | number;
  title?: string;
  description?: string;
}

export interface QuestionProperty {
  type?: 'string' | 'number' | 'integer' | 'boolean' | string;
  title?: string;
  description?: string;
  enum?: (string | number)[];
  enumNames?: string[];
  /** Answers with a title. */
  oneOf?: QuestionOption[];
  /** The answers of a question that takes several (`type: 'array'`). */
  items?: { enum?: (string | number)[]; anyOf?: QuestionOption[] };
  default?: unknown;
}

/** The answer of an access request: who allowed the host (in the sandbox or the workspace), or
 *  rejected it; or `closed` with no answer (the sandbox is gone, or it does not hold the
 *  connection any more), and why. */
export interface AccessAnswer {
  outcome: 'approved' | 'rejected' | 'closed' | string;
  scope: string | null;
  by: string | null;
  reason: string | null;
}

/** A connection that the session's sandbox denied, and the rule the sandbox proposes for it
 *  (`access_request`). An approver answers it (`access_answer`); it stays open across turns
 *  and a stop of the agent, and closes with the session. */
export interface AccessRequestView {
  kind: 'access';
  requestId: string;
  seq: number;
  turnId: string | null;
  toolCallId: null;
  host: string;
  port: number | null;
  binary: string;
  rule: { name: string | null; protocol: string | null; access: string | null; binaries: string[] };
  container: string | null;
  sandbox: string | null;
  answer: AccessAnswer | null;
  closed: boolean;
  truncated: boolean;
}

export type AgentRequest = PermissionRequest | QuestionRequest | AccessRequestView;

export interface PlanEntry {
  content: string;
  priority: string | null;
  status: 'pending' | 'in_progress' | 'completed' | string;
}

export interface UsageView {
  context: { used: number; size: number } | null;
  cost: { amount: number; currency: string } | null;
}

export interface TokenUsage {
  input?: number;
  output?: number;
  total?: number;
  thought?: number;
  cache_read?: number;
  cache_write?: number;
}

/** A file that a person's message links to (an ACP `resource_link`). */
export interface FileLink {
  uri: string;
  name: string;
  mimeType: string | null;
  size: number | null;
}

/** A give-back's import of the TUI's turns: `done`, `skipped` (the history changed in a way
 *  the service does not know), `none` (a close with a pending import). */
export type GiveBackImport = 'done' | 'skipped' | 'none' | string;

export type TimelineItem =
  | { type: 'user'; seq: number; text: string; files: FileLink[]; truncated: boolean; fromTerminal: boolean }
  | { type: 'text'; seq: number; role: 'agent' | 'thought'; text: string; truncated: boolean; fromTerminal: boolean }
  | { type: 'tool'; seq: number; toolCallId: string; fromTerminal: boolean }
  | { type: 'request'; seq: number; requestId: string }
  | { type: 'plan'; seq: number; entries: PlanEntry[]; truncated: boolean; fromTerminal: boolean }
  | { type: 'takeover'; seq: number; by: string | null; turnCancelled: boolean }
  | { type: 'give_back'; seq: number; reason: string; by: string | null; import: GiveBackImport; count: number }
  | { type: 'mode'; seq: number; mode: string }
  /** The agent's model, or its effort, changed (null: this one did not). */
  | { type: 'settings'; seq: number; model: string | null; effort: string | null }
  | { type: 'status'; seq: number; state: string; detail: string | null }
  | { type: 'error'; seq: number; code: string; message: string; stderr: string | null; truncated: boolean }
  | { type: 'unknown'; seq: number; kind: string; data: Record<string, unknown> };

export interface TurnEnd {
  seq: number;
  stopReason: string;
}

/** A turn of the session, or (`id` null) the events between turns: a stop, an error. */
export interface TurnView {
  id: string | null;
  items: TimelineItem[];
  end: TurnEnd | null;
  tokens: TokenUsage | null;
}

export interface SessionView {
  lastSeq: number;
  state: SessionState | null;
  mode: string | null;
  /** What its agent works with, by its latest event (null: no event says it). */
  settings: AgentSettings | null;
  seenSettings: SeenSettings;
  usage: UsageView;
  turns: TurnView[];
  tools: Record<string, ToolStep>;
  requests: Record<string, AgentRequest>;
  /** The ids of the requests that wait for an answer, oldest first. */
  openRequests: string[];
  /** Where a session on an enrolled machine runs: its first `starting` status (null on ABI). */
  placement: SessionPlacement | null;
  /** Its latest `starting` status: when, and whether the agent had never been up before it. */
  starting: { at: string; first: boolean } | null;
  /** How long its turns that ended took, and since when the one that runs does. */
  worked: { ms: number; since: string | null };
}

export function emptyView(state: SessionState | null = null): SessionView {
  return {
    lastSeq: 0,
    state,
    mode: null,
    settings: null,
    seenSettings: NOTHING_SEEN,
    usage: { context: null, cost: null },
    turns: [],
    tools: {},
    requests: {},
    openRequests: [],
    placement: null,
    starting: null,
    worked: { ms: 0, since: null },
  };
}

// -- reading untyped data --------------------------------------------------------------

const str = (value: unknown, fallback = ''): string => (typeof value === 'string' ? value : fallback);
const strOrNull = (value: unknown): string | null => (typeof value === 'string' ? value : null);
const num = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null);
const has = (data: Record<string, unknown>, key: string) => Object.prototype.hasOwnProperty.call(data, key);
const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);

function textOfContent(content: unknown): string {
  if (typeof content === 'string') return content;
  if (!Array.isArray(content)) return '';
  return content
    .map((block) => (isRecord(block) && typeof block.text === 'string' ? block.text : ''))
    .filter(Boolean)
    .join('\n');
}

function linksOfContent(content: unknown): FileLink[] {
  if (!Array.isArray(content)) return [];
  return content.flatMap((block) =>
    isRecord(block) && block.type === 'resource_link' && typeof block.uri === 'string' && typeof block.name === 'string'
      ? [{ uri: block.uri, name: block.name, mimeType: strOrNull(block.mimeType), size: num(block.size) }]
      : [],
  );
}

function contentItems(value: unknown): ToolContentItem[] {
  if (!Array.isArray(value)) return [];
  return value.filter(isRecord).map((item) => ({
    type: str(item.type, 'other'),
    text: strOrNull(item.text) ?? undefined,
    path: strOrNull(item.path) ?? undefined,
    terminal_id: strOrNull(item.terminal_id) ?? undefined,
  }));
}

function locations(value: unknown): ToolLocation[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter(isRecord)
    .filter((loc) => typeof loc.path === 'string')
    .map((loc) => ({ path: loc.path as string, line: num(loc.line) }));
}

function planEntries(value: unknown): PlanEntry[] {
  if (!Array.isArray(value)) return [];
  return value.filter(isRecord).map((entry) => ({
    content: str(entry.content),
    priority: strOrNull(entry.priority),
    status: str(entry.status, 'pending'),
  }));
}

const STATES = new Set<string>(['starting', 'idle', 'running', 'waiting', 'taken_over', 'stopped', 'closed', 'failed']);

/** The event came from the agent's TUI, imported at a give-back. */
const fromTerminal = (event: SessionEvent): boolean => event.data.source === 'terminal';

// -- the timeline ------------------------------------------------------------------------

/** The view with `item` at the end of the turn `turnId` (a new turn when it has none yet). */
function addItem(view: SessionView, turnId: string | null, item: TimelineItem): SessionView {
  return { ...view, turns: withItem(view.turns, turnId, item) };
}

function withItem(turns: TurnView[], turnId: string | null, item: TimelineItem): TurnView[] {
  const index = turnIndex(turns, turnId);
  if (index < 0) return [...turns, { id: turnId, items: [item], end: null, tokens: null }];
  const next = turns.slice();
  next[index] = { ...turns[index], items: [...turns[index].items, item] };
  return next;
}

/** Where an event of `turnId` goes: its turn, or (no turn) the last block if it has no turn. */
function turnIndex(turns: TurnView[], turnId: string | null): number {
  if (turnId === null) {
    const last = turns.length - 1;
    return last >= 0 && turns[last].id === null ? last : -1;
  }
  for (let i = turns.length - 1; i >= 0; i -= 1) if (turns[i].id === turnId) return i;
  return -1;
}

function updateTurn(view: SessionView, turnId: string | null, change: (turn: TurnView) => TurnView): SessionView {
  const index = turnIndex(view.turns, turnId);
  const turns = view.turns.slice();
  if (index < 0) turns.push(change({ id: turnId, items: [], end: null, tokens: null }));
  else turns[index] = change(turns[index]);
  return { ...view, turns };
}

/** Agent text grows: a chunk right after one of the same role joins it. */
function addText(view: SessionView, event: SessionEvent): SessionView {
  const role = event.data.role === 'thought' ? 'thought' : 'agent';
  const text = str(event.data.text);
  const truncated = event.data.truncated === true;
  const terminal = fromTerminal(event);
  const index = turnIndex(view.turns, event.turn_id);
  const last = index >= 0 ? view.turns[index].items[view.turns[index].items.length - 1] : undefined;
  if (last && last.type === 'text' && last.role === role && last.fromTerminal === terminal) {
    return updateTurn(view, event.turn_id, (turn) => ({
      ...turn,
      items: [...turn.items.slice(0, -1), { ...last, text: last.text + text, truncated: last.truncated || truncated }],
    }));
  }
  return addItem(view, event.turn_id, { type: 'text', seq: event.seq, role, text, truncated, fromTerminal: terminal });
}

function newTool(toolCallId: string, seq: number): ToolStep {
  return {
    toolCallId,
    seq,
    title: '',
    kind: null,
    status: 'pending',
    input: null,
    output: null,
    content: [],
    locations: [],
    diffs: [],
    truncated: false,
  };
}

/** A tool call, or an update that merges the fields it changes. */
function addToolCall(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  const toolCallId = str(data.tool_call_id);
  if (!toolCallId) return unknownRow(view, event);
  const known = view.tools[toolCallId];
  const base = known ?? newTool(toolCallId, event.seq);
  // An update's content replaces the one before it, and its changes follow as events of their own: a
  // program sends an edit as it plans it, then as the file has it. A step that failed keeps what it tried.
  const replaces = has(data, 'content') && data.status !== 'failed';
  const step: ToolStep = {
    ...base,
    diffs: replaces ? [] : base.diffs,
    title: has(data, 'title') && data.title !== null ? str(data.title, base.title) : base.title,
    kind: has(data, 'kind') && data.kind !== null ? strOrNull(data.kind) : base.kind,
    status: has(data, 'status') && data.status !== null ? str(data.status, base.status) : base.status,
    input: has(data, 'input') && (data.input !== null || !base.input) ? data.input : base.input,
    output: has(data, 'output') && (data.output !== null || !base.output) ? data.output : base.output,
    content: has(data, 'content') ? contentItems(data.content) : base.content,
    locations: has(data, 'locations') ? locations(data.locations) : base.locations,
    truncated: base.truncated || data.truncated === true,
  };
  const next = { ...view, tools: { ...view.tools, [toolCallId]: step } };
  return known
    ? next
    : addItem(next, event.turn_id, { type: 'tool', seq: event.seq, toolCallId, fromTerminal: fromTerminal(event) });
}

function addDiff(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  const toolCallId = str(data.tool_call_id) || `diff-${event.seq}`;
  const change: DiffChange = {
    seq: event.seq,
    path: str(data.path),
    oldText: strOrNull(data.old_text),
    newText: str(data.new_text),
    truncated: data.truncated === true,
  };
  const known = view.tools[toolCallId];
  const base = known ?? { ...newTool(toolCallId, event.seq), title: change.path, kind: 'edit', status: 'completed' };
  const next = { ...view, tools: { ...view.tools, [toolCallId]: { ...base, diffs: [...base.diffs, change] } } };
  return known
    ? next
    : addItem(next, event.turn_id, { type: 'tool', seq: event.seq, toolCallId, fromTerminal: fromTerminal(event) });
}

/** The latest plan of a turn, at the place of its latest event; older plans of the turn go. */
function addPlan(view: SessionView, event: SessionEvent): SessionView {
  const item: TimelineItem = {
    type: 'plan',
    seq: event.seq,
    entries: planEntries(event.data.entries),
    truncated: event.data.truncated === true,
    fromTerminal: fromTerminal(event),
  };
  return updateTurn(view, event.turn_id, (turn) => ({
    ...turn,
    items: [...turn.items.filter((i) => i.type !== 'plan'), item],
  }));
}

function addRequest(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  const requestId = str(data.request_id);
  if (!requestId) return unknownRow(view, event);
  const common = {
    requestId,
    seq: event.seq,
    turnId: event.turn_id,
    toolCallId: strOrNull(data.tool_call_id),
    answer: null,
    closed: false,
    truncated: data.truncated === true,
  };
  const request: AgentRequest =
    event.kind === 'permission'
      ? {
          ...common,
          kind: 'permission',
          title: str(data.title),
          options: Array.isArray(data.options)
            ? data.options.filter(isRecord).map((o) => ({ id: str(o.id), name: str(o.name, str(o.id)), kind: str(o.kind) }))
            : [],
        }
      : {
          ...common,
          kind: 'question',
          message: str(data.message),
          schema: isRecord(data.schema) ? (data.schema as QuestionSchema) : null,
          url: strOrNull(data.url),
        };
  const next: SessionView = {
    ...view,
    requests: { ...view.requests, [requestId]: request },
    openRequests: [...view.openRequests.filter((id) => id !== requestId), requestId],
  };
  return addItem(next, event.turn_id, { type: 'request', seq: event.seq, requestId });
}

function addAccessRequest(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  const requestId = str(data.request_id);
  if (!requestId) return unknownRow(view, event);
  const rule = isRecord(data.rule) ? data.rule : {};
  const request: AccessRequestView = {
    kind: 'access',
    requestId,
    seq: event.seq,
    turnId: event.turn_id,
    toolCallId: null,
    host: str(data.host, str(rule.host)),
    port: num(data.port) ?? num(rule.port),
    binary: str(data.binary),
    rule: {
      name: strOrNull(rule.name),
      protocol: strOrNull(rule.protocol),
      access: strOrNull(rule.access),
      binaries: Array.isArray(rule.binaries) ? rule.binaries.filter((b): b is string => typeof b === 'string') : [],
    },
    container: strOrNull(data.container),
    sandbox: strOrNull(data.sandbox),
    answer: null,
    closed: false,
    truncated: data.truncated === true,
  };
  const next: SessionView = {
    ...view,
    requests: { ...view.requests, [requestId]: request },
    openRequests: [...view.openRequests.filter((id) => id !== requestId), requestId],
  };
  return addItem(next, event.turn_id, { type: 'request', seq: event.seq, requestId });
}

function addAccessAnswer(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  const requestId = str(data.request_id);
  const request = view.requests[requestId];
  if (!request || request.kind !== 'access') return unknownRow(view, event);
  const answered: AccessRequestView = {
    ...request,
    answer: {
      outcome: str(data.outcome, 'rejected'),
      scope: strOrNull(data.scope),
      by: strOrNull(data.by),
      reason: strOrNull(data.reason),
    },
  };
  return {
    ...view,
    requests: { ...view.requests, [requestId]: answered },
    openRequests: view.openRequests.filter((id) => id !== requestId),
  };
}

function addAnswer(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  const requestId = str(data.request_id);
  const request = view.requests[requestId];
  if (!request) return unknownRow(view, event);
  const by = strOrNull(data.by);
  if (request.kind === 'access') return unknownRow(view, event);
  const answered: AgentRequest =
    request.kind === 'permission'
      ? { ...request, answer: { outcome: str(data.outcome, 'cancelled'), optionId: strOrNull(data.option_id), by } }
      : {
          ...request,
          answer: { action: str(data.action, 'cancel'), content: isRecord(data.content) ? data.content : null, by },
        };
  return {
    ...view,
    requests: { ...view.requests, [requestId]: answered },
    openRequests: view.openRequests.filter((id) => id !== requestId),
  };
}

/** The open requests of `turnId` (every one when null) end with no answer. An access request
 *  belongs to the sandbox, not to a turn: only `withAccess` (a close, a failure) ends it. */
function closeRequests(view: SessionView, turnId: string | null, withAccess = false): SessionView {
  const closing = view.openRequests.filter((id) => {
    const request = view.requests[id];
    if (request?.kind === 'access' && !withAccess) return false;
    return turnId === null || request?.turnId === turnId;
  });
  if (closing.length === 0) return view;
  const requests = { ...view.requests };
  for (const id of closing) requests[id] = { ...requests[id], closed: true };
  return { ...view, requests, openRequests: view.openRequests.filter((id) => !closing.includes(id)) };
}

function addStatus(view: SessionView, event: SessionEvent): SessionView {
  const state = str(event.data.state);
  const detail = strOrNull(event.data.detail);
  let next: SessionView = STATES.has(state) ? { ...view, state: state as SessionState } : view;
  if (state === 'starting') {
    // Written again before the agent was up (another login, another engine): still its first start.
    const first = view.starting === null ? view.state === null : view.starting.first && view.state === 'starting';
    next = { ...next, starting: { at: event.at, first } };
  }
  // The first start on a machine says where it runs; a resume's status does not change it.
  if (next.placement === null) {
    const placement = placementOf(event);
    if (placement) next = { ...next, placement };
  }
  if (state === 'stopped' || state === 'closed' || state === 'failed') {
    // A stopped session keeps its sandbox: its access requests stay open.
    next = closeRequests(next, null, state !== 'stopped');
    // A stop, a close or a failure says so in the timeline; the other moves show in the header.
    next = addItem(next, event.turn_id, { type: 'status', seq: event.seq, state, detail });
  }
  return next;
}

function addUsage(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  let usage = view.usage;
  if (isRecord(data.context)) {
    const used = num(data.context.used);
    const size = num(data.context.size);
    if (used !== null && size !== null) usage = { ...usage, context: { used, size } };
  }
  if (isRecord(data.cost)) {
    const amount = num(data.cost.amount);
    if (amount !== null) usage = { ...usage, cost: { amount, currency: str(data.cost.currency, 'USD') } };
  }
  let next: SessionView = usage === view.usage ? view : { ...view, usage };
  if (isRecord(data.tokens)) {
    const tokens = data.tokens as TokenUsage;
    next = updateTurn(next, event.turn_id, (turn) => ({ ...turn, tokens }));
  }
  return next;
}

function unknownRow(view: SessionView, event: SessionEvent): SessionView {
  return addItem(view, event.turn_id, {
    type: 'unknown',
    seq: event.seq,
    kind: event.kind,
    data: isRecord(event.data) ? event.data : {},
  });
}

function apply(view: SessionView, event: SessionEvent): SessionView {
  const data = event.data;
  switch (event.kind) {
    case 'status':
      return addStatus(view, event);
    case 'user_message':
      return addItem(view, event.turn_id, {
        type: 'user',
        seq: event.seq,
        text: textOfContent(data.content),
        files: linksOfContent(data.content),
        truncated: data.truncated === true,
        fromTerminal: fromTerminal(event),
      });
    case 'text':
      return addText(view, event);
    case 'tool_call':
      return addToolCall(view, event);
    case 'diff':
      return addDiff(view, event);
    case 'plan':
      return addPlan(view, event);
    case 'permission':
    case 'question':
      return addRequest(view, event);
    case 'permission_answer':
    case 'question_answer':
      return addAnswer(view, event);
    case 'access_request':
      return addAccessRequest(view, event);
    case 'access_answer':
      return addAccessAnswer(view, event);
    case 'usage':
      return addUsage(view, event);
    case 'takeover':
      return addItem(view, event.turn_id, {
        type: 'takeover',
        seq: event.seq,
        by: strOrNull(data.by),
        turnCancelled: data.turn_cancelled === true,
      });
    case 'give_back':
      return addItem(view, event.turn_id, {
        type: 'give_back',
        seq: event.seq,
        reason: str(data.reason, 'button'),
        by: strOrNull(data.by),
        import: str(data.import, 'none'),
        count: num(data.count) ?? 0,
      });
    case 'agent_settings': {
      const settings = readSettings(data);
      // As the mode: the first report is the session's own, a chip only when a value changes.
      const { seen, model, effort } = settingsChange(view.seenSettings, settings);
      const next = { ...view, settings, seenSettings: seen };
      return model || effort ? addItem(next, event.turn_id, { type: 'settings', seq: event.seq, model, effort }) : next;
    }
    case 'mode': {
      const mode = str(data.mode);
      if (!mode || mode === view.mode) return { ...view, mode: mode || view.mode };
      const next = { ...view, mode };
      // The first mode is the session's own: a chip only when it changes.
      return view.mode === null ? next : addItem(next, event.turn_id, { type: 'mode', seq: event.seq, mode });
    }
    case 'turn_start':
      return updateTurn({ ...view, worked: { ...view.worked, since: event.at } }, str(data.turn_id) || event.turn_id, (turn) => turn);
    case 'turn_end': {
      const turnId = str(data.turn_id) || event.turn_id;
      const { ms, since } = view.worked;
      const took = since === null ? 0 : Date.parse(event.at) - Date.parse(since);
      const worked = { ms: took > 0 ? ms + took : ms, since: null };
      const ended = updateTurn({ ...view, worked }, turnId, (turn) => ({
        ...turn,
        end: { seq: event.seq, stopReason: str(data.stop_reason, 'end_turn') },
      }));
      return closeRequests(ended, turnId);
    }
    case 'error':
      return addItem(view, event.turn_id, {
        type: 'error',
        seq: event.seq,
        code: str(data.code, 'error'),
        message: str(data.message),
        stderr: strOrNull(data.stderr),
        truncated: data.truncated === true,
      });
    default:
      return unknownRow(view, event);
  }
}

/** The view after `event`; the same view for an event it has already. */
export function reduceSession(view: SessionView, event: SessionEvent): SessionView {
  if (!event || typeof event.seq !== 'number' || event.seq <= view.lastSeq) return view;
  const data = isRecord(event.data) ? event.data : {};
  const next = apply(view, { ...event, turn_id: event.turn_id ?? null, data });
  return { ...next, lastSeq: event.seq };
}

export function reduceEvents(view: SessionView, events: readonly SessionEvent[]): SessionView {
  return events.reduce(reduceSession, view);
}

/** A turn's end in words. */
export function stopReasonLabel(reason: string): string {
  switch (reason) {
    case 'end_turn':
      return translate(msg('common.done'));
    case 'cancelled':
      return translate(msg('agentSessions.reasons.stopped'));
    case 'interrupted':
      return translate(msg('agentSessions.reasons.restart'));
    case 'error':
      return translate(msg('common.error'));
    case 'max_tokens':
      return translate(msg('agentSessions.reasons.maxTokens'));
    case 'max_turn_requests':
      return translate(msg('agentSessions.reasons.maxTurns'));
    case 'refusal':
      return translate(msg('agentSessions.reasons.refused'));
    default:
      return reason;
  }
}

/** Why a terminal takeover ended (a `give_back` event's `reason`), in words. */
export function giveBackReasonLabel(reason: string): string {
  switch (reason) {
    case 'button':
      return translate(msg('agentSessions.reasons.givenBack'));
    case 'tui_exit':
      return translate(msg('agentSessions.reasons.exited'));
    case 'no_browser':
      return translate(msg('agentSessions.reasons.noTab'));
    case 'engine_stop':
      return translate(msg('agentSessions.reasons.engineStopped'));
    case 'close':
      return translate(msg('agentSessions.reasons.sessionClosed'));
    case 'error':
      return translate(msg('agentSessions.reasons.terminalFailed'));
    default:
      return reason;
  }
}

/** How the last turn ended; null when none did, or when the owner worked in the terminal since. */
export function lastEnd(view: SessionView): string | null {
  for (let i = view.turns.length - 1; i >= 0; i -= 1) {
    const turn = view.turns[i];
    if (turn.end) return turn.end.stopReason;
    if (turn.id === null && turn.items.some((item) => item.type === 'give_back' && !(item.import === 'done' && item.count === 0))) return null;
  }
  return null;
}

/** The requests that wait for an answer, oldest first. */
export function openRequests(view: SessionView): AgentRequest[] {
  return view.openRequests.map((id) => view.requests[id]).filter(Boolean);
}
