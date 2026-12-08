# What a new organization starts with: "Default organization access"

- **Status:** Accepted
- **Date:** 2026-12-08

> Updated by `20261208_organization_offer_layer`: the copy made here is the organization's "<O> access",
> the platform's layer. The organization's own layer, "<O> offer", is made under it from its Allows; with
> `offer_from`, only the source's "<O> access" is copied.

## Context

A new organization's "<O> access" offered nothing (`container_defaults.nothing_document`): every workspace
made in it offered nothing either, until a platform admin widened the organization's offer, feature by
feature and module by module, in Platform settings › Access. A platform that hosts many similar
organizations redid the same choices each time. A workspace moved into a new organization (ADR
`20261207_workspace_move_between_organizations`) lost everything its new parent did not offer, so the new
organization had to be widened before the move.

"Platform access" (ADR `20261127_platform_offer`) is not a template: it records the features the platform
offers, and is deliberately not the IAM parent of the organizations' offers (its point 5).

## Decision

1. **"Default organization access"**, a policy the platform owns (attached to nobody, the parent of
   nothing), in the offer's form (`workspace_offer`), is the offer a new organization starts with. It is made
   once, at the first start that finds none (`container_defaults.migrate`, `ensure_default_org_offer`),
   **offering nothing**: nothing changes on deploy. Found by its name and its description, so an
   organization named "Default organization" (whose "<O> access" has the same name) is never mistaken for it.
2. **A copy, never a parent.** Creating an organization writes its "<O> access" from that policy's document
   (`default_org_offer.document_for`), once. A later change of the default changes no organization made
   before, and an organization's admins keep narrowing or widening their own offer alone. Making it the
   parent of every "<O> access" would bound every organization by a template, reparent every existing one,
   and turn a later edit of the template into a change of every organization at once.
3. **Or another organization's offer** (`POST /api/organizations` `offer_from`): its "<O> access" is copied
   instead, re-scoped (`names.rebased_json`: what named the source organization names the new one). The
   creator must be able to read the source's offer (`ListOrganizationCatalog` on it); one they cannot read,
   one that does not exist, or one with no offer of its own answers 404, and nothing is made.
4. **Edited with the pages that edit an organization's offer**, at the platform: Platform settings ›
   Access › Features, Modules, Datasets and Vectors list "New organizations" in their Organization picker
   (`/api/platform/default-organization/feature-access`, `/offer`, `/offer/datasets` and
   `/offer/vectors`). Written as the caller: IAM's `iam:UpdatePolicy` decides (a platform admin). A
   feature the platform does not offer cannot be added to it (the ceiling Features shows is "Platform
   access", applied by Nexus as for every organization). The dataset namespaces (or single datasets) and
   vector collections it closes (`OfferDatasetsDeny`, `OfferVectorsDeny`, written within `${scope}`) are
   copied with the rest: a new organization starts with them closed for its workspaces, and its own
   admins (or the platform admin) reopen them in its offer. Access levels are not edited there: an
   organization's admins set them.
5. **A move keeps Settings.** The move's plan no longer lists Settings among the features the new
   organization does not offer: no offer switches it (`feature_flags.PINNED_FEATURES`), so it is kept and
   never named as trimmed.

## Consequences

- A platform admin sets the default once; every organization made afterwards starts with it, and a
  workspace moved into one keeps what that default offers. Its dataset and vector closures included: a
  namespace or a collection the default closes stays closed in an organization made from it until that
  organization's offer reopens it.
- Two organizations made from the same default drift apart as their admins change them: by design.
- Organizations made before this change keep their offer; the default does not reach them. An organization
  made while the moves are pending (or by the start-up pass, for one with no record) still starts offering
  nothing, as before.
- The New organization form gets a "Starts with the offer of" picker: the platform default (first, picked)
  or an organization the caller lists.
