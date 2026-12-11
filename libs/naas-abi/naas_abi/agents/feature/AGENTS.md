# Feature agents (`naas_abi/agents/feature`)

The shared plumbing of the Nexus feature office agents (Files, Documents, Slides,
Sheets, Apps, Code, ...) and of their tools in `naas_abi/tools/*_tools.py`.

## Files

| File | What it holds |
|---|---|
| `builder.py` | `build_feature_agent`: the construction every feature agent's `New` calls |
| `registry.py` | The feature agents by feature key (kept in sync with the web map) |
| `context.py` | The open feature (`nexus_feature_context`), `turn_workspace_id` |
| `runtime.py` | What a tool runs with: `tool_context`, `run` / `run_db`, `require_action`, `check_project_action`, `readable_project_slugs`, safe results |
| `competency.py`, `competency_eval.py` | The questions every feature agent must answer, and their grading |

Tests sit beside each file (`*_test.py`); a tool's tests beside the tool
(`naas_abi/tools/<feature>_tools_test.py`).

## Decision: a feature tool authorizes like its route

A feature tool is another door to what a Nexus route does, and a prompt (the
user's, or text injected into what the agent reads) chooses which tool runs and
with what arguments. Workspace membership alone let a Viewer write through the
Documents agent, or a member denied `hr/*` read it through the Files agent.

Decision:

- Every feature tool asks IAM what the matching route asks, as the chatting user,
  in the turn's workspace: the same action, the same resource id, the same
  feature (`runtime.require_action(user, workspace, action, id=..., feature=...)`,
  which wraps `AUTHZ.require`). A refusal is `{"error": ...}` for the model.
- The office tools (`documents`, `slides`, `sheets`) go through
  `check_project_action(kind, action, slug)`: `project/<kind>/<slug>` with the
  kind as feature, `-` for a list or a create, as `project_guard` and the
  routes' own `authz.require` do. Their list tools keep only what the user may
  read (`readable_project_slugs`, the list routes' `readable_projects`).
- Files asks the router's `_ACTIONS` on `file/workspace/<path>` (My Files:
  `file/<user>/<path>`, decided at the platform as the route names no
  workspace). Apps asks `ListAppProjects` / `CreateAppProject` on `-`, and
  `GetAppProject` / `UpdateAppProject` / `SubmitAppProject` on the slug. Code
  asks `ReadCode`, then `belongs_to_workspace` / `authorize_repo` as the user.
- No hard-coded role names (`owner`, `admin`, `member`) in a tool: the role
  reaches a tool through IAM, with the policies attached to the user.

Consequences:

- A policy that hides or protects something from the UI does the same in chat;
  so does a feature that is off (`code` is off by default, so are its tools).
- A new tool names the route it mirrors and its check, and its test shows the
  action and resource id asked (a recording `AUTHZ.require`) and a refusal with a
  real IAM (`iam/testing.py` `NexusIam`).
- When a route's check changes, the tool mirroring it changes with it.

## Decision: admin tools act on the turn's workspace only (#908)

`nexus_admin_tools.py` (membership, roles, invitations) is reachable from any
turn, and a document read in workspace A could name organization B.

Decision:

- Every membership tool acts on `turn_workspace_id()` and that workspace's
  organization only; an argument naming another is refused before the user is
  asked. A turn with no workspace manages nobody.
- Every change waits for the user's approval (core `agent/confirmation.py`).
- A credential with a limit (a coding agent's key on `/v1`) lists no
  organization, workspace or organization members and changes no membership
  (`refuse_a_limited_credential`).

Consequences:

- Managing another workspace's people is done from a chat opened in it.
- Tests: `naas_abi/tools/nexus_admin_tools_test.py`.
