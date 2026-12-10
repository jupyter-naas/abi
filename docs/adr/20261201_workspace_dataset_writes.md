# Dataset writes from a workspace: owners and admins, on top of the kernel's check

- **Status:** Accepted
- **Date:** 2026-12-01

## Context

The Nexus Datasets epic (#1684, sub-issue #1689) lets a workspace change its tables:
create a table from CSV, upload CSV (append or replace) and drop a table. Only the
workspace's owners and admins may; everyone else reads.

Until now `/api/datasets` only read. Its type, `nexus:dataset/<namespace>/<name>`, is
platform-level: a namespace belongs to no workspace, and the roles' platform companions
reach it with the read actions (`PLATFORM_ACCESS`). The platform companions have no
admin tier, so an `admin` action on `dataset` would be the platform admin's alone, never
a workspace admin's. The kernel's dataset service decides every operation on its own
`dataset:dataset/<namespace>/<name>`, placed in the container that created the namespace,
by level: there, `Create` and `Write` are a member's and `Drop` an admin's.

The Platform's data browser (`/api/admin/system/resources/dataset`, super admins) already
wrote tables from CSV, with its own parsing and type conversion.

## Decision

- **A placed Nexus type for the writes**: `dataset_table/<namespace>/<name>` in the
  workspace's container, with `CreateDatasetTable`, `WriteDatasetTable` and
  `DropDatasetTable`, all `admin` and behind the `datasets` feature. The built-in roles
  give them to the workspace's owners and admins; a policy can still give or deny them.
  Catalog version 23.
- **A write needs the read first** (`access.require_write`): the table must be one the
  workspace reads (`GetDataset`: not closed in its offer, no Deny on it or its
  namespace), then the write action. Refused: 403 with a plain message.
- **The kernel decides too.** The routes call the kernel `DatasetService` in the
  caller's call context (its container is the workspace's), so a namespace the
  deployment shares (placed on the platform) stays read-only to every workspace
  (`PermissionDeniedError` → 403), and a new namespace is placed in the workspace.
- **One CSV reader** (`services/datasets/csv_tables.py`): header rules, `#` lines, type
  conversion, create-then-append with a drop on failure. The Platform resources adapter
  imports it. A CSV is at most 8 MiB, one write request of the dataset service (the
  NATS client sends it as one message).
- Routes: `POST /api/datasets/{ns}/{name}` (create, CSV body), `POST
  /api/datasets/{ns}/{name}/rows?mode=append|replace`, `DELETE /api/datasets/{ns}/{name}`,
  each with `?workspace_id=` as the reads take it.

## Consequences

- A workspace admin can't write a shared namespace, whatever Nexus allows: the kernel's
  placement is the boundary, as it is for the agents' tools.
- A workspace member holds the kernel's `Create` and `Write` in their workspace; Nexus
  refuses them in the UI routes. A module or tool that writes as the user follows the
  kernel's rule, not this one.
- A table named `query` can't be created through the route (`POST /{ns}/query` is the
  SQL route); the Platform browser still can.
- The web knows who may write from the workspace role (`currentUserRole` owner or admin);
  the API decides.
