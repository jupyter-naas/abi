/** Wire types of /api/admin/system/jobs (sysadmin jobs domain). */

/** SKIPPED: the run had nothing to do (the handler called ctx.skip); hidden by default. */
export type RunStatus = 'RUNNING' | 'RETRYING' | 'SUCCEEDED' | 'SKIPPED' | 'FAILED' | 'TIMED_OUT' | 'CANCELLED';

/** A JSON Schema object, as a module's descriptor declares it. */
export type JsonSchema = Record<string, unknown>;

export interface JobTrigger {
  kind: 'cron' | 'every' | 'event' | string;
  spec: string;
  time_zone: string;
  /** Cron and every: the input each tick carries (workflows). */
  input: Record<string, unknown> | null;
  summary: string;
  next_at: string | null;
}

export interface RunSummary {
  key: string;
  module_id: string;
  job: string;
  run_id: string;
  status: RunStatus | string;
  attempt: number;
  max_attempts: number;
  trigger: { kind: 'schedule' | 'manual' | 'event' | string; scheduler: string };
  fired_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  instance: string;
  error: string;
  trace_id: string;
  skip_reason: string;
}

/** A workflow step: ``child`` is the run a ``call`` step started (``key`` opens it). */
export interface RunStep {
  key: string;
  kind: 'step' | 'call' | string;
  status: 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED' | string;
  attempt: number;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  error: string;
  child: { module_id: string; workflow: string; run_id: string; key: string } | null;
  result_bytes: number | null;
}

/** What a workflow run adds: its steps in start order (``truncated``: more exist). */
export interface WorkflowDetail {
  steps: RunStep[];
  truncated: boolean;
}

export interface RunDetail extends RunSummary {
  /** In a workspace: read by someone who may not read it whole (no input, result, logs). */
  restricted?: boolean;
  payload: unknown;
  /** A workflow's result over 16 KiB is ``{truncated: true, bytes, preview}``. */
  result: unknown;
  logs: string[];
  trace_url: string | null;
  /** Null for a plain job's run. */
  workflow: WorkflowDetail | null;
}

export interface JobView {
  key: string;
  module_id: string;
  name: string;
  description: string;
  location: 'engine' | 'remote' | string;
  instances: number;
  /** A workflow is a job with an input and output schema and a step journal. */
  kind: 'job' | 'workflow';
  input_schema: JsonSchema | null;
  output_schema: JsonSchema | null;
  triggers: JobTrigger[];
  next_at: string | null;
  max_concurrency: number;
  max_attempts: number;
  timeout_seconds: number | null;
  queued: number | null;
  in_flight: number | null;
  running: number;
  last_run: RunSummary | null;
  recent: RunSummary[];
  /** The latest run that had nothing to do (not in ``recent``). */
  last_skipped: RunSummary | null;
  /** In a workspace (``/api/workspaces/{id}/orchestrations``): its module scope type, and what
   *  the person may do with it there. Absent on the platform's page: everything. */
  type?: 'job' | 'workflow' | 'pipeline';
  can_run?: boolean;
  can_read_runs?: boolean;
  /** Its schedules are paused: their ticks are recorded skipped, not run. */
  paused?: boolean;
  /** Why, when it is paused: by a platform admin, or automatically. */
  pause?: JobPause | null;
  /** In a workspace: whether the person may pause it (a platform admin, a scheduled job). */
  can_pause?: boolean;
}

/** A paused schedule: by a platform admin, or (automatic) by its host after its scheduled
 *  runs kept failing. A test run every few hours resumes an automatic pause once it succeeds. */
export interface JobPause {
  automatic: boolean;
  at: string | null;
  /** The last error's first line ("" for a person's pause, or who may not read the runs). */
  reason: string;
  /** The failed scheduled runs that paused it, the first one since. */
  failures: number;
  since: string | null;
  /** When it was last tried. */
  probe_at: string | null;
}

export interface SourceStatus {
  available: boolean;
  reason: string;
}

export interface JobsOverview {
  project: string;
  jobs: JobView[];
  sources: Record<string, SourceStatus>;
}

export interface RunsPage {
  runs: RunSummary[];
  next: string | null;
}

/** Runs that failed or timed out since ``since`` (the Jobs notification). */
export interface JobFailures {
  since: string;
  count: number;
  more: boolean;
  runs: RunSummary[];
}
