/**
 * The coordinators panel's data: each person's own coordinators (one of each project, of the
 * workspace and of the organisation), their chats and threads, the requests they send, the
 * person's Master, and Settings › Coordinators of the organisation.
 *
 * The routes (`/api/work/coordinators`, `/api/work/masters`, `/api/work/settings/coordinators`)
 * take the person from the call: a coordinator is named by its place alone (`project:<id>`,
 * `workspace:<id>`, `organisation:<id>`). Another person's coordinator, Master or request is a 404.
 *
 * The live part: the workspace's change stream names the coordinators' and the Masters'
 * collections (`PANEL_COLLECTIONS`), sent only to their person, and a request also to who may
 * approve it. `panelReadsOf` says what a change asks the panel to read again.
 */
import { msg, translate } from '@/i18n/message';
import { query, type WorkClient } from './api';
import type { BoardChange } from './types';

// -- shapes ---------------------------------------------------------------------------

export type CoordinatorKind = 'project' | 'workspace' | 'organisation';

/** An agent's provider (an agent profile), model and effort; null: the agent's default. */
export interface CoordinatorRecipe {
  provider: string;
  model: string | null;
  effort: string | null;
}

export interface Coordinator {
  /** Its place: `project:<id>`, `workspace:<id>` or `organisation:<id>`. */
  key: string;
  kind: CoordinatorKind | string;
  label: string;
  enabled: boolean;
  recipe: CoordinatorRecipe;
  /** Its recipe is the default of its kind (Settings › Coordinators). */
  inherits: boolean;
  live: boolean;
  starting: boolean;
  session_id: string | null;
  resumes: boolean;
  queued: number;
  /** Why it last failed to start, or stopped. */
  error: string | null;
  unread: number;
  escalations: number;
  open_items: number;
  proposals: number;
  requests: number;
  /** Null for the organisation's. */
  workspace_id: string | null;
  project_id: number | null;
}

export interface LogEntry {
  id: number;
  /** `you`, `reply` (what the coordinator said), or what happened (waits, proposals, requests, threads). */
  kind: string;
  text: string;
  at: string;
  author: string | null;
  recipient: string | null;
  task_id: number | null;
  thread_id: number | null;
  details: Record<string, unknown>;
}

export interface CoordinatorLog {
  /** Oldest first. */
  entries: LogEntry[];
  /** Older entries remain: read them with `before` = the first entry's id. */
  more: boolean;
  /** The newest entry its person read. */
  read_up_to: number;
  unread: number;
}

export type ThreadStatus = 'open' | 'wrapped_up' | 'closed' | string;

export interface CoordinatorThread {
  id: number;
  coordinator: string;
  title: string;
  status: ThreadStatus;
  opened_at: string;
  updated_at: string;
  opener: string;
  summary: string;
  ended_at: string | null;
  project_ids: number[];
  task_ids: number[];
  unread: number;
  live: boolean;
  starting: boolean;
  session_id: string | null;
  error: string | null;
}

export interface CoordinatorRequest {
  id: number;
  /** Whose coordinator asks. */
  person: string;
  /** `steps`, `master`, ... */
  kind: string;
  reason: string;
  state: string;
  at: string;
  task_id: number | null;
  steps: string[];
  /** The steps in words. */
  says: string;
  /** The steps its person may not do, which a request approver settles. */
  needs: string[];
  coordinator: string;
  settled_at: string | null;
  outcome: string | null;
  ran: number;
  settled_by: string | null;
  /** The caller is its person. */
  yours: boolean;
  may_approve: boolean;
  may_decline: boolean;
  /** Its coordinator's workspace; null for an organisation coordinator's. */
  workspace_id: string | null;
}

export interface MasterState {
  live: boolean;
  starting: boolean;
  session_id: string | null;
  project_id: number | null;
  provider: string | null;
  model: string | null;
  effort: string | null;
  /** A Start picks its last conversation up again. */
  resumes: boolean;
  error: string | null;
  /** Its last conversation was lost: what was lost and what to do. It stays while the fresh one runs. */
  notice?: string | null;
  /** The lost agent sessions kept with their sandbox, oldest first: its person closes them. */
  kept_session_ids?: string[];
}

