/**
 * Typed calls to the agent session routes. A refusal becomes an `AgentSessionApiError`
 * whose `kind` the page acts on (a 409 `TURN_RUNNING` reads the session again, a 503
 * `CAPACITY` says that no agent slot is free, ...).
 */
import { msg, translate, type Message } from '@/i18n/message';
import type {
  AgentProfile,
  AgentSession,
  AnswerInput,
  BranchItem,
  ContentBlock,
  PullItem,
  RepoItem,
  ResourceLink,
  SessionEvent,
  SessionPage,
  SessionState,
  StartInput,
} from './types';
import type { AccessAnswerInput, AccessRequestRecord, SessionAccessRights } from './sandbox-policy';
import type { Machine, MachinePage } from '@/lib/machines';

export const AGENT_SESSIONS_API = '/api/agent-sessions';

export type AgentSessionErrorKind =
  | 'not_found'
  | 'forbidden'
  | 'turn_running'
  | 'request_not_open'
  | 'conflict'
  | 'invalid'
  | 'too_big'
  | 'capacity'
  | 'unavailable'
  | 'other';

export class AgentSessionApiError extends Error {
  readonly kind: AgentSessionErrorKind;
  readonly status: number;
  /** The service's code (`TURN_RUNNING`, `MODEL_NOT_OFFERED`, ...), when it gave one. */
  readonly code: string | null;
  /** The body field a 422 names, when it names one. */
  readonly field: string | null;

  constructor(kind: AgentSessionErrorKind, status: number, message: string, code: string | null = null, field: string | null = null) {
    super(message);
    this.name = 'AgentSessionApiError';
    this.kind = kind;
    this.status = status;
    this.code = code;
    this.field = field;
  }
}

export function isApiError(error: unknown, kind?: AgentSessionErrorKind): error is AgentSessionApiError {
  return error instanceof AgentSessionApiError && (kind === undefined || error.kind === kind);
}

/** The kind of a refusal, from its status and the service's code. */
export function errorKind(status: number, code: string | null): AgentSessionErrorKind {
  if (status === 404) return 'not_found';
  if (status === 403) return 'forbidden';
  if (status === 409 && code === 'TURN_RUNNING') return 'turn_running';
  if (status === 409 && code === 'REQUEST_NOT_OPEN') return 'request_not_open';
  if (status === 409) return 'conflict';
  if (status === 422) return 'invalid';
  if (status === 413) return 'too_big';
  if (status === 503 && code === 'CAPACITY') return 'capacity';
  if (status === 503) return 'unavailable';
  return 'other';
}

const FALLBACK_MESSAGE: Partial<Record<AgentSessionErrorKind, Message>> = {
  not_found: msg('agentSessions.errors.notFound'),
  forbidden: msg('agentSessions.errors.forbidden'),
  too_big: msg('agentSessions.errors.tooBig'),
  capacity: msg('agentSessions.errors.capacity'),
  unavailable: msg('agentSessions.errors.unavailable'),
};

/** The page's words for a refusal the service gave no words for. */
function fallbackMessage(kind: AgentSessionErrorKind): string | undefined {
  const message = FALLBACK_MESSAGE[kind];
  return message && translate(message);
}

/** The error of a refused answer: `{detail: {code, message}}`, `{detail: "..."}` or FastAPI's 422 list. */
export function errorFromBody(status: number, body: unknown): AgentSessionApiError {
  let code: string | null = null;
  let message = '';
  let field: string | null = null;
  const detail = body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined;
  if (typeof detail === 'string') {
    message = detail;
  } else if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown; loc?: unknown };
    message = typeof first.msg === 'string' ? first.msg : '';
    if (Array.isArray(first.loc)) {
      // ["body", "prompt", "str"]: the field is the first part after the location; the
      // parts after it name a type of a union, or an index.
      const part = first.loc.filter((p) => p !== 'body' && p !== 'query' && p !== 'path')[0];
      field = part === undefined ? null : String(part);
    }
  } else if (detail && typeof detail === 'object') {
    const value = detail as { code?: unknown; message?: unknown };
    code = typeof value.code === 'string' ? value.code : null;
    message = typeof value.message === 'string' ? value.message : '';
  }
  const kind = errorKind(status, code);
  if (kind === 'capacity') message = fallbackMessage('capacity') ?? message;
  return new AgentSessionApiError(kind, status, message || fallbackMessage(kind) || `HTTP ${status}`, code, field);
}

export type FetchFn = (url: string, init?: RequestInit) => Promise<Response>;

function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== '') search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

const id = (value: string) => encodeURIComponent(value);

