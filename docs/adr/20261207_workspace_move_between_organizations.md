# Moving a workspace from one organization to another

- **Status:** Accepted
- **Date:** 2026-12-07
- **Relates to:** epic #1856, with S1 #1857 (IAM `move_container`), S2 #1858 (move service), S3 #1859 (API), S4 #1860 (web) and S6 #1900 (the people a move takes out). It builds on these ADRs:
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
   - The blockers are: the caller may not move W, W is unknown, O2 is unknown, W is already in O2, and O2 is not ready (no "<O2> access" yet). A caller who may not move W gets that blocker and nothing else about W.
   - The commit of the database rows is the last step that can be undone. What follows it (point 7) never undoes the move.

3. **Who may move:** the platform admin, or a user who is an owner or admin of both organizations. A role held through "<O> admins" counts. A workspace in no organization is moved by the platform admin only.

4. **Ties to O1 are cut, not carried.**
   - W's offer is re-parented under "<O2> access". What O2 does not offer is removed: the module items, bounded as the Features settings show it (`ceiling_of`), and the id sections (features, search sources, ontologies, models), bounded by each allow-list of O2's chain that writes them. The given sections and W's own Denies are not bounded by the chain, so they stay.
   - Statements of W's offer that name O1 resources outside W are dropped: O1's organization files, O1's graphs and the maps of other O1 workspaces.
   - O1-owned policies attached at W are detached.
   - Pending invitations to W are cancelled: their inviter acted for O1. An invitation to W alone is revoked. An invitation to O1 and W keeps its O1 part, pending, and loses its W part. The IAM pending grants at W are dropped.
   - The view-as sessions on W are ended.
   - The dry run lists each of these.

5. **W's people keep W.** W's own groups move with its path. They are not removed from O1's groups, because they may work in other O1 workspaces. O1's policies stop matching W once its path changes.

   **Those who reach W only through O1 are listed, and kept as members unless the caller unticks them** (#1900). O1's owners and admins reach each O1 workspace through their role below O1 (`<O1>/*`), not as members of W. A move takes W from them.
   - The dry run lists them in `losing`, with name, email and role in O1. People who stay are not listed: W's own members, the owners and admins of O2, and the platform admin.
   - `POST …/move` takes `keep`, the user ids of `losing` kept. Leaving it out keeps every one of them, and `[]` keeps none. An id not in `losing` is ignored, so a move never adds anyone else.
   - A kept person joins W's membership group ("<W> workspace", as Nexus for no user, after the caller was checked) in the same all-or-nothing move. Their level stays, and someone with no level gets the member level, as for anyone who joins a workspace. They become **members, never admins**, of W or of O2: an O1 admin role says nothing of what O2 entrusts them with.
   - **No mail is sent.** The person already used W, and nothing changes for them but its organization.
   - A failure after this step takes them out again, along with the level given: the undo is in `AccessSnapshot`. The activity record names them (`kept`).
   - The web confirmation lists them with a box each, ticked.

   **Adding a member under an organization's level caps is not refused** (#1900). A cap in "<O> access" (`AccessLevelCap`, a Deny) binds every member of O's workspaces, the admin who adds someone included. Joining "<W> workspace" puts the person under the same cap, and is done as Nexus after the route checked the caller. So "grant only what you hold" is never asked for what the cap denies. A test pins it for an org admin, a workspace admin and the platform admin. A refusal seen once came from running the people service outside the API process. With no session for `ContainerDefaults`, the workspace looked "recorded before #1585", and the member role was attached directly to the person as the caller. A direct attachment is not bound by the cap, so IAM rightly refused it.

6. **What stays with O1, by design and listed in the dry run:**
   - analytics history (`20261119_analytics_scoped_rollups`);
   - organization-scoped skills created in W.

7. **After a move:**
   - the authz `container_of` and offer caches, the IAM caches and the container-default records are forgotten in every process, over the NATS broadcast of `20261204_nexus_multi_process_state`. The service forgets them in its own process (`LocalMoveCaches`), and IAM forgets its own in `move_container`. Other processes' IAM follows the store's revision. `forget_workspace`, `forget_offers` and `ContainerDefaults.moved` each tell the other processes (#1794): `moved` sends both container names, so another process drops the record under the old one and a miss it holds under the new one (`MISS_SECONDS`), and reads the record again. A test runs two processes on one broadcast. A lost message leaves each cache to its TTL: 30 s for `container_of`;
   - W's connections are re-checked by the connection warden (`20261119_kick_connections_on_iam_change`), with no code of the move's: `move_container` notifies IAM's change listeners in the process that moved, and the warden of another process sees the store's revision move;
   - the identity graph is resynced: the workspace row is updated through the ORM, so its identity event is published after the commit and schedules the sync;
   - the engine's activity log (`ActivityLogService`, not a workspace's activity feed) records `workspace.moved` with from, to, the caller and the people kept. A lost record is logged and leaves the move made.

8. **Platform seeds never move a workspace back.** `org_seed` and `workspaces_import` leave an existing workspace's organization as it is (the import fills only a missing one), and `users_import` gives roles where the workspace is now. A test pins each.

9. **`PATCH /api/workspaces/{id}` refuses `organization_id`** with a 400 naming the move route; it used to ignore it. A move has its own routes, which declare `DeleteWorkspace` and `CreateWorkspace` (W leaves O1 and arrives in O2, as `move_container` requires):
   - `GET /api/workspaces/{id}/move?organization_id=`: the plan (200);
   - `POST /api/workspaces/{id}/move` with `{organization_id, keep?}`: the move (200), with `kept`.

   A refusal says its reason: 403 `forbidden` (a caller who sees W), 404 `unknown_workspace` (also a caller who does not see W) or `unknown_organization`, 409 `same_organization` or `organization_not_ready`, 500 `move_failed` (nothing changed; the cause is logged, not returned).

## Consequences

- An organization's admins gain or lose a workspace in one step. No O1 grant, offer statement or admin role reaches W after a move. Those who used W through their O1 role keep it as its members when the caller keeps them, which is the default. The bound is the documented cache freshness in other processes.
- A partial rename would make data invisible, not exposed, because names that are not rewritten resolve to nothing. The transaction and the reversal exist to avoid both outcomes.
- Moving a workspace can narrow what it is offered, when O2 offers less. The dry run says so before the user confirms.
- Re-placing other resources between workspaces (a collection, a dataset) is still not supported. `move_container` is the first re-parenting primitive, and later work can reuse it.
