/**
 * Typed calls to the work routes (`/api/work`). A refusal becomes a `WorkApiError` whose
 * `kind` the page acts on:
 *
 * - `not_found` (404): no such resource, or the caller may not see it, or the feature is off;
 * - `forbidden` (403): the caller may not do this; show a notice or a toast, never a broken page;
 * - `conflict` (409): it changed since it was read; `version` is the stored one (and a task's
 *   `edits`): read it again. Code `BUSY`: a schedule's run now while the task of its last run
 *   (`taskId`) is open;
 * - `invalid` (422): the work rules refuse it, or a body of the wrong shape (`field` names it,
 *   when the route knows it);
 * - `too_large` (413), `capacity` (429, or 503 `CAPACITY`), `unavailable` (503: retry after
 *   `retryAfter` seconds), `unknown` (504: read the resource before a retry), `other`.
 *
 * Later pages of the Work section add their calls with `createWorkClient` (its `get`, `post`,
 * `patch`, `put`, `del`), so they share the errors.
 */
import { msg, translate, type Message } from '@/i18n/message';
import type {
  Board,
  KeptSandbox,
  Landing,
  NewProjectInput,
  NewScheduleInput,
  NewTaskInput,
  Note,
  Project,
  ProjectChanges,
  ProjectList,
  RepositoryBranches,
  RepositoryList,
  Round,
  Run,
  Schedule,
  ScheduleChanges,
  ScheduleFile,
  ScheduleList,
  SendBackInput,
  SentBack,
  Task,
  TaskChanges,
  TaskDetail,
  TaskDiff,
  TaskEvent,
  TaskFile,
  TakeOver,
  TaskLandingState,
  TaskLink,
  Workflow,
  WorkflowDefinition,
  WorkflowList,
  WorkflowOptions,
} from './types';

export const WORK_API = '/api/work';

export type WorkErrorKind =
  | 'not_found'
  | 'forbidden'
  | 'conflict'
  | 'invalid'
  | 'too_large'
  | 'capacity'
  | 'unavailable'
  | 'unknown'
  | 'other';

export class WorkApiError extends Error {
  readonly kind: WorkErrorKind;
  readonly status: number;
  /** The service's code (`CONFLICT`, `INVALID`, `UNAVAILABLE`, ...), when it gave one. */
  readonly code: string | null;
  /** A 409: the stored version, when the caller may read it. */
  readonly version: number | null;
  /** A 409 on a task: the stored edit count of each text field. */
  readonly edits: Record<string, number> | null;
  /** A 422: the request's field it names (a body of the wrong shape, or a field the route knows). */
  readonly field: string | null;
  /** A 422 of the work rules: the element it names (a column, an agent, an edge), when it names one. */
  readonly element: string | null;
  /** A 409 `BUSY`: the open task of the schedule's last run. */
  readonly taskId: number | null;
  /** A 503: the seconds to wait before a retry. */
  readonly retryAfter: number | null;

  constructor(
    kind: WorkErrorKind,
    status: number,
    message: string,
    extra: {
      code?: string | null;
      version?: number | null;
      edits?: Record<string, number> | null;
      field?: string | null;
      element?: string | null;
      taskId?: number | null;
      retryAfter?: number | null;
    } = {},
  ) {
    super(message);
    this.name = 'WorkApiError';
    this.kind = kind;
    this.status = status;
    this.code = extra.code ?? null;
    this.version = extra.version ?? null;
    this.edits = extra.edits ?? null;
    this.field = extra.field ?? null;
    this.element = extra.element ?? null;
    this.taskId = extra.taskId ?? null;
    this.retryAfter = extra.retryAfter ?? null;
  }
}

export function isWorkError(error: unknown, kind?: WorkErrorKind): error is WorkApiError {
  return error instanceof WorkApiError && (kind === undefined || error.kind === kind);
}

/** The kind of a refusal, from its status and the service's code. */
export function errorKind(status: number, code: string | null): WorkErrorKind {
  if (status === 404) return 'not_found';
  if (status === 403) return 'forbidden';
  if (status === 409) return 'conflict';
  if (status === 413) return 'too_large';
  if (status === 422) return 'invalid';
  if (status === 429 || (status === 503 && code === 'CAPACITY')) return 'capacity';
  if (status === 503) return 'unavailable';
  if (status === 504) return 'unknown';
  return 'other';
}