export function createAgentSessionsApi(fetchFn: FetchFn) {
  async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    // A form sets its own multipart type, with its boundary.
    if (init.body !== undefined && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json');
    const res = await fetchFn(url, { ...init, headers });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      throw errorFromBody(res.status, body);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }
  const post = <T>(url: string, body?: unknown, signal?: AbortSignal) =>
    call<T>(url, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body), signal });

  return {
    /** The caller's own sessions; `repository` and `branch` keep those started on them. */
    list: (params: {
      workspaceId: string;
      state?: SessionState;
      repository?: string;
      branch?: string;
      cursor?: string | null;
      limit?: number;
      signal?: AbortSignal;
    }) =>
      call<SessionPage>(
        `${AGENT_SESSIONS_API}${query({
          workspace_id: params.workspaceId,
          state: params.state,
          repository: params.repository,
          branch: params.branch,
          cursor: params.cursor,
          limit: params.limit,
        })}`,
        { signal: params.signal },
      ),
    get: (sessionId: string, signal?: AbortSignal) => call<AgentSession>(`${AGENT_SESSIONS_API}/${id(sessionId)}`, { signal }),
    start: (input: StartInput) => post<AgentSession>(AGENT_SESSIONS_API, input),
    prompt: (sessionId: string, content: string | ContentBlock[]) =>
      post<{ turn_id: string }>(`${AGENT_SESSIONS_API}/${id(sessionId)}/prompt`, { content }),
    /** Write one file into the session's sandbox; its link, for a next prompt. */
    addFile: (sessionId: string, file: File, signal?: AbortSignal) => {
      const form = new FormData();
      form.append('file', file, file.name);
      return call<ResourceLink>(`${AGENT_SESSIONS_API}/${id(sessionId)}/files`, { method: 'POST', body: form, signal });
    },
    answer: (sessionId: string, requestId: string, answer: AnswerInput) =>
      post<void>(`${AGENT_SESSIONS_API}/${id(sessionId)}/answers/${id(requestId)}`, answer),
    /** What the caller may answer of the session's access requests. */
    accessRights: (sessionId: string, signal?: AbortSignal) =>
      call<SessionAccessRights>(`${AGENT_SESSIONS_API}/${id(sessionId)}/access-rights`, { signal }),
    /** Approve (in the sandbox, or in the workspace) or reject an access request of the session. */
    answerAccess: (workspaceId: string, requestId: string, input: AccessAnswerInput) =>
      post<AccessRequestRecord>(
        `${AGENT_SESSIONS_API}/access-requests/${id(requestId)}/answer${query({ workspace_id: workspaceId })}`,
        input,
      ),
    cancel: (sessionId: string) => post<{ cancelled: boolean }>(`${AGENT_SESSIONS_API}/${id(sessionId)}/cancel`),
    /** `credential`: `organisation` or one of the caller's login ids (none: the session's own, else their order). */
    resume: (sessionId: string, credential?: string) =>
      post<{ state: SessionState }>(
        `${AGENT_SESSIONS_API}/${id(sessionId)}/resume`,
        credential === undefined ? undefined : { credential },
      ),
    close: (sessionId: string) => post<AgentSession>(`${AGENT_SESSIONS_API}/${id(sessionId)}/close`),
    /** Run the agent's own TUI in place of the agent. During a turn only with `cancelTurn` (else `turn_running`). */
    takeOver: (sessionId: string, cancelTurn = false) =>
      post<AgentSession>(`${AGENT_SESSIONS_API}/${id(sessionId)}/takeover`, { cancel_turn: cancelTurn }),
    /** Stop the TUI and start the agent again; the TUI's turns come as events (`source: "terminal"`). */
    giveBack: (sessionId: string) => post<AgentSession>(`${AGENT_SESSIONS_API}/${id(sessionId)}/give-back`),
    events: (sessionId: string, afterSeq = 0, limit = 100, signal?: AbortSignal) =>
      call<{ items: SessionEvent[] }>(
        `${AGENT_SESSIONS_API}/${id(sessionId)}/events${query({ after_seq: afterSeq, limit })}`,
        { signal },
      ),
    profiles: (workspaceId: string, signal?: AbortSignal) =>
      call<{ items: AgentProfile[] }>(`${AGENT_SESSIONS_API}/profiles${query({ workspace_id: workspaceId })}`, { signal }),
    /** Whether the workspace's organization allows direct mode on enrolled machines. */
    directMode: (workspaceId: string, signal?: AbortSignal) =>
      call<{ organisation_allows: boolean }>(`${AGENT_SESSIONS_API}/direct-mode${query({ workspace_id: workspaceId })}`, { signal }),
    /** The caller's enrolled machines (`GET /api/machines`, every page). */
    machines: async (signal?: AbortSignal): Promise<Machine[]> => {
      const items: Machine[] = [];
      let cursor: string | null = null;
      do {
        const page: MachinePage = await call<MachinePage>(`/api/machines${query({ limit: 200, cursor })}`, { signal });
        items.push(...page.items);
        cursor = page.cursor;
      } while (cursor);
      return items;
    },
    /** One of the caller's machines (`GET /api/machines/{id}`): its name, for the session page. */
    machine: (machineId: string, signal?: AbortSignal) =>
      call<Machine>(`/api/machines/${encodeURIComponent(machineId)}`, { signal }),
    repos: (workspaceId: string, signal?: AbortSignal) =>
      call<RepoItem[]>(`/api/coding-environments/repos${query({ workspace_id: workspaceId })}`, { signal }),
    branches: (workspaceId: string, repoId: string, signal?: AbortSignal) =>
      call<BranchItem[]>(`/api/coding-environments/branches${query({ workspace_id: workspaceId, repo_id: repoId })}`, { signal }),
    /** The repository's pull requests, open and closed. */
    pulls: (workspaceId: string, repoId: string, signal?: AbortSignal) =>
      call<PullItem[]>(`/api/code-review/proposals${query({ workspace_id: workspaceId, repo_id: repoId, state: 'all' })}`, { signal }),
  };
}

export type AgentSessionsApi = ReturnType<typeof createAgentSessionsApi>;
