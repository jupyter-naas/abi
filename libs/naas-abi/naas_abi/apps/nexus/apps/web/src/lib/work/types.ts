/**
 * The shapes of `/api/work`, as the routes give them (`work__primary_adapter__models.py`).
 *
 * `allowed`: the `work:` actions the caller may perform on the resource, by their bare
 * names. The pages hide the write actions that are not in it; the API still decides each
 * write. The board gives a task's by project (`Board.allowed`); a task's own read gives
 * its own; the answer of a write gives none (null): keep the one read last.
 */

/** An action of the work service's IAM catalog that the pages act on. */
export type WorkAction =
  | 'GetProject'
  | 'UpdateProject'
  | 'DeleteProject'
  | 'CreateProject'
  | 'CreateTask'
  | 'GetTask'
  | 'UpdateTask'
  | 'MoveTask'
  | 'ArchiveTask'
  | 'AddNote'
  | 'AddFile'
  | 'LinkTasks'
  | 'StartRun'
  | 'StopRun'
  | 'LandTask'
  | 'TakeOverWork'
  | 'DeleteTask'
  | 'ApproveStage'
  | 'GetWorkflow'
  | 'UpdateWorkflow'
  | 'DeleteWorkflow'
  | 'CreateWorkflow'
  | 'CreateSchedule'
  | 'GetSchedule'
  | 'UpdateSchedule'
  | 'DeleteSchedule';

export interface Project {
  id: number;
  workspace_id: string;
  name: string;
  instructions: string;
  setup: string;
  use_workspace: boolean;
  use_organisation: boolean;
  workflow_id: number | null;
  pull_requests: boolean;
  issues: boolean;
  /** Where its tasks with no branch chosen land; null: the repository's default branch. */
  default_branch: string | null;
  /** The repository its tasks land in (`acme/app`, `github:acme/app`); null: nothing of it lands. */
  repository: string | null;
  version: number;
  /** Why a branch its tasks land on is not protected on the forge. Absent from an older server. */
  unprotected?: string | null;
  /** The forge protects each of them. False with no `unprotected`: not known yet, as after each write. */
  protected?: boolean;
  allowed: string[];
}

export interface ProjectList {
  items: Project[];
  /** `CreateProject` when the caller may make a project in the workspace. */
  allowed: string[];
}

export interface NewProjectInput {
  name: string;
  instructions?: string;
  setup?: string;
  use_workspace?: boolean;
  use_organisation?: boolean;
  pull_requests?: boolean;
  default_branch?: string | null;
  repository?: string;
}

/** The fields to change; a field left out is kept. */
export interface ProjectChanges {
  name?: string;
  instructions?: string;
  setup?: string;
  use_workspace?: boolean;
  use_organisation?: boolean;
  workflow_id?: number;
  pull_requests?: boolean;
  issues?: boolean;
  /** `''`: the repository's default branch. */
  default_branch?: string;
  /** `''`: no repository. */
  repository?: string;
}

/** A repository a project may name (`GET /workspaces/{id}/repositories`). */
export interface RepositoryOption {
  /** As a project stores it. */
  id: string;
  /** The forge's name; empty: the default forge. */
  forge: string;
  forge_label: string;
  default_branch: string | null;
  /** Its page on the forge. */
  url: string | null;
  /** It has no branch yet: a project can't name it. */
  empty: boolean;
  in_workspace: boolean;
}

export interface RepositoryList {
  /** False: the platform has no source control. */
  available: boolean;
  items: RepositoryOption[];
  /** The forges that did not answer: their repositories are not in `items`. */
  unanswered: { forge: string; label: string }[];
}

/** A repository's branches the caller may list. */
export interface RepositoryBranches {
  repository: string;
  default_branch: string | null;
  items: { name: string; default: boolean }[];
}