const FALLBACK_MESSAGE: Partial<Record<WorkErrorKind, Message>> = {
  not_found: msg('work.errors.notFound'),
  forbidden: msg('work.errors.forbidden'),
  conflict: msg('work.errors.conflict'),
  too_large: msg('work.errors.tooLarge'),
  capacity: msg('work.errors.capacity'),
  unavailable: msg('work.errors.unavailable'),
  unknown: msg('work.errors.unknown'),
};

function numberOr(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function editsOf(value: unknown): Record<string, number> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const found: Record<string, number> = {};
  for (const [key, count] of Object.entries(value as Record<string, unknown>)) {
    if (typeof count === 'number') found[key] = count;
  }
  return found;
}

/**
 * The error of a refused answer: `{detail: {code, message, version?, edits?, field?, element?, task_id?}}`,
 * `{detail: "..."}` or FastAPI's 422 list (`[{loc, msg}]`).
 */
export function errorFromBody(status: number, body: unknown, retryAfter: string | null = null): WorkApiError {
  let code: string | null = null;
  let message = '';
  let field: string | null = null;
  let element: string | null = null;
  let taskId: number | null = null;
  let version: number | null = null;
  let edits: Record<string, number> | null = null;
  const detail = body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined;
  if (typeof detail === 'string') {
    message = detail;
  } else if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown; loc?: unknown };
    message = typeof first.msg === 'string' ? first.msg : '';
    if (Array.isArray(first.loc)) {
      const part = first.loc.filter((p) => p !== 'body' && p !== 'query' && p !== 'path')[0];
      field = part === undefined ? null : String(part);
    }
  } else if (detail && typeof detail === 'object') {
    const value = detail as Record<string, unknown>;
    code = typeof value.code === 'string' ? value.code : null;
    message = typeof value.message === 'string' ? value.message : '';
    version = numberOr(value.version);
    edits = editsOf(value.edits);
    element = typeof value.element === 'string' ? value.element : null;
    field = typeof value.field === 'string' ? value.field : null;
    taskId = numberOr(value.task_id);
  }
  const kind = errorKind(status, code);
  const fallback = FALLBACK_MESSAGE[kind];
  const seconds = retryAfter !== null && /^\d+$/.test(retryAfter.trim()) ? Number(retryAfter.trim()) : null;
  return new WorkApiError(kind, status, message || (fallback && translate(fallback)) || `HTTP ${status}`, {
    code,
    version,
    edits,
    field,
    element,
    taskId,
    retryAfter: kind === 'unavailable' ? seconds : null,
  });
}

/** Words for a person, from a refusal (a toast, a notice). */
export function errorMessage(error: unknown): string {
  if (error instanceof WorkApiError) return error.message;
  if (error instanceof Error && error.name === 'AbortError') return translate(msg('work.errors.cancelled'));
  return translate(msg('work.errors.offline'));
}

/** A board read that names tasks (`taskIds`) names this many at most (the route's limit). */
export const MAX_BOARD_TASK_IDS = 100;

export type FetchFn = (url: string, init?: RequestInit) => Promise<Response>;

type QueryValue = string | number | boolean | null | undefined;

export function query(params: Record<string, QueryValue>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== '') search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

const seg = (value: string | number) => encodeURIComponent(String(value));

