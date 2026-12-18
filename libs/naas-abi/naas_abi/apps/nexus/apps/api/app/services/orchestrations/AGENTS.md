# Orchestrations domain

Module jobs, workflows and pipelines **in a workspace**, at
`/api/workspaces/{workspace_id}/orchestrations` (the workspace feature
"Orchestrations"). The platform's view is `sysadmin`'s Jobs admin
(`/api/admin/system/jobs`, Platform Settings › Orchestrations); this domain answers the
same routes with the same shapes, narrowed to what IAM gives the caller there, so the
web serves both pages with one component and another API base. ADR
`docs/adr/20261130_workspace_orchestrations.md`.

## Layout

- `access.py`: pure. `scope_of(module_id, name, kind)` (a job is `job/...`, a workflow
  `workflow/...`, a `pipeline.<slug>` workflow `pipeline/...`), `Access` (`can_run`,
  `can_read_runs`, `visible`), `restricted(detail)` (a run as someone who may not read
  it whole sees it: no error, trace, input, result, logs; steps without errors).
- `service.py`: `OrchestrationsService(jobs, owners)`, over `sysadmin`'s
  `JobsAdminService` and `workflows`' `RunOwnersPort`. Told which orchestrations the
  caller sees (`keys`, `<module>/<job>`): `runs` (reads up to `MAX_PAGES` pages of the
  feed to fill one), `failures`, `require_run` (`RunNotFound` for another's), `trigger`
  (records the run as the caller's in the workspace), `cancel`, `started_by`, `origins`
  (the workspace each run was started from, `None` for a schedule's, an event's or a
  platform admin's: the owners of a page read at once, `RunOwnersPort.get_many`).
- **What a caller sees is reused 30 s** (`service.remembered`, `ACCESS_TTL_SECONDS`), by
  user and workspace, for the reads (overview, runs, failures, a run). Never for a narrowed
  credential (an API key whose call carries a `scope`: `_narrowed`), and never for a write:
  a cancel asks IAM afresh (`_seen(..., fresh=True)`); a trigger calls `require_scope`.
- **Every run stays in its workspace.** The every-run action reads whole the runs started
  from this workspace or from none; a run another workspace started is summarized and
  answered `restricted` like a runner's (`_whole`), and is not cancelled from here.
- `adapters/primary/orchestrations__primary_adapter__FastAPI.py`: `router`
  (`handlers/` re-exports it, mounted in `app/api/router.py`). IAM decides there:
  `authz.filter_scopes` once for the start actions and once per type for the
  every-run action.
- `factory.py`: `get_orchestrations_service` (the API's jobs admin, the SQL run owners).

## HTTP

Open to the users of the workspace (`nexus:GetWorkspace`); every orchestration is IAM's
alone, by module scope (core `services/iam/AGENTS.md`, "Module scopes").

| Route | Answer |
|---|---|
| `GET ""` | `{project, jobs, sources}` as the admin overview, the caller's orchestrations alone, each with `type` (`job`, `workflow`, `pipeline`), `can_run`, `can_read_runs`. Without `can_read_runs`, `recent` / `last_run` / `last_skipped` carry no error, trace id or skip reason. |
| `GET /runs` | `{runs, next}`: `module`, `job`, `status` (comma-separated), `trigger` (`schedule`, `manual`, `event`), `before`, `limit` (≤ 200). |
| `GET /failures` | `{since, count, more, runs}`: the caller's orchestrations' runs that failed or timed out since `since` (the workspace's badge). |
| `GET /runs/{module_id}/{run_id}` | The admin run detail, whole for whoever started it here, or holds the every-run action and the run was started here or from no workspace; else `restricted: true` (`access.restricted`). 404 for a run of an orchestration the caller does not see. |
| `POST /{module_id}/{job}/trigger` | `{payload}` → 202 `{run_id, key}`; the start action (403 without), a workflow's input checked against its schema (422). Audited by the jobs admin; recorded as the caller's run. |
| `POST /runs/{module_id}/{run_id}/cancel` | 202 `{ok}`; the start action, and the run is the caller's or they read it whole (403). 409 when it is not running. |

Errors name their source: `orchestrations` (404, 409, 422), `audit`, `jobs`, `runs` for a 503.

## Tests

`adapters/primary/orchestrations__primary_adapter__FastAPI_test.py`: in-memory jobs
admin and run owners, the Nexus IAM harness (`nexus_iam`).
