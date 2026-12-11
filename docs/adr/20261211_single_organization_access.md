# One policy per organization: "<O> access", owned by the organization

- **Status:** Accepted
- **Date:** 2026-12-11
- **Supersedes:** `20261208_organization_offer_layer`
- **Updates:** `20261126_access_levels` (point 6), `20261208_default_organization_offer`

## Context

ADR `20261208_organization_offer_layer` gave each organization O two policies: "<O> access", the
platform's limit on O (owner `abi:`), and under it "<O> offer", O's own (owner O), held by "<O> admins"
below O, the parent of every "<W> access" of O and of O's own policies. The platform's pages edited the
limit (`/api/platform/organizations/{id}/…`, target `org-limit:<id>`), the organization's pages the
offer.

The second layer protected nothing more. O's admins hold "<O> offer" below O, so core IAM already lets
them only narrow it ("grant only what you hold", `_require_held`; an edit dropping a Deny that restricts
them is refused, `_require_keeps_own_denies`): widening it, even within the limit, and reopening what it
closed were the platform admin's anyway, as for a workspace's admins and "<W> access". The limit only
said again what the offer said, one policy deeper in every chain, with two pages and two routes for one
choice, and a migration to keep both in step with every start-up pass that writes an organization's
policy.

## Decision (2026-12-11, #1910)

1. **One policy per organization.** "<O> access" is what "<O> offer" was: owner O's container
   (`scope=container`), **no parent**, held by "<O> admins" below O. Every "<W> access" of O and O's own
   policies are sub-policies of it. "Platform access" keeps applying through
   `feature_flags.deployment_catalog`, not as a parent.
2. **Who writes.** O's owners and admins edit it and only narrow (IAM: 403 on a widening or a reopening).
   The platform admin edits it too, and opens and closes. Organization settings and Platform settings
   (the organization picked atop) both edit it at `/api/organizations/{id}/…` (target `org:<id>`); the
   routes `/api/platform/organizations/{id}/…` and the target `org-limit:<id>` are removed.
3. **A workspace reads it as "closed above"**, naming "<O> access". Whether the platform or the
   organization closed something is no longer told apart.
4. **A new organization** gets "<O> access" as a whole copy of "Default organization access"
   (`default_org_offer`), or of the source's "<O> access" with `offer_from`, owned by O.
5. **Removed:** "<O> offer" (`make_org_offer`, `org_offer_id`, its name and description),
   `container_defaults.offer_policy_id` (field and column use; migration 0082 deleted, the column is left
   where it was added and no longer read or written), the move's `offer_cut.bounded_by` chain through it.
6. **Migration** (`organization_access_v2`, once, as `api`, last of the start's moves, an organization
   at a time; a failure takes that organization back and is retried at the next start; a report is
   logged). It replaces `organization_offer_v1` and handles both states a deployment can be in:
   - **Never ran `organization_offer_v1`** ("<O> access" is the platform's): "<O> access" is given to O
     in place with core IAM's `move_policies` (same id, same document, attachments and sub-policies
     kept). Where IAM refuses (e.g. a raw Allow only the platform may own), an O-owned copy with the same
     name, description and document is made, attached to "<O> admins" before the old one is detached,
     the policies below are re-parented to it, the record is updated, and the old policy is deleted.
   - **Ran `organization_offer_v1`** (two layers): "<O> offer" becomes "<O> access": renamed, its
     description replaced, its parent dropped, and its document made the **effective intersection** of
     both layers (Allows the limit no longer allows dropped, the limit's closures and Denies added, the
     lower level caps kept), so no workspace gains or loses anything. Holders and sub-policies left on
     the old limit move to it, the record points at it (the offer column cleared), and the platform's
     old policy is deleted.
   The start-up passes (`plan_and_apply`, `align_names`, the late-organization pass, seeded offers) all
   make and widen the single layer.

## Consequences

- One page, one policy, one route per organization feature, for the organization and the platform; a
  workspace's chain is one policy shorter.
- **Lost:** the attribution "closed by the platform" versus "closed by the organization"; a workspace
  sees only "closed above" ("<O> access").
- **Lost:** a place for the platform to bound what an organization's admins could widen to. Letting O's
  admins widen within a platform limit (rather than only narrow) would need a separate limit again, or a
  core change that checks a widening against something other than what the editor holds.
- The `offer_policy_id` column stays in deployments that ran migration 0082, unused; dropping it is left
  for a later migration if it ever gets in the way.
- Supersedes `20261208_organization_offer_layer`; updates `20261126_access_levels` point 6 and
  `20261208_default_organization_offer` (the copy is the organization's one policy).
