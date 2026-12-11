# An organization's own offer, under the platform's limit

- **Status:** Superseded by `20261211_single_organization_access`
- **Date:** 2026-12-08
- **Updates:** `20261126_access_levels` (point 6), `20261208_default_organization_offer`

> Superseded on 2026-12-11 by `20261211_single_organization_access`: one policy per organization,
> "<O> access", owned by O, in place of the two layers below. "<O> offer", `offer_policy_id` and the
> `/api/platform/organizations/{id}/…` routes are gone; the move `organization_access_v2` folds them.

## Context

"<O> access" is the platform's policy on organization O (owner `abi:`): what O may use. Every workspace's
"<W> access" is a sub-policy of it, so its Denies reach every workspace of O. ADR `20261126_access_levels`
(point 6) has Organization › Access › Features, Services and Modules edit it, "its admins only narrow".
IAM does not let them: the policy is the platform's, and an organization's owner gets 404 ("Policy … not
found") when writing it. The read routes still answer `editable: true` to her.

Since #1899 and #1911, Platform settings › Features › Datasets and Vectors edit the same policy, for an
organization picked atop. If O's admins wrote it, they would reopen what the platform closed.

Epic #1910 has each level edit its own offer: the platform what it offers an organization, the
organization what it offers its workspaces, the workspace what it uses. One policy holds two of them.

## Decision (2026-12-08, #1912)

1. **Two layers.** "<O> access" stays the platform's limit on O, written only by the platform admin
   (Platform settings: Access › Features, Features › Datasets, Vectors…, with the organization picker).
   Below it, a policy O owns, **"<O> offer"** (owner O's container, parent "<O> access"): what O offers
   its workspaces. O's owners and admins write it. They never reopen what the platform closed: the
   platform's Denies are in its chain, and a widening beyond "<O> access" grants nothing (core
   "Sub-policies"); the service also refuses it (422), as for a workspace.
2. **The workspaces hang under it.** Every "<W> access" of O is a sub-policy of "<O> offer". The chain of a
   workspace's bound is "<W> access" → "<O> offer" → "<O> access".
3. **Datasets and vectors.** O closes a namespace or a collection for its workspaces in "<O> offer", as
   `OfferDatasetsDeny` and `OfferVectorsDeny` (the workspace's form). A workspace reads both layers as
   "closed above", naming the one that closes it.
4. **Recorded.** `container_defaults` gains `offer_policy_id` for an organization's row (null for a
   workspace). `ContainerDefaults.record_of` gives it.
5. **Who reads, who writes.** Organization settings › Features (Datasets, Vectors; Models, Search, Files,
   Ontologies in S3) are read by O's owners and admins and by the platform admin, and written by them, in
   "<O> offer". The routes stay `/api/organizations/{id}/offer/…`. `editable` says whether IAM lets the
   caller write the policy read, never more.
6. **A new organization gets both.** `make_org` makes "<O> access" (a copy of "Default organization
   access", or of the source's "<O> access" with `offer_from`) and then "<O> offer" under it. With
   `offer_from`, only the platform's layer is copied: the source organization's own choices are its
   own.
7. **A workspace moved** to O2 is re-parented under "<O2> offer" (the move's `offer_cut.bounded_by`
   meets the whole chain: "<O2> offer", then "<O2> access").
8. **Migration** (`organization_offer_v1`, once, as `api`): for each recorded organization, make
   "<O> offer", record it, move "<O> admins" and re-parent the policies below "<O> access" (point 11). Nothing is closed or opened: a workspace's chain allows exactly what it allowed.
   Idempotent, an organization at a time; a failure leaves that organization as it was, retried at the
   next start. It runs last of the start's moves, after those that still write "<O> access" (search
   sources, ontologies, files, graphs, models, maps), so that the offer copies what they wrote; until it
   ran, the start-up pass makes an organization it finds with no record as before (no "<O> offer",
   "<O> access" held by its admins), which the move then converts.

9. **What "<O> offer" is written as (Q1).** An allow-list in the offer's form, as "<W> access": features,
   modules, models, search sources, ontologies, files… and its Denies. It starts as a copy of the Allows
   of "<O> access" (when made, and in the migration); the platform's Denies stay in "<O> access", which
   applies them through the chain. A feature the platform adds later reaches O's workspaces once "<O>
   offer" offers it too (see Consequences: the platform admin widens it).
10. **The organization's Access pages (Q2).** Organization › Access › Features, Core Services, Modules and
    their levels (caps) edit "<O> offer", within "<O> access" (shown as the ceiling, as a workspace's
    pages show its organization's). "<O> access" is edited from Platform settings alone, at
    `/api/platform/organizations/{id}/…` (the routes of `/api/organizations/{id}/…`, platform admins
    only); the platform's pages pick an organization as `org-limit:<id>`.
11. **Holders and policies (Q3).** "<O> admins" hold "<O> offer" below O, in place of "<O> access". O's
    own policies (Organization › Access › Policies) are sub-policies of "<O> offer". The migration moves
    both: it attaches "<O> offer", detaches "<O> access", and re-parents every policy owned by O or one
    of its workspaces whose parent was "<O> access".

## Consequences

- An organization's admins edit what their workspaces get, and the platform's limit holds whatever
  they do.
- **They narrow, they do not widen.** Core IAM checks "grant only what you hold" where a policy is
  attached and refuses an edit that drops a Deny to anyone the policy restricts
  (`_require_keeps_own_denies`). O's admins hold "<O> offer" below O, so they close and take back in it,
  but widening it (even within "<O> access") and reopening what it closed are the platform admin's, as
  in a workspace, whose admins hold its "<W> access". The organization's pages say so through
  `editable` and the 403 IAM answers. Letting them widen within the limit is a separate decision (hold
  "<O> access" below O as well, or a core change that checks a widening against the parent chain).
- A workspace's chain is one policy deeper (4 of `policy.MAX_DEPTH` 8 with a policy made in it).
- "Default organization access" and the source of `offer_from` stay the platform's layer only.
- Organization settings get a Features group; its pages and Access › Features link to each other.
- Seeded workspaces (the configuration's own) widen both layers of their organization: the
  configuration is the platform's choice, and must reach the workspaces.
- Updates `20261126_access_levels` point 6 (the organization's pages edit "<O> offer") and
  `20261208_default_organization_offer` (the copy is the platform's layer; "<O> offer" is made from it).
