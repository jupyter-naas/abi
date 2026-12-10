# Orchestrations in a workspace: jobs as module scopes, and who reads a run

- **Status:** Accepted
- **Date:** 2026-11-30

## Context

Module jobs, workflows and pipelines run on the jobs runtime and, until now, only
platform admins saw them: Platform Settings › System › Jobs over
`/api/admin/system/jobs` (`require_superadmin`). Epic #1667 shows them in a
workspace as a feature, **Orchestrations**, with a page per workspace and a badge
when one of them fails.

What existed for a workspace did not cover it:

- `/api/workspaces/{id}/workflows` listed the **workflows and pipelines** a user may
  start there (`module:RunWorkflow` / `RunPipeline`), and their **own** runs
  (`ReadWorkflowRuns` / `ReadPipelineRuns`, through `workflow_run_owners`).
- A **plain job** (most scheduled ones) had no module scope: nothing could grant it.
- A **scheduled run is nobody's**: no one could ever read it in a workspace.

These jobs run once for the platform, not once per workspace: a run's input, result
and logs can carry any workspace's data, so seeing that an orchestration ran is not
the same as reading what it carried.

## Decision

1. **A plain job is a module scope**, `job/<module>/<name>` of core's `module`
   catalog, with `RunJob` (write: start it) and `ReadJobRuns` (read: every run of it).
   A workflow is still `workflow/...` and a pipeline `pipeline/...`
   (`pipeline.<slug>`).
2. **Every run is an action of its own** per runnable type
   (`module_scopes.ALL_RUNS_ACTION`): `ReadJobRuns`, `ReadAllWorkflowRuns`,
   `ReadAllPipelineRuns`. `ReadWorkflowRuns` / `ReadPipelineRuns` keep meaning
   "one's own runs".
3. **What a workspace user reads** (`services/orchestrations/access.py`):
   - the **start** action lists the orchestration, starts it, and shows the status,
     times and duration of **every** run of it there; error, trace, input, result
     and logs are left out (a run detail answers `restricted: true`);
   - the **every-run** action lists it and reads whole every run of it **started from
     this workspace or from none** (a schedule's, an event's, a platform admin's from
     Platform Settings); a run another workspace started stays as a runner sees it
     (`restricted`), since a shared module's runs carry their own workspace's data;
   - a run the user started from the workspace is theirs to read whole (the run
     owners `workflows` records, now for jobs too);
   - cancelling needs the start action, and the caller must read the run whole (theirs,
     or one the every-run action reads whole here).
4. **`/api/workspaces/{id}/orchestrations` answers as `/api/admin/system/jobs` does**
   (same paths, same shapes, `type`, `can_run` and `can_read_runs` added): one web
   page serves Platform Settings and the workspace, with another API base.
5. **The offer and the levels name them.** "<W> access" gets an `OfferJobs` section
   (`RunJob`, `ReadJobRuns`), and the Workflows and Pipelines sections get their
   every-run action; a module offered whole offers its jobs. The Workspace Admin
   level holds jobs and every run of what the workspace offers. "Workflow runners"
   keeps start and own runs: running is not reading everyone's runs.
6. **Offers written before are upgraded at start** (`iam/offer_upgrade.py`): an offer
   whose module sections name other actions than this version's, or that offers a
   module's workflows or pipelines whole and not its jobs, is rewritten in place,
   keeping what it offers. Idempotent; the level policies are rewritten by
   `ensure_levels` as before.

## Consequences

- A workspace admin sees and runs every orchestration the workspace offers, and
  reads whole every run of it started there or by no one; other workspaces' runs of a
  shared module keep what they carried (an audit found the first version did not). A
  member sees those a policy grants them, as for workflows.
- Granting `RunJob` alone is safe to give widely: it shows that a job ran and how it
  went, never what it carried. `ReadJobRuns` and `ReadAll*Runs` are given with care.
- The feed in a workspace filters the platform's feed: a page reads up to five pages
  of it to fill itself (`MAX_PAGES`), so a workspace with few orchestrations among
  many may get short pages; `next` goes on.
- A new runnable type must add its start and every-run actions, an offer section,
  and its kind in the web's `OFFER_KINDS`.