export interface MasterRequest {
  id: number;
  person: string;
  /** Its person's name, as the workspace names people; null for one the caller may not see. */
  person_name?: string | null;
  master: string;
  /** `{kind: 'api', method, path, body}` or `{kind: 'git', project_id, task_id, argv}`. */
  action: Record<string, unknown>;
  why: string;
  created_at: string;
  expires_at: string | null;
  state: string;
  comment: string | null;
  decided_at: string | null;
  decided_by: string | null;
  finished_at: string | null;
  status: number | null;
  code: number | null;
  error: string | null;
  has_output: boolean;
  needs: string[];
  yours: boolean;
  may_approve: boolean;
  may_decline: boolean;
}

export interface CoordinatorSettings {
  project_recipe: CoordinatorRecipe;
  workspace_recipe: CoordinatorRecipe;
  organisation_recipe: CoordinatorRecipe;
  master_recipe: CoordinatorRecipe;
  wait_timeout_minutes: number;
  idle_stop_minutes: number;
  quiet_minutes: number;
  max_open_threads: number;
  /** Where the organisation's coordinators and the Masters run. */
  home_project: number | null;
  version: number;
}

export interface NewThreadInput {
  title: string;
  text: string;
  project_ids?: number[];
  task_ids?: number[];
}

/** The last answered requests that the panel shows. */
export const ANSWERED_REQUESTS = 20;

// -- calls -------------------------------------------------------------------------------

const seg = (value: string | number) => encodeURIComponent(String(value));

/** The organisation's coordinator is read through a workspace of the organisation. */
function placeQuery(key: string, workspaceId: string, extra: Record<string, string | number | null | undefined> = {}) {
  return query({ workspace_id: isOrganisationKey(key) ? workspaceId : null, ...extra });
}

export function createCoordinatorsApi(c: WorkClient) {
  const one = (key: string) => `/coordinators/${seg(key)}`;
  const ws = (workspaceId: string) => query({ workspace_id: workspaceId });
  return {
    list: (workspaceId: string, signal?: AbortSignal) =>
      c.get<{ items: Coordinator[] }>(`/coordinators${ws(workspaceId)}`, signal),
    get: (workspaceId: string, key: string, signal?: AbortSignal) =>
      c.get<Coordinator>(`${one(key)}${placeQuery(key, workspaceId)}`, signal),
    /** On (the caller's consent that it acts for them) or off; `recipe` null: the default of its kind. */
    configure: (workspaceId: string, key: string, enabled: boolean, recipe?: CoordinatorRecipe | null) =>
      c.put<Coordinator>(`${one(key)}${placeQuery(key, workspaceId)}`, recipe ? { enabled, recipe } : { enabled }),
    log: (
      workspaceId: string,
      key: string,
      params: { threadId?: number | null; before?: number | null; limit?: number } = {},
      signal?: AbortSignal,
    ) =>
      c.get<CoordinatorLog>(
        `${one(key)}/log${placeQuery(key, workspaceId, {
          thread_id: params.threadId ?? null,
          before: params.before ?? null,
          limit: params.limit,
        })}`,
        signal,
      ),
    markRead: (workspaceId: string, key: string, upTo: number, threadId: number | null = null) =>
      c.post<CoordinatorLog>(
        `${one(key)}/read${placeQuery(key, workspaceId)}`,
        threadId === null ? { up_to: upTo } : { up_to: upTo, thread_id: threadId },
      ),
    send: (workspaceId: string, key: string, text: string, threadId: number | null = null) =>
      c.post<LogEntry>(
        `${one(key)}/messages${placeQuery(key, workspaceId)}`,
        threadId === null ? { text } : { text, thread_id: threadId },
      ),
    wake: (workspaceId: string, key: string) => c.post<Coordinator>(`${one(key)}/wake${placeQuery(key, workspaceId)}`),
    threads: (workspaceId: string, key: string, signal?: AbortSignal) =>
      c.get<{ items: CoordinatorThread[] }>(`${one(key)}/threads${placeQuery(key, workspaceId)}`, signal),
    openThread: (workspaceId: string, key: string, input: NewThreadInput) =>
      c.post<CoordinatorThread>(`${one(key)}/threads${placeQuery(key, workspaceId)}`, input),
    closeThread: (workspaceId: string, key: string, threadId: number) =>
      c.post<CoordinatorThread>(`${one(key)}/threads/${seg(threadId)}/close${placeQuery(key, workspaceId)}`),
    /** The open ones, then the last answered ones of the caller's own coordinators. */
    requests: (workspaceId: string, signal?: AbortSignal) =>
      c.get<{ items: CoordinatorRequest[] }>(
        `/coordinators/requests${query({ workspace_id: workspaceId, answered: ANSWERED_REQUESTS })}`,
        signal,
      ),
    approve: (workspaceId: string, requestId: number) =>
      c.post<CoordinatorRequest>(`/coordinators/requests/${seg(requestId)}/approve${ws(workspaceId)}`),
    decline: (workspaceId: string, requestId: number, reason?: string) =>
      c.post<CoordinatorRequest>(
        `/coordinators/requests/${seg(requestId)}/decline${ws(workspaceId)}`,
        reason ? { reason } : {},
      ),
    master: (workspaceId: string, signal?: AbortSignal) => c.get<MasterState>(`/masters${ws(workspaceId)}`, signal),
    startMaster: (workspaceId: string) => c.post<MasterState>(`/masters/start${ws(workspaceId)}`),
    newMaster: (workspaceId: string) => c.post<MasterState>(`/masters/new${ws(workspaceId)}`),
    stopMaster: (workspaceId: string) => c.post<MasterState>(`/masters/stop${ws(workspaceId)}`),
    masterRequests: (workspaceId: string, signal?: AbortSignal) =>
      c.get<{ items: MasterRequest[] }>(`/masters/requests${ws(workspaceId)}`, signal),
    approveMaster: (workspaceId: string, requestId: number, comment?: string) =>
      c.post<MasterRequest>(`/masters/requests/${seg(requestId)}/approve${ws(workspaceId)}`, comment ? { comment } : {}),
    denyMaster: (workspaceId: string, requestId: number, comment?: string) =>
      c.post<MasterRequest>(`/masters/requests/${seg(requestId)}/deny${ws(workspaceId)}`, comment ? { comment } : {}),
    masterOutput: (workspaceId: string, requestId: number, signal?: AbortSignal) =>
      c.get<{ output: string }>(`/masters/requests/${seg(requestId)}/output${ws(workspaceId)}`, signal),
    settings: (workspaceId: string, signal?: AbortSignal) =>
      c.get<CoordinatorSettings>(`/settings/coordinators${ws(workspaceId)}`, signal),
    /** Saved over `settings.version` (a 409 when they changed since). */
    saveSettings: (workspaceId: string, settings: CoordinatorSettings) =>
      c.put<CoordinatorSettings>(`/settings/coordinators${ws(workspaceId)}`, settings),
  };
}

