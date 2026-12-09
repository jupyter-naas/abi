# IAM admin pages - AGENTS.md

## Purpose

The Nexus side of the IAM admin UI: policies, attachments, groups, service accounts and keys, module permission
approvals, the access simulator and the audit of every change.
Every call is IAM's, made **as the signed-in user**: IAM's `iam:*` actions decide what each page may read and change
([`libs/naas-abi-core/.../services/iam/AGENTS.md`](../../../../../../../../../naas-abi-core/naas_abi_core/services/iam/AGENTS.md)).
Nexus adds no role check of its own.

## Files

| File | Role |
|---|---|
| `port.py` | `IamGateway`: IAM bound to a user (`bind`), the catalogs, whether a type is listed (`listable`), and the engine's own name lookups |
| `service.py` | `IamAdminService`: the use cases, audit (`run_audited`), the `access` view, the empty-list-is-a-refusal rule, `publishers` and `resources` (what the caller may grant, by publisher; what they may list) |
| `narrowing.py` | What narrowing a manifest means: Allow patterns may be removed, never added; Deny stays |
| `views.py` | IAM records as the JSON the pages read; a key's value only in `created_key` |
| `runtime.py` | Builds the service (engine IAM + `default_audit_log("iam.")`, the event log, #1866); tests `configure` another |
| `adapters/secondary/engine.py` | `EngineIamGateway`: the engine's IAM in process, acting as the user from the verified session |
| `adapters/primary/iam_admin__primary_adapter__FastAPI.py` | `/api/iam/admin/*`; each route `declares` the `iam:*` action it performs |
| `testing.py` | `MemoryAudit` (remembers records; `broken` makes every write fail) |

## Routes

`/api/iam/admin` (session only, like the rest of `/api/iam/`):

- `GET /access?scope=` the actions the caller may do (platform, or attachments and that level's policies and groups
  at `scope`; at a scope, what the platform alone administers is false; no role feature defaults exist to
  report: no role brings a feature, a policy does; at the platform also `nexus:ReadSystem` and the accounts'
  `nexus:ListUsers`, `InviteUser`, `UpdateUser`, `SuspendUser`, `ResumeUser`, `DeleteUser`, on
  `abi:nexus:user/-` as their routes ask them, false at a scope: `services/accounts`; and the drives'
  `nexus:ListDrives` on `abi:nexus:drive/-`, likewise: `services/drives`);
  `GET /catalogs?scope=&parent=` (only the actions the caller may grant
  at `scope`, the platform by default, and the types they name: a catalog with none is left out; with `parent`,
  within that policy, as `/grantable`)
- `GET /grantable?scope=` what the caller may grant at `scope` (IAM's `grantable`: per catalog, its `publisher`,
  the actions, the `resource_types` each acts on and the resource patterns they hold there, `${scope}` or
  `${scope}/…`, minus their Denies), for the policy builder; any caller, about themselves, like `/access`.
  `&parent=<policy>`: what a sub-policy of it may grant there, within its chain (IAM's `grantable(parent=)`: 403
  for a parent the caller may neither derive from nor read); `&derive=true` for a new sub-policy, the parent
  refused as creating it would (403 not derivable, 422 owner or depth). `/publishers` and `/catalogs` take both
- `GET /publishers?scope=` the same by publisher (core's `publishers.by_publisher`): the engine, then naas_abi,
  then the modules by key (`{id, kind, types: [{service, type, description, id, placement, container, listed,
  module, actions: [{action, name, level, description, resources, excluded}]}]}`); a type appears only with an
  action the caller may grant, a publisher only with such a type; `listed` says whether `/resources` lists it
  (false: offered as wildcards). A module's agents, apps, workflows and pipelines come from the module listing
  (`modules/scopes.exposed_types`, read as Nexus, then narrowed to what the caller may grant). Any caller,
  about themselves
- `GET /resources?scope=&service=&type=&q=&cursor=&module=&limit=` the existing resources of a type at `scope`
  that the caller may list (IAM's `list_resources`, as the caller): `{scope, service, type, items: [{name, id,
  label, description}], next_cursor, listed}`. A stranger gets an empty page, not a 403; an unknown type is a 404,
  a malformed scope a 422. `module` keeps one module's items of the `module` catalog. Any caller
- `GET|POST /policies` (`?scope=`; the body's `scope` is the owner, its `parent` the policy it is a sub-policy
  of), `GET|PUT|DELETE /policies/{id}`, `POST /policies/validate?scope=` (`document` or YAML/JSON `text`).
  A policy carries `parent_id`; `GET /policies/{id}` adds `parent` (`{id, name, owner_scope, managed}`, the
  name read as `api` for the id the caller sees, null fields when it cannot be) and `sub_policies` (those below
  it the caller may list, IAM's `list_sub_policies`). `PUT` takes `parent`: absent keeps it, `null` or `""`
  removes it, an id sets it. Deleting a parent that has sub-policies is a 409 naming them
- `GET|POST|DELETE /attachments` (`?scope=`, `?principal_id=`, `?policy_id=`; without `scope`, at every level, each
  attachment kept by IAM where the caller may `iam:ListAttachments` it; `GET` takes `principal_id` repeated, at most
  `MAX_PRINCIPALS_PER_READ` (100, else 422): each one's rows in the order named, as one request each would answer
  them, each policy and principal named once: a person's groups in one read, #1608), `GET /attachable-policies?scope=`.
  `POST` at a container attaches to a user only once related to its top container (an attachment of their own within
  it: a membership, an accepted invitation; `IamGateway.belongs`), unless the caller may attach the policy unscoped
  (the platform admin): anyone else is invited, and an unrelated user is answered 404, as an unknown one, with no
  profile. So every profile these routes name is of a principal related to a level the caller administers. An
  attachment carries `policy_owner_scope` (where its policy is owned, read as `api` for the id the caller sees), so a
  page links each row to the policy at its owner
- `GET /principals` (`?kind=&after=&q=`: `q` is IAM's search text, `list_principals(text=)`), `GET /principals/{id}`,
  `GET /principals/{id}/groups` (IAM's `list_principal_groups`: the groups of the principal the caller may
  `iam:GetGroup`, at every level; empty, not a 403, for a principal they see nothing of),
  `POST /principals/{id}/suspend|resume`
- `GET|POST /groups` (`?scope=`; the body's `scope`, or `org` alone, which names that organization's container, is the owner;
  `GET` is a page in IAM's order, `?after=&limit=` (1 to `GROUPS_PAGE_MAX`, 500; IAM's 100 by default) with `next_after`,
  and `?member_counts=true` adds each group's `member_count`: decided in one `filter("iam:GetGroup", …)` as
  `GET /groups/{id}` decides each, null where that detail would be refused, a view's outside included; no member is
  named, so the Groups list reads no detail per group, #1608), `GET|DELETE /groups/{id}`, `PATCH /groups/{id}` (`{name}`: a rename, IAM's `update_group`, `iam:UpdateGroup`), `PUT|DELETE /groups/{id}/members/{member}`,
  `PUT|DELETE /groups/{id}/idp-mappings`. A group's view carries its markers (core #1584): `membership_of`
  (the container its members are members of, "<W> workspace") and `level_group` ("Viewers", "Members").
- `GET /capabilities?scope=` (`iam:ListGroups` at the level) and `POST /capabilities` (`{capability, scope}`,
  `iam:CreateGroup`): the capability groups (`../iam/capabilities.py`) of a level, an organization's "Workflow
  runners" (a workspace's scope names its organization's) and the platform's "Models · all"; each
  `{capability, name, owner_scope, group_id, policy_id, can_create}`. POST makes one on demand, idempotent, as
  `api` (`IamGateway.capability`) once the caller is checked: `iam:CreateGroup` there, plus `iam:CreatePolicy`
  there (Workflow runners) or `iam:AttachPolicy` at the platform (Models · all). Workflow runners is bounded by
  "<O> access" (`org_access_of`, `container_defaults`); an organization without one is refused (422).
- `GET|POST /service-accounts`, `DELETE /service-accounts/{id}`, `GET|POST /service-accounts/{id}/keys`,
  `DELETE …/keys/{key}`, `POST …/keys/{key}/rotate`
- `GET /manifests?status=`, `POST /manifests/{principal}/{sha256}/approve` (optional narrowed `document`) and `/reject`
- `POST /simulate` (`principal_id`, `action`, `resource`); `GET /audit` (`require_superadmin`; IAM's and the System app's changes, `type`)
- No set route: `/sets` and `/sets/{org}[/workspaces/{ws}]` are gone with the sets (what an org or a workspace
  uses is its access policy, edited as any policy here)

Every `scope` (a query parameter or a body field) is a container's name or the platform's, as core names them
(core `services/iam/AGENTS.md`, "Resource names", "Attachments and scope"): `abi:` for the platform,
`abi:nexus:organization/<org>` for an organization, `abi:nexus:organization/<org>/nexus:workspace/<ws>` (or
`abi:nexus:workspace/<ws>` for a workspace in no organization) for a workspace, and an attachment's scope may be
below a container, `<container>/*`. Nexus builds them with `services/iam/names.py`; IAM validates them (422).

## Rules

- **Act as the user.** `bind(user)` takes the identity from the request's verified context (`AUTHZ.context`), never a
  request field. `api` is not widened for this: it stays out of IAM's administration.
- **Name the action with `declares`.** The route matrix needs it; the check is IAM's, inside the call. A read that
  travels as POST or a caller-only route goes in the matrix's allowlists with its reason.
- **A list that comes back empty for a caller who may list nothing is a 403** (`_listing`), not an empty page. One
  principal's or one policy's attachments across levels (`/attachments?principal_id=` or `?policy_id=`, no `scope`)
  are not: IAM kept each attachment the caller may list, so an empty answer says only that there is none to show
  them, and a 403 would be decided at the platform, where an organisation's or a workspace's admin never holds it.
- **Audit before the change** (`_change`): no record, no change; the record names the actor, the operation, the
  resource and a short detail, never a key's value or a policy's text. A new change operation goes through `_change`.
- **Keys:** the value is in `created_key`'s answer only (`Cache-Control: no-store`); never log or audit it.
- **Narrowing** is checked here (`narrowing.py`): IAM's `approve_manifest` checks that the approver holds what the
  approved document grants, not that it is no wider than what the module submitted.
- **A grant beyond what the caller holds** (IAM's `GrantNotHeldError`, "Grant only what you hold" in core's
  `services/iam/AGENTS.md`) is a 403 whose detail is IAM's message: the statement, action and resource the caller
  does not hold. Creating or editing a policy, attaching one, adding a group member and approving a manifest all
  answer it.
- **Never format a scope.** A scope, an owner and a resource are built by `services/iam/names.py` (or core's
  `names`) and parsed by them: a group's `org` in its view is `names.org_of(owner_scope)`.
- Names of principals and policies in a list are read as `api` (`gateway.principal`, `gateway.policy`) for ids the
  caller already sees through a list IAM let them read.

## Decisions

- **The pages are IAM calls made as the signed-in user.** `services/iam_admin` binds the engine's IAM to the
  user's own `CallContext` (their IdP groups included) and calls it in process. IAM's `iam:*` actions decide each
  page and button; Nexus adds no role check and no list of "who is an admin". `GET /access` asks IAM which actions
  the caller holds, so the pages show only what will answer. `api` keeps its enumerated statements: acting as the
  user is what keeps `api` out of IAM's administration.
- **Scopes are container names.** Decision: the pages take and show the scopes and owners IAM stores, container
  names (an organization's, a workspace's, `abi:` for the platform; an attachment may be below a container,
  `<container>/*`), never fields of an `abi:<org>:<ws>` scope: the grammar before container paths is gone from
  every route. A scope below a container answers, in `access`, `catalogs`, `validate` and the lists of policies
  and groups, for that container (`_owner_of`, `names.container_of_scope`); a group is created with IAM's
  `create_group(name, scope=)`, the body's `org` read as that organization's container. Consequences: an
  organization's page passes `abi:nexus:organization/<org>`, an organization's owners and admins attach below it
  with `abi:nexus:organization/<org>/*`, and a policy written for a scope says `${scope}` (the container itself)
  or `${scope}/<service>:<type>/…` (what it holds). A page that still sends `abi:<org>:-` is refused (422).
- **One UI, one API, the scope a parameter.** Decision: attachments, policies and groups are the IAM types
  named in an org's and a workspace's container (attachments at their scope, policies and groups at the scope that owns them:
  core `services/iam/AGENTS.md`, "Owner scopes"), and every route takes the scope as a parameter: `POST
  /policies` and `POST /groups` create at the body's `scope`, `GET /policies?scope=` and `GET /groups?scope=`
  list that level's own plus what the caller may attach there from above (IAM's `list_policies` /
  `list_groups`; a policy from above only where the caller may list it at its owner or where it is attached
  at that level or above, so no organisation's admin sees another's "<O> access"), `GET
  /attachable-policies?scope=` (`&principal_id=`) the policies the caller may attach there, as IAM's
  `attachable_policies` decides them (leaving out a policy owned by another org or workspace, one owned above
  that the caller may not know of there and, at a scope, a platform policy with a Deny outside `${scope}` for
  anyone but the platform admin, as IAM refuses it; a right to attach without one to list still offers the
  level's own), and `GET /access?scope=`, `/catalogs?scope=`,
  `/grantable?scope=` and `/policies/validate?scope=` answer for that level (a scope below a container, in these
  and in the lists, answers for that container). One web module serves every level (Nexus `AGENTS.md`, "Access
  UI module"): the pages of Platform settings, Organization settings and Workspace settings › Access mount it
  with their scope, and `GET /access?scope=` alone decides its pages and buttons. Consequences: an org or
  workspace admin holds, at their scope, the attachment actions and that level's policies and groups, and
  nothing else of IAM; members and viewers hold none of it. Service accounts and keys, module approvals, the
  simulator, IdP mappings and the audit are the platform's: `access` answers their actions (`_PLATFORM_ONLY`,
  `nexus:ReadSystem`) false at any scope, the platform admin's included, so only the platform's page shows them.
  The Platform Settings sidebar shows each page of Access for an action of it `GET /access` grants (Policies:
  `iam:ListPolicies`, `iam:CreatePolicy` or `iam:ListAttachments`; Groups: `iam:ListGroups`; and so on), and the
  tables and System only with `nexus:ReadSystem`: a delegated IAM admin without it sees those pages alone, a
  stranger a 403; Organization and Workspace settings show their Policies and Groups on the same rule at their scope.
- **Every change is audited, fail-closed.** The System app's `run_audited` and audit adapter are reused: a
  `requested` record is written first and nothing changes if it cannot be (503); `succeeded` or `failed` (the
  exception type only) follows. IAM's records are events of the IAM change types (`abi:iam/PolicyChange`,
  `PolicyAttachmentChange`... by operation, `event_audit_log.py`, #1866), with the actor, the operation, the resource and a short detail (a name, a scope), never a key's value
  or a policy's text. A refused attempt is a record too. The joins and leaves made for someone
  (`MEMBERSHIPS`, `audit.audit_group_change`) are recorded once made, as `GroupMembershipChange` events, and
  show here too; invitations are audited by their own routes; the platform's accounts
  (`services/accounts`: inviting, renaming, superadmin, suspending, resuming, deleting a user) write theirs here,
  so the Audit section shows them beside IAM's. The start, stop and refused starts of a view as another person (`services/view_as`: `iam.view_as_start`,
  `iam.view_as_stop`) are in the same log and show there too. The Audit section also shows the System app's changes
  (`abi:sysadmin/ResourceChange`, `ResourceReveal`, `JobChange`, `AgentRunChange`) and the "Other change"
  (`abi:AdminChange`) of an earlier release's operation copied from `audit_logs`, as that table held them all:
  `GET /audit` lists the types it answers (`audit_labels`), filters on one (`type`, a 422 for any other) and says
  each change's `type` and `service`.
- **Policies are edited visually or as text, and IAM validates both.** The editor autocompletes actions from the
  registered catalogs and resources from the name grammar; the text view takes YAML or JSON. `POST
  /policies/validate` returns every error IAM lists (and the normalized document), so the editor shows them as the
  user types and a save refused for them says the same. With `?scope=` at an org or a workspace it also applies the
  rule of a policy that level owns (core's `check_owned_document`: every pattern `${scope}` or `${scope}/…`), so a document
  it calls valid there is one `POST /policies` with that `scope` takes.
- **Keys are shown once.** Creating or rotating a service account's key returns its value in that one answer
  (`Cache-Control: no-store`); IAM keeps a hash, the audit and every list never carry it, and the page holds it in
  component state until dismissed.
- **A manifest is approved as submitted, narrowed or rejected, never widened.** IAM's `approve_manifest` takes any
  valid document the approver holds, so the API checks the narrowing itself (`narrowing.py`): an Allow statement may
  lose actions and resources, none may gain or appear, and Deny statements stay exactly as submitted (dropping one
  widens). A delegated approver approves no more than they hold: narrow what they do not.
- **Nothing lists more to someone who may grant less.** Decision: `/publishers`, `/catalogs` and
  `/api/modules/scopes` answer from IAM's `grantable` at the scope, as the caller, and `/resources` from IAM's
  `list_resources`, as the caller; none answers from the registered catalogs or the module listing alone.
  Consequences: a user holding only agent A and `iam:CreatePolicy` sees A and `iam:CreatePolicy` and nothing
  else, in every one of them; an admin who holds no module scope sees no module there; the editor's validation
  still reads every registered catalog, so a document naming what the caller may not grant is refused for that
  (`GRANT_NOT_HELD`), not as unknown. `/publishers` and `/resources` need no permission, like `/grantable`: they
  say only what the caller already holds or may list (the route matrix lists them with the caller-only routes).
- **The policy builder offers what the caller may grant.** `GET /publishers?scope=&parent=` is IAM's `grantable`
  by publisher (within a sub-policy's parent), so the builder and IAM's refusal agree: what it lists is what the
  caller holds at that scope (it may list less, never more). It needs no permission: it says only what the caller
  holds, and of a parent only what the caller may derive from or read.
- **No modules × workspaces page.** Decision: the sets are gone (core `services/iam/AGENTS.md`, "Policies are
  the one place access is decided"), so is the page that edited them, its routes and the directory port that named
  its rows. Consequences: what an organization or a workspace uses is its access policy ("<O> access", "<W>
  access", made by the upgrade: `../iam/AGENTS.md`, "The upgrade"), edited, narrowed and derived from here like
  any policy; `GET /access` reports no `iam:GetSet` or `iam:PutSet`.
- **The simulator is `explain`.** "Can X do Y on Z" is IAM's `explain` on the principal (`iam:Explain`): the answer
  names the deciding side, policy, statement, attachment, scope and group, and shows the statement when the
  caller may read its policy; for a sub-policy, `bounded_by` (each parent's statement that allowed it too) and
  `through` (the sub-policies a parent's Deny was reached by).
- **Sub-policies are IAM's, passed through.** Decision: `POST` and `PUT /policies` hand `parent` to IAM's
  `create_policy` / `update_policy` as the user, through `_change` (the audit detail says `sub-policy of <id>`,
  `parent <id>` or `no parent`); every rule (one parent, a cycle, a chain deeper than 8, a missing parent, an owner
  outside the parent's, derive only from what you hold, grant only what you hold within the chain, no deleting a
  parent) is IAM's, so its refusals come back as they do over NATS and through the SDK: 403 (`PERMISSION_DENIED`,
  `GRANT_NOT_HELD`), 404, 409, 422 with IAM's message. Consequences: the editor shows a policy's parent and keeps it
  on save (it leaves `parent` out of the `PUT`); choosing a parent and the tree of policies are the builder's
  (a later change).
- **A workspace's admins edit its access policy at the workspace.** *Decision:* "<W> access" is owned by the workspace
  (`../iam/AGENTS.md`, "Access policies and default groups"), so Workspace settings › Access › Policies
  lists it as the workspace's own, with its sub-policies below it, and opens it in the editor with the builder within
  "<O> access": `/publishers?scope=<W>&parent=<O access>` answers its editors (core's `grantable` for whoever may update
  a sub-policy of the parent at the scope), though they may neither read "<O> access" nor derive from it.
  *Consequences:* the builder offers what the editor holds within the organization's access (a feature the organization
  does not have is not offered); a statement written by hand naming what the parent allows nowhere is a 422 with IAM's
  words ("… which pol_… (Acme access), above it, does not allow …: it would grant nothing"), never a policy that grants
  less than it says; a widening beyond what the editor holds is a 403 (`GRANT_NOT_HELD`).
- **A principal's and a policy's access at every level are IAM's lists.** *Decision:* the person's page, the group's page
  and a policy's attachments (Nexus `AGENTS.md`, "Access UI module") read `/attachments?principal_id=` and
  `?policy_id=` without a scope, `/principals/{id}/groups` and, at the platform, `/principals?q=`; the filtering is
  IAM's (`list_attachments`, `list_principal_groups`, `list_principals(text=)`, in process, over NATS and in the
  SDK), Nexus adds none. *Consequences:* the platform admin sees everything a person holds, an organization's admin
  what is inside the organization, a workspace's admin what IAM lets them list, a member nothing (empty lists: across
  levels nothing is refused, each row is kept or not); a workspace's policy attached nowhere reads as attached nowhere
  to its admin; the search finds no one for whoever may not list principals (a 403, as the list).
- **The routes take a session only** (the `/api/iam/` prefix): an API key cannot administer permissions.
- A user holding a custom role with only `iam:ListPolicies` gets exactly that page; a stranger gets 403 on all of
  them. Group and service-account deletion keep the id (IAM's rule); the lists hide deleted ones.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam_admin --import-mode=importlib --no-cov -q
```

The route tests run a real IAM on the memory store (`team` fixture: `owner`, `admin`, `member`, `viewer`,
`stranger`; plus `root`, a platform admin, and `lister`, who holds only `iam:ListPolicies` on
`abi:iam:policy/*` and `abi:*/iam:policy/*`, every policy wherever it is owned). The `ws2` fixture adds `ws-2` of `org-1` with
`ws2admin` and `colleague`, and `outsider` in another org: a workspace admin's and an org admin's policies
and groups.

`adapters/primary/iam_admin__primary_adapter__FastAPI_access_views_test.py` runs a person's access as each viewer may list
it (Bob, a member of org-1, of its ws-2 and of another organisation's "Ontology demo", with a policy there and a
group's policy at ws-2): the platform admin, org-1's admin, ws-2's admin and a member; a policy's attachments, an
unattached one and a person holding nothing as empty lists to ws-2's and org-1's admins; the search.

`adapters/primary/iam_admin__primary_adapter__FastAPI_publishers_test.py` runs `/publishers`, `/resources` and the
narrowed `/catalogs` on the same world, with listers registered for graphs, workspaces and features (`listed`
fixture): a workspace admin's graphs, a stranger's empty pages, a disabled feature listed nowhere, and a user
holding only agent A and `iam:CreatePolicy`.

`adapters/primary/iam_admin__primary_adapter__FastAPI_batched_reads_test.py` runs the batched reads (#1608): each
group's count equals its detail's members for the platform admin, an org admin and a workspace admin at each scope,
none where the detail is refused or outside a view, 500 groups paged, no member named for a count (a counting
gateway), several principals' attachments equal to one request each per viewer, the level rule at a scope, the bound.

`adapters/primary/iam_admin__primary_adapter__FastAPI_capabilities_test.py` runs `/capabilities`: an org admin makes
Workflow runners once (bounded by "<O> access"), a workspace page reads its organization's, a member and a
stranger are refused, Models · all is the platform admin's, and a group's view carries its markers.