/** The low-level calls: JSON in and out, a refusal as a `WorkApiError`. */
export function createWorkClient(fetchFn: FetchFn) {
  async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    if (init.body !== undefined && typeof init.body === 'string') headers.set('Content-Type', 'application/json');
    const res = await fetchFn(`${WORK_API}${path}`, { ...init, headers });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      throw errorFromBody(res.status, body, res.headers?.get?.('Retry-After') ?? null);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }
  const json = (body: unknown) => (body === undefined ? undefined : JSON.stringify(body));
  return {
    get: <T>(path: string, signal?: AbortSignal) => call<T>(path, { signal, cache: 'no-store' }),
    post: <T>(path: string, body?: unknown, signal?: AbortSignal) =>
      call<T>(path, { method: 'POST', body: json(body), signal }),
    patch: <T>(path: string, body: unknown, signal?: AbortSignal) =>
      call<T>(path, { method: 'PATCH', body: json(body), signal }),
    put: <T>(path: string, body: unknown, signal?: AbortSignal) =>
      call<T>(path, { method: 'PUT', body: json(body), signal }),
    del: <T = void>(path: string, signal?: AbortSignal) => call<T>(path, { method: 'DELETE', signal }),
    /** A raw body (a file's bytes), its type in `Content-Type`. */
    upload: <T>(path: string, body: Blob, contentType: string, signal?: AbortSignal) =>
      call<T>(path, { method: 'POST', body, headers: { 'Content-Type': contentType || 'application/octet-stream' }, signal }),
  };
}

export type WorkClient = ReturnType<typeof createWorkClient>;

