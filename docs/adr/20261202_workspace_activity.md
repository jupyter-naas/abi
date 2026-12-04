# Workspace activity: its own table, recorded by the routes, read through each resource's IAM check

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Issue #1727 adds an Activity panel to the Nexus top navbar: the recent changes of the
page's resource (a graph, a dataset, a deck, a task board, ...) or of the whole
workspace, read by the workspace's members. Each member may see only the changes on the
resources they may read, under the same IAM checks as the resource itself.

Nexus already has two logs, and neither fits:

- `audit_logs` (migration 0002) is the security log: logins, token revocations, IAM
  changes (`iam.`), Platform Settings edits (`sysadmin.`, fail-closed). It holds IP
  addresses and user agents, failures as well as successes, and only super admins read
  it (`GET /api/admin/system/resources/history`). It has no workspace column.
- The kernel's activity log (`http.request` events) records every request, reads included,
  under the actor's own catalog. It knows nothing of resources or workspaces.

The question was whether to add `workspace_id` to `audit_logs` (a migration) or to add a
table.

## Decision

- **A table of its own: `workspace_activity`** (migration 0075, `WorkspaceActivityModel`):
  `id`, `workspace_id` (cascade on the workspace's deletion), `actor_id` (no foreign key:
  a removed account's changes stay), `action` (`created`, `updated`, `deleted`, `run`,
  `paused`, `resumed`), `resource_type`, `resource_id`, `summary` and `created_at`, with
  indexes on `(workspace_id, created_at)` and `(workspace_id, resource_type, resource_id,
  created_at)`.
  - `resource_label` (migration 0076) is the name a reader recognises: a task's title
    where its id is a uuid, a deck's title where its id is a slug. A change that passes
    none (`record_activity(..., label=...)`) takes the label of the resource's latest
    change, so a deletion still names what went. Rows from before it read as `''`, and
    the panel names those from the id.
  - Members read it, the audit log is for super admins. Its rows carry no address, agent
    or failure, and it can have a retention of its own.
  - Mixing the two would put workspace reads on the security log's table, and every
    audit reader would have to tell the two apart by an action prefix.
- **One recorder, called after a successful write.** `services/workspace_activity`:
  - a port (`ActivityStorePort`, `ReadAccessPort`), a service, the SQL store and an
    in-memory one;
  - `recorder.record_activity(workspace, action, type, id, summary)`, and `recorded(result,
    ...)` for a route that returns what it wrote.
  - The actor is the call's (`call_subject`), never a request field.
  - **Recording never fails a write.** Every error is caught and logged, the write stands.
  - **A burst of saves is one change.** An `updated` by the same person on the same
    resource within 10 minutes moves the last row, so an editor's autosave doesn't flood
    the panel.
- **The routes record, one call each.** We record in the primary adapters (the routes),
  which hold the workspace, the resource id and the outcome. The services stay as they
  are: several have no domain layer (office projects), and the graph service changes in
  parallel (epic #1714).
- **Read through each resource's own check** (`IamReadAccess`). `GET
  /api/workspaces/{id}/activity` first requires `GetWorkspace` (membership). It then
  keeps each row only when the reader may read its resource:

  | Resource type | Check |
  |---|---|
  | graph | the `graph` feature, then `triple_store:Query` on the graph (the kernel's decision) |
  | ontology | `ListOntologies` |
  | dataset (`<namespace>/<name>`) | `GetDataset` on the table and its namespace, within the workspace's offer |
  | slides, documents, sheets | the feature, then `GetProject` |
  | task | `ListTasks` |
  | file (a path in Workspace Files) | `GetFile` on the path |
  | app | `GetAppProject` |
  | orchestration (`<module>/<name>`) | what the workspace's Orchestrations page lists for the reader |

  A type with no reader is never shown.
- **Paging with a cursor.** `before` is the `next_before` of the previous page: the last
  row's `(created_at, id)`. A page scans the store until it has `limit` readable rows, or
  it has scanned five store pages.

## Consequences

- Platform Settings' Recent changes stays on `audit_logs`, unchanged.
- **Not recorded:**
  - reads and views;
  - My Files, Organization, Platform and System Files (they belong to no workspace);
  - Tasks' board settings and iterations;
  - ontology icons;
  - writes an agent's tools make without going through a route.

  Recording them later is one more call at the write.
- **The graph check is IAM's, not the workspace's view.** A graph the workspace no longer
  offers still shows to a member whom IAM lets read it.
- A row outlives its resource, so a deleted deck's history still shows. Its link then
  opens the section's list.
- Recording costs one insert per write, plus one read for an `updated`. A failure costs
  a log line.
