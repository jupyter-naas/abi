# A graph shared with its organization, and given at creation

- **Status:** Accepted
- **Date:** 2026-12-02
- **Amends:** `20261125_offer_gives_outside_resources.md` (the Graphs part of a workspace's offer).
- **Issue:** #1716 (epic #1714)

## Context

A workspace's offer ("<W> access") gives its people the graphs that lie outside it (`given_graphs`): `GivenGraphs` and `GivenGraphsWrite` name each graph, and `GivenGraphsAll` ("read all graphs, including future graphs") names every graph of the organization. Settings › Graphs edits it after the fact, one workspace at a time.

Epic #1714 asks that a graph be given when it is created: to the creating workspace (always), to other workspaces the creator administers, and to the organization (every workspace of it) for organization admins. The organization can only receive a graph today through `read_all`, which is the platform admin's and covers every graph.

A given statement is a grant to the people of the container whose bound holds it (core IAM, "Given statements"). "<O> access" can't carry one for the workspaces' people. It is the platform's policy, held by "<O> admins" below O, and is no bound of a membership group. "<O> people" doesn't hold every workspace's people either: someone with a role only in a workspace is not in it.

## Decision

1. **A per-graph organization grant is a section of each workspace's offer: `GivenGraphsOrg`.** It is an Allow of the read actions (list and read) on each graph the organization shares, named as IAM placed it. It sits in every workspace of the organization, and the level still caps it (a Viewer reads, and so does a Member: it gives no write). `WorkspaceGraphPolicyConfig.organization` and `Offer.graphs_org` read it back.
2. **The organization's admins write it.** `FeatureAccessService.share_graph_with_organization` writes the same name into the access policy of every workspace of the organization, as the caller. Those policies are the sub-policies of "<O> access" that a workspace owns, listed as Nexus (`api`). IAM's held check applies: an organization admin holds its workspaces' graphs, while a workspace admin holds only their own workspace's graphs. Nexus checks `UpdateOrganization` first.
3. **A workspace made later starts with it.** `ContainerDefaults.workspace_created` adds the organization's shared graphs to the new offer. These are the `GivenGraphsOrg` names its siblings hold (`container_defaults.organization_graphs`).
4. **The workspace's own editor keeps it.** Settings › Graphs shows the organization's grants (the `organization` list). A save keeps them as they are: the workspace admin neither drops nor adds one.
5. **Given at creation.** `POST /api/graph/create` takes `access`: a list of `{kind: workspace | organization, id, access: read | write}`. Before anything is made, each target is decided on the server (`workspaces/access_targets.authorize_targets`); the client's list is never trusted.
   - The creating workspace is always included and never a target.
   - Another workspace needs `UpdateResourceAccess` on its `graphs` (an admin there).
   - The organization needs `UpdateOrganization`: it must be the creating workspace's own, and it is given read only.

   The grants are then written as the caller (`graph/sharing.share_new_graph`). If one fails, the grants already written are taken back and the graph is discarded. `GET /api/workspaces/{id}/resource-access/{kind}/targets` answers the form with the same decisions. Both are written for any resource kind, so an ontology (#1718) reuses them.
6. **Graph IRIs carry no uuid.** A graph is `<namespace>graph/<slug>` (`ontology_iri.graph_iri`). A slug already taken by a graph or a `KnowledgeGraph` record, in any workspace, is refused with 409. A label that gives no slug is refused with 400.

## Consequences

- One write per workspace of the organization when a graph is shared with it, and an offer section that is the organization's, held in each workspace's policy. This is the precedent Maps set ("writes the offer of each workspace a change touches"). No core change was needed, and IAM still enforces every read.
- A workspace that leaves the organization keeps the section until its offer is rewritten. Moving workspaces between organizations is not supported today.
- Taking a graph back from the organization (`shared=False`) exists in the service. No page offers it yet.
- Shares made at creation are partially atomic. A failure undoes the grants already written, and the graph is discarded as `api`, because its creator may be a Member who can't drop it.