export interface Task {
  id: number;
  project_id: number;
  workspace_id: string;
  title: string;
  description: string;
  /** Its column's id in its workflow. */
  stage: string;
  /** Its order in its column: lower first. */
  rank: number;
  created_at: string;
  updated_at: string;
  workflow_id: number | null;
  parent_id: number | null;
  subtask_ids: number[];
  /** The agent sessions on it, newest first. */
  agents: string[];
  archived_at: string | null;
  owner_id: string | null;
  summary: string;
  links: string[];
  idempotency_key: string | null;
  version: number;
  /** How many times each text field was edited: what an edit of it starts from. */
  edits: Record<string, number>;
  /**
   * A move into the column that lands lands it: its landing is on, it has not landed, and its
   * project names a repository. null, or left out: the engine does not say.
   */
  lands?: boolean | null;
  /**
   * The caller's actions on it, from its own read (`GET` a task); null on the board (see
   * `Board.allowed`) and in the answer of a write.
   */
  allowed: string[] | null;
}

export interface NewTaskInput {
  title: string;
  description?: string;
  stage?: string;
  links?: string[];
  workflow_id?: number;
  idempotency_key?: string;
}

export interface TaskChanges {
  title?: string;
  description?: string;
  links?: string[];
  summary?: string;
  /** The edit count each changed text field was read at (`Task.edits`). */
  versions?: Record<string, number>;
}

export interface Note {
  id: number;
  task_id: number;
  /** An agent's id in the workflow, "you" or "work". */
  author: string;
  kind: string;
  body: string;
  created_at: string;
  /** Who did it: a person's IAM principal id, or a service account's id. */
  by_id: string | null;
  /** The person's name now; null for a person the reader may not see (one who left). */
  by_name: string | null;
  /** The reader did it. */
  by_you: boolean;
  /** Comments pinned to lines of the task's changes (a review round's note). */
  comments?: LineComment[];
}

/**
 * A comment on lines `line` to `end_line` of a file of the task's changes. `side`: `new`, lines
 * of the branch; `old`, removed lines, numbered as in the base. `commit`: the branch's head it
 * was made on. `text`: the lines it quotes, one text line for each.
 */
export interface LineComment {
  path: string;
  side: 'new' | 'old' | string;
  line: number;
  end_line: number | null;
  commit: string;
  text: string;
  body: string;
}

export interface TaskFile {
  id: number;
  task_id: number;
  name: string;
  content_type: string;
  size: number;
  sha256: string;
  added_at: string;
  added_by: string;
}

/** The task comes after `other_id`; `title` and `project` are null for one the caller may not see. */
export interface TaskLink {
  other_id: number;
  kind: 'starts' | 'lands' | string;
  landed: boolean;
  title: string | null;
  project: string | null;
}

export interface TaskEvent {
  id: string;
  task_id: number;
  kind: string;
  author: string;
  at: string;
  /** Who did it: a person's IAM principal id, or a service account's id. */
  by_id: string | null;
  /** The person's name now; null for a person the reader may not see (one who left). */
  by_name: string | null;
  /** The reader did it. */
  by_you: boolean;
  source: string | null;
  target: string | null;
  field: string | null;
}

export interface Run {
  id: string;
  task_id: number;
  agent: string;
  column: string;
  status: string;
  started_at: string;
  session_id: string | null;
  ended_at: string | null;
  error: string | null;
  asked_at: string | null;
  /** `waiting` for a free place among the live agents: how many starts are ahead of it. A waiting resume keeps its `ended_at`. */
  ahead?: number | null;
}

/** Why a sandbox stays. A newer server may say another word. */
export type KeptWhy = 'only_copy' | 'unpushed' | 'unread' | 'landing' | 'failed' | 'conflict' | 'not_landed' | 'in_work';

/** The sandbox of a run that stays once its task finished, or once its person left the workspace. */
export interface KeptSandbox {
  run_id: string;
  agent: string;
  /** Null: not looked into yet. */
  why: KeptWhy | (string & {}) | null;
  /** Its person has no role in the workspace any more. */
  left: boolean;
  /** Its work is being taken over now. */
  taking: boolean;
  /** Why the last take-over did not end. */
  refused: string | null;
  /** Whether it holds work that is nowhere else: only `checkSandboxes` says it. Null: not known. */
  only_copy: boolean | null;
}

