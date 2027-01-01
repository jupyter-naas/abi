/**
 * The shapes of the agent session routes (`/api/agent-sessions`), as the API gives them.
 * The service, its events and its states: the core `agent_session` service's AGENTS.md.
 */

export type SessionState = 'starting' | 'idle' | 'running' | 'waiting' | 'taken_over' | 'stopped' | 'closed' | 'failed';

export const SESSION_STATES: readonly SessionState[] = [
  'starting',
  'idle',
  'running',
  'waiting',
  'taken_over',
  'stopped',
  'closed',
  'failed',
];

export interface OpenRequest {
  request_id: string;
  kind: 'permission' | 'question' | string;
}

/** Who holds a taken-over session's terminal (the IAM principal), and since when. */
export interface TerminalLease {
  holder: string;
  since: string;
}

/** A model or an effort: `value` is what the program reports (null: nothing), `source` says how
 *  sure it is: `used` (its provider's answer), `option` (its own setting), `asked` (no report). */
export interface AgentValue {
  asked: string | null;
  value: string | null;
  source: 'used' | 'option' | 'asked' | null;
  /** The program did not take the value asked for. */
  refused: boolean;
}

/** What a session's agent works with. */
export interface AgentSettings {
  program: string;
  model: AgentValue;
  effort: AgentValue;
}

/** What the agent used, as its program last said it (null: the program did not say it). */
export interface SessionUsage {
  context_used: number | null;
  context_size: number | null;
  cost: number | null;
  currency: string | null;
}

/** The task a session was started for, in the words of its board: the stage then, and the agent of that stage. */
export interface StartedFor {
  task_id: number;
  stage: string;
  agent: string;
}

export interface AgentSession {
  id: string;
  owner: string;
  workspace_id: string;
  profile_id: string;
  title: string | null;
  state: SessionState;
  mode: string | null;
  agent: { name: string | null; version: string | null; protocol_version: number | null; load_session: boolean } | null;
  current_turn_id: string | null;
  open_requests: OpenRequest[];
  last_seq: number;
  created_at: string;
  updated_at: string;
  last_activity_at: string;
  machine_id: string | null;
  direct: boolean;
  environment_id: string | null;
  repository: string | null;
  branch: string | null;
  /** The branches its own was cut from, when the start made it (absent from an older API). */
  cut_from?: string[];
  /** Set while the session is `taken_over` (absent from an API with no terminal takeover). */
  lease?: TerminalLease | null;
  /** What its agent runs on: `organisation` or the id of one of its owner's logins; never a value. */
  credential?: string | null;
  /** A usage limit: no login of its owner had room; it continues by itself at this time. */
  usage_wait_until?: string | null;
  /** What its agent works with (null: not known; absent from an older API). */
  settings?: AgentSettings | null;
  /** The last context and cost (null: no report; absent from an older API). */
  usage?: SessionUsage | null;
  /** How its last turn ended (null: no turn ended, or a session stored before it was recorded). */
  last_stop_reason?: string | null;
  /** The task it works on (null: a session of the person's own, or one stored before it was recorded). */
  started_for?: StartedFor | null;
}

export interface SessionPage {
  items: AgentSession[];
  cursor: string | null;
}

/** One stored event: `seq` orders them in a session, from 1. */
export interface SessionEvent {
  session_id: string;
  seq: number;
  at: string;
  kind: string;
  turn_id: string | null;
  data: Record<string, unknown>;
}

export interface AgentProfile {
  id: string;
  name: string;
  description: string | null;
  program: string;
  model: string;
  builtin: boolean;
  workspace_id: string | null;
  /** The caller may start a session with it. */
  usable: boolean;
  /** The workspace offers its model. */
  model_offered: boolean;
  /** Its program has a TUI: a session of it can be taken over in a terminal. */
  terminal?: boolean;
  /** The kinds of the person's own logins its program can run on (Account › Logins). */
  logins?: string[];
  /** It has no organisation key: it runs on one of the person's logins only. */
  login_only?: boolean;
}

export interface RepoItem {
  repo_id: string;
  name: string;
  default_branch: string;
  empty: boolean;
}

export interface BranchItem {
  name: string;
  protected: boolean;
}

/** A pull request of a repository, as the code review routes give it. */
export interface PullItem {
  number: number;
  title: string;
  /** `open`, `merged` or `closed`. */
  state: string;
  source_branch: string;
  target_branch: string;
}

/** A link to a file of the session (`POST /{id}/files` gives it), for a prompt. */
export interface ResourceLink {
  type: 'resource_link';
  uri: string;
  name: string;
  mimeType?: string;
  size?: number;
}

export interface TextBlock {
  type: 'text';
  text: string;
}

/** A prompt's content: text, and links to the session's files. */
export type ContentBlock = TextBlock | ResourceLink;

export interface StartInput {
  workspace_id: string;
  profile_id: string;
  title?: string;
  prompt?: string;
  repository?: string;
  branch?: string;
  /** Make `branch` from the first of these that the repository has, when it does not have `branch`. */
  cut_from?: string[];
  /** Run on this enrolled machine of the caller (none: on ABI, in a sandbox there). */
  machine_id?: string;
  /** Ask to run directly as the caller on that machine (it runs in its sandbox unless the
   *  organization and the machine's node allow it too). */
  direct?: boolean;
  /** What the agent runs on: `organisation` or one of the caller's login ids (none: their order). */
  credential?: string;
}

/** A permission takes `option_id`; a question takes `action` (and `content` on accept). */
export type AnswerInput =
  | { option_id: string }
  | { action: 'accept'; content: Record<string, unknown> }
  | { action: 'decline' | 'cancel' };