export type CoordinatorsApi = ReturnType<typeof createCoordinatorsApi>;

// -- keys and states -------------------------------------------------------------------------

export function isOrganisationKey(key: string): boolean {
  return key.startsWith('organisation:');
}

const KIND_ORDER: Record<string, number> = { organisation: 0, workspace: 1, project: 2 };

/** The organisation's first, the workspace's, then the projects' by name. */
export function sortCoordinators(items: readonly Coordinator[]): Coordinator[] {
  return [...items].sort(
    (a, b) =>
      (KIND_ORDER[a.kind] ?? 3) - (KIND_ORDER[b.kind] ?? 3) ||
      a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }) ||
      a.key.localeCompare(b.key),
  );
}

/**
 * A coordinator's name for its person: its project's name, "This Business workspace", or the
 * service's label (the organisation's). The service's label names the workspace by its id.
 */
export function coordinatorTitle(c: Pick<Coordinator, 'kind' | 'label' | 'project_id'>, projectNames: ReadonlyMap<number, string>): string {
  if (c.kind === 'project' && c.project_id !== null) return projectNames.get(c.project_id) ?? c.label;
  if (c.kind === 'workspace') return translate(msg('work.coordinators.place.workspace'));
  return c.label;
}

/**
 * Which coordinator asks, for a person: "Alpha" (a project of this Business workspace), "This
 * Business workspace", "The organisation", else the key the service gives.
 */
export function requestPlace(
  request: Pick<CoordinatorRequest, 'coordinator' | 'workspace_id'>,
  workspaceId: string,
  projectNames: ReadonlyMap<number, string>,
): string {
  const [kind, id] = request.coordinator.split(':');
  if (kind === 'organisation') return translate(msg('work.coordinators.place.organisation'));
  if (request.workspace_id !== workspaceId) return request.coordinator;
  if (kind === 'workspace') return translate(msg('work.coordinators.place.workspace'));
  if (kind === 'project') return projectNames.get(Number(id)) ?? translate(msg('work.coordinators.place.project', { id }));
  return request.coordinator;
}

/** The agent profile a recipe's provider names: `providers` maps an agent provider (`claude`) to its profile. */
export function profileOf(provider: string, providers: Readonly<Record<string, string>> | undefined): string {
  return providers?.[provider] ?? provider;
}