/** What a take-over saved: a commit on a branch, or a file of the task. */
export interface TakeOver {
  task_id: number;
  /** It goes on in the background: the task's `kept` follows it. */
  running: boolean;
  branch: string | null;
  commit: string | null;
  file: string | null;
  /** What stays only in the old sandbox, which is then kept. */
  left: string[];
}

/** The task panel's read. */
export interface TaskDetail {
  task: Task;
  notes: Note[];
  files: TaskFile[];
  links: TaskLink[];
  history: TaskEvent[];
  runs: Run[];
  /** The sandboxes that stay, and why. An older server gives none. */
  kept?: KeptSandbox[];
  /** The caller's id as a task's `owner_id` and an agent session's `owner` give it (not the Nexus user id). */
  you?: string | null;
}

// -- changes, review rounds and the landing --------------------------------------------

/** One file of a task's changes. `patch` is null for a binary file, a file over a limit (`too_large`), or one the forge gave none for. */
export interface ChangedFile {
  path: string;
  old_path: string | null;
  /** As the forge says: added, modified, removed, renamed... */
  status: string;
  additions: number;
  deletions: number;
  patch: string | null;
  binary: boolean;
  too_large: boolean;
}

/** Why a task's changes show nothing. */
export type NothingReason = 'nothing' | 'landed' | 'gone' | 'no_repository' | 'unpushed';

/**
 * `GET /tasks/{id}/changes`: the task's branch at `head` against `base` (at `base_commit`, from
 * their merge base), or since round `since`. `truncated`: files are missing. With nothing to
 * show, `nothing` says why and `reason` says it to a reader (`commit`: the landed commit).
 */
export interface TaskDiff {
  task_id: number;
  files: ChangedFile[];
  branch: string | null;
  base: string | null;
  head: string | null;
  base_commit: string | null;
  since: number | null;
  truncated: boolean;
  nothing: NothingReason | string | null;
  reason: string | null;
  commit: string | null;
}

/** A review round: a move of the task back into its build column, with its note and the branch's head then. */
export interface Round {
  number: number;
  task_id: number;
  author: string;
  at: string;
  /** The column it was sent back from. */
  source: string;
  /** Its build column. */
  target: string;
  by_id: string | null;
  by_name: string | null;
  by_you: boolean;
  /** The head commit of the task's branch then; null when it was not read. */
  head: string | null;
  note: Note | null;
}

/** `POST /tasks/{id}/send-back`: one note with its line comments, then the task back to its build column. */
export interface SendBackInput {
  body: string;
  comments: LineComment[];
  idempotency_key?: string;
}

export interface SentBack {
  note: Note;
  task: Task;
  /** An earlier call with the same key did it all: this one did nothing. */
  repeated: boolean;
}

/** A landing's status: `not_landed` keeps the work of a task whose landing is off. */
export type LandingStatus = 'landing' | 'landed' | 'failed' | 'conflict' | 'not_landed' | 'discarding' | 'discarded';

/** The task's latest landing. */
export interface Landing {
  task_id: number;
  status: LandingStatus | string;
  branch: string;
  started_at: string;
  base: string | null;
  /** The commit it landed as. */
  commit: string | null;
  error: string | null;
  ended_at: string | null;
  git_refused: boolean;
  pull_request: string | null;
  pull_number: number | null;
  /** What it waits for (the checks of its pull request). */
  waiting: string | null;
  branch_note: string | null;
  version: number;
  /**
   * Why it is `landed` with nothing on a branch: `no_repository`, the project names none, so the work
   * is only in the task's sandbox and files. Null (or not said, by an older API) for any other landing.
   */
  nothing?: string | null;
}

export interface PullCheck {
  name: string;
  /** pending, passing, failing or skipped. */
  state: string;
  link: string | null;
}

