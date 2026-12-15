# Platform Files and Organization Files in a workspace: the double check

- **Status:** Accepted
- **Date:** 2026-12-11
- **Issue:** #1988
- **Amends:** `20261125_offer_gives_outside_resources.md` (how the given Files sections are read).

## Context

A workspace's offer ("<W> access") gives its people what lies outside it. Its Files part is
`GivenPlatformFiles` and `GivenOrgFiles` (`off`, `read`, `write`). IAM reads each given
statement as a grant to the people of W while they belong to W. The grant names absolute
resources: `abi:nexus:platform_file/*` and `<O>/nexus:file/organization/*`.

So IAM's answer to "may this user list Platform Files" is per person, not per workspace:

- Someone W1 gives Platform Files to holds them in every other workspace they belong to.
- A platform admin holds them everywhere.
- An organization's admin holds its Organization Files in every one of its workspaces.

Nexus asked exactly that question:

- `may_use_platform_files(user_id)`;
- `GET /api/files/views` and the files routes (`ListPlatformFiles` at the platform,
  whatever the `workspace_id`);
- for Organization Files, `ListOrgFiles` at the organization.

So a workspace whose offer has Platform Files `off` still showed them, and so did the data a
module builds on them. Remote modules had the same leak. They ask IAM
`explain(nexus:ListPlatformFiles, abi:nexus:platform_file/platform, principal_id=user)`,
which answers the same in every workspace.

Other workspace features already use a double check: what `filter_scopes` lists is IAM's
decision, then narrowed by the workspace's offer (`offer_of`).

## Decision

1. **The double check.** In workspace W, Platform Files, or W's own organization's
   Organization Files, are available only when both hold:
   1. IAM lets the user use them. A platform admin may.
   2. W's offer gives them, in `read` or `write` mode.

   A write (`Put*`, `Delete*`) needs `write`. The offer is read through
   `AUTHZ.files_offered`, over the cached `offer_of`, which a change of an offer forgets.
   - A workspace whose offer cannot be read (no record, or a policy that is no
     allow-list yet) is not narrowed, as `filter_scopes`.
   - Both drives are off for a workspace IAM does not know, and while the sets wait to
     become policies (`upgrading()`).
2. **Outside a workspace nothing changes.** A request with no `workspace_id` gets IAM's
   decision on Platform Files alone. Organization Files always come from a workspace.
3. **One decision in Nexus** (`services/files/drive_access.py`) is used by:
   - `GET /api/files/views?workspace_id=`;
   - every files route reached with a `workspace_id`;
   - `may_use_platform_files(user_id, workspace_id, write=)` and `may_use_org_files` for
     in-engine modules;
   - the remote app proxy.

   In a view (`view_as`) it is the person's decision in the viewed workspace.
4. **Remote modules get the decision with the request.** When Nexus forwards a browser
   request to a module's app, it adds the decision for the grant's user in the grant's
   workspace: `HttpRequest.platform_files` and `org_files`, each `off`, `read` or `write`.
   - A link made in a view gets at most `read`.
   - While IAM is not there, both are `off`.

   The SDK's app host keeps the two fields only when discovery verified a user **and** the
   verified actor speaks for Nexus. Otherwise it clears them. The actor is Nexus's service
   account (`api`), or the host's own account: Nexus calls an app for a signed-in user with
   a delegation addressed to the host, and IAM's token exchange names the module whose
   host it is as the actor, never `api` (#2000 amendment). Only a first-party identity
   exchanges a delegation for another account, and discovery checks it is addressed to
   this host. It hands
   them to the app as `request.scope["abi"]["files"]`. `naas_abi_sdk.drives`
   (`may_use_platform_files(request, write=)`, `may_use_org_files`, `drive_mode`) reads
   them. An empty or unknown mode, from an older Nexus for example, reads `off`.

### Options considered for modules

- **An SDK helper over an existing RPC (IAM `explain`, `authorize`).** Rejected. IAM cannot
  answer "in this workspace": a given statement is a grant to the person, and the narrowing
  by W's offer is Nexus's rule. A module would also need to read "<W> access" itself:
  permission to read policies, the policy's id (Nexus's records) and the offer's parsing,
  duplicated outside Nexus.
- **A Nexus-answered NATS request** (`abi.nexus.…`, like the `abi.mod` and `discovery`
  subjects). Rejected for now. Nexus serves no NATS subject today. It would need:
  - a new responder and its broker permissions;
  - a manifest permission for the modules that ask;
  - a way for Nexus to tell which modules may ask about which users.

  It would also cost a round trip per check. It would serve callers that have no request
  (a scheduled job, an agent turn), but none needs it yet.
- **A fact carried with the request** (chosen). Nexus already decides who the user is and
  which workspace the app is opened in, and sends both with the request. The drives
  decision joins them. The design:
  - one decision, Nexus's, which the files routes also use;
  - no new subject, no new permission, no IAM call from the module;
  - it is never browser-controlled: Nexus computes it from the grant, and the host keeps
    it from Nexus alone.

## Consequences

- **What admins will notice.** A platform admin no longer sees Platform Files, nor an
  organization's admin its Organization Files, in a workspace whose offer does not give
  them. The same goes for people given Platform Files by another workspace. The routes
  refuse them there with a 403:
  - "Platform Files are not available in this workspace";
  - "… are read-only in this workspace" for a write where the offer gives `read`.

  To use them in W, give them in W's offer (Workspace settings > Files).
- **Workspaces without Organization Files in their offer.** Such a workspace no longer
  shows Organization Files to anyone, its organization's admins included. Before, an
  organization's role alone was enough.
- **Remote modules** must stop calling IAM `explain` on `abi:nexus:platform_file/platform`
  for the user. They read `request.scope["abi"]["files"]` (`naas_abi_sdk.drives`) instead.
  - Updating the SDK before Nexus fails closed (`off`).
  - The manifest permission that allowed `explain` on the user (if any) can go.
- **The answer is per request.** A job started from an app request gets it as an input. A
  module that needs the decision without a request (a scheduled job, an agent turn) has no
  supported way yet. A Nexus-answered request (option 2) is the path when one does.
- **Per-request cost.** A forwarded request reads the offer (cached 30 s and forgotten on
  change) and asks IAM only when the offer gives a drive: at most five decisions.
- **Not narrowed here:** the object storage half of the given sections (`GivenPlatformFiles2`,
  `GivenOrgFiles2`). IAM still decides it per person, with no workspace. Code that reads
  the platform drive with the person's own object storage rights from a workspace must
  ask the files decision first.