export function kindLabel(kind: string): string {
  if (kind === 'organisation') return translate(msg('work.coordinators.kind.organisation'));
  if (kind === 'workspace') return translate(msg('work.coordinators.kind.workspace'));
  if (kind === 'project') return translate(msg('work.coordinators.kind.project'));
  return kind;
}

export type CoordinatorStateKind = 'off' | 'live' | 'starting' | 'refused' | 'asleep';

export interface CoordinatorStateView {
  state: CoordinatorStateKind;
  label: string;
  /** Why it is refused (or why it last stopped), in the service's words. */
  reason: string | null;
}

/** Off, with a conversation it resumes: its agent session stays open, idle, and acts no more. */
export const OFF_IDLE =
  msg('work.coordinators.offIdle');

/**
 * What a coordinator (or a thread's agent) is now: off (saying so when its last session stays
 * open, idle); live (its agent session runs); starting; refused (on, but its last start failed
 * or it was stopped, with the reason); asleep (on, no session: it starts when something wakes it).
 */
export function coordinatorState(
  c: Pick<Coordinator, 'enabled' | 'live' | 'starting' | 'error'> & Partial<Pick<Coordinator, 'resumes'>>,
): CoordinatorStateView {
  if (!c.enabled) return { state: 'off', label: translate(msg('common.off')), reason: c.resumes ? translate(OFF_IDLE) : null };
  if (c.live) return { state: 'live', label: translate(msg('work.coordinators.state.live')), reason: null };
  if (c.starting) return { state: 'starting', label: translate(msg('work.coordinators.state.starting')), reason: null };
  if (c.error) return { state: 'refused', label: translate(msg('work.coordinators.state.refused')), reason: c.error };
  return { state: 'asleep', label: translate(msg('work.coordinators.state.asleep')), reason: null };
}

export function masterState(m: MasterState | null): CoordinatorStateView {
  if (!m) return { state: 'off', label: translate(msg('common.off')), reason: null };
  if (m.live) return { state: 'live', label: translate(msg('work.coordinators.state.live')), reason: null };
  if (m.starting) return { state: 'starting', label: translate(msg('work.coordinators.state.starting')), reason: null };
  if (m.error) return { state: 'refused', label: translate(msg('work.coordinators.state.refused')), reason: m.error };
  return { state: 'off', label: translate(msg('work.coordinators.state.stopped')), reason: null };
}

/** A thread that has ended reads as a log: it takes no message. */
export function threadEnded(thread: Pick<CoordinatorThread, 'status'>): boolean {
  return thread.status !== 'open';
}

// -- the chat -----------------------------------------------------------------------------------

/** `older` before `newer`, each entry once (by id), oldest first. */
export function mergeEntries(older: readonly LogEntry[], newer: readonly LogEntry[]): LogEntry[] {
  const byId = new Map<number, LogEntry>();
  for (const entry of older) byId.set(entry.id, entry);
  for (const entry of newer) byId.set(entry.id, entry);
  return [...byId.values()].sort((a, b) => a.id - b.id);
}

/** The id of the first entry after the read mark that its person did not write (the "New" line goes above it), or null. */
export function firstUnread(entries: readonly LogEntry[], readUpTo: number): number | null {
  // The person's own words are never news to them.
  const found = entries.find((entry) => entry.id > readUpTo && entry.kind !== 'you');
  return found ? found.id : null;
}

/** The newest entry's id, or 0. */
export function newestEntry(entries: readonly LogEntry[]): number {
  return entries.reduce((max, entry) => Math.max(max, entry.id), 0);
}

/** The agent session that a `lost` entry says was kept with its sandbox, for its person to close; else null. */
export function keptSession(entry: LogEntry): string | null {
  const lost = entry.kind === 'lost' ? (entry.details.lost as { session_id?: string; replaced?: boolean } | undefined) : undefined;
  return lost && lost.replaced === false && lost.session_id ? lost.session_id : null;
}

/** Who wrote an entry, as the chat shows it. */
export function entryAuthor(entry: LogEntry): string {
  if (entry.kind === 'you') return translate(msg('work.author.you'));
  if (entry.kind === 'reply') return translate(msg('work.coordinators.author.coordinator'));
  if (entry.kind === 'lost') return translate(msg('work.coordinators.author.lost'));
  return entry.kind.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
}

// -- the live part ---------------------------------------------------------------------------