/** The task's pull request as the forge last answered; `number` null: none, and `reason` says why. */
export interface PullRequest {
  task_id: number;
  number: number | null;
  url: string | null;
  /** open, merged or closed. */
  state: string | null;
  repository: string | null;
  /** Its head branch and its base branch. */
  head: string | null;
  base: string | null;
  head_commit: string | null;
  mergeable: boolean | null;
  checks: PullCheck[];
  reason: string | null;
  /** Opening it failed: a retry opens it. */
  failed: boolean;
  read_at: string | null;
  updated_at: string | null;
  held_reason: string | null;
  version: number;
}

/** `GET /tasks/{id}/landing`: `opening`, its pull request opens now; `starting`, its landing starts now. */
export interface TaskLandingState {
  task_id: number;
  landing: Landing | null;
  pull_request: PullRequest | null;
  opening: boolean;
  starting: boolean;
  /** Whether its landing is on (its work lands in the column that lands). Null or absent: an older API that does not say. */
  lands?: boolean | null;
}

/** What a card shows of a task beyond the task itself: read with the board only. */
export interface TaskState {
  task_id: number;
  /** Why the work service no longer starts its agents by itself (a limit, a refusal); null: not held. */
  held: string | null;
  /** The tasks it comes after that have not landed. */
  after: number[];
  /** What they hold back now: its build (`starts`) or its landing (`lands`); null: nothing. */
  after_hold: 'starts' | 'lands' | null;
  /** The newest run of each agent of the column it is in, newest first. */
  runs: Run[];
}

export interface Board {
  tasks: Task[];
  /**
   * By project id, the caller's actions on the project's tasks, as its roles give them. A
   * grant or a refusal on one task alone shows in that task's own read.
   */
  allowed: Record<string, string[]>;
  /** One per task, in the same order (an archived task's holds nothing and runs nothing). */
  states?: TaskState[];
  /** The caller's id as a task's `owner_id` gives it (not the Nexus user id): "Mine" compares on it. */
  you?: string | null;
}

// -- workflows ---------------------------------------------------------------------

export type AgentRole = 'plans' | 'builds' | 'reviews' | 'helps' | 'lands';
export type AgentStart = 'on_entry' | 'by_hand' | 'on_landing_refusal';
export type EdgeBy = 'agents' | 'you';

export interface Recipe {
  /** An agent profile's id. */
  provider: string;
  model: string | null;
  effort: string | null;
  prompt: string;
}

export interface WorkflowAgent {
  id: string;
  label: string;
  role: AgentRole;
  start: AgentStart;
  recipe: Recipe;
}

export interface WorkflowColumn {
  id: string;
  label: string;
  agents: WorkflowAgent[];
  lands: boolean;
  final: boolean;
  split: boolean;
  landing_refusal_limit: number;
  pull_request: boolean;
  incoming: boolean;
}

export interface WorkflowEdge {
  from: string;
  to: string;
  by: EdgeBy;
  note: boolean;
  approves: boolean;
  limit: number | null;
}

/** A workflow's `definition`, as the workflow codec writes it. */
export interface WorkflowDefinition {
  id?: number;
  name?: string;
  columns: WorkflowColumn[];
  edges: WorkflowEdge[];
  send_back_limit?: number;
  subtasks?: number | null;
  go?: string | null;
  final_review?: string | null;
  start?: string | null;
  default?: boolean;
  owner_id?: string | null;
  version?: number;
}

export interface Workflow {
  id: number;
  workspace_id: string;
  name: string;
  default: boolean;
  definition: WorkflowDefinition;
  owner_id: string | null;
  version: number;
  allowed: string[];
}

export interface WorkflowList {
  items: Workflow[];
  /** `CreateWorkflow` when the caller may make a workflow in the workspace. */
  allowed: string[];
}

/**
 * An agent profile that the caller may choose for a recipe: `models`, the models of it that the
 * workspace offers (a profile runs one model: none when the workspace does not offer it);
 * `efforts`, the efforts its program takes (none: no effort setting).
 */
export interface RecipeOption {
  id: string;
  name: string;
  models: string[];
  efforts: string[];
}

