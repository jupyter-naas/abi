# Moving a workspace from one organization to another

- **Status:** Accepted
- **Date:** 2026-12-07
- **Relates to:** epic #1856, with S1 #1857 (IAM `move_container`), S2 #1858 (move service), S3 #1859 (API) and S4 #1860 (web). It builds on these ADRs:
  - `20261120_access_levels_and_groups`;
  - `20261125_offer_gives_outside_resources`;
  - `20261127_platform_offer`;
  - `20261119_analytics_scoped_rollups`;
  - `20261204_nexus_multi_process_state`.

## Context

A workspace W belongs to one organization, O1. That fact lives in two places that both act as a source of truth:
- the `workspaces.organization_id` column;
- IAM's container registry.

It is also copied into every IAM name under W, because a workspace's IAM name is a path, `abi:nexus:organization/<O1>/nexus:workspace/<W>`. That path appears in:
- policy owner scopes, statement resources and patterns;
- principal owner scopes and the `membership_of` group markers that `${my workspaces}` resolves;
- attachments and pending grants;
- placements, including the kernel-claimed placements of vectors, datasets and documents;
- key narrowings and manifests.

IAM treats a container as fixed: registering it under another parent raises `IAMConflictError`.

The access model of W also depends on O1:
- **The offer.** W's offer, "<W> access", is a sub-policy of "<O1> access", so O1's offer bounds it. It may hold statements that name O1's resources: the organization drive, every O1 graph, and maps shared from other O1 workspaces.
- **O1's groups.** "<O1> admins" administers W through `<O1>/*`. "<O1> people" reaches W through `${my workspaces}`.
- **O1-owned policies.** These may be attached at W.

Some rows that are not IAM also name O1, or W's path:
- `container_defaults.container`;
- `view_as_views`;
- pending invitations;
- organization-scoped skills;
- analytics rollups.

## Decision

1. **A move is a rename of W's container path, done by IAM in one transaction.** `IAMService.move_container(name, new_parent)` re-parents the container. It then rewrites every name under the old path to the new one, in every table the name appears in, kernel-claimed placements included. Every adapter implements it (port method). The move is refused, with no change, when:
   - the new parent is unknown;
   - the destination is taken;
   - the move would make a cycle.

2. **The Nexus move is all or nothing, behind a dry run.**
   - `plan(W, O2)` answers what the move changes and what blocks it.
   - `move(W, O2)` recomputes the plan, refuses on a blocker, calls `move_container`, then updates W's offer and the database rows in the same request.
   - If a step fails after IAM, the move is reversed (`move_container(W, O1)` plus the policy snapshot) and refused.

3. **Who may move:** the platform admin, or a user who is an owner or admin of both organizations.

4. **Ties to O1 are cut, not carried.**
   - W's offer is re-parented under "<O2> access". What O2 does not offer is removed.
   - Statements of W's offer that name O1 resources are dropped.
   - O1-owned policies attached at W are detached.
   - Pending invitations to W are cancelled: their inviter acted for O1.
   - The dry run lists each of these.

5. **W's people keep W.** W's own groups move with its path. They are not removed from O1's groups, because they may work in other O1 workspaces. O1's policies stop matching W once its path changes.

6. **What stays with O1, by design and listed in the dry run:**
   - analytics history (`20261119_analytics_scoped_rollups`);
   - organization-scoped skills created in W.

7. **After a move:**
   - the authz `container_of` and offer caches, the IAM caches and the container-default records are forgotten in every process, over the NATS broadcast of `20261204_nexus_multi_process_state`;
   - W's connections are re-checked;
   - the identity graph is resynced;
   - the activity log records `workspace.moved` with from, to and the caller.

8. **Platform seeds never move a workspace back.** `org_seed` already leaves an existing workspace where it is, and a test pins that.

9. **`PATCH /api/workspaces/{id}` keeps refusing `organization_id`.** A move has its own routes:
   - `GET /api/workspaces/{id}/move?organization_id=`: the plan;
   - `POST /api/workspaces/{id}/move`: the move.

## Consequences

- An organization's admins gain or lose a workspace in one step. No O1 grant, offer statement or admin reaches W after a move. The bound is the documented cache freshness in other processes.
- A partial rename would make data invisible, not exposed, because names that are not rewritten resolve to nothing. The transaction and the reversal exist to avoid both outcomes.
- Moving a workspace can narrow what it is offered, when O2 offers less. The dry run says so before the user confirms.
- Re-placing other resources between workspaces (a collection, a dataset) is still not supported. `move_container` is the first re-parenting primitive, and later work can reuse it.