/** The collections of a person's coordinators: their switches, sessions, chats, threads, proposals. */
export const COORDINATOR_COLLECTIONS: ReadonlySet<string> = new Set([
  'coordinator_configs',
  'coordinator_sessions',
  'coordinator_log',
  'coordinator_log_reads',
  'coordinator_threads',
  'coordinator_proposals',
]);
export const COORDINATOR_REQUESTS = 'coordinator_requests';
export const MASTER_SESSIONS = 'master_sessions';
export const MASTER_REQUESTS = 'master_requests';

export const PANEL_COLLECTIONS: ReadonlySet<string> = new Set([
  ...COORDINATOR_COLLECTIONS,
  COORDINATOR_REQUESTS,
  MASTER_SESSIONS,
  MASTER_REQUESTS,
]);

/** What a change asks the panel to read again. */
export interface PanelReads {
  /** The coordinators list (switches, states, counts). */
  coordinators: boolean;
  /** The open chat or thread (its log), and the threads. */
  chat: boolean;
  requests: boolean;
  master: boolean;
  masterRequests: boolean;
}

const NOTHING: PanelReads = { coordinators: false, chat: false, requests: false, master: false, masterRequests: false };

export function panelReadsOf(change: BoardChange): PanelReads {
  const reads = { ...NOTHING };
  // An organisation's change too large to name its documents: anything of the person may have changed.
  if (change.all && change.organisation) {
    return { coordinators: true, chat: true, requests: true, master: true, masterRequests: true };
  }
  for (const document of change.documents) {
    const collection = document.collection;
    if (COORDINATOR_COLLECTIONS.has(collection)) {
      reads.coordinators = true;
      if (collection !== 'coordinator_configs') reads.chat = true;
    } else if (collection === COORDINATOR_REQUESTS) {
      reads.requests = true;
      reads.coordinators = true; // its counts
    } else if (collection === MASTER_SESSIONS) {
      reads.master = true;
    } else if (collection === MASTER_REQUESTS) {
      reads.masterRequests = true;
    }
  }
  return reads;
}

export function anyRead(reads: PanelReads): boolean {
  return reads.coordinators || reads.chat || reads.requests || reads.master || reads.masterRequests;
}

// -- the URL ------------------------------------------------------------------------------------

export type PanelTab = 'mine' | 'approvals' | 'master' | 'settings';

export interface PanelQuery {
  tab: PanelTab;
  /** The coordinator open (its key). */
  coordinator: string | null;
  /** The thread open in it. */
  thread: number | null;
  /** A request a "Needs you" item names (`?request=<id>`). */
  request: number | null;
  /** A Master's request a "Needs you" item names (`?master-request=<id>`). */
  masterRequest: number | null;
}

const ID = /^[1-9][0-9]{0,15}$/;
const TABS: readonly PanelTab[] = ['mine', 'approvals', 'master', 'settings'];

function idOf(value: string | null): number | null {
  return value && ID.test(value) ? Number(value) : null;
}

/** The panel's query. A "Needs you" link opens the requests (`request`) or the Master (`master-request`). */
export function parsePanelQuery(search: URLSearchParams | string | null | undefined): PanelQuery {
  const params = typeof search === 'string' || !search ? new URLSearchParams(search ?? '') : search;
  const request = idOf(params.get('request'));
  const masterRequest = idOf(params.get('master-request'));
  const asked = params.get('tab');
  let tab: PanelTab = TABS.includes(asked as PanelTab) ? (asked as PanelTab) : 'mine';
  if (!asked && request !== null) tab = 'approvals';
  if (!asked && masterRequest !== null) tab = 'master';
  const coordinator = params.get('coordinator');
  return {
    tab,
    coordinator: coordinator && /^(project|workspace|organisation):[^/?#\s]{1,200}$/.test(coordinator) ? coordinator : null,
    thread: idOf(params.get('thread')),
    request,
    masterRequest,
  };
}

export function panelQueryString(q: Partial<PanelQuery>): string {
  const params = new URLSearchParams();
  if (q.tab && q.tab !== 'mine') params.set('tab', q.tab);
  if (q.coordinator) params.set('coordinator', q.coordinator);
  if (q.thread) params.set('thread', String(q.thread));
  if (q.request) params.set('request', String(q.request));
  if (q.masterRequest) params.set('master-request', String(q.masterRequest));
  return params.toString();
}

// -- requests ------------------------------------------------------------------------------------

/** The requests where the caller is an approver, not the person: "Approvals for me". */
export function approvalsForMe(items: readonly CoordinatorRequest[]): CoordinatorRequest[] {
  return items.filter((r) => !r.yours && requestOpen(r) && (r.may_approve || r.may_decline));
}

/** The open requests of the caller's own coordinators. */
export function myRequests(items: readonly CoordinatorRequest[]): CoordinatorRequest[] {
  return items.filter((r) => r.yours && requestOpen(r));
}

export const requestOpen = (request: Pick<CoordinatorRequest, 'state'>): boolean => request.state === 'open';

/** The requests of the caller's own coordinators that have an answer, the last one first. */
export function answeredRequests(items: readonly CoordinatorRequest[]): CoordinatorRequest[] {
  return items
    .filter((r) => r.yours && !requestOpen(r))
    .sort((a, b) => (b.settled_at ?? '').localeCompare(a.settled_at ?? '') || b.id - a.id);
}

/** A character as its code: `\\u202e`, or `\\u{e0061}` past four digits. */
const charCode = (char: string) => {
  const hex = char.codePointAt(0)!.toString(16);
  return hex.length > 4 ? `\\u{${hex}}` : `\\u${hex.padStart(4, '0')}`;
};

/** What a browser draws as nothing, or that turns the text: controls, direction marks, fillers, selectors, tags. */
const UNSEEN = /[\p{C}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}]/gu;