/** `GET /workspaces/<id>/workflow-options`: what the workflow editor offers. */
export interface WorkflowOptions {
  limits: { columns: number; agents_per_column: number };
  profiles: RecipeOption[];
  /** The profile that each agent provider id names (`claude`, as Standard was seeded before recipes named profiles). */
  providers?: Record<string, string>;
}

// -- schedules -----------------------------------------------------------------------

/** The start agent of each run's task: an agent profile, and its model and effort when chosen. */
export interface ScheduleChoice {
  provider: string;
  model: string | null;
  effort: string | null;
}

export interface ScheduleFile {
  id: number;
  schedule_id: number;
  name: string;
  content_type: string;
  size: number;
  sha256: string;
  added_at: string;
}

/**
 * What the latest due time handled came to: `created #N`, `skipped: #N still open`,
 * `failed: <reason>` or `caught up`. `task_id`: the task it made, or the open one it skipped for.
 */
export interface ScheduleRun {
  due: string;
  at: string;
  outcome: string;
  task_id: number | null;
}

/**
 * A schedule: a template of a task of its project, and the times (a 5-field cron expression in
 * an IANA zone) to make one from it. `next_run` is null while paused. `paused_reason` says why
 * the work service paused it (its owner no longer works on the project); null for a pause by
 * hand. `owner_id` is an IAM principal id; `owner_name` is null for a reader who may not list
 * the workspace's members.
 */
export interface Schedule {
  id: number;
  project_id: number;
  workspace_id: string;
  title: string;
  cron: string;
  timezone: string;
  created_at: string;
  updated_at: string;
  description: string;
  workflow_id: number | null;
  stage: string | null;
  links: string[];
  target: string | null;
  lands: boolean;
  new_branch: boolean;
  new_from: string | null;
  choice: ScheduleChoice | null;
  paused: boolean;
  paused_reason: string | null;
  owner_id: string | null;
  owner_name: string | null;
  owner_is_you: boolean;
  next_run: string | null;
  last_run: ScheduleRun | null;
  latest_task: number | null;
  files: ScheduleFile[];
  version: number;
  allowed: string[];
}

export interface ScheduleList {
  items: Schedule[];
}

/** The template and the times of a new schedule (`POST /projects/<id>/schedules`). */
export interface NewScheduleInput {
  title: string;
  cron: string;
  timezone: string;
  description?: string;
  workflow_id?: number | null;
  stage?: string | null;
  links?: string[];
  target?: string | null;
  lands?: boolean;
  new_branch?: boolean;
  new_from?: string | null;
  choice?: ScheduleChoice | null;
  paused?: boolean;
}

/** The fields a schedule's form can empty (`clear`). */
export type ClearableScheduleField = 'workflow_id' | 'stage' | 'target' | 'new_from' | 'choice';

/** `PATCH /schedules/<id>`: the fields to change; `project_id` moves it; `version` is the one read. */
export interface ScheduleChanges {
  title?: string;
  description?: string;
  cron?: string;
  timezone?: string;
  project_id?: number;
  workflow_id?: number;
  stage?: string;
  links?: string[];
  target?: string;
  lands?: boolean;
  new_branch?: boolean;
  new_from?: string;
  choice?: ScheduleChoice;
  clear?: ClearableScheduleField[];
  version?: number;
}

// -- live changes ------------------------------------------------------------------

/** One document a change names: ids and versions only. */
export interface ChangedDocument {
  collection: string;
  id: string;
  version?: number;
  deleted?: boolean;
}

/** `event: work.changed`. `project` is null for the workspace's own documents. */
export interface BoardChange {
  workspace: string;
  project: number | null;
  documents: ChangedDocument[];
  /** The project changed as a whole: read it again. */
  all?: boolean;
  /** A change of the organisation's partition (its coordinators', its Masters'): its id. */
  organisation?: string;
}

/** Whether `allowed` names `action`. Null (not read yet) names nothing. */
export function may(allowed: readonly string[] | null | undefined, action: WorkAction): boolean {
  return Boolean(allowed && allowed.includes(action));
}