export function createWorkApi(fetchFn: FetchFn) {
  const c = createWorkClient(fetchFn);
  const ws = (workspaceId: string) => `/workspaces/${seg(workspaceId)}`;
  const task = (taskId: number) => `/tasks/${seg(taskId)}`;
  const schedule = (scheduleId: number) => `/schedules/${seg(scheduleId)}`;
  return {
    client: c,
    // projects
    projects: (workspaceId: string, signal?: AbortSignal) => c.get<ProjectList>(`${ws(workspaceId)}/projects`, signal),
    createProject: (workspaceId: string, input: NewProjectInput) => c.post<Project>(`${ws(workspaceId)}/projects`, input),
    project: (projectId: number, signal?: AbortSignal) => c.get<Project>(`/projects/${seg(projectId)}`, signal),
    updateProject: (projectId: number, changes: ProjectChanges) => c.patch<Project>(`/projects/${seg(projectId)}`, changes),
    deleteProject: (projectId: number) => c.del(`/projects/${seg(projectId)}`),
    /** The repositories a project of the workspace may name, the workspace's own first. */
    repositories: (workspaceId: string, signal?: AbortSignal) =>
      c.get<RepositoryList>(`${ws(workspaceId)}/repositories`, signal),
    /** A repository's branches; `not_found`: the caller may not read it, or it is gone. */
    repositoryBranches: (workspaceId: string, repository: string, signal?: AbortSignal) =>
      c.get<RepositoryBranches>(`${ws(workspaceId)}/repositories/branches${query({ repository })}`, signal),
    createTask: (projectId: number, input: NewTaskInput) => c.post<Task>(`/projects/${seg(projectId)}/tasks`, input),
    // the board
    board: (
      workspaceId: string,
      params: {
        projectId?: number | null;
        stage?: string | null;
        archived?: boolean;
        /** Only these tasks (at most `MAX_BOARD_TASK_IDS`), not the whole projects: cards read again after a change. */
        taskIds?: readonly number[];
      } = {},
      signal?: AbortSignal,
    ) => {
      const search = query({ project_id: params.projectId, stage: params.stage, archived: params.archived || undefined });
      const named = (params.taskIds ?? []).map((id) => `task_id=${seg(id)}`).join('&');
      const tail = named ? (search ? `${search}&${named}` : `?${named}`) : search;
      return c.get<Board>(`${ws(workspaceId)}/board${tail}`, signal);
    },
    // a task
    task: (taskId: number, signal?: AbortSignal) => c.get<TaskDetail>(task(taskId), signal),
    updateTask: (taskId: number, changes: TaskChanges) => c.patch<Task>(task(taskId), changes),
    deleteTask: (taskId: number) => c.del(task(taskId)),
    moveTask: (taskId: number, stage: string, before: number | null = null) =>
      c.post<Task>(`${task(taskId)}/move`, before === null ? { stage } : { stage, before }),
    approveStage: (taskId: number, stage?: string) =>
      c.post<Task>(`${task(taskId)}/approve`, stage === undefined ? undefined : { stage }),
    archiveTask: (taskId: number) => c.post<Task>(`${task(taskId)}/archive`),
    unarchiveTask: (taskId: number) => c.post<Task>(`${task(taskId)}/unarchive`),
    notes: (taskId: number, signal?: AbortSignal) => c.get<{ items: Note[] }>(`${task(taskId)}/notes`, signal),
    addNote: (taskId: number, body: string) => c.post<Note>(`${task(taskId)}/notes`, { body }),
    files: (taskId: number, signal?: AbortSignal) => c.get<{ items: TaskFile[] }>(`${task(taskId)}/files`, signal),
    addFile: (taskId: number, name: string, data: Blob, contentType: string) =>
      c.upload<TaskFile>(`${task(taskId)}/files${query({ name })}`, data, contentType),
    /** Remove a file of the task; the answer is the file as it was. */
    removeFile: (taskId: number, fileId: number) => c.del<TaskFile>(`${task(taskId)}/files/${seg(fileId)}`),
    /** The path of a file's bytes, under the API's host. */
    filePath: (taskId: number, fileId: number) => `${WORK_API}${task(taskId)}/files/${seg(fileId)}`,
    links: (taskId: number, signal?: AbortSignal) => c.get<{ items: TaskLink[] }>(`${task(taskId)}/links`, signal),
    linkTasks: (taskId: number, otherId: number, kind: 'starts' | 'lands' = 'starts') =>
      c.post<TaskLink>(`${task(taskId)}/links`, { other_id: otherId, kind }),
    unlinkTasks: (taskId: number, otherId: number) => c.del(`${task(taskId)}/links/${seg(otherId)}`),
    history: (taskId: number, signal?: AbortSignal) => c.get<{ items: TaskEvent[] }>(`${task(taskId)}/history`, signal),
    runs: (taskId: number, signal?: AbortSignal) => c.get<{ items: Run[] }>(`${task(taskId)}/runs`, signal),
    startRun: (taskId: number, agent: string) => c.post<Run>(`${task(taskId)}/runs`, { agent }),
    stopRun: (taskId: number, runId: string) => c.post<Run>(`${task(taskId)}/runs/${seg(runId)}/stop`),
    // changes, review rounds and the landing
    /** The task's changes on the forge, or since round `since` (a 422 when that round's head is gone: read them all). */
    changes: (taskId: number, since: number | null = null, signal?: AbortSignal) =>
      c.get<TaskDiff>(`${task(taskId)}/changes${query({ since })}`, signal),
    rounds: (taskId: number, signal?: AbortSignal) => c.get<{ items: Round[] }>(`${task(taskId)}/rounds`, signal),
    /** One note with its line comments, then the task back to its build column. */
    sendBack: (taskId: number, input: SendBackInput) => c.post<SentBack>(`${task(taskId)}/send-back`, input),
    landing: (taskId: number, signal?: AbortSignal) => c.get<TaskLandingState>(`${task(taskId)}/landing`, signal),
    /** Land, Retry, or (`reopen`) Reopen and retry. */
    land: (taskId: number, reopen = false) => c.post<Landing>(`${task(taskId)}/land`, reopen ? { reopen: true } : undefined),
    discardLanding: (taskId: number) => c.post<Landing>(`${task(taskId)}/landing/discard`),
    /** Open, or update, its pull request again. */
    openPullRequest: (taskId: number) => c.post<TaskLandingState>(`${task(taskId)}/pull-request`),
    /** Each sandbox of the task's runs, looked into now: what goes when the task is archived or deleted. One that is stopped starts for it. */
    checkSandboxes: (taskId: number, signal?: AbortSignal) =>
      c.post<{ items: KeptSandbox[] }>(`${task(taskId)}/sandboxes/check`, undefined, signal),
    /** Take over the work of a person who left the workspace. */
    takeOver: (taskId: number) => c.post<TakeOver>(`${task(taskId)}/take-over`),
    /** The path of a run's events (SSE), under the API's host. */
    runEventsPath: (taskId: number, runId: string) => `${WORK_API}${task(taskId)}/runs/${seg(runId)}/events`,
    // workflows
    workflows: (workspaceId: string, signal?: AbortSignal) => c.get<WorkflowList>(`${ws(workspaceId)}/workflows`, signal),
    createWorkflow: (workspaceId: string, input: { name?: string; copy_of?: number } = {}) =>
      c.post<Workflow>(`${ws(workspaceId)}/workflows`, input),
    workflow: (workspaceId: string, workflowId: number, signal?: AbortSignal) =>
      c.get<Workflow>(`${ws(workspaceId)}/workflows/${seg(workflowId)}`, signal),
    updateWorkflow: (workspaceId: string, workflowId: number, definition: WorkflowDefinition, version: number) =>
      c.put<Workflow>(`${ws(workspaceId)}/workflows/${seg(workflowId)}`, { definition, version }),
    setDefaultWorkflow: (workspaceId: string, workflowId: number) =>
      c.post<Workflow>(`${ws(workspaceId)}/workflows/${seg(workflowId)}/default`),
    deleteWorkflow: (workspaceId: string, workflowId: number) => c.del(`${ws(workspaceId)}/workflows/${seg(workflowId)}`),
    /** What the workflow editor offers: the limits, and the agent profiles the caller may choose for a recipe. */
    workflowOptions: (workspaceId: string, signal?: AbortSignal) =>
      c.get<WorkflowOptions>(`${ws(workspaceId)}/workflow-options`, signal),
    // schedules
    schedules: (workspaceId: string, signal?: AbortSignal) => c.get<ScheduleList>(`${ws(workspaceId)}/schedules`, signal),
    /**
     * The next `count` due times of `cron` in `timezone`. With `projectId`, the right to read is
     * checked on that project (a person with a role on one project only), else on the workspace.
     */
    previewSchedule: (
      workspaceId: string,
      params: { cron: string; timezone: string; count?: number; projectId?: number | null },
      signal?: AbortSignal,
    ) =>
      c.get<{ due: string[] }>(
        `${ws(workspaceId)}/schedules/preview${query({
          cron: params.cron,
          timezone: params.timezone,
          count: params.count,
          project_id: params.projectId,
        })}`,
        signal,
      ),
    schedule: (scheduleId: number, signal?: AbortSignal) => c.get<Schedule>(schedule(scheduleId), signal),
    createSchedule: (projectId: number, input: NewScheduleInput) =>
      c.post<Schedule>(`/projects/${seg(projectId)}/schedules`, input),
    updateSchedule: (scheduleId: number, changes: ScheduleChanges) => c.patch<Schedule>(schedule(scheduleId), changes),
    deleteSchedule: (scheduleId: number) => c.del(schedule(scheduleId)),
    pauseSchedule: (scheduleId: number) => c.post<Schedule>(`${schedule(scheduleId)}/pause`),
    resumeSchedule: (scheduleId: number) => c.post<Schedule>(`${schedule(scheduleId)}/resume`),
    /** Run now: a 409 `BUSY` names the open task of the last run (`taskId`). */
    runSchedule: (scheduleId: number) => c.post<Schedule>(`${schedule(scheduleId)}/run`),
    /** Hand over to `ownerId`, an IAM principal id (a member's `principal_id`). */
    handOverSchedule: (scheduleId: number, ownerId: string) =>
      c.post<Schedule>(`${schedule(scheduleId)}/owner`, { owner_id: ownerId }),
    addScheduleFile: (scheduleId: number, name: string, data: Blob, contentType: string) =>
      c.upload<ScheduleFile>(`${schedule(scheduleId)}/files${query({ name })}`, data, contentType),
    removeScheduleFile: (scheduleId: number, fileId: number) => c.del(`${schedule(scheduleId)}/files/${seg(fileId)}`),
    /** The path of a schedule file's bytes, under the API's host. */
    scheduleFilePath: (scheduleId: number, fileId: number) => `${WORK_API}${schedule(scheduleId)}/files/${seg(fileId)}`,
    /** The path of the board's live changes (SSE), under the API's host. */
    changesPath: (workspaceId: string) => `${WORK_API}${ws(workspaceId)}/changes`,
  };
}

export type WorkApi = ReturnType<typeof createWorkApi>;