/**
 * A body or a command as it is, with no character that hides or reorders a part of it: such a
 * character shows as its code. Line breaks and tabs stay.
 */
export function inPlainSight(text: string): string {
  return text.replace(UNSEEN, (char) => (char === '\n' || char === '\t' ? char : charCode(char)));
}

/** `inPlainSight` for what is one line: a line break, a tab or a space shows as its code too, so no part reads as a next line. */
const inOneLine = (text: string) => inPlainSight(text).replace(/\s/g, charCode);

/** An argument of a command: in quotes when it would read as more than one, or as none. */
const argument = (arg: string) => (/^[\w@%+=:,./~^{}-]+$/.test(arg) ? arg : JSON.stringify(arg));

/** The body that a write request of the Master sends with its call; empty when it sends none. */
export function masterBody({ kind, body }: Record<string, unknown>): string {
  if (kind !== 'api' || body === null || body === undefined) return '';
  return inPlainSight(typeof body === 'string' ? body : JSON.stringify(body, null, 2));
}

/** What a Master's write request does, in one line: `POST /api/work/...` or `git <argv>`. */
export function masterAction(action: Record<string, unknown>): string {
  if (action.kind === 'api') {
    const method = typeof action.method === 'string' ? action.method : '';
    const path = typeof action.path === 'string' ? action.path : '';
    return `${inOneLine(method)} ${inOneLine(path)}`.trim();
  }
  if (action.kind === 'git') {
    const argv = Array.isArray(action.argv) ? action.argv.map((arg) => argument(String(arg))) : [];
    return inPlainSight(['git', ...argv].join(' '));
  }
  return inOneLine(String(action.kind ?? 'action'));
}

// -- Settings › Coordinators -----------------------------------------------------------------

/** The bounds of the numbers (the coordinators domain's: a 422 outside them). */
export const SETTINGS_BOUNDS = {
  wait_timeout_minutes: { min: 1, max: 24 * 60 },
  idle_stop_minutes: { min: 1, max: 24 * 60 },
  quiet_minutes: { min: 0, max: 24 * 60 },
  max_open_threads: { min: 1, max: 50 },
} as const;

/** The longest message and thread title the routes take. */
export const MAX_MESSAGE = 7_500;
export const MAX_THREAD_TITLE = 120;
export const MAX_REASON = 4_000;

export type SettingsNumber = keyof typeof SETTINGS_BOUNDS;

/** What is wrong with each number of a draft, in words; empty when it may be saved. */
export function settingsErrors(draft: CoordinatorSettings): Partial<Record<SettingsNumber | 'home_project', string>> {
  const errors: Partial<Record<SettingsNumber | 'home_project', string>> = {};
  for (const name of Object.keys(SETTINGS_BOUNDS) as SettingsNumber[]) {
    const { min, max } = SETTINGS_BOUNDS[name];
    const value = draft[name];
    if (!Number.isInteger(value) || value < min || value > max) errors[name] = translate(msg('work.coordinators.settings.wholeNumber', { min, max }));
  }
  if (draft.home_project !== null && (!Number.isInteger(draft.home_project) || draft.home_project < 1)) {
    errors.home_project = translate(msg('work.coordinators.settings.chooseProject'));
  }
  return errors;
}
