# IAM Service - AGENTS.md

## Purpose

Who may do what, for every kernel service: principals (users, groups, service
accounts), AWS-style policies, attachments, built-in roles, containers, placements,
action catalogs, and the evaluator that decides. It also authenticates service
accounts: their keys, the engine's ES256 tokens and JWKS, module permission
manifests and the broker permissions derived from them. User login stays with
the identity providers (`services/identity`). This file is the canonical
specification of the policy engine: grammar, names and evaluation rules are
defined here, and a change to one of them changes this file in the same pull
request.

- **Deny by default.** Nothing is allowed without a matching Allow, for every
  principal, `engine` and `api` included. An explicit Deny always wins. There is
  no superuser bypass in code: `engine`, `api` and the platform admin hold
  attached policies like anyone else.
- **One check for every caller.** Domain services call `iam.require` and
  `iam.filter`; both read the caller from the current `CallContext`
  (`engine/call_context.py`), set by primary adapters from verified credentials
  (see `engine/AGENTS.md`). Never take identity from a request field.
- **IAM authorizes itself** with its own `iam:*` catalog (`iam_catalog.py`).

Every kernel service enforces. The data services (object storage, document,
key-value, secret, cache, vector store, triple store and dataset) use `enforcement.py`; the runtime services (event, activity_log, email,
model_registry, discovery, source_control, coding_environment) use
`guard.py`. Each has its catalog in `services/<name>/iam_catalog.py` (see
"Enforcing in a domain service" and "Enforcing in a data service").

## Contents

- [Files](#files), [Ports](#ports)
- The model: [Vocabulary](#vocabulary), [Principals](#principals),
  [Policy language](#policy-language), [Resource names](#resource-names),
  [Placements](#placements), [Evaluation](#evaluation),
  [Action catalogs](#action-catalogs), [Publishers and listing](#publishers-and-listing),
  [Sealed resources](#sealed-resources),
  [Built-in policies](#built-in-policies), [Module scopes](#module-scopes),
  [Sub-policies](#sub-policies),
  [Grant only what you hold](#grant-only-what-you-hold),
  [Viewing as a principal](#viewing-as-a-principal)
- Using it: [Service API](#service-api),
  [Enforcing in a domain service](#enforcing-in-a-domain-service-guardpy),
  [Enforcing in a data service](#enforcing-in-a-data-service-enforcementpy)
- Credentials: [Tokens](#tokens),
  [Token exchange, personal keys and links](#token-exchange-personal-keys-and-links),
  [Service accounts, keys, tokens and manifests](#service-accounts-keys-tokens-and-manifests),
  [Broker permissions](#broker-permissions)
- [Invitations and IdP group bindings](#invitations-and-idp-group-bindings)
- [Adapters and configuration](#adapters-and-configuration), [NATS and SDK](#nats-and-sdk)
- [Migrating an existing install](#migrating-an-existing-install), [Decisions](#decisions),
  [Known limits and open questions](#known-limits-and-open-questions)
- [Tests](#tests), [Adding a new adapter](#adding-a-new-adapter)

## Files

| File | Role |
|---|---|
| `names.py` | Canonical names, paths of containers `abi:<service>:<type>/<id>/…/<service>:<type>/<id>`, id encoding, scopes and owners, `*`/`?` matching, variables |
| `person_name.py` | `without_emails`: a display name with no email in it, for every service that shows a person's name to others |
| `catalog.py` | `ActionCatalog` (with its `publisher`), `ResourceType`, `ActionSpec` (with its `events`), `CatalogRegistry` (catalog format) |
| `action_types.py` | Every registered action as an `abi:ActionType` subclass: rendering, the committed engine file and its check ("Action catalogs", "Action types") |
| `listing.py` | The lister port (`ResourceLister`, `ListingQuery`, `ListedPage`, `ListerDirectory`) and the listing as the caller (`run_listing`, `ResourcePage`) |
| `publishers.py` | Catalogs and what the caller may grant, grouped by publisher (`by_publisher`) |
| `policy.py` | Policy documents: schema, validation (every error listed), `Statement` |
| `evaluator.py` | The evaluation algorithm: `check`, `filter`, `explain` over a `PolicySource` |
| `grants.py` | Grant only what you hold: glob containment of resource patterns, within a sub-policy's chain too, `Holdings` (what a caller holds, side by side), `grantable`, `within_chain` |
| `roles.py` | Built-in managed policies generated from the catalogs, and the enumerated ones of `engine`, `api` and engine jobs |
| `iam_catalog.py` | IAM's own `iam:*` catalog and the code-declared seals |
| `guard.py` | `ServiceGuard`: how a runtime service checks (names, require, filter, create rule, placements) and the shared wire codes |
| `enforcement.py` | `ResourceGuard`, what a data service enforces with; `scan_allowed`, `own_storage`, `internal_call`, wire codes |
| `kernel_catalogs.py` | The kernel services' catalogs (`services/<name>/iam_catalog.py`), registered at boot, and `register_listers` (what the loaded services and engine modules list) |
| `module_scopes.py` | The `module` catalog (what modules expose, per workspace) and the checks of a catalog a module declares |
| `keys.py` | Keys `abi_sk_` (service accounts), `abi_pk_` (personal), `abi_gk_` (link grants): generation, parsing, hashing |
| `exchange.py` | `TokenExchanger`: RFC 8693 token exchange: subjects, audiences, actors, scopes, renewal |
| `tokens.py` | `TokenIssuer`: ES256 signing keys, their rotation, the JWKS and the tokens it signs |
| `modules.py` | Module accounts `module/<project>/<module_id>`, manifest hashing, variable binding, namespace placements |
| `machines.py` | Enrolled machines `machine/<name>`: the name pattern, the account name |
| `agent_accounts.py` | The accounts of the work agents (`coordinator/…`, `thread/…`, `master/…`): their forms, their seal, their reach and their one managed policy |
| `broker.py` | `BrokerPermissions` of an account, derived from its effective policy |
| `IAMPorts.py` | Records, errors, `IAMStore`, `IAuthorizer`, `PolicySource`, `IIAMService` |
| `IAMService.py` | The domain service: decisions, cached effective policies and records (`CachedRecords`), self-authorized CRUD, bootstrap |
| `IAMFactory.py` | Composition: store + authorizer + bootstrap; SQLite/PostgreSQL/memory helpers |
| `adapters/secondary/iam_sql.py` | The SQL store on SQLAlchemy Core, shared by SQLite and PostgreSQL |
| `adapters/secondary/IAMStoreSQLite.py`, `IAMStorePostgreSQL.py`, `IAMStoreMemory.py` | Store adapters |
| `adapters/secondary/authorizer__policy.py`, `authorizer__allow_all.py` | Authorizer adapters |
| `adapters/secondary/IAMSecretsSecretService.py`, `IAMSecretsMemory.py` | `IAMSecrets`: signing keys and the engine's key, under `iam/` |
| `adapters/secondary/IAMSecondaryAdapterNATSClient.py` | `IIAMService` over NATS, for client-role engines |
| `adapters/secondary/listers__nats.py` | `NATSModuleListers`: the listers remote modules serve, found through discovery |
| `adapters/primary/iam__primary_adapter__NATS.py` | `abi.iam.v1.*` endpoints and `abi.iam.v1.changed` |
| `adapters/iam_nats_codec.py` | Records and errors on the wire, shared by both NATS sides |
| `tests/iam__secondary_adapter__generic_test.py` | The `IAMStore` contract every adapter passes |
| `tests/iam_harness.py`, `conftest.py` | A bootstrapped service on the memory store, and helpers |
| `tests/authorization_contract.py` | The contract every runtime service passes per operation: no policy, granted, denied, in process and over NATS |
| `tests/data_service_contract.py` | The data services' contract: a table of cases for no policy, granted and denied principals, list filtering, in process and over NATS |
| `tests/grant_contract.py` | Grant only what you hold: the refusals and what keeps working, in process and over NATS |
| `tests/view_as_contract.py` | Viewing as a principal: the scenario's cast (Root, Acme, Alpha, Bravo, Olivia, Bob, Carol, Dave), what is allowed and refused, groups, the budget and what the roles give, in process |
| `tests/sub_policy_contract.py` | Sub-policies: what they grant, live narrowing, inherited Denies, `explain`, the refusals, deriving, deleting, in process and over NATS |
| `IAMService_given_test.py` | Given statements: members of any membership group receive them while members, capped by their level, unbounded by the chain, `explain`; writing, attaching and narrowing them, no re-giving, the refusals |
| `IAMService_record_cache_test.py` | Principal, attachment and policy records through the caches (#1833): read once, decided per caller, a change here seen at once, another service's within the revision check, never past `cache_ttl_seconds`, immutable, `_TTLCache.get_many` |
| `IAMService_membership_cache_test.py` | Who is in which group through the caches (#1850): read once, a batch reads only what is not cached, one read for concurrent readers, decided per caller, adds, removals, group and principal deletion and container changes seen at once here and by another service (SQLite, PostgreSQL) within the revision check and not before, never past `cache_ttl_seconds`, an unreadable revision drops them, immutable |
| `IAMService_move_container_test.py` | Moving a container (#1857), on the memory, SQLite and PostgreSQL stores: what it holds keeps its access under the new path, the old parent's policies stop reaching it, the refusals, a failure midway changes nothing, re-registering at start; the store side is in `IAMStoreContract` |
| `agent_accounts_test.py` | The work agents' accounts, on the memory, SQLite and PostgreSQL stores: the forms, only `work` makes and changes one, the managed policy, a refusal outside the scope, where the person lacks the right (the account holds it), after a switch-off, for a suspended person, a delegation for its own person only, the personal `ApproveRequest` |
| `IAMService_membership_test.py` | Membership and level groups and `${my workspaces}`: equal to the role at W for every catalog action at viewer, member and admin level, freshness, the ceiling's Deny, no reach without a membership, `explain`, grant only what you hold and the level-group exception, markers, listing, `grantable` |

## Ports

**`IAMStore`** (secondary): principals (unique `(issuer, subject)` for users,
unique service-account names; a group's markers `membership_of` and `level_group`; several
read at once: `get_principals(ids)`), static
group members (and, read for one member or one container, the memberships they make:
`memberships_of(member)`, `membership_groups(container)`; for several groups or members at
once: `group_member_dates_of(group_ids)`, `groups_of_members(member_ids)`, #1789), IdP group mappings,
policies with optimistic revisions and their parents (`list_sub_policies`; a
parent is not deleted while it has sub-policies), attachments (unique per policy, principal
and scope; read by principal, by policy, or for several principals or policies at once:
`attachments_for`, `attachments_of`), containers (unique per type and id, with their parent; moved, with every name below
them, by `move_container`), placements, catalogs, keys (hashed), manifests (one row
per submitted version), token floors (with their principals' issuer and subject in one read:
`list_token_floors`, #1819) and signing keys (public half and schedule). What an older version
recorded of the sets of orgs and workspaces (`iam_scope_sets`) is read as stored
(`legacy_scope_sets`) and dropped (`drop_legacy_scope_sets`) by whoever moves it into policies,
and by nothing else. Every write bumps `revision()` in
the same transaction; `install_id()` is generated once. Errors:
`IAMNotFoundError`, `IAMConflictError`, `RevisionConflictError`. The store is not
the Document Service: IAM authorizes that.

**`IAuthorizer`** (shaped like OpenFGA): `check(ctx, action, resource)` →
`Decision(allowed, visible, reason)`, `filter(ctx, action, resources)` →
`FilterResult(allowed, prefix_hints)`, `explain(ctx, action, resource)` →
`Explanation` naming the deciding statement (side, policy, statement index or
`sid`, attachment, scope, group). The `policy` adapter reads a `PolicySource`
(implemented by `IAMService`); a relationship-based adapter can replace it
without touching callers. `allow_all` is an explicit opt-out that warns at boot.

**`IAMSecrets`** (secondary): IAM's own secrets, `get`/`put`/`delete` under
`iam/`: signing keys' private halves (`iam/signing-keys/<kid>`), the engine
account's key for client-role engines (`iam/service-keys/engine`) and the job
trigger seal key (`iam/job-trigger-seal`). The engine
passes the secret service built from its local adapters, never `nats_rpc`.

**`IIAMService`**: what callers use, implemented in process by `IAMService` and
over NATS by `IAMSecondaryAdapterNATSClient`. `require` is defined once, on the
port, from `authorize`.

**`ResourceLister`** (`listing.py`, secondary): the existing resources of one type,
candidates for a listing as the caller ("Publishers and listing"). In process
(`register_lister`) or a remote module's, found by a **`ListerDirectory`**
(`listers__nats.NATSModuleListers`, discovery and `abi.mod.<project>.<sa>.<instance>.iam.list`).

## Vocabulary

| Term | Meaning |
|---|---|
| **Principal** | Who acts. A user, a group or a service account. |
| **Actor** | The principal that holds the credential on a call. |
| **On behalf of (OBO)** | The user an actor acts for. Optional. |
| **Action** | `<service>:<Action>`, one per operation, for example `triple_store:Query`. |
| **Resource name** | A path of containers: `abi:<service>:<type>/<id>/…/<service>:<type>/<id>`. |
| **Container** | A resource that holds resources: a step of their names. Declared by its catalog, registered with IAM. |
| **Policy** | A versioned document of statements. Attached to principals. |
| **Attachment** | (principal, policy, optional scope: a container, below one, or the platform). |
| **Placement** | The container a kernel resource sits in. Recorded by IAM. |
| **Catalog** | A service's list of actions and resource types, registered at load time. |
| **Sealed resource** | A resource only one named principal can ever be allowed on. |

Authorization is identity-based only. There are no resource-based policies: a
resource never carries a policy of its own. Sharing is a statement attached to
the receiving principal.

## Principals

Three kinds. Ids are a kind prefix plus a lowercase ULID, for example
`usr_01jabcdefghjkmnpqrstvwxyz0` (`usr_`, `grp_`, `sa_`; policies are `pol_`,
attachments `att_`). Ids never change and are never reused.

**Users**

- A user is the pair `(issuer, sub)` from a verified IdP token, never an email.
  IAM creates the user on first sign-in (`ensure_user`, `iam:CreateUser`; the
  token exchange and the identity service do it as `engine`). It holds no password.
- It stores `issuer`, `sub`, the provider `name`, and the last seen `email`,
  `email_verified` and display name. Those fields are informational, except that
  a pending grant is claimed through the provider and the verified email (see
  "Invitations and IdP group bindings").
- `(issuer, sub)` is unique. Accounts are never linked automatically across
  providers: the same person through two IdPs is two principals unless an admin
  links them (`iam:LinkUser`).

**Groups**

- A group has a `name` and an **owner scope** (`owner_scope`): the platform (`abi:`)
  or a registered container. Its name carries it (`<owner>/iam:group/<id>`, see
  "Resource names"), so the admins of that container manage it. Groups cannot contain
  groups.
- **Renaming** a group is `update_group(group_id, name=)`, decided as `iam:UpdateGroup`
  on its name at its owner scope (an `admin` action: `builtin.admin` and `builtin.owner`
  of the scope, the platform admin, and the Nexus API account hold it). Its id, owner,
  members and attachments stay; a deleted group is not found.
- **Static members** are users or service accounts, kept in IAM. A group owned by a
  container holds only **users of its top container** (the first step of its owner's
  path: an organisation for its workspaces' groups): users with an attachment of their
  own at that container or below it. Service accounts never join one: a module's account
  is approved by its manifest. A user of no relation to it is answered as an unknown
  principal (`IAMNotFoundError`), so adding one tells nothing of who exists elsewhere. A user whose last attachment within that top container is
  detached (`detach_policy`, or `delete_container` of the container it was at) leaves
  the groups owned within it. Platform groups take any user or service account.
- **Where it is attached.** A group owned by a container receives attachments only at
  its owner or below it (`names.within_owner`: an organisation's at the organisation,
  below it or at any of its workspaces; a workspace's at that workspace or inside it),
  always at a scope.
  IAM's own companions (`builtin.platform.*`) follow its roles as for any principal. Platform groups receive attachments anywhere.
- **Mapped members** come from IdP group claims: a mapping `(provider name,
  claim value) -> group id` is set with `iam:MapIdpGroup`. Mappings stay the
  platform admin's, whatever owns the group: `MapIdpGroup` and `UnmapIdpGroup`
  are decided on the group's platform name, which no role reaches. At a token exchange
  IAM reads the provider's `groups_claim`, maps each value and writes the group ids
  into the engine token's `grp` claim. Mapped membership lasts as long as the
  token, ten minutes at most.
- A user's effective groups are their static groups plus the token's `grp`. A
  service account has static groups only.
- **Membership groups.** A group marked `membership_of: <container>` (a registered
  container at or below the group's owner: "<W> workspace", owned by W, of W) makes each of
  its active members a **member of that container**: there, and only there, the policies
  they hold at `${my workspaces}` apply ("Attachments and scope"). A person's memberships are
  read for that person alone (`IAMStore.memberships_of`, one indexed read, with the token's
  `grp` groups' markers), cached with their subject and dropped with it on every change: a
  join, a leave, a marker set or cleared take effect at the next decision, and the change
  listeners (the NATS connection warden, ADR `20261119_kick_connections_on_iam_change`) end
  the module connections whose permissions moved. A member of a container belongs to its top
  container (`_belongs_to`): it may join the other groups owned there. **The first tie**: a
  first-party account acting for no user (Nexus, after its route authorized the change) may
  add a user who belongs to nothing yet to a membership group, and that membership ties them
  to its top container; any other writer, and any other group, still takes only the users who
  belong there (#1585). Deleting a container clears the markers that name it.
- **Level groups.** A group marked `level_group` ("Members", "Viewers") holds the generic
  level policies at `${my workspaces}`. Who joins or leaves it is decided as for any group
  (`iam:AddGroupMember` / `iam:RemoveGroupMember` on it), **or** by whoever holds that action
  on the group as named in one of the person's containers within the group's owner
  (`<container>/iam:group/<group>`: an admin of any of their workspaces, of their
  organisation, the platform admin). Either way, its attachments at `${my workspaces}` are
  not checked against what the writer holds ("Grant only what you hold"), and the change is
  audited (`IAMService.add_audit_listener`, `AuditEvent`, and a log line). Marking or
  unmarking a level group is decided as `iam:UpdateGroup` on the group's platform name, which
  only unscoped grants reach (the platform admin, `engine`, `api`), as IdP mappings are.
- **Markers.** `create_group(name, scope=, membership_of=, level=)` and
  `mark_group(group_id, membership_of=, level=)` (both markers at once; `iam:UpdateGroup` on
  the group). A new `membership_of` on a group that has members is checked as adding each of
  them to a membership group of that container.

**Service accounts**

A service account has a unique `name` and an optional owner (the user who
created it, for scripts, CI and enrolled machines).

| Form | Example | Used by |
|---|---|---|
| `engine` | | Built-in, the engine process |
| `api` | | Built-in, Nexus |
| `idp` | | Built-in, the built-in IdP (when it does not run as a module) |
| `module/<project>/<module_id>` | `module/acme/people` | One per remote module |
| `ci/<name>` | `ci/nightly-export` | Scripts and CI |
| `machine/<name>` | `machine/ada-laptop` | An enrolled machine outside the host (a laptop, a devbox), over the broker's WebSocket listener (`machines.py`) |
| `job/<module_id>` | | The jobs of an engine module (`builtin.job`, dropped by the serving engine when the module leaves its configuration) |
| `coordinator/<org>/<person>/<key>` | `coordinator/org-1/usr_01j…/project:3` | A person's coordinator of a project, a workspace or an organisation (the work service) |
| `thread/<org>/<person>/<key>` | `thread/org-1/usr_01j…/org-1:7` | The agent of one of a person's coordinator threads (the work service) |
| `master/<org>/<person>` | `master/org-1/usr_01j…` | A person's Master in an organisation (the work service) |

A machine's `<name>` is strict (`machines.MACHINE_NAME`): lowercase letters, digits, `-`,
`_` and `.`, starting with a letter or a digit, 63 characters at most, never a `/`.
`create_service_account` refuses a `machine/` name that does not match. Other names are
free text. Keys and manifests: "Service accounts, keys, tokens and manifests".

**The work agents' accounts** (`agent_accounts.py`). Each coordinator, each thread's agent and
each Master has its own account, which **acts on behalf of its person**: its owner (`owner_id`),
named in its name. `<org>`, `<person>` and `<key>` are each one token (letters, digits and `.`,
`_`, `:`, `@`, `+`, `-`, 128 characters at most; no `:` in a person); `<key>` names the
coordinator (`project:3`, `workspace:w1`, `organisation:o1`) or the thread.

- **Only the work service makes and changes them.** `create_agent_account(name, reach=)`
  (`iam:CreateAgentAccount`; an account that exists suspended is made active again, with its
  reach), `set_agent_account_reach` and `suspend_agent_account` (`iam:UpdateAgentAccount`),
  `delete_agent_account` (`iam:DeleteAgentAccount`; its policy goes, its id stays). Each is decided
  on the account's name, `abi:iam:agent_account/<form>/<org>/<person>[/<key>]`, which is **sealed
  to `work`** (`agent_accounts.SEALS`): `builtin.work` names these forms only (sid
  `AgentAccounts`), and no other principal, the platform admin included, gets one; acting for a
  user never opens it. In process only (no subject). The generic paths refuse them
  (`IAMConflictError`): `create_service_account` of such a name, `suspend_principal`,
  `resume_principal`, `delete_principal`, a key (it holds none, and never connects), an
  attachment to it or of its policy to anyone, a group. A service account that holds such a name
  from before (`create_service_account` took them) and that `create_agent_account` did not make
  (another owner than the person, a key not revoked, a group, an attachment but its own policy)
  is never taken over: it is renamed `previous-<id>/<name>` with all it holds (no longer of an
  agent's form, so an admin manages it again), and the agent's account is made new.
- **IAM records each change itself** (`own_events`): `iam:ServiceAccountChange`, operation
  `create_agent_account`, `set_agent_account_reach`, `suspend_agent_account` or
  `delete_agent_account`, with the account's id (`resource_id`), its name and the number of
  containers it reaches (`detail`); never a key or a policy. A suspend or a delete that changes
  nothing records nothing.
- **Its one managed policy** (`agent.<account id>`), which IAM writes from its form and its
  **reach** (one to 64 registered containers of its organisation: a Master's is its organisation
  alone, a thread's are projects; a thread's follows its tasks to another project with
  `set_agent_account_reach`). A coordinator or a thread: `work:ListProjects`, `GetProject`,
  `ListTasks`, `GetTask`, `AddNote`, `MoveTask`, `CreateTask`, `LinkTasks`, `StartRun`,
  `StopRun` on its reach and below (`PersonTasks`); `GetCoordinator` and `TalkToCoordinator` on its
  person's coordinators there and its person's Master (`PersonChain`). A Master: every `list`
  and `read` action of the registered catalogs but IAM's and the secrets', in its organisation
  (what its person reads, as of the last write of its policy); it writes nothing itself (its
  writes are requests, which run as their approver). Each: its person's agent sessions in its
  reach (`GetSession`, `ReadEvents`, `Prompt`, `Answer`, `Cancel`, `Resume`, `StartSession`,
  `CloseSession`: its own and its person's run sessions; the person id is written in the policy,
  so another person's are not) and the profiles there (`ListProfiles`, `GetProfile`,
  `UseProfile`), and `activity_log:Record` on its person's log alone (`PersonLog`: what it does is
  recorded there). Always a Deny of every approval (`work:ApproveStage`, `ApproveRequest`,
  `LandTask`, `agent_session:ApproveAccess`), of a coordinator's switch
  (`work:ConfigureCoordinator`), of `iam:*` and of `secret:*`. IAM writes it at a switch-on, at a
  start of a thread or a Master, and at a change of reach; and each start of IAM writes it again for
  the active accounts that exist (`bootstrap`, `agent_accounts.rewritten`), so a coordinator that
  stays on gets the policy of this version. That keeps the reach (and a Master's reads) that the
  stored policy has, and makes no suspended account active.
- **Both decide.** It is not first party: a call it makes for its person is allowed only when its
  policy and the person's own rights both allow it (a Member made Viewer stops its coordinator's
  moves). It acts for its own person only (its policy names their sessions; a delegation for
  anyone else is refused). Its suspension (a switch-off), its deletion, or its person's suspension
  or deletion denies every check at once, a delegation already made included.
- **The consent and the delegation** are the work service's (`services/work/AGENTS.md`): for each
  of its actions the engine mints in process an `abi:delegated:agent` token, the account as
  `act`, the person as `sub` ("Token exchange"), never stored. The engine's token source renews
  it at half its life (a JWT exchange as `engine`: same actor, user and start, eight hours at
  most), and a host that serves it keeps it for its next hop (engine `AGENTS.md`).

**Status.** Every principal is `active`, `suspended` or `deleted`. Suspending
takes effect at once: every check for that principal, as actor or as OBO user,
is denied; token exchange refuses it; the NATS auth callout refuses its
connections. `deleted` keeps the id so audit records stay readable; nothing can
be attached to it.

**On behalf of.** A call carries an actor and, optionally, a user it acts for
(Nexus serving a signed-in user; an agent module serving the user who chats).
Both must be allowed. OBO never unlocks a sealed resource.

## Policy language

The same schema in YAML and JSON (`policy.py`):

```yaml
version: "2026-10-13"
statements:
  - sid: ReadSalesGraph            # optional
    effect: Allow                  # Allow | Deny
    actions:
      - triple_store:Query
      - triple_store:ListGraphs
    resources:
      - "abi:org-1a2b3c4d5e6f:ws-0f1e2d3c4b5a:triple_store:graph/http%3A%2F%2Fontology.naas.ai%2Fgraph%2Fsales-*"
  - effect: Deny
    actions: ["triple_store:DropGraph", "triple_store:ClearGraph"]
    resources: ["*"]
```

Validation rejects the whole document on any failure and lists every error:

| Field | Rule |
|---|---|
| `version` | Required. `"2026-10-13"` is the only version. |
| `statements` | Required, 1 to 100 items. |
| `sid` | Optional. `^[A-Za-z0-9]{1,64}$`, unique within the document. |
| `effect` | Required. Exactly `Allow` or `Deny`. |
| `actions` | Required, 1 to 100 action patterns. A pattern without a wildcard must name a registered action; one with a wildcard must match at least one registered action. |
| `resources` | Required, 1 to 100 resource patterns. Each is `*` or starts with `abi:`. |
| `conditions` | Reserved: rejected in this version. |
| anything else | Rejected. |

The serialized document is at most 32 KiB. Written as text, it is YAML or JSON with no
anchors or aliases (`policy.load_document_text`; a manifest's text too), so what is read
is never larger than the text; `create_policy` authorizes the caller before it reads the
text. Managed policies are generated by IAM
and validated without catalogs, since they may name services that register later.

**Stored policies**: `id` (`pol_<ulid>`, or `builtin.<name>` / `module.<project>.<module_id>`
for managed ones), `name`, `description`, `document`, `managed` (only IAM rewrites
it), `revision` (increments on every change; `update_policy(expected_revision=)`
is optimistic concurrency), `owner_scope` and `parent_id` (the policy it is a
sub-policy of, or none: "Sub-policies"; never set on a managed policy).

**Owner scopes.** Every policy is owned by the platform (`abi:`, the default and every
managed policy's) or by a registered container; it never changes. Its name carries it,
`<owner>/iam:policy/<id>` (`abi:iam:policy/<id>` for the platform's), so whoever holds
`iam:CreatePolicy` (and the rest) there manages it. A container owns something only once it
is registered ("Containers"). A policy owned by a container:

- is written for its scope: **every** resource pattern, a Deny's included, is `${scope}`
  or starts with `${scope}/` (refused at create and update with `PolicyValidationError`;
  `policy.check_owned_document`, which Nexus's validate route calls too), so attached to
  anyone it neither grants nor refuses anything beyond its scope. One exception: an Allow
  whose resources are **all** absolute (no `${...}`) is a **given statement** ("Given
  statements"); an Allow mixing `${scope}` and absolute names is refused;
- is attached only at its owner or at a container below it, always at a scope
  (`names.within_owner`): an organisation's at the organisation, below it or at any of its
  workspaces, a workspace's at that workspace or at a container inside it. No unscoped
  attachment of it exists. An owner or a scope of the grammar before container paths
  (`abi:<org>:<ws>`, which only the start-up moves write until the names are rewritten)
  follows the old rules (an organisation's `abi:<org>:-` at it, `abi:<org>:*` and its
  workspaces; a workspace's at that workspace), and is never within a name of the other
  grammar, nor is anything within `names.UNRESOLVED`: the moves' own mistakes are refused,
  as anyone's.

A refusal names the owner to whoever may read the policy or the group, and is "not
found" for anyone else.

**Action patterns.** An action is `<service>:<Action>`: `service` is the catalog
name `^[a-z][a-z0-9_]*$`, `Action` is PascalCase `^[A-Z][A-Za-z0-9]*$`. Patterns
use `*` (any characters, including none) and `?` (exactly one); matching is
case-sensitive. Examples: `triple_store:*`, `triple_store:List*`, `*`.

**Attachments and scope.** An attachment binds a policy to a principal (user,
group or service account) with an optional `scope`:

| `scope` | Meaning | `${scope}` expands to |
|---|---|---|
| `<container>` | The container: what it holds directly and itself | the container's name, `abi:nexus:organization/org-1` |
| `<container>/*` | **Below**: the container and every container under it, at any depth, each as if the policy were attached there | each container from `<container>` down to the resource's own (below) |
| `abi:` | The platform: platform-level resources | `abi:` (`${scope}/` reads `abi:`) |
| none | The policy uses no `${scope}` | none |
| `${my workspaces}` (`names.MY_CONTAINERS_SCOPE`) | **Each container the holder is a member of**: for a user or an account, the containers of its membership groups; through a group, those of the member being evaluated. Only those within the owner of the policy and of the principal it is attached to. Nowhere else: a holder in no membership group reaches nothing through it | each of those containers, one at a time, as if the policy were attached there |

A policy attached at a scope must write every Allow resource pattern `${scope}` or
`${scope}/…` (a Deny only narrows, so it may name anything): the scope only fills
`${scope}`, so any other pattern would let whoever may attach at that scope grant beyond
it. **A policy attached at a container reaches only `${scope}/…`**: IAM refuses such an
attachment, refuses to update a policy attached at a scope beyond it, and enforces the rule
when it evaluates: a statement reached through a scoped attachment keeps only its
`${scope}` and `${scope}/` Allow patterns, whatever the policy says (`policy.within_scope`).
A pattern that names a type stays at its level (`${scope}/nexus:member/*` names the members
of the container, never those of a container inside it); `${scope}/*` reaches everything
below.

- **Below** replaces the organisation-wide scope: an organisation's owners and admins hold
  their role `<org>/*` (Nexus mirrors it), so the role's `${scope}/triple_store:graph/*`
  reaches the graphs of the organisation and of each of its workspaces, and its `${scope}`
  each workspace itself. A role attached at `<org>` alone reaches the organisation's own
  level: what sits directly in it, and the organisation itself.
- **The platform's own.** `${scope}` never reaches the platform's own policies, groups
  and unscoped attachments (`abi:iam:policy/…`, `abi:iam:group/…`,
  `abi:iam:attachment/…`): a statement reached through an attachment at the platform
  (`abi:`) does not match them (`evaluator`, and `grants.Holdings` leaves them out of what
  it holds), and a statement attached at a container names only what is in it. Only an
  unscoped statement written for them (`abi:iam:policy/*`, `abi:*`, `*`: the platform
  admin's, `engine`'s, `api`'s) reaches them. A role attached at the platform therefore
  never edits a platform policy, which may be attached unscoped. This rule is what the
  `%2A` names said before.

A Deny is kept whole, so a policy with a Deny outside `${scope}` refuses beyond the
scope it is attached at. Such a policy (`confined_to_scope` but not
`wholly_within_scope`, only ever the platform's) is attached at a scope, invited to
(`create_pending_grant`) or bound (`bind_idp_group`) only by whoever may also attach it
unscoped, `iam:AttachPolicy` on `abi:iam:attachment/<policy>/<principal>`: the platform
admin. A scope's admins and owners are refused with `PermissionDeniedError`, and lists at a
scope (`list_policies(scope=)`, `attachable_policies`, Nexus `/attachable-policies`) do not
offer it to them.

An attachment is named at its scope's container, `<container>/iam:attachment/<policy>/<principal>`
(a below one too; the platform's, an unscoped one and one at `${my workspaces}`
`abi:iam:attachment/…`, which only unscoped statements reach: attaching at `${my workspaces}`,
which may reach any container, is the platform admin's and the first-party accounts').

**`${my workspaces}`.** A level policy is attached once, to a level group, at
`${my workspaces}`; a "<W> workspace" membership group says where. "Members" holding the
member role there plus "<W> workspace" decides as the member role attached at W does, the
platform companion included (`builtin.platform.member` while a member, admin or owner role
reaches a container whose type brings it, `.viewer` for viewer roles alone; derived when
the subject is computed, never stored). A Deny reached elsewhere (W's ceiling, attached to
"<W> workspace") still wins. Its Denies apply at each container it reaches, and once as
written when it reaches none.

**Bounds** (#1585, the intersection of ADR `20261120_access_levels_and_groups` item 4). What a
membership group of C holds **at C itself** is C's **bound**, not a grant: "<W> workspace"
holding "<W> access" at W. Its Allows grant nothing; its Denies (and its chain's) apply to its
members as any Deny. When a customer policy attached at `${my workspaces}` is expanded at C,
each of its Allows counts only where every bound of C allows it too, the bound's chain
included (each bound is one more `Bound` of the statement, as a parent is: several bounds at
C let an Allow through if any of them does). So a level policy ("Member access", generic,
`${scope}/module:agent/*`) gives at W only what W offers. A **built-in role** expanded there
is not bounded: generated from the catalogs, it holds no module scope and no policy-only type,
which are what a bound offers. A container whose membership groups hold nothing at it is not
narrowed. What the group holds elsewhere (unscoped, below C, at `${my workspaces}`) grants as
usual. `explain` names the bound in `bounded_by`. No stored field: the rule reads the group's
`membership_of` and the attachment's scope (`IAMService._is_bound`, `_membership_bounds`,
`_bounded`). It is an attachment's scope only: an invitation
(`create_pending_grant`) or an IdP binding at it is refused (`ValueError`), and no listing
is at it. Attaching below a container grants at every container under it,
so "Grant only what you hold" checks it there: an admin of an organisation's own level holds
nothing in its workspaces and attaches nothing below it.

**Given statements** (ADR `20261125_offer_gives_outside_resources`). In a bound, an Allow
whose resources are all absolute (`policy.is_given`: no `${...}`; `*` included) is a
**grant** to the people of the container: every active member of any of its active
membership groups ("<W> workspace" and "<W> admins" alike), whichever group holds the
bound, while they are members (leaving ends it at the next decision). Its Denies and its
`${scope}` Allows stay the bound, as above; a given statement bounds nothing (it is left
out of the container's `Bound`). An Allow mixing `${scope}` and absolute names is refused
when written; at evaluation a scoped attachment keeps only its `${scope}` patterns.

- **The level caps it.** Each action counts only when its catalog level is one of the
  levels (`roles.ROLE_LEVELS`) of the built-in roles the person holds at the container:
  reached through `${my workspaces}`, attached at it, or attached below it or a container
  above it (`<O>/*`); `builtin.platform_admin` unscoped holds every level. A wildcard is
  written out to the registered actions it matches; an unregistered action grants nothing.
  So "read and write" lets a Viewer list and read, a Member write too, an admin administer.
- **What it is.** `IAMService._given` emits each as an `EffectiveStatement` with
  `given=True`, `scope` the container, `via_group` the group holding the bound,
  `membership_group` the person's membership group of it, and no `bounds`: the bound's
  chain does not narrow it. `explain` names the bound policy and its statement
  (`DecidingStatement.given`, in process; not carried over NATS).
- **Nobody gives it again.** What was given is never part of what a writer holds
  (`IAMService._held_side` leaves it out), for every held check.
- **Writing it.** A container's policy may hold given statements (`check_owned_document`);
  attached at a scope, only as a bound (`_check_attachable(bound=)`, `update_policy`).
  `create_policy` (a container's), `update_policy` (a container's, or one attached as a
  bound) and `attach_policy` as a bound hold-check each given statement the change adds,
  **unscoped and with no chain** (`IAMService._require_given_held`; on update only the
  resources the previous given statements do not cover, `_given_added`): only the platform
  admin gives platform resources, an org admin what they hold in their organisation, and a
  workspace admin narrows or removes one, and edits the rest around it, never adds one. A
  first-party account acting for no user is not checked. `_require_within_chain` skips them
  in a container's policy. Joining or leaving a membership group is not checked against
  them. Lists at a scope count a policy whose other Allows are given statements as
  confined (`PolicyDocument.confined_or_given`); `attachable_policies` offers it for a
  membership group of that scope (or for anyone, unnamed). Moving a platform policy into a
  container still refuses its absolute Allows.

**Variables** are substituted into resource patterns before matching, against
the principal whose policies are being evaluated (`X` in `principal_decision(X)`
below): the actor when computing the actor's decision, the OBO user when
computing the user's.

| Variable | Value |
|---|---|
| `${scope}` | The attachment's container's name (each container from it down, for an attachment below one; `abi:` at the platform, where `${scope}/` reads `abi:` and `${scope}` alone matches nothing). Invalid in a policy attached without one. |
| `${principal.id}` | `X`'s principal id. A policy reached through a group resolves to the member being evaluated, never to the group; percent-encoded as one segment. |
| `${user.id}` | The call's user: the OBO user if the call is on behalf of one, else the actor if it is a user, else unresolved. The same on both sides, so an actor's policy can name the user it serves. |
| `${module.id}`, `${module.project}` | Manifest-only: bound when a module's manifest is approved; they match nothing for any other principal. |

A statement with an unresolved variable matches nothing. Variables are not
allowed in actions. On a Nexus call the actor is `api` and the user is the
signed-in one: `builtin.self` is attached to the user, so in the user's decision
its `${principal.id}` is the user; `api`'s policies never see the user as
`${principal.id}`.

## Resource names

A resource name is a **path of containers**: `abi:`, then the steps of the containers
the resource sits in, from the top, then the resource's own step.

```abnf
resource-name  = "abi:" *( container-step "/" ) step
container-name = "abi:" container-step *( "/" container-step )
platform       = "abi:"                                     ; the path of no container
container-step = service ":" type "/" segment               ; a container's id is one segment
step           = service ":" type "/" id
service        = %x61-7A *( %x61-7A / DIGIT / "_" )         ; catalog name
type           = %x61-7A *( %x61-7A / DIGIT / "_" )         ; declared in the service catalog
id             = "-" / segment *( "/" *pchar )              ; only the last step's id may be a path id
segment        = 1*pchar
pchar          = unreserved / pct-encoded
unreserved     = ALPHA / DIGIT / "-" / "." / "_" / "~"
pct-encoded    = "%" 2HEXDIG                                ; uppercase hex
```

```text
abi:nexus:organization/org-1/nexus:workspace/ws-2/triple_store:graph/<iri>
abi:nexus:organization/org-1/nexus:workspace/ws-2/crm:project/p-9/crm:deal/d-1
abi:nexus:organization/org-1/nexus:member/u-7
abi:model_registry:model/gpt-x                      (the platform: no container)
```

- **Parsing.** Ids are percent-encoded, so a raw `:` appears only between a step's
  service and type: after `abi:`, the `/`-separated tokens holding a raw `:` start the
  steps; every other token is an id segment. A container step has exactly one id segment;
  the last step takes the rest (`names.parse_resource_name`).
- **Containers.** A catalog marks which of its types are containers
  (`ResourceType.container`, "Action catalogs"). A container of any service may sit in a
  container of any other; core knows that a container holds resources, nothing more. A
  container's **name** is its own resource name, `<parent>/<service>:<type>/<id>`: the
  organisation `org-1` is `abi:nexus:organization/org-1`, its workspace `ws-2` is
  `abi:nexus:organization/org-1/nexus:workspace/ws-2`. Actions on a container are decided
  on that name.
- **One container per resource.** Each resource sits in exactly one container, or in
  none (the platform, `abi:`). Something used in several places (an agent, a shared graph)
  is shared through policies.
- **The platform** is the path of no container, written `abi:` where a container is
  expected (an owner, a scope, a placement): `abi:model_registry:model/gpt-x` is
  platform-level.
- `-` as the whole `id` names a singleton (`service/-`).
- **No reserved names.** Nothing is named with `%2A` or any marker: the platform's own
  policies, groups and unscoped attachments are named at the platform
  (`abi:iam:policy/<id>`), and the rule that keeps them from the scopes is explicit
  (see "Attachments and scope": `${scope}` never reaches them).
- **`${my workspaces}` is no name.** `names.MY_CONTAINERS_SCOPE` is an attachment scope
  only, a literal that never starts with `abi:`: IAM resolves it, when it decides, to the
  containers of the holder's membership groups and fills `${scope}` with each. It names no
  container, owns nothing, places nothing and is never listed at; its attachments are named
  at the platform (`abi:iam:attachment/<policy>/<principal>`).

**Encoding ids.** The id is percent-encoded UTF-8: every octet outside
`unreserved` is encoded, including `:`, `/`, `*`, `?`, `%` and spaces. Each
resource type declares its id kind in its catalog:

- **`opaque`**: one segment, the whole value encoded (a `/` becomes `%2F`): graph
  IRIs, key-value, cache and secret keys, event types, model ids, every container's id.
  `http://ontology.naas.ai/graph/x` becomes `http%3A%2F%2Fontology.naas.ai%2Fgraph%2Fx`.
- **`path`**: a hierarchy; each part is encoded on its own and the parts joined with
  a raw `/`: object paths, document namespace/collection/id, dataset
  namespace/name, vector collection/id. Object storage joins `prefix` and `key`
  with one `/` after stripping leading and trailing `/` from the prefix: prefix
  `workspaces/ws-1/files`, key `q3 report.pdf` is `object/workspaces/ws-1/files/q3%20report.pdf`.
  A container type is never a path type.
- **`singleton`**: `-`, for service-wide resources.

Canonical names are built and parsed only by `names.py` (`resource_name(..., container=)`,
`container_name`, `parse_resource_name`, `parse_container`), never by string formatting in
callers (SDK modules do not build names: the engine's services and IAM do).

**Wildcards** are unchanged. A resource pattern is matched against the whole canonical
name. `*` matches any sequence of characters, including none and including `:` and `/`
(it crosses levels); `?` matches exactly one character of the encoded form (so it can match
one character of `%2F`); everything else is literal. There is no escaping and there are no
regular expressions: canonical names never contain a raw `*` or `?` (they are `%2A`,
`%3F`), so a wildcard is never confused with a literal. `*` alone matches every resource.
**A pattern that names a type stays at its level**: the step `<service>:<type>/` must
follow the container literally, and a raw `:` is only ever a step's, so
`<container>/nexus:member/*` names the members directly in the container, never those of a
container below it. `<container>/*` reaches everything below, at any depth. End an id
before the wildcard: `…/nexus:organization/org-1/*` matches org `org-1` only,
`…/nexus:organization/org-1*` also matches `org-10`.

| Pattern | Matches |
|---|---|
| `abi:nexus:organization/org-1/nexus:workspace/ws-2/*` | everything in ws-2, including what its CRM projects hold |
| `abi:nexus:organization/org-1/*` | everything in org-1 and in all its workspaces |
| `abi:nexus:organization/org-1/nexus:member/*` | org-1's members only |
| `abi:nexus:organization/org-1/*/triple_store:graph/*` | every graph anywhere under org-1 |
| `abi:nexus:organization/org-1` | org-1 itself (its own actions: `nexus:UpdateOrganization`) |
| `abi:triple_store:graph/*`, `abi:*/triple_store:graph/*` | every platform graph; every graph in some container. Together, every graph (`names.anywhere`) |
| `abi:document:namespace/people`, `…:collection/people/*`, `…:document/people/*` | the platform's `people` document namespace, its collections and documents. Not `document:*/people*`: that also matches another namespace's collection named `people`. |

A type stays at its level only when the type is not a container of the same type's
service nested in itself: `<C>/crm:folder/*` also reaches what a folder inside a folder
holds, as it reaches everything inside the folders directly in `C`.

## Containers

IAM keeps the **registry of containers** (`iam_containers`), each with its type, id and
parent: `(service, type, id) -> parent container` (`ContainerRecord`). A container's id is
unique within its type, so its path is read from its type and id alone
(`iam.container(service, type, id)`, None for an unknown one).

- **Registering** (`iam.register_container(service, type, id, parent=)`) is a create on its
  name as placed: the caller needs the type's create action (the action its catalog marks
  `creates: true` on that type) on `<parent>/<service>:<type>/<id>`. The parent must be the
  platform or a registered container, and the type a container type of a registered
  catalog. A type that names its `parents` sits in those only (`ValueError`
  elsewhere). Registering again under the same parent changes nothing; under another parent
  it is refused (`IAMConflictError`): a container moves only through `move_container`.
- **Deleting** (`iam.delete_container(service, type, id)`) needs the type's delete action
  (marked `deletes: true`) on its name. It drops what the container owns and everything
  below it, deepest first: its containers, the policies and groups they own (a policy with
  its attachments and invitations, a group with its attachments, members and mappings,
  sub-policies before their parents), every attachment, pending grant and binding at them
  (deep ones included), and their placements. A user left with no attachment within the
  top container of its path leaves the groups owned there.
- **Moving** (`iam.move_container(name, new_parent)`, in process only, #1857) puts a
  registered container in another parent, the platform or a registered container. Its
  path changes, so IAM writes every name at or below the old path at the new one
  (`names.rebased`), in one store transaction (`IAMStore.move_container`):
  - the container, and the parent of every container below it;
  - the owner and the document of every policy owned at or below it (revision bumped),
    managed or not;
  - the owner and the `membership_of` marker of every principal (`${my workspaces}`
    follows);
  - the scope of attachments and pending grants;
  - placements, the ones services claimed at creation included;
  - keys' narrowing (`resource` and statements) and manifests (their policy, not their
    catalog).

  **What is left alone.** The documents of policies owned outside it, even when they name
  it: their owner decides. Such a statement names the old path, which resolves to nothing
  any more. A policy scoped above it (`<old parent>/*`) stops reaching it.

  **Who may move it.** The caller needs the type's delete action on the old name and its
  create action on the new one: the container leaves one place and is created in the other.

  **Refusals.** A move into the parent it is in changes nothing. Each of these is refused
  and changes nothing:
  - an unknown container (under that path) or parent: `IAMNotFoundError`;
  - a parent that is the container or below it, or one its type does not sit in:
    `ValueError`;
  - a destination already named by a stored row, or a container moved meanwhile:
    `IAMConflictError`.

  **Afterwards.** `_changed()` forgets the caches and tells the change listeners. It
  returns a `ContainerMove`: the name before and after, and the rows it rewrote
  (`MOVE_COUNTS`). Registering the container again under its new parent changes nothing;
  under the old one it is a conflict.
- **Who registers.** naas_abi registers its organisations and workspaces as it creates
  them, with its own account (`api`), and deletes them with them: a workspace's parent is
  its organisation, a workspace in no organisation sits at the platform. A remote module's
  SDK registers its own (`engine.services.iam.register_container`), as the user it acts for
  when there is one: both must hold the create action.
- **Over NATS**: `register_container`, `delete_container`, `get_container`. Reading a
  container's path (`get_container`, `IAMService.read_container`) answers only a caller
  allowed some action of the container's type (its catalog's) on it; anyone else gets
  none, as for an unknown container, so an unapproved module learns neither that a
  workspace exists nor which organisation holds it. In process, the services that own a
  resource read the registry unchecked (`container`, `call_container`).

## Placements

A kernel service builds `<service>:<type>/<id>` from the request. It cannot take
the container from the request (anyone could claim a container they belong to while
addressing another container's data), and data ids rarely encode one (Nexus graph IRIs
are `…/graph/<slug>-<uuid>`). So IAM keeps **placements**: `(service, id-key) -> container`.

- The container is a container name, or the platform `abi:`. `id-key` is an exact canonical
  id, or a prefix ending in `*` (plain string prefix matching on the canonical id, covering
  every type of that service whose id starts that way: a document placement on
  `nexus-ws-1` plus `nexus-ws-1/*` covers the namespace, its collections and its
  documents).
- **Resolution** (`IAMService.placement_of`): an exact key beats a prefix, a longer
  prefix beats a shorter one; no match means the resource is platform-level,
  `abi:<service>:<type>/<id>`. A resource type a catalog declares `placement: platform`
  (model_registry models, discovery modules) always resolves to platform. A container type
  is never placed: its name comes from the registry.
- **Id prefixes.** A resource type marked `id_prefix: true` holds children whose ids extend
  its own (`<its id>/<rest>`): document `namespace` and `collection`, vector_store
  `collection`, source_control `repo`, dataset `namespace`. They are not containers (a
  container is a step of the path): a placement on one is written as a pair, the exact id
  and the prefix `<id>/*`, so its children resolve to its placement, platform included.
- **Every existing id prefix has a placement.** Those created through a service record one
  at creation; approving a module's manifest records platform placements for the module's
  own `<module_id>` document and dataset namespaces unless already placed (`modules.py`);
  Nexus places its per-workspace prefixes and namespaces in the workspace when it creates
  one. "No placement covers this name" therefore means a new top-level resource or a new
  id prefix.

**The container of the call.** `CallContext.container` is the container a call is made in,
a container name, or none. It is request data, not identity: a caller may name any
container, and IAM reads it only to name what the call creates and the module scopes and
declared actions it uses (see "Module scopes"). IAM takes it only once it checked that it is
the registered path of its last step (`IAMService.call_container`); a container it does not
know, or named under another path, places nothing and names nothing: the create or the use
is refused as not found. It travels in process (`CallContext.container`), over NATS
(`common.CallContext.container`) and through the SDK (`call_context.container`).

A call from the published SDK 0.2 sets the older `common.CallContext.workspace_id` and no
container. The engine refuses such a call when `workspace_id` is set
(`INVALID_ARGUMENT`, "upgrade the SDK: this engine takes the container of a call, not a
workspace id", `nats_identity`), so it is never placed wider than before; a call of SDK
0.2 that names no workspace runs as before.

**Writing placements**

1. **On creation.** A create operation is marked `creates: true` in the catalog.
   Before it runs, the service resolves the placement of the would-be name
   (`ServiceGuard.create`, `ResourceGuard.create`). The create always needs its
   action allowed on the name *as placed*.
   - A child of an existing id prefix, or any name an existing placement covers,
     takes that placement. The call's container must be empty or equal to it
     (for a platform placement: empty); on a mismatch the call is denied with the
     "not found or permission denied" outcome computed on the name as placed. Nothing
     new is recorded. So a member of ws-A cannot claim a name inside ws-B's namespace or
     a module's platform namespace by making the call in ws-A.
   - The call's container decides only for a name no placement covers. With one set
     the name is placed in it; a container IAM does not know (or names under another
     path) makes the create not found, whoever asks: it is placed nowhere. With none
     the name is platform-level. On success `Creation.record()` writes the
     placement: exact for a top-level resource (none when platform-level), exact plus
     `<id>/*` for an id prefix, platform included. It writes as a compare-and-set
     (`claim_placement`, one store write under the store's lock): when a concurrent
     create of the same new name placed it in another container first, nothing is
     written and the create is refused (`PermissionDeniedError`), so a name never moves
     to the last of two racing creates. A service undoes its backend create where that
     create was exclusive (a dataset's table); an idempotent ensure (a collection, a
     document namespace) created nothing the first create does not own.
   - **Implicit id prefixes**: a create whose name sits under an id prefix that does not
     exist yet (the first `dataset:Create` in a new namespace) first places that prefix by
     the rule above, then creates the child inside it.
2. **Explicitly**, with `iam:PutPlacement`, mainly for prefixes.
3. **On delete.** Deleting an id prefix or placed resource drops the placements the
   create recorded (`forget`); deleting a container drops every placement in it or below.

The container of the call never renames an existing resource or overrides a placement:
for an operation on an existing resource it is ignored. Placements are cached like
policies. Placements are written as `engine` (`PLACEMENT_WRITER`), so a caller never needs
`iam:PutPlacement` to create.

## Evaluation

**Inputs**: the context (the actor `P`, the optional OBO user `U`, the effective
groups of each, the token's narrowing statements `T`), an action and a canonical
resource name. A statement matches when at least one action pattern matches the
action and at least one resource pattern (after substitution) matches the
resource.

```text
decide(ctx, action, resource):
  1. if P.status != active, or U set and U.status != active:  DENY (suspended)
  2. if a seal closes action on resource, and P is not its
     owner or U is set:                                       DENY (sealed)
  3. d_P = principal_decision(P)
     d_U = principal_decision(U) if U set else ALLOW
  4. if d_P == EXPLICIT_DENY or d_U == EXPLICIT_DENY:         DENY (explicit_deny)
  5. if d_P != ALLOW or d_U != ALLOW:                         DENY (implicit_deny)
  6. if T set and no statement of T matches:                  DENY (implicit_deny)
  7. ALLOW

principal_decision(X):
  S = statements of every policy attached to X and to each of X's effective groups,
      one at ${my workspaces} once per container X is a member of (its ${scope} that
      container; a customer policy's Allows there bounded by the container's bounds),
      but only the Denies of a bound (a membership group's attachment at its own
      container), plus the given statements of the bounds of each container X is a
      member of, within X's level there ("Given statements"), and, for a sub-policy,
      the Deny statements of each policy of its chain
  if any Deny statement in S matches:   EXPLICIT_DENY
  if any Allow statement in S matches,
     and, for a sub-policy's, an Allow of each policy of its chain matches too:
                                        ALLOW
  otherwise:                            IMPLICIT_DENY
```

- **Sub-policies** ("Sub-policies") narrow: an Allow of a sub-policy counts only where an
  Allow of its parent, and of each policy above it, matches the same action and resource,
  their variables filled from the sub-policy's attachment. Their Denies refuse through it.
  IAM reads the chain when it decides; nothing is copied.

- An explicit Deny wins over any number of Allows, including Allows reached
  through another group.
- **OBO is an intersection**: an agent module that may write graph G, acting for
  a user who may only read G, cannot write G.
- **Token narrowing (`T`) only narrows.** It holds Allow statements only (a
  Deny is rejected when the token is issued; a statement's `actions` and
  `resources` must be lists of strings, anything else matches nothing).
- **Resource names are container paths.**
*Decision.* A name is `abi:`, the steps of its containers from the top, then the resource
(`<service>:<type>/<id>` each, ids percent-encoded, only the last id a path). A catalog marks
its container types; IAM registers containers with their parents and knows nothing more of
them: no organisation, workspace or other module concept. Placements map a resource to a
container, the call carries the container it is made in (`CallContext.container`), and
attachments and owners are any container, below one, or the platform. Wildcards are
unchanged: a type stays at its level, `<container>/*` reaches everything below. What
`%2A` names did is an explicit rule: `${scope}` never reaches the platform's own policies,
groups and unscoped attachments. Roles are attached at any container and stay at its level;
attached below a container (`<container>/*`) they count at every container under it. A
container type's actions are decided at the container itself (`${scope}`), its create action
in its parent.
*Consequences.* Any module declares containers (a project in a workspace) and a policy
attached at one reaches what it holds and nothing else. naas_abi is one such module: its
`organization` and `workspace` are containers it registers through IAM's public API, and its
mirror of an organisation's owners and admins is an attachment below the organisation. A
name is longer and an id at a container's place has no `/`. SDK 0.2 calls naming a workspace
are refused. A rule that read "organisation versus workspace" is restated per container, and
these behaviours change (listed for the owner in the task notes): a group of a workspace in no
organisation takes the users of that workspace only (before: of every workspace in no
organisation); an admin of an organisation's own level may detach an attachment below the
organisation of a role below owner (before: only one held there); a role attached at the
platform no longer manages attachments at the platform (only unscoped grants do); a
container type nested in itself (a folder in a folder) is reached by a grant on the type at
the level of the outer one; registering a container needs its create action, deleting one its
delete action (before: `iam:PutScope`, `iam:DeleteScope`).

**Policies are the one place access is decided.** Nothing bounds an Allow but its own
  chain and the other side of the call: there are no sets of an org or a workspace, and no
  workspace switch (what an older version kept of them became policies: "Migrating an
  existing install").
- Reasons: `allow`, `explicit_deny`, `implicit_deny`, `suspended`, `sealed`.
  `explain` returns the outcome, the reason and the deciding statement (side,
  policy id, statement index or `sid`, attachment, scope, group; through
  `${my workspaces}`: `scope` the container it applied at, `via_group` the group holding
  the policy, the level group, and `membership_group` the membership group that made the
  container the principal's), and the chain: for an
  Allow of a sub-policy, `bounded_by`, the statement of each parent that allowed it too,
  nearest first; for a parent's Deny refusing through a sub-policy, `through`, the
  sub-policies it was reached by, the attached one first.
- An inactive actor or OBO user (`suspended`, `deleted`) is denied everything.
- A sealed resource opens to its owner only (the actor, never through OBO).
- The built-in IdP's admin app (`discovery:app/*/idp/admin`) is denied `OpenApp` by `builtin.platform.viewer`,
  `builtin.platform.member` and `builtin.module_bootstrap` (`roles._no_idp_admin_app`): whoever holds a workspace role
  reaches the platform's apps, never the one that edits who a `sub` is. Only the engine opens it.
- Variables: `${scope}` (the attachment's), `${principal.id}` (the principal
  being evaluated, never a group, percent-encoded as one segment), `${user.id}`
  (the call's user). An unresolved variable makes its pattern match nothing.

**Not found or permission denied.** When `decide` denies, the service computes
`visible(ctx, resource)`: true when some action of the same service whose catalog
lists the resource's type is allowed on it.

- `require` raises `PermissionDeniedError` (wire code `PERMISSION_DENIED`) when the
  caller can see the resource, otherwise the caller's `not_found()` (the service's
  own not-found error and wire code, with the same message shape: `GRAPH_NOT_FOUND`,
  `DatasetNotFoundError`, `KV_NOT_FOUND`, ...), else `ResourceNotFoundError`
  (`NOT_FOUND`).
- **Order.** The check runs before the backend is touched; a denied call never
  reveals existence through timing, side effects or error text.
- **Create.** A create on a name that does not exist yet uses the same rule on the
  name as placed: a caller who can see that name gets `PERMISSION_DENIED`, anyone
  else the not-found of the type being created (`GRAPH_NOT_FOUND` for `CreateGraph`),
  or the generic `NOT_FOUND`. The error never says whether the name, its container
  or its workspace is the missing part.
- **Credentials.** Missing, invalid or expired credentials are `UNAUTHENTICATED`:
  authentication, not authorization.

**Lists.** A list action is checked against each item, with the list action
itself (`triple_store:ListGraphs` on each `graph/…`).

- A list returns the items an Allow covers and no Deny excludes, and nothing
  else, counts derived from hidden items included. `filter` keeps input order.
  `limit` and cursors apply after filtering (adapters over-fetch or push down).
- Container-scoped lists (`ListObjects(prefix)`, `ListVectors(collection)`,
  `ListKeys(prefix)`, `document:Collections(namespace)`): when the container is
  itself a resource (a vector or document collection) it first gets the visibility
  rule above (not found if invisible), then its items are filtered.
- Engine-wide lists (`ListGraphs`, `ListCollections`, secret `List`) never fail for
  authorization: they return the allowed subset, possibly empty.
- Container-level reads (`document:Find`, `document:Count`, `vector_store:Search`,
  `vector_store:CountVectors`, `dataset:InlinedRowCount`) are checked once, on their
  container, and their results are not item-filtered: grant them only where the
  whole container may be read.
- **Push-down.** `filter` also returns `prefix_hints`, the literal prefixes of the
  matching Allow patterns, so storage can push them down (a SPARQL `VALUES` list, a
  key-prefix scan, a SQL `LIKE` on ids): `[""]` means no push-down, `[]` means
  nothing is allowed. Denies apply after the push-down.

**Freshness.** Policy (a parent's included), attachment, group, placement and status changes take effect
at the next check after IAM's change event reaches the checking process: at once
in process, within the event's delivery over NATS. A missed event cannot keep
stale grants for long either: before it reads a cached subject or policy, the
service compares the store's revision (every such write bumps it) at most every
2 seconds (`revision_check_seconds`, never more than `cache_ttl_seconds`) and drops
its caches when it moved, or when it cannot be read. An unchanged subject is kept
up to ten minutes (`subject_ttl_seconds`); placements and token floors expire after
`cache_ttl_seconds` (60). An entry missing or expired is computed once per key at a time:
the callers that ask meanwhile wait for that compute and get its value or its error
(nothing is stored on an error); a compute a change straddled answers only the calls
already waiting for it and is not stored (#1819). Group membership carried in a token's `grp` lasts until
the token expires (ten minutes at most).

The records the read operations answer with are cached the same way (#1833):
principals by id (`get_principal`, `get_principals`, `get_group`, `get_groups`, and
the groups `list_group_members`, `list_group_member_dates`, `list_principal_groups`,
`list_memberships`, `list_memberships_of`, `list_container_members` and
`list_idp_group_mappings` name; an unknown id too), attachments by principal and/or
policy (`list_attachments`; the listing of every attachment is not kept) and policies
by id (`get_policy`, the cache the subjects read). Each read runs the revision check
first, `invalidate` drops them with the subjects, and principals and attachments
expire after `cache_ttl_seconds` (policies with the subjects): a change made through
the service is seen at once, one another process made within
`revision_check_seconds` (or at its change notice). A batch
(`get_principals`, `attachments_for`) reads the ids not cached in one store read
(`_TTLCache.get_many`, one compute per key as above). Only records are shared: each
call is still decided for its caller (`require`, `filter`) on the cached record.
The records are frozen and the lists copies, so a caller changes nothing another
reads. A write reads the store itself (`_get_principal`, `_find_group`,
`_find_policy`): it decides on the record as it is. `IAMService.records`
(`CachedRecords`) reads the same cached records without a decision, as `store`
does, for in-process code that reads the store already (Nexus's people lists, which
their routes authorized); it writes nothing.

Who is in which group is cached the same way (#1850): the members of a group with
when each joined, by group (`list_group_members`, `list_group_member_dates`,
`list_groups_member_dates`, `list_container_members`); the groups of a member, by
member (`list_principal_groups`, `list_memberships`, `list_memberships_of`,
`CachedRecords.groups_of` and `groups_of_members`); and the membership groups of a
container, by container (`list_container_members`). Same revision check first, same
`invalidate`, expiry after `cache_ttl_seconds`, one compute per key; a batch
(`list_groups_member_dates`, `list_memberships_of`, `groups_of_members`, a
container's groups) reads the keys not cached in one store read. A membership read
combines them with the cached group records (`list_memberships` is a member's
groups that are membership groups, not deleted), which `invalidate` drops together.
They are kept as tuples and each call builds its own lists and dicts. Every write
that changes who is in which group goes through the service and calls `_changed`:
`add_group_member`, `remove_group_member`, `delete_group` and `delete_principal`
(`_unlink` drops the memberships), linking an identity (`link_user`: `_merge_user` moves them),
`create_group` and `mark_group` (a group's `membership_of`), `delete_container`
(its groups' markers dropped, its users leaving the groups owned there), detaching
a role's last attachment in a container (`_leave_groups_of`), `rewrite_names`; the
bulk paths (Nexus's seeds, invitations, access migration, default groups) call
those operations. IdP group mappings write no membership (the mapped groups ride
in the token's `grp`); `map_idp_group` and `unmap_idp_group` call `_changed` too.
The SQL store bumps the revision in the transaction of each of those writes
(`_change`, `_delete`), so another process sees them within
`revision_check_seconds`. Suspending a principal keeps its memberships.
The write paths and the subjects' own computes still read memberships from the
store (`store.list_group_members`, `store.memberships_of`, `store.groups_of`).

## Action catalogs

**Access levels.** Every action has a level; the built-in roles are defined by
level, so it is part of the contract:

| Level | Meaning |
|---|---|
| `list` | Enumerate resources or their names. |
| `read` | Read content or metadata, run read-only queries, invoke a model. |
| `write` | Create resources, change or delete data inside a container, invoke an agent or job. |
| `admin` | Drop or clear containers, maintenance, service lifecycle, permission changes, cross-user views. |

**Format.** Each service declares its catalog next to its domain code
(`services/<name>/iam_catalog.py` in core, `iam_catalog.yaml` in a module package)
and registers it when it loads: in process with `iam.register_catalog(catalog)`
during engine boot, before the service serves; over NATS with
`abi.iam.v1.register_catalog`, from a module whose approved policy allows
`iam:RegisterCatalog` on `abi:iam:catalog/<service>`.

```yaml
service: triple_store
version: 1                      # bumped on every change; IAM keeps the highest
resource_types:
  - name: graph
    id: opaque                  # opaque | path | singleton
    placement: placed           # placed | platform
    container: false            # true: a container, a step of the names it holds ("Containers")
    id_prefix: false            # true: children's ids extend this id (not a container)
    platform_companions: false  # true (a container type): a role attached at one brings the platform companions
    no_membership_roles: false  # true (a container type): a built-in role attached at ${my workspaces} gives nothing at one
    parents: []                 # a container type: the containers it sits in ("<service>:<type>", "-" the platform); empty: any
    parent_roles: false         # true (a container type in containers): the built-in roles of its parent count in it
    personal: false             # true: the id starts with the owner's principal id
    policy_only: false          # true: no built-in role holds it, a policy grants it
    description: A named graph, by IRI. `default` is the default graph.
actions:
  - name: Query
    level: read
    resource_types: [graph]
    subjects: ["abi.svc.triple_store.v1.query"]
    description: Run a SPARQL query over the graphs the caller may query.
  - name: CreateGraph
    level: write
    resource_types: [graph]
    creates: true               # placed in the container of the call; a container type's: registering one
    subjects: ["abi.svc.triple_store.v1.create_graph"]
  - name: DropGraph
    level: admin
    resource_types: [graph]
    owner_only: false           # true: an admin action no role below owner holds
    deletes: false              # true, on a container type: deleting one (iam.delete_container)
    events:                     # the event types a run records (LogProcess class IRIs), "Action types"
      - http://ontology.naas.ai/abi/triple_store/GraphDropped
      - http://ontology.naas.ai/abi/triple_store/TripleStoreError
platform_access:                # first-party catalogs only: what the roles' platform companions reach
  - resources: ["view/*"]       # <type>/<id>, named abi:<service>:<type>/<id>
    viewer: [QueryView]         # builtin.platform.viewer and .member
    member: []                  # builtin.platform.member
    self: []                    # builtin.self
```

`iam/v1/iam.proto` defines `ActionCatalog`, `ResourceType`, `ActionSpec` and
`PlatformAccess` with the same fields.

**What the built-in roles leave out is the catalog's to say**, so core names no
service's actions or types in its roles (`roles.py`):

- `policy_only` on a resource type: no role holds it at its scope, owners included; only
  a policy grants it (Nexus's `feature`).
- `owner_only` on an `admin` action: no role below owner holds it (Nexus's
  `DeleteWorkspace`, `DeleteOrganization`). Validation refuses it on another level.
- `platform_access`: rows of the platform types table ("Built-in policies") for this
  catalog's platform-level resources: `viewer`, `member` and `self` actions, each a
  registered action of the catalog, on `<type>/<id>` patterns of its types. Only a
  first-party catalog (no `module`) declares them: a module's catalog grants nothing to
  every member, and validation refuses one that tries.
- `container` on a resource type: a container ("Containers"): a step of the names of what
  it holds, registered with IAM, never placed, never a path type; its catalog declares an
  action on it marked `creates: true` (registering one) and may mark one `deletes: true`
  (deleting one). Any catalog, a module's included, declares containers.
  `platform_companions` on a container type: a role attached at one brings the platform
  companions ("Built-in policies"; Nexus's `workspace`). `no_membership_roles` on a
  container type: a built-in role attached at `${my workspaces}` gives nothing at a
  container of that type (`IAMService._membership_reach`: evaluation, `explain`, the held
  checks and the listings alike); a customer policy there still applies, within the
  container's bound (Nexus's `organization`: its people hold a view policy, its admins
  their roles attached at it). On the wire, `ResourceType.no_membership_roles` (field 12).
  `parent_roles` on a container type whose parents are containers: it is a part of its
  parent, so a built-in role attached at the parent (or reached there through
  `${my workspaces}`) counts at it and at what it holds, as if attached there
  (`roles._role_statements` adds `${scope}/<service>:<type>/*/<service>:<held type>/*`, and
  `${scope}/<service>:<type>/*` for the container's own actions). What a part holds may be
  of another service: the parts of every catalog (`roles._parts`) apply to the types of each
  catalog (a work `project` holds the agent sessions of its runs:
  `${scope}/work:project/*/agent_session:session/${principal.id}/*`). A role attached at the
  container itself is unchanged, and a role of another parent reaches nothing in it. Only
  the built-in roles change: a customer policy names what it reaches (the work service's
  `project`: a workspace's Viewer reads its projects' boards). On the wire,
  `ResourceType.parent_roles` (field 13). `parents` on a container type:
  the containers it may sit in (`<service>:<type>`, `-` for the platform; empty: any):
  registering one elsewhere is refused, and "Grant only what you hold" counts its names
  there only (`grants.universe`), so a create action granted with `*` (Nexus's
  `CreateOrganization` on `abi:nexus:organization/*`) reaches no organization inside a
  workspace. Nexus's `organization` sits at the platform, its `workspace` in an
  organization or at the platform.
- `id_prefix` on a resource type: its id is the prefix of its children's ids (document
  `namespace` and `collection`, ...): placed as a pair ("Placements"). Formats 1 and 2
  called it `container`; a stored catalog of those formats is read with its `container`
  as `id_prefix`, and so is a catalog over NATS (`ResourceType.id_prefix` keeps the field
  number `container` had, the new `container` has its own). A module's catalog in a
  manifest has no format: there `container` is the new flag.
- `format` (`catalog.CATALOG_FORMAT`, 3): in the stored form (`to_dict(stored=True)`,
  `from_dict(..., stored=True)`) and over NATS, never in what a module manifest hashes, so
  no manifest changes hash on an upgrade. A same version registered again with a lower
  format (an older writer) never replaces the stored one: it is ignored.
  A stored catalog written before the flags has none (format 1) and says nothing of them,
  which must never read as "nothing is policy only": a **first-party catalog whose flags
  are unknown holds nothing for the built-in roles or the platform companions** until it
  is registered again (`ActionCatalog.flags_known`). IAM loads the stored catalogs and
  regenerates the roles at boot, so an engine started on an older store narrows (that
  service's actions are no role's for a moment), never widens, before or after a
  registration that fails. A module's catalog has no flags to read.

**Action types** (`action_types.py`, ADR `docs/adr/20261209_activity_permissions_bridge.md`).
Every registered action is an ontology process type: the class
`<http://ontology.naas.ai/abi/action/<service>/<Action>>`, a subclass of `abi:ActionType`
(a BFO process, `ontologies/modules/ActionOntology.ttl`), labelled with its qualified name
(`abi:iamAction`) and level (`abi:actionLevel`). The classes are generated from the
catalogs and committed: `ontologies/modules/EngineActionTypes.ttl` for IAM's own and the
kernel catalogs (`python -m naas_abi_core.services.iam.action_types`), Nexus's next to its
catalog in naas_abi; a test fails when one is stale. An event type (`abi:LogProcess`
subclass) names the actions it realizes with the annotation `abi:realizesAction` in its
own ontology, and an action names its event types in `ActionSpec.events` (`events` in the
format, `ActionSpec.events`, field 9, on the wire; left out of the format when empty, so
no module manifest changes hash); `action_types_test.py` keeps the two equal and lists the
event types that realize no action yet.

Rules: action names are unique within a service; a new version may only
add actions or resource types, and removing one is refused while a policy still names
it explicitly; `subjects` drives broker permissions (stream actions list their
service's transfer subjects, in-process-only actions list none).

**Request-to-resource rules shared by every service**

- **Ids are canonical**; the container comes from placement (or, for a container, the
  registry), never from the request.
- **"All" calls.** An operation that takes an optional container and means "all" when
  it is empty (`event:Query` with no type, `triple_store:Get`) is filtered per item.
- **Several resources.** An operation naming several resources
  (`vector_store:DeleteVectors`, SQL touching several tables) requires the action on
  each: one denial fails the whole call, with the outcome of the first denied
  resource.
- **Personal resources.** A type with `personal: true` has an id whose first segment
  is its owner's principal id: the owner id alone (`actor/<owner>`,
  `forge_user/<owner>`, `coder_user/<owner>`) or `<owner>/<rest>`
  (`conversation/<owner>/<id>`, `environment/<owner>/<id>`, `run/<owner>/<project>/<invocation>`,
  `key/<owner>/<key id>`). Services read the owner from their own records, never from
  the request. A role reaches a personal type only through its owner, with both forms:
  `<type>/${principal.id}` and `<type>/${principal.id}/*`.

**Kernel catalogs** (`services/<name>/iam_catalog.py`, registered by
`kernel_catalogs.register_kernel_catalogs`; the action list and its resources are
the catalog file, each service's AGENTS.md "Authorization" section says how its
operations map):

| Service | Resource types (id kind; `placed` unless noted) |
|---|---|
| `object_storage` | `object` (path) |
| `document` | `namespace`, `collection` (id prefixes), `document` (path) |
| `keyvalue`, `secret` | `key` / `secret` (opaque) |
| `cache` | `key` (opaque), `service` (singleton, platform) |
| `vector_store` | `collection` (id prefix), `vector` (path), `service` (singleton, platform) |
| `triple_store` | `graph` (opaque), `view` (opaque, platform), `schema` (path, platform: a schema of the schema graph by its source) |
| `dataset` | `namespace` (id prefix), `dataset` (path), `catalog` (singleton, platform) |
| `event` | `event_type` (opaque), `cursor` (path) |
| `activity_log` | `actor` (opaque, personal, platform), `service` (singleton, platform) |
| `email` | `sender` (opaque, platform), `message` (opaque, placed on send) |
| `model_registry` | `model` (opaque, platform) |
| `discovery` | `module`, `agent`, `model`, `app`, `job`, `job_run` (path, platform), `run` (path, personal, platform) |
| `source_control` | `repo` (id prefix), `branch`, `proposal` (path), `forge_user` (personal, platform) |
| `coding_environment` | `environment` (path, personal, placed), `template` (platform), `coder_user` (personal, platform) |
| `agent_session` | `session` (path, personal, placed), `machine` (path, personal, platform), `service` (singleton, platform) |
| `identity` | `provider` (opaque, platform) |
| `iam` | `attachment` (path, at its scope's container), `policy` and `group` (opaque, at their owner); `principal`, `key` (personal for personal keys), `manifest`, `placement`, `container`, `catalog`, `audience`, `agent_account` (path: a work agent's account by its name, sealed to `work`) (platform); `scope` (deprecated, authorizes nothing) |
| `module` | `agent`, `app`, `workflow`, `pipeline` (path, module scopes): see "Module scopes" |
| `<module service>` | a module's own catalog (`acme_people` for `acme.people`), every type a module scope: see "Module scopes" |
| `nexus` | registered by Nexus at start, not by core: `organization` and `workspace` are its containers; see `libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam_admin/AGENTS.md` |

Rules that cut across services and are easy to get wrong:

- **Triple store.** `Query`, `QueryStream` and `QueryView` run over a dataset
  restricted to the graphs the caller may `Query`: a graph named in `FROM`,
  `FROM NAMED` or `GRAPH <iri>` must be allowed (an invisible one is
  `GRAPH_NOT_FOUND`), `GRAPH ?g` ranges over the allowed graphs, and the default
  graph is `graph/default` limited to the allowed ones. SPARQL Update through
  `query` needs the matching action on each target graph (`INSERT DATA` `Insert`,
  `DELETE DATA` `Remove`, `CLEAR` `ClearGraph`, `DROP` `DropGraph`, `CREATE`
  `CreateGraph`, `ADD`/`MOVE`/`COPY` `Query` on the source and `Insert` on the target,
  `DropGraph` on the source for `MOVE`); `DEFAULT`, `NAMED` and `ALL` need it on every
  graph they cover; a request the parser cannot classify is refused
  (`INVALID_ARGUMENT`). Adapters that cannot confine a dataset (filesystem, object
  storage, Neptune) refuse a confined caller. See `services/triple_store/AGENTS.md`.
- **Dataset.** `Query` takes its table references from DuckDB's parser and needs
  `dataset:Query` on each; unresolvable tables, file-reading table functions and
  `ATTACH` are refused (`INVALID_ARGUMENT`). `dataset:QueryUnchecked` (admin, on
  `catalog/-`) skips the per-dataset check for the engine's own catalog maintenance;
  `builtin.api` and every default module manifest deny it. See
  `services/dataset/AGENTS.md`.
- **Discovery.** `AuthorizeAgent`, `AuthorizeModel` and `AuthorizeApp` are lease
  checks only: the hosting module asks IAM `check` with the caller's context.
  `Register` can be held only by the module's own service account. Its grants
  are the broker-side check of using a module's agent, app or job; which one a
  user uses in a workspace is the module scope's, which Nexus checks first
  ("Module scopes").
- **Source control.** `AddCollaborator` is an admin action that grants write on any
  repository: no default manifest allows it. A `repo_id` of another workspace has
  another placement, so the caller gets `REPO_NOT_FOUND`. Nexus grants a member write
  on a workspace repo by checking `source_control:UpsertFile` for the user, then calling
  `AddCollaborator` as `api`. `RemoveCollaborator` is an admin action too, for whoever
  may `AddCollaborator` as well (a manifest approved before the action existed denies
  only that one): when a right
  ends, the serving engine takes the access back as `api` (`source_control/forge_access.py`).
- **Coding environment, source control.** The owner and the user are read from
  `CallContext` and the service's own records, never `request.user_id`.
- **Secrets.** `secret/iam%2F*` is sealed to `engine` and `secret/idp%2F*` to `idp`.

## Publishers and listing

What the policy builder shows: each publisher, its resource types, their actions, and the
existing resources of each type that the caller may list.

**Publishers.** Every catalog names who publishes it (`ActionCatalog.publisher`):

| Publisher | Catalogs |
|---|---|
| `engine` (the default) | the kernel services' (`kernel_catalogs.py`), `iam`, and the `module` catalog itself |
| `naas_abi` | `nexus`, registered by Nexus |
| a module, by its key | its declared catalog (its publisher is its `module`, whatever it writes), and its agents, apps, workflows and pipelines of the `module` catalog |

A module's key is a remote module's id, an engine module's configured key (`module_key`).
The `module` catalog is the engine's, but each of its resources is one module's:
`<container>/module:<type>/<module>/<name>` belongs to `<module>`, so a view by publisher
shows the `module` types under each module that exposes some (`publishers.by_publisher`).
`publisher` is in the stored form and on the wire (`ActionCatalog.publisher`), written only
when it is neither `engine` nor the catalog's own module, so no module manifest changes hash.

**Listers.** A resource type may have a lister (`listing.ResourceLister`): given a
`ListingQuery` (service, type, container, search text, the name to start after, a page
size) it returns the type's existing resources in that container (in it or below it), by
canonical name, sorted by name, after the name given, at most a page, and whether there are
more (`ListedPage`). It finds candidates and decides nothing: what it returns is filtered as
below before anyone sees it. `listing.page_of` pages an in-memory list for one.

- **In process**, for the engine's services and engine modules:
  `iam.register_lister(service, type, lister)` (`IAMService`, not over NATS; the catalog must
  be registered and declare the type; a later registration replaces an earlier one). The
  engine registers, once its modules are loaded, the listers its loaded kernel services
  offer (each service's `iam_listers()`, `{(service, type): lister}`) and its modules'
  (`BaseModule.iam_listers()`, for its declared catalog), as the engine
  (`kernel_catalogs.register_listers`; one refused is logged, its type offered as wildcards);
  naas_abi registers its own at start.
  A kernel lister reads its adapter unchecked (the graphs, collections, namespaces, objects,
  event types, models, datasets, repositories, providers, templates it holds), its items named
  where IAM places them (`ResourceGuard.name`): `list_resources` is the one check, so a
  listing is filtered once, and "nothing here" (an object prefix that does not exist) is an
  empty page, not a failure. The services' own list calls stay guarded for their callers.
  Reading unchecked keeps the service's own input rules: object storage lists under the
  caller's search text only when it is a plain path (no `.`, `..` or empty segment, no
  leading `/`, the check every guarded object call makes), else nothing, since a name is
  checked as written while the backend lists what the path resolves to.
- **Over NATS**, for a remote module: the SDK serves the listers a module registers
  (`Module.listers`, `@lister`) on `abi.mod.<project>.<sa>.<instance>.iam.list`
  (`ListerRequest` / `ListerResponse`) and names their types in its discovery descriptor
  (`ModuleDescriptor.listers`). The host subscribes before the instance renews as
  initialized, and discovery reports an instance `STARTING` until then, so IAM, which asks
  `READY` instances only, never picks one that does not answer yet. A serving engine on NATS
  gives IAM a directory of them
  (`IAMService.remote_listers`, `adapters/secondary/listers__nats.py`): for a type of a
  module's catalog with no lister in process, IAM asks a ready instance of that module that
  names the type (at most two instances, each within the directory's timeout, all within one
  wait; the directory is closed at the engine's shutdown). `has_lister` asks the same
  directory, so a type of a module's catalog that no ready instance lists is offered as
  wildcards in the publishers' view too. No action names that subject, so the broker lets only
  the engine's own connections publish there; the module answers as itself, and its answer is
  filtered here.
- **Containers**: IAM lists a container type itself, from its registry. A lister registered
  for one only adds labels: an item it returns that the registry does not hold under that
  name is dropped, and the registry alone answers when it has none or it fails.
- **Singletons**: IAM lists the one resource of a singleton type itself:
  `<container>/<service>:<type>/-` for a placed one at a container, `abi:<service>:<type>/-`
  for a platform one at the platform.
- **A type with none of these is offered as wildcards only** (`ResourcePage.listed` false).

**A listing runs as the caller.** `iam.list_resources(service, type, scope=, text=,
cursor=, limit=, module=)` returns a `ResourcePage`:

- **Scoped.** `scope` is a container or the platform (`abi:`); below a container
  (`<container>/*`), that container. Only what sits in it or below it is returned, and the
  container itself when it is of the type asked (what `${scope}` names there: a workspace's
  Workspaces are that workspace): what a policy attached there can name (a platform resource
  is listed at the platform only; `listing.at_container`).
- **Only what the caller may list**: a resource is kept when one of the type's `list`
  actions allows it, or, for a type with no `list` action, any action of the type, as
  `filter` decides for the current caller (`listing.listing_actions`). A stranger gets
  nothing. It needs no `iam:*` action: like `grantable`, it says only what the caller could
  already list.
- **Searched.** `text` keeps the resources whose id or label contains it, case folded.
  `module` keeps the `module` catalog's resources of that module only.
- **Paged by name.** `cursor` is the last name of the previous page; `next_cursor` is None at
  the end. IAM reads the lister page by page until its own page is full, examining at most
  `listing.MAX_EXAMINED` candidates and `listing.MAX_SECONDS` per call (a page may then be
  short, with a `next_cursor`). A cursor never names a resource the caller was not returned:
  a page stopped on its budget past its last item carries a sealed cursor (`~...`,
  `listing.SEALED_CURSOR`: encrypted with a key of the deployment's, good for that caller and
  listing for `SEALED_CURSOR_TTL`), which only the same call opens. What a lister returns
  outside the scope, after-cursor order or type is dropped.
- **A lister that fails** (raises, times out, answers what cannot be read): the type is
  offered as wildcards (`listed` false) and the failure is logged at warning level with the
  service and the type. It never fails the call.
- An unknown service or type is `IAMNotFoundError`; a malformed scope `ValueError`.
- Over NATS: `list_resources` (`ListResourcesRequest` / `ListResourcesResponse`), the same
  answer; in the SDK, `engine.services.iam.list_resources`.

What a caller may grant at a container (`grantable`) is per catalog; by publisher and type,
`publishers.by_publisher(catalogs, grantable, modules=, listable=)` groups it: the engine
first, then naas_abi, then the modules by key, each with the types the caller may grant
something of, each type with its actions, what the caller may grant of each, and whether
it is listed. Under a type, an action keeps only its granted patterns that can name one of
that type's resources at the scope (`by_publisher(scope=)`, `grants.overlaps` within the
type's names: `grants.universe(..., nesting=)`, where each container sits only in its
parents, so no organisation is in a workspace); a `module` catalog action goes under a
module when one of them can name that module's items. The nesting is for showing what a
pattern names only: IAM decides within the names without it. A pattern holding a literal
step of a type that is no container and not the type itself (`.../nexus:agent/*` under
graphs) names none of the type's resources, since a name is its containers' steps, then
its own: it is left out before the search, which would leave it out too, slowly (an owner
who is also the platform admin holds every type's pattern). When the searches run out of
budget, the type shows the patterns the caller holds that this check left, unsure but never
one it ruled out. Nothing appears that the caller may not grant.

## Sealed resources

A sealed resource is a resource pattern bound to its owner (`Seal.owner`, and any
`co_owners`). No other principal is ever allowed on it, whatever its policies say,
`engine`, `api` and the platform admin included, and acting on behalf of a user never
opens one. A seal may close only some actions (`Seal.actions`): the others stay IAM's
to give. Seals are declared
in code by the service that owns them (`iam_catalog.py`, next to each service's
catalog) and loaded at boot; no API changes them, so editing policies cannot open
them. The seals: the built-in IdP's document namespace `idp` (namespace, collections
and documents) and secrets `idp%2F*`, sealed to `idp` (and to the module id `idp`,
`Seal.module_id`); `secret/iam%2F*`, sealed to `engine`; and the writes of the
platform's own graphs (`graph/platform` and below, #2235: insert, remove, create,
clear, drop), sealed to `api`, which rebuilds them, and `engine`, which restores
snapshots. The first two match at any placement: each is written for the platform and
for any container (`names.anywhere`, `abi:document:namespace/idp` and
`abi:*/document:namespace/idp`). The graphs' are the platform's alone. An operator who needs the IdP's data back uses the IdP's own admin API
or the database directly, outside ABI's authorization by design.

## Built-in policies

Built-in policies are managed: IAM generates their documents from the registered
catalogs (so a new service's actions join the roles automatically), stores them with
explicit action lists (so `explain` shows real statements), and regenerates them when
a catalog version changes (`roles.py`). **Roles are attached at any container**:
"viewer on workspace W" is `builtin.viewer` attached with scope
`abi:nexus:organization/O/nexus:workspace/W`, "admin of organisation O and of everything
in it" is `builtin.admin` at `abi:nexus:organization/O/*`.

For each catalog resource type that can be placed in a container, the role's statement
covers `${scope}/<service>:<type>/*`; a personal type covers
`${scope}/<service>:<type>/${principal.id}` and `…/${principal.id}/*` instead
(`${principal.id}` is the member being evaluated, so on a Nexus call it is the user,
not `api`). **A container type** is decided where it is: the actions on it cover
`${scope}`, the container the role is attached at (an admin of W updates W), and its
create action (`creates: true`) covers `${scope}/<service>:<type>/*`, so the role at a
container makes containers of that type in it (an admin of O creates a workspace in O)
and nothing else of them: a role attached at O never reaches a workspace of O, unless it
is attached below O. **The roles are cumulative**: `viewer` ⊆ `member` ⊆ `admin` ⊆
`owner`; each holds every statement of the role below it, so a principal needs one role
attachment per scope.

| Policy | Allows on the scope's types | Excludes |
|---|---|---|
| `builtin.viewer` | every `list` and `read` action | every `policy_only` type; the whole `iam` catalog; every module scope type |
| `builtin.member` | viewer, plus every `write` action | every `policy_only` type; the whole `iam` catalog; every module scope type |
| `builtin.admin` | member, plus every `admin` action, except on the `iam` `attachment` type; the scope's policies and groups (`ListPolicies`, `GetPolicy`, `CreatePolicy`, `UpdatePolicy`, `DeletePolicy`, `ListGroups`, `GetGroup`, `CreateGroup`, `UpdateGroup`, `DeleteGroup`, `AddGroupMember`, `RemoveGroupMember` on `${scope}/iam:policy/*` and `${scope}/iam:group/*`); `iam:ListAttachments` on `${scope}/iam:attachment/*`, and `iam:AttachPolicy` and `iam:DetachPolicy` on `${scope}/iam:attachment/builtin.admin/*`, `…/builtin.member/*`, `…/builtin.viewer/*` and `…/pol_*/*` (customer policies: the scope's own and those above it, IAM refusing one owned elsewhere; one owned above is listed there only where it is attached at the scope or above, "Service API"); `iam:ViewAs` on `${scope}/iam:view_as/*` (a statement of its own: "Viewing as a principal") | every `policy_only` type; every module scope type; anything on `attachment/builtin.owner/*` and the other managed policies; `iam:MapIdpGroup`, `iam:UnmapIdpGroup`; every `owner_only` action |
| `builtin.owner` | admin (`iam:ViewAs` included), plus every action on every `attachment/…` (owner included) and every `owner_only` action | every `policy_only` type; every module scope type; `iam:MapIdpGroup`, `iam:UnmapIdpGroup` |
| `builtin.platform_admin` | `*` on `*` (attached without scope) | sealed resources |
| `builtin.self` | held implicitly by every user (no attachment row, unknown users included; `explain` shows it with no attachment id): the catalogs' `self_` rows, the **personal rows of placed types** (`roles.PERSONAL_PLACED`: `work:ApproveRequest` on the person's own `abi:*/work:coordinator/${principal.id}/*` and `abi:*/work:master/${principal.id}`, so a person answers their own coordinator's and Master's requests whatever their role), plus the deployment's **self grants** (`set_self_grants`, `roles.SelfGrant`, stored as `GrantSelf…` statements and read back by every regeneration, as the platform grants are: Nexus's personal workspaces when its configuration allows them) | none |
| `builtin.machine` | attached by `create_service_account` to each `machine/<name>` account: `iam:ListKeys`, `iam:CreateKey`, `iam:RevokeKey` on `abi:iam:key/${principal.id}/*` (its own keys, for rotation) | everything else |

- **IAM administration is the admins' and owners'.** Viewers and members hold nothing
  of the `iam` catalog at their scope (no list, no read): every IAM administration
  call refuses them. Owners and admins at a container manage that container's policies
  and groups and attach them there; attached below a container (an organisation's owners
  and admins, which Nexus mirrors), they manage those of every container under it too.
  They also see, in a list at their scope, what they may attach there from above (see
  "Service API"). They alone hold `iam:ViewAs` on `${scope}/iam:view_as/*`, at the
  container they are attached at, or at every container under it when attached below one:
  who may view as whom is decided by "Viewing as a principal".
- **Owner protection.** An admin cannot attach or detach `builtin.owner`; demoting or
  removing an owner means detaching their owner attachment, so only an owner can, at
  every container alike.
- **A role at a container stays at its level.** A role attached at a container reaches
  what sits directly in it and the container itself; one attached below it reaches every
  container under it as well. Nexus attaches an organisation's roles at the organisation
  and mirrors its owners' and admins' below it: organisation membership alone never grants
  workspace access.
- **Platform types.** A role at a container never reaches a platform-level resource
  (`abi:<service>:…`). Two more managed policies, kept in step with role attachments by IAM,
  carry what members need there (`roles.PLATFORM_TYPES` is the kernel services' table:
  discovery modules/agents/apps/runs, views, coding templates, the user's own
  forge/coder/activity/key/principal resources, drives; a first-party catalog adds its rows
  with `platform_access`, as Nexus does for provider models and a user's own files and
  storage). **No model**: neither policy holds a `model_registry` action; models are a
  model set's (a policy on `model/<canonical id>`, Nexus's "Models · <set>"), and an
  agent's own model is decided by the agent's scope (`model_registry/agent_models.py`): `builtin.platform.member` while the principal has a
  `member`, `admin` or `owner` attachment that brings the companions,
  `builtin.platform.viewer` while it has only `viewer` ones. **An attachment brings them**
  when it is below a container, or at a container whose type its catalog marks
  `platform_companions: true` (Nexus's `workspace`); an attachment at any other container
  (an organisation's own level) brings neither. Because Nexus calls as `api` on behalf of
  the user, the user must hold these, not only `api`. A member holds `discovery:TriggerJob`
  on `workflow/*`, the second name of every job of kind `workflow` (a viewer nothing), as it
  holds `InvokeAgent` on `agent/*`: which workflow it starts is the module scope's. An
  explicit Deny on a workflow's `job/…` name still refuses it (discovery
  `trigger_decision`). Not reached by any role (platform admin, built-in accounts and
  explicit policies only): plain jobs and job runs, email senders and messages,
  `dataset:catalog`, `cache:service`, `vector_store:service`, `activity_log:service`, and
  unplaced data until placed or granted.
- **Zero trust for `policy_only` types.** No role holds one, owners included, and IAM
  generates no policy for one: what reaches it is a policy someone attached, as for any
  grant. Nexus's features are such a type: a member of a workspace uses no feature until
  a policy grants one (a workspace's "Features of <role>", attached directly, through a
  group or with an invitation). Core IAM has no feature logic; that a feature outside
  Nexus's `enabled_features` is usable by nobody, the platform admin included, is Nexus's
  rule, applied before it asks IAM (`services/iam/authz.py` there).
- **The work service's account.** `work` holds `builtin.work`: `agent_session:GetSession`,
  `ReadEvents`, `Cancel` and `CloseSession` on `abi:*/work:project/*/agent_session:session/*` (sid
  `RunSessions`), and `iam:CreateAgentAccount`, `UpdateAgentAccount` and `DeleteAgentAccount` on
  the names of its agents' accounts (sid `AgentAccounts`, sealed to it: "Principals"), and nothing else. The work service reads the agent session of a run and
  cancels its turn as `work`, after its own check on the task (`work:GetTask`,
  `work:StopRun`); the `agent_session` service lets it cancel a session it does not own
  (`CANCELS_FOR_OWNERS`, in process only), and close one: the Master of a person who left, whose own account
  may no longer act. It is not a first-party account: it vouches for no user. Its reads of a forge (the open
  pull requests, for no one) carry its own token over NATS too (`engine/nats_credentials.py`,
  `WorkAccountSource`): `source_control` decides with this policy there, never with the engine's reach.
- **Built-in account names are reserved.** `create_service_account` refuses each name of
  `roles.SERVICE_ACCOUNTS`. IAM makes a built-in account with a fixed id
  (`roles.builtin_account_id(name)`, the same in every engine), so two engines that boot at
  once make one account (the second create fails, and boot reads the account; an attach
  another engine made first is kept). Boot adopts the stored account of a built-in name
  that IAM made: one of the first boot (`roles.FIRST_BOOT_ACCOUNTS`: `engine`, `api`,
  `idp`), one with the fixed id, or one that holds its built-in policy. No one detaches a
  built-in policy from its built-in account (`detach_policy`: 409), so that mark stays. An
  account someone made under that name before it was built in gets none of the built-in
  rights: boot renames it `<name>-previous-<id>` (with its rights and keys, which go by
  id), logs a warning, and makes the built-in account. An admin can then delete the
  renamed account like any other.
- **First-party accounts.** `builtin.engine`, `builtin.api` and `builtin.job` are
  enumerated: one statement per service, each with a `sid` saying what needs it. The
  engine holds IAM's administration and the kernel services; `api` holds `nexus:*`, the
  kernel services it calls for its users (each user bounds the call), the sign-in identity
  actions and those of a person at their provider (`identity:ProvisionUser`,
  `FindProvisionedUser`, `UpdateProvisionedUser`, `DeleteProvisionedUser`: an organization's or a
  workspace's invitation IAM authorized makes the account as `api` itself; the platform's Users page
  calls on behalf of the administrator, whose rights bound them),
  `iam:ExchangeToken`, `iam:ViewAs` (Nexus asks it for the viewer: the viewer's own rights decide too), the IAM actions that keep memberships, scopes and
  placements, those of the policies it keeps (shared graphs, each container's access
  policy) and of the groups it keeps (`ContainerAccessAndGroups`: each organisation's and
  workspace's members and admins groups, Nexus `services/iam/AGENTS.md`), and denies
  `dataset:QueryUnchecked`; `builtin.job` is what the account
  `job/<module_id>` of an engine module's jobs holds: the kernel services a job works with
  on what the platform holds (`abi:<service>:*`, never an organisation's or a workspace's,
  for a run made for a user too: the account and the user both decide), its own secrets
  (`secret/${module.id}/...`: for a jobs account `${module.id}` is its module's,
  `modules.variables`), and a Deny of `dataset:QueryUnchecked`. The kernel's own
  maintenance jobs (owners `naas_abi_core.*`) run as the engine
  (`EngineJobLoader.job_identity`). The three hold every module scope,
  `module:*` and each module's own catalog (`<service>:*`, generated as modules
  register), on behalf of users who must hold it too. Nobody holds `*` but the platform
  admin. A retired policy (`roles.RETIRED_POLICIES`: the old `builtin.transitional.*`) is
  dropped, with what was attached to it, at boot. Those an older version generated by
  prefix (`roles.RETIRED_POLICY_PREFIXES`: the `builtin.features.*` it made from Nexus's
  settings and attached beside each role) are not: they stay in force, unchanged, until
  whoever made them has moved what they grant, then go with `iam.retire_policies(ids)`
  (in process, `iam:DeletePolicy` on each, every id checked before any goes;
  `iam.retired_policies()` lists them). Until then such a policy follows **its own role**,
  the last segment of its key (`builtin.features.org-1.admin` rode with `builtin.admin`,
  `roles.retired_role`): detaching that role at a scope detaches it there, whatever role
  is still held (an admin made viewer loses the admin's), and adding a member to a group
  skips it as one of the group's role companions while that role is held
  (`_retired_companions`, one rule for both). No new one is ever attached.
- **`builtin.idp`**: the built-in IdP's own namespace, secrets and sender, for the
  built-in account `idp`. By default the IdP (`libs/naas-abi-idp`) runs as the
  module account `module/<project>/idp` with its approved manifest instead; the
  seals and the secret endpoint (`secret_nats_contract.is_idp`)
  name both, so the module id `idp` is reserved: an admin creates its account,
  nothing else does.
- **`builtin.platform.viewer` / `.member`**: attached and detached by IAM in step
  with the role attachments that bring them (above). They also carry the deployment's **platform grants**
  (`set_platform_grants`, `roles.PlatformGrant`: Nexus's shared repository and the kernel's datasets) as
  `GrantViewer…` / `GrantMember…` statements. Those statements are the only storage of the grants: every
  regeneration of the managed policies (a changed catalog registered by any process, a module approval, the
  engine's boot) reads them back (`roles.stored_platform_grants`) and rebuilds them against its registry, so an
  instance that never called `set_platform_grants` does not drop them. Only `set_platform_grants` replaces
  the set; a grant whose catalog is not registered yet is not stored, so register `nexus` first. A catalog's own
  `platform_access` needs no such storage: it is read from the registered catalog.
- **`builtin.module_bootstrap`**: a module account before approval (see "Service accounts,
  keys, tokens and manifests").
- **`LEGACY_NEXUS_ISSUER`** (`urn:abi:nexus`): a Nexus user named on a call by its Nexus id resolves to IAM's user of
  that issuer. Nexus has no login of its own: such a user keeps that naming (its Nexus id is what every
  row and call names) and is *linked* to the built-in provider's identity at its first sign-in (`link_user`, which
  only the built-in provider's verified email triggers, in Nexus's `OidcSignInService`); a person who never
  signed in stays legacy. Users of an identity provider are IAM users named by their principal id
  (`services/identity`). Nexus holds no implicit grant for either: a user reaches what its role attachments
  reach (`services/iam/memberships` in Nexus). `api` holds `iam:LinkUser` (the sign-in rule decides when).
- Nexus seeding turns `users[].is_superadmin` into a `builtin.platform_admin`
  attachment (`org_seed.sync_platform_admins`).

## Module scopes

Everything a module exposes is grantable per container (a workspace, a module's project), one item at a time
(`module_scopes.py`). Two kinds, both marked `module_scope: true` on their resource
types (`ResourceType.module_scope`), so the UI finds them and no role holds them:

- **The `module` catalog.** Every agent, app, workflow, pipeline and job of every module,
  engine or remote, is `<container>/module:<type>/<module>/<name>`, named in the container
  of the call (`scope_resource`). `<module>` is the module's stable identifier: an engine
  module's configured key (`naas_abi`, `naas_abi_marketplace.applications.github`, which is
  `BaseModule.module_key`, its class's Python module), the same in every install; a
  remote module's id (`acme.people`), the same across restarts. `<name>` is the
  agent's name, the app's folder or name, the workflow's job name (a process class's
  is `workflow.<slug>` or `pipeline.<slug>`).

  | Type | Use | Own runs | Every run |
  |---|---|---|---|
  | `agent` | `UseAgent` (write): chat, `/v1`, the roster, as a sub-agent | | |
  | `app` | `OpenApp` (read): the listing, the iframe, links and grants | | |
  | `workflow` | `RunWorkflow` (write): the listing, a start, as an agent's tool | `ReadWorkflowRuns` (read) | `ReadAllWorkflowRuns` (read) |
  | `pipeline` | `RunPipeline` (write) | `ReadPipelineRuns` (read) | `ReadAllPipelineRuns` (read) |
  | `job` | `RunJob` (write): a plain job (not a workflow), started by hand | | `ReadJobRuns` (read) |

  "Every run" (`ALL_RUNS_ACTION`) reads any run of the item in the container, a
  schedule's or another person's, with its input, result and logs; the use action
  alone shows the runs' status and times there (Nexus's Orchestrations, ADR
  `20261130_workspace_orchestrations`). A job's run is nobody's, so a job has no
  "own runs" action.

- **Declared catalogs.** A module may ship a catalog of its own: `iam_catalog.yaml`
  beside its module class (an engine module: `BaseModule.iam_catalog`, registered by
  the engine at load, `register_module_catalogs`), or the `catalog` key of its
  manifest (an SDK module: `Module.iam_catalog` or `iam_catalog.yaml` beside it,
  `permissions.module_manifest`; registered when the manifest is approved, as part of
  what the admin approves, and hashed with it, so a changed catalog is a new pending
  version). Its service is the module's own, `module_service(<module>)` (lower case,
  every other character `_`: `acme.people` is `acme_people`); it is refused when it
  names a kernel service, `iam`, `nexus`, `module` or another module's service
  (`module_catalog`, `ModuleCatalogError`), and IAM refuses registering a catalog
  another module owns (`ActionCatalog.module`, `IAMConflictError`). Every type is
  named in the container of the call, but a container type, which is registered
  ("Containers"). Approval adds `OwnCatalog` (`<service>:*` on `abi:<service>:*` and
  `abi:*/<service>:*`, `names.anywhere`) to the module's managed policy: the module's side of its own
  actions, for the users it acts for (it grants the broker nothing). It is added after
  the approver's grant check ("Grant only what you hold"), which covers the approved
  permissions: it names only the module's own service, which exists with this manifest
  alone, and a user's grant still decides each declared action done for them.

  An engine module's catalog that cannot be used (an unreadable file, a refused
  catalog, another module's service) is logged and left out (`declared_catalog`,
  `register_module_catalogs`): one module never stops the engine, and its own checks
  of the actions it declares are refused (fail closed). The service comes from the
  module id alone, so one module id declares a catalog in one project: a manifest of
  another project's module of that id declaring one is refused (`IAMConflictError`)
  while the first project's approved manifest declares it.

The module enforces a declared action on the caller's context:
`iam.require_declared("<service>:<Action>", "<type>", [parts])` in an engine module
(`BaseModule.require_action(action, type, parts)`), `await
engine.services.iam.require_declared(...)` in an SDK module (`Module.require_action`).
IAM names the resource itself (`authorize_declared`): in the container of the call
(`CallContext.container`, or `container=`), once IAM checked it is registered under that
path; platform level without one; refused as not found for a container IAM does not know.
A declared container type's own resource is the container: `authorize_declared(action,
"project", ["p-9"])` names `<container of the call>/crm:project/p-9`.

**The container of the call is safe.** A module scope is a permission to use
something in a container, not data a container owns, so its name is placed in the
container the call is made in, never looked up. The use happens there: Nexus checks
the scope in the workspace the request names after checking the user belongs to it,
and a user who claims another container gets what they hold there, which is what
using it there needs. A user who holds nothing in a container holds no module scope
there. A pattern names a type at its level, so a grant at a workspace does not reach
what is used inside a project of it: the project's own grants do.

**Zero trust.** No built-in role holds a module scope type, `builtin.admin` and
`builtin.owner` included (`roles._role_statements` leaves every `module_scope` type out): a
user uses a module's agent, app, workflow, pipeline or declared action in a container only
with a policy granting it there, an admin or an owner of a workspace with no policy nothing.
For example:

```yaml
statements:
  - effect: Allow
    actions: ["module:UseAgent"]
    resources: ["${scope}/module:agent/acme.people/Recruiter"]
  - effect: Allow
    actions: ["module:RunWorkflow", "module:ReadWorkflowRuns"]
    resources: ["${scope}/module:workflow/acme.people/*"]
```

attached to the member (or a group) at the workspace,
`abi:nexus:organization/<org>/nexus:workspace/<ws>`. Discovery's grants stay
the broker-side check (`builtin.platform.member`: `InvokeAgent`, `OpenApp`,
`TriggerJob` on workflows); Nexus checks the module scope first, so no user reaches a module's
resource in a workspace without it. An in-process agent's sub-agents and the
workflows and pipelines it reaches as tools are bounded by the user's scopes:
Nexus binds them per turn (`agent_workspace_enabled_class_names`,
`agent_usable_module_scopes`), and the turn's copy of the agent is built without
the sub-agents the user may not use (`Agent.duplicate(keep=)`: no handoff tool,
bound tool, graph node or intent route to them; `call_tools` refuses a handoff to
an agent that is no sub-agent, `IntentAgent` an intent to one; Abi's prompt lists the kept
sub-agents alone, in the copy's own configuration, `AbiAgent.with_agents_section`), and the agent refuses a tool of a workflow outside
them (`services/agent/context.tool_scope_refused`; the engine marks each process
instance, `EngineProcessBridge.tag_process_scopes`).

## Sub-policies

A policy may have a **parent** (`parent_id`), one at most: it is then a **sub-policy** of it.
A sub-policy never grants more than its parent, and IAM reads the parent when it decides, so
narrowing a parent narrows every sub-policy below it at the next decision.

**What a sub-policy grants.** Its **chain** is its parent, its parent's parent, and so on up
to a policy with none, nearest first.

- An Allow statement of the sub-policy counts for an action on a resource only if the parent
  allows that action on that resource through its own chain: an Allow of every policy of the
  chain matches it (`EffectiveStatement.bounds`, the chain's Allow statements, read through
  the policy cache).
- The Denies of every policy of the chain apply to whoever holds the sub-policy, as if they
  were its own.
- The parent's variables are filled from the sub-policy's attachment: `${scope}` is the
  sub-policy's attachment scope, `${principal.id}` the member being evaluated, `${user.id}`
  the call's user. A parent's Allows are bounds, not grants: `policy.within_scope` applies
  to the sub-policy's own Allows at a scope, never to its parent's (a platform parent
  allowing `abi:*/module:agent/a` bounds a workspace's `${scope}/module:agent/*` to that
  agent).
- Nothing is copied: a change of a parent, or of anything above it, drops the policy cache
  like any change (in process at once, over NATS within `abi.iam.v1.changed`).
- A chain IAM cannot read whole (a cycle or a chain past the depth, which only a write
  that bypasses IAM makes: every store write locks the state row first) grants nothing:
  the sub-policy's Allows count for nothing, its Denies and those of the chain it could
  read still apply. A grant of such a policy (attaching it, inviting to it, a member
  joining a group holding it) is refused with `IAMConflictError` until its parent is
  fixed, so a repaired chain never grants what nobody was checked for.

| Parent P allows | Sub-policy S allows | A holder of S only |
|---|---|---|
| `${scope}/module:agent/m/a`, `…/m/b` | `${scope}/module:agent/*` | uses a and b |
| `${scope}/module:agent/m/a` (b removed) | unchanged | uses a only, at the next decision |
| `${scope}/module:agent/*`, Deny `${scope}/module:agent/m/b` | `${scope}/module:agent/*` | uses every agent but b |

**Refused**, at create and update, with `ValueError` (`INVALID_ARGUMENT`) unless said. A
parent that exists is first checked against "derive only from what you hold", so a caller
who may not derive from it learns nothing more of it (its owner, its chain):

- a **cycle**: a parent that is the policy itself or one of its sub-policies, at any depth;
- a chain **deeper than 8** (`policy.MAX_DEPTH`): the root is at depth 1, and a policy, with
  the sub-policies below it, may sit no deeper than 8;
- a parent that **does not exist**: `IAMNotFoundError`;
- a **managed** child: built-in and module policies may be parents, never sub-policies;
- an **owner** outside the parent's: a sub-policy is owned by its parent's owner or a
  container below it (`names.within_owner(parent owner, child owner)`): a platform
  policy's by the platform or any container; an organisation's by it or a container in it
  (one of its workspaces); a workspace's by it or a container inside it;
- a statement naming, **written out, what its chain allows nowhere**
  (`IAMService._require_within_chain`): at create and at a change of parent, the whole
  document; at an update of the document, only what the edit adds (an action or a
  resource no Allow of the current document writes), so a name its parent stopped
  allowing since never blocks an edit; a resource naming an encoded NUL (`%00`) names
  nothing that exists (how a new access policy allows nothing, `Nothing`) and is never
  checked, nor the actions of a statement naming only such resources:
  an action with no wildcard that a policy of the chain allows on nothing, or a resource
  with no wildcard once `${scope}` is the owner that a policy of the chain allows for none
  of the statement's actions. It would grant nothing, silently; the refusal names it and
  the policy above ("statements[0] (Agents) allows <W>/module:agent/dev.market/Pricer,
  which pol_… (Acme access), above it, does not allow for module:UseAgent: it would grant
  nothing"). Only the certain is refused: a wildcard stays bounded by the chain (a
  sub-policy of every agent under a parent of two is fine), and a pattern of the chain
  naming another variable, or wildcards on both sides of an action, count as allowing.
  Attached below its owner, a sub-policy and its chain read `${scope}` at each container
  under it, the same for both (the evaluator's `_scopes`): two patterns written from
  `${scope}` meet at the owner exactly when they meet there; a pattern of the chain that
  names no `${scope}` (a platform parent naming one workspace's agents) counts as allowing
  a resource written from `${scope}` when it may name it at some container under the
  owner, among the names of its type that can exist (`grants.overlaps`, "may" past the
  budget). A first-party account writing for no user (an upgrade's move) is not checked. Narrowing a
  parent later never refuses what is below it.

**Derive only from what you hold.** A caller makes a policy a sub-policy of P only if P is
attached to them, or to one of their groups (static or carried in the token's `grp`), at the
sub-policy's owner or above (`IAMService._require_derivable`): the attachment's container
(below it or not) is the owner or a container the owner sits in, or the attachment is
unscoped or at the platform. For a sub-policy owned by workspace W of organisation O, an
attachment of P unscoped, at `abi:`, at O, below O, at W or below W; for one owned by O, at
O's or above; for the platform's, unscoped or at `abi:`. Holding P through a sub-policy of P
does not count. The caller is the call's user
when there is one, plus an actor that is not first-party, as in "Grant only what you hold".

- The platform admin (`builtin.platform_admin` attached unscoped or at `abi:`, directly
  or through a group) derives from any policy.
- A first-party account (`engine`, `api`) acting for no user is not checked, as in
  `_require_held`.
- The refusal is `PermissionDeniedError` (`PERMISSION_DENIED`) naming the parent and the
  scope: "You derive only from a policy attached to you or to one of your groups at
  abi:nexus:organization/O/nexus:workspace/W or above: pol_… is not". It comes after `iam:CreatePolicy` (or
  `iam:UpdatePolicy`) on the sub-policy, so only whoever may write policies there learns
  whether a parent exists.

**Grant only what you hold** checks the sub-policy's effective grant: its own Allows
intersected with its chain's, less what its chain's Denies refuse, at every scope it is
checked at (see there).

**Write-time checks read the store.** A chain is read from the policy cache when IAM
decides, and from the store when it checks a write (attaching, inviting, binding, creating,
updating, the scope rules), so a parent another process just changed is met as it is now.

**Changing the parent** is an update with the optimistic revision (`update_policy(parent=)`:
an id sets it, `""` removes it, None keeps it), checked like a create: the new chain is
refused as above, the caller derives only from what they hold, and the sub-policy's
effective grant under the new chain is checked at each scope it is written for, attached or
invited at. Removing a parent widens the sub-policy to its own document, which is checked
the same way. A change of a policy's parent, or of its document that may let through
something the old one did not (`IAMService._widens`: an Allow reaching beyond the old
Allows, or an old Deny reaching beyond the new Denies, a Deny lifted or narrowed; both
compared as grants are, unproven counting as a widening), also checks, for each policy
below it, its effective grant under the new chain at its own scopes: widening a parent,
its Denies included, widens them. Narrowing a parent (fewer Allows, more Denies) is never
refused for what is below it.
A change that gives the policy, or one below it, a chain that denies beyond `${scope}` it
did not before is that policy attached anew wherever it is attached or invited at a scope:
refused (`PermissionDeniedError`) to whoever may not attach it unscoped there, as attaching
it would be (`IAMService._check_new_denies`).

**Attaching a sub-policy.** The rules of "Policy language" read the chain:

- a sub-policy whose chain names `${scope}` is attached at a scope only;
- at a scope, the sub-policy's own Allows are `${scope}` or `${scope}/…` (its parent's need
  not: they only bound);
- a Deny of the chain outside `${scope}` is a Deny of the sub-policy: attached at a scope
  only by whoever may attach it unscoped (the platform admin), and offered at a scope by
  `list_policies(scope=)` only to them.

**Deleting.** A policy that has sub-policies cannot be deleted: `IAMConflictError`
(`CONFLICT`) naming each the caller may list (`iam:ListPolicies`) and counting the rest
("Policy pol_P has sub-policies: pol_S (W analysts), and 1 you may not list. Delete them or
give them another parent first"). The store refuses it too. `delete_container` deletes of
what a container owns every sub-policy before its parent, from the store's parent links
(`_deletion_order`); a sub-policy is owned at or below its parent's owner, so deleting a
parent's owner deletes its sub-policies with it. A cycle among them is cut first; a
sub-policy owned elsewhere (only a write bypassing IAM makes one) refuses the deletion
before anything changes.

**Reading.** A policy's record carries `parent_id`. `list_sub_policies(policy_id)` lists its
direct sub-policies: `iam:GetPolicy` on the parent (not found otherwise), then each
sub-policy the caller may list (`iam:ListPolicies` at its owner), the others left out.
`explain` names the chain (see "Evaluation").

```python
# workspace: the workspace's container name
iam.create_policy("W analysts", document, scope=workspace, parent="pol_P")
iam.update_policy("pol_S", expected_revision=2, parent="pol_Q")  # "" removes it
iam.list_sub_policies("pol_P")  # [Policy(id="pol_S", parent_id="pol_P", ...)]
```

## Grant only what you hold

No one gives anyone more than they hold. IAM refuses a change whose result would let a
principal do something, at a scope, that the caller cannot do there (`grants.py`,
`IAMService._require_held`). The check runs in `IAMService`, so in process, over NATS,
through the SDK, the CLI and Nexus alike.

**What is checked**, and at which scopes:

| Operation | The grant | Scopes |
|---|---|---|
| `create_policy` | the document, within its chain's for a sub-policy | its owner's: a container's, or for a platform policy unscoped and at the platform (`abi:`), never below its owner (see "Where a policy is held") |
| `update_policy` with a new document or a new parent | the new document within the new chain's; and, when the parent changes or the new document may let through what the old one did not, an Allow added or widened or a Deny lifted or narrowed (`IAMService._widens`), each policy below it within its new chain's | as `create_policy`, plus every scope it is attached or invited at; for each policy below, its own |
| `attach_policy` (user, group, service account) | the policy | the attachment's (below a container: at it and at every container under it) |
| `add_group_member` | every attachment of the group, but IAM's companions of its roles, which follow them: the unscoped `builtin.platform.*` its role sync wants for the group's roles (`IAMService._companions`). A platform policy attached to the group by hand is checked like any other. Joining a membership group, also the member's own attachments at `${my workspaces}` (theirs and their groups'), which now reach its container. A level group's attachments at `${my workspaces}` are not checked (the exception below) | each attachment's; one at `${my workspaces}` at each container the member is or becomes a member of (within the owners); the member's own at the joined container |
| `attach_policy` at `${my workspaces}` | the policy | each container the principal (a group: each of its members) is a member of now, within the owners |
| `create_policy`, `update_policy`, `attach_policy` as a bound, of given statements ("Given statements") | each given statement the change adds, never what was only given to the writer | unscoped, with no chain |
| `mark_group` with a new `membership_of` | each member's attachments at `${my workspaces}` | the new container |
| `create_pending_grant` | the policy | the invitation's |
| `bind_idp_group` | the policy, before the group is made, unless the binding is there already | the binding's |
| `approve_manifest`, narrowed or not | the approved document, its module variables bound | unscoped (the module's policy is attached unscoped) |

Attaching what is attached already, inviting again, binding again or adding a member a
group holds grants nothing new and is not checked.

**The one exception: a level group.** Joining or leaving a group marked `level_group`
changes a person's level in every container they are a member of. It is allowed to whoever
may add or remove members of the group itself, and to whoever may on the group as named in
one of the person's containers (an admin of any of their workspaces, an org admin, the
platform admin: "Principals", "Level groups"), even where the writer holds less than the
group's `${my workspaces}` policies give; those are not checked, its other attachments are.
Every such change is audited (`AuditEvent`: the action, the group, the person, the writer
and the user it acts for, the containers that allowed it). Only the platform's grants mark
a level group.

**Where a policy is held.** A policy grants nothing until it is attached, invited to or
bound, and each of those is checked at its own scope; a policy below it grants within it,
checked at its own scopes. So a policy is held where it applies: at its owner, at every
scope it is attached or invited at, and each policy below it at its own. Never below its
owner as such: a platform policy is not held at every container (`abi:*`) it might one day
be attached in, as a container's policy is not held at every container under its owner.
"<O> access" (the platform's, attached below O) is held unscoped, at `abi:` and at `<O>/*`:
a Deny of the writer in a workspace of another organisation never stops it, one in a
workspace of O does (#1519). It holds for every writer, the platform admin as any other.
A policy attached at `${my workspaces}` is held where it applies: at each container its
holder is a member of when it is attached, and at the container of each later membership
when that membership is made (joining a membership group, `mark_group`); a check that does
not know the holder's containers (`update_policy`, removing one that carries a Deny) holds
it below every container (`abi:*`).

**Removing a restriction.** `detach_policy`, `revoke_pending_grant` and
`unbind_idp_group` of a customer policy holding a Deny are decided like attaching it there
(`IAMService._require_lift`: `iam:AttachPolicy` on the attachment, holding what its Allows
give), and the principal it restricts (the caller, or a group the caller is in, stored or in
its token; for an invitation, the caller's own provider and email) never removes it unless
it may attach it unscoped (the platform admin). A built-in or managed policy's Denies come
with its own Allows, which leave with it: `iam:DetachPolicy` alone decides those.

**Held below a container.** A `${scope}` held below a container (`<container>/*`) reaches
each container under it, as the evaluator reads it, and nothing else: it counts for the
names of an action's container types only (`Holdings._allowed(on_containers=)`), never for
another type of the same action, so a grant on `${scope}/<type>/*` of a non-container type
needs a holding of its own. `grantable` offers it only for an action on container types
alone.

**The rule.** Take each Allow statement of the grant at the scope (`${scope}` filled; at a
scope, `policy.within_scope` applied first). Every action it matches must be allowed to the
caller, on every resource it matches. For a sub-policy, only the resources an Allow of each
policy of its chain also matches for that action count (`first_uncovered(parents=)`, the
chain's patterns in the same product search, their `${scope}` the same scope): the grant is
its effective one, its own within its parent's. An action the chain allows nowhere (written
out, it is refused before: "Sub-policies", `_require_within_chain`) is not
granted, and needs no cover. An action kept as a pattern (a wildcard of a service with no
catalog) is bounded by every Allow of the chain whose actions may meet it. Its actions (`Holdings._actions`):

- **A wildcard is expanded against the registered catalogs, and the bus.** The bus has no
  catalog, yet the broker turns `bus:*`, `*` or `*:Publish` into publishing and consuming a
  topic: a wildcard matching `bus:Publish` or `bus:Consume` is checked for them, on the
  bus's topics (`abi:bus:topic/<t>`, `grants.UNCATALOGUED`), like the names themselves.
  A topic is never at a scope, so a scoped grant reaches none. Any run after
  `abi:bus:topic/` is a topic, a raw `:` included, so every topic resource needs cover.
  Topics are compared in the spelling the broker grants (`grants.canonical_topic`: each
  literal run decoded, then encoded as a canonical name): `topic/pay:ments` is
  `topic/pay%3Aments`, `topic/pay%6Dents` is `topic/payments`, and in a grant the runs
  around a variable too (`topic/pay%6Dents.${principal.id}` is
  `topic/payments.${principal.id}`). What the caller holds is made canonical when concrete.
  A Deny of the caller is matched in its written and its canonical spellings, and refuses
  the topic's sub-topics with it (`topic/payments` refuses `topic/payments.eu`): the broker
  grants a topic with `<topic>.>`, and its queue stream holds them. A topic pattern (a `*`
  or `?`) is kept as written: the broker grants none, and the evaluator compares it with
  canonical names. The broker substitutes no variable, so a topic naming one is granted no
  subject (`broker.topic_problem`) and a manifest naming one is refused, its module
  variables bound first (`topic/${module.id}.events` is fine). A stored policy names the bus
  only by a wildcard of every service (validation refuses `bus:Publish` and `bus:*` as
  unregistered), so only a caller
  holding one on the topics (the platform admin) gives it.
- **A wildcard of one named service with no catalog** (`acme:*`) is taken as written: only
  a caller whose actions match that pattern itself gives it. A concrete name no catalog
  registers is taken as written too. A wildcard of every service (`*`) reaches the actions
  the catalogs and the bus have; a service that has neither has no actions anyone checks.

On every resource:

- **Resources are languages.** `*` is any run, `:` and `/` included; `?` one character (one
  of the three of `%2F`). Only names of the action's resource types count (`grants.universe`):
  `abi:`, container steps `<service>:<type>/<id>/` of the registered container types, then
  `<service>:<type>/<id>` of the action's type, with no raw `:` or `/` in a step's fields
  (but in a path id), so `${scope}/triple_store:*` is no wider than
  `${scope}/triple_store:graph/*` for an action on graphs while `triple_store` declares no
  container. A container type registered later makes names that a wildcard granted before
  may reach, as an action a catalog adds later does. A grant is covered by the union of what
  the caller holds, not one pattern of it. A resource that names no name of the action's
  types grants nothing for that action, so it needs no cover there
  (`${scope}/triple_store:graph/*` under `triple_store:*` for an action
  on views): refusing it would refuse every statement that lists several types.
- **Variables keep their form.** A `${principal.id}` or `${user.id}` of the grant is covered
  by the caller holding the same variable there (an admin holds `…/${principal.id}/*` of a
  personal type as the member role grants it), or a `*`, never a literal id nor a `?`: a
  variable is a whole id. A module variable is covered only by a `*`, except in an approved
  manifest, where it is bound. With no user (an account acting for nobody), the caller's
  patterns naming `${user.id}` match nothing, as the evaluator reads them, so they hold
  nothing.
- **Below a container, and the platform.** What a statement attached below a container C
  holds is, for `${scope}/R`, `C/R` and `C/*/R` (R starting with a step or a `*`; any other R
  only `C/R`), and for `${scope}` alone C itself and, for an action on a container type,
  `C/*`. The same below the platform (`abi:*`, how `_widens` compares a platform policy's
  `${scope}`) gives `abi:R` and `abi:*/R`. A statement attached at the platform holds nothing of the
  platform's own policies, groups and unscoped attachments ("Attachments and scope").
- **No Deny of the caller may overlap it.** A Deny's variables are also taken bound to the
  caller's ids, so a Deny on `…/${principal.id}/*` refuses a grant of the caller's own literal
  id. A Deny statement of the grant never needs cover: it only narrows.
- **A Deny of a sub-policy's chain takes from its grant.** What a Deny of a policy of the
  chain refuses the action on, the sub-policy never grants: it needs no cover, and no Deny
  of the caller refuses it. A workspace's people policy is given on by one of its people,
  whom the workspace's own Deny binds too (`grants._chain_denies`).
  - What is taken may say less than the evaluator refuses, never more: the Deny's exact
    held forms at the scope checked (`over=False`), not the wider ones a Deny of the caller
    is read in. Below a container C, a Deny on `${scope}` takes C alone, not `C/*`; one on
    `${scope}/x*` takes `C/x*`, not `C/*x*`.
  - For an action kept as a pattern (a service with no catalog), a Deny counts only when
    its actions are shown to take every action the pattern names.
  - A Deny of the caller is first searched against the grant alone (the pruned overlap);
    only one that meets it is searched again, against the chain's Denies.
  - Still refused, as before: a chain Deny naming `${principal.id}` or `${user.id}` (taken
    as a mark, while the caller's own copy of it is bound to their literal ids), and one on
    a bus topic (the caller's Deny also holds the topic's `.*` sub-topics and its spellings
    as written, which the chain's exact forms do not).
  - Freshness: the check reads the chain from the store, decisions read it from the policy
    cache. A process that still caches a parent from before a Deny was added lets the
    sub-policy through for that name until it sees the store's revision move: at most
    `revision_check_seconds` (2) after the write, sooner on the change event ("Freshness").
    The same bound already held for a parent's Allows, which bound the grant the same way.
- **What a sub-policy of the caller holds** is its Allows within its chain's, shown without
  a search (`grants.within_chain`): pairs of action and resource patterns, each a pattern
  of the sub-policy that a pattern of a policy of the chain embeds, or the other way round,
  level after level, compared in held form (`${scope}` filled, variables as marks). The rest
  counts for nothing: it may say less than the caller holds, never more. The chain's Denies
  are the caller's Denies. The broker grants a connection what such an Allow opens the same
  way (`IAMService._derive`).
- **Every side decides.** The caller is the call's user when there is one (`api` or `engine`
  acting for a user: their own statements never stand in for the user's), plus an actor
  that is not first-party (a module acting for a user is bounded by its own policy too),
  plus the credential's narrowing (`abi_scope`): a read-only personal key grants no write.
  Nothing else is a side: a module scope or a feature is granted by whoever holds it, through
  a policy, as any other grant.
- **Unproven is refused.** A grant one held pattern embeds (each `*` of it within a `*`,
  each `?` within a `?` or a `*`, the rest character for character) is covered without a
  search: the built-in roles, at a container or below one, mostly are. The
  rest is decided on the product of the patterns' automata. Outside a chain, the literal
  prefix of the grant is read, not searched, and what is left is searched once for all the
  containers of a type (`_search_after_prefix`): with a Deny, `grantable` proves every
  pattern held, in each container (#2335). One search past `grants.STATE_BUDGET` states is not proven, and refused as not held; the
  searches of one change together past `grants.CALL_BUDGET` (every statement, action, scope
  and, for `add_group_member`, every attachment: `grants.budget()`) leave the rest unproven,
  and the change is refused as too costly to prove. Each is about a second of work; a
  built-in role takes a few hundred states at most.

**The refusal** is `GrantNotHeldError` (a `PermissionDeniedError`, wire code
`GRANT_NOT_HELD`, the SDK's `GrantNotHeld`). Its message names the first uncovered statement
(index, `sid`, policy), action, resource and scope, and why: not held there, a Deny of a
named policy, or the credential's scope. Nexus answers it with a 403 carrying the message
(`services/exceptions.py`, and `_call` in `iam_admin`); `abi iam` prints it.

**Built-in roles still work.** The roles are cumulative, so an admin attaches member and
viewer, an owner owner, and an org's owners and admins assign roles in its workspaces through
their role below the organisation (`abi:nexus:organization/<org>/*`), on the workspace routes and on the organization's
`PUT /organizations/<org>/members/<user>/workspaces` alike (as the caller, checked at each
workspace before any change). No role holds a `policy_only` type, so an owner gives a
feature only if a policy gives it to them: a custom policy on `${scope}/nexus:feature/*`
is refused to whoever holds fewer features.

**What may I grant.** `iam.grantable(scope)` (`abi.iam.v1.grantable`, the SDK's
`iam.grantable`, Nexus `GET /api/iam/admin/grantable?scope=`) lists, for the caller at that
scope, per catalog (a kernel service or a module), the actions they hold there and the
resource patterns they hold them on, written `${scope}/…` or `${scope}` (`GrantableCatalog`,
`GrantableAction`), minus their Denies: a pattern a Deny covers whole is left out, one it
covers in part lists the Deny in `excluded`, written as the resources are (`${scope}/…` for
the part of it under the scope, as stored when none can be told). It may say less than the
caller reaches there, never more, and it stops listing past `grants.CALL_BUDGET`. Like `explain` of oneself it is about the caller only, so it needs no `iam:*`
action, and a module's connection may always ask (`broker.IAM_ALWAYS`).

`iam.grantable("${my workspaces}")` is what may be granted there, which may be any
container: per catalog, each action and the patterns a role writes for it
(`${scope}/<service>:<type>/*`, `${scope}` for a container type) that the caller holds below
every container (`abi:*`), checked as `_require_held` would (`_grantable_anywhere`). The
policy builder offers that scope with it; with `parent` it is refused (a sub-policy is owned
by a container). `attachable_policies("${my workspaces}")` lists the platform's policies
confined to `${scope}` that the caller may attach unscoped.

`iam.grantable(scope, parent=<policy>)` (`GrantableRequest.parent`) is what a sub-policy of
`parent` owned at `scope` may grant: the same, within the parent's chain (`Holdings.grantable(
parents=)`): per policy of the chain, its Allows naming the action, restricted to the scope,
met with what the caller holds (`grants._meet`: the patterns of either side the other embeds,
so it may say less than the chain lets through, never more; a pattern naming a variable other
than `${scope}` is left out), each then checked as the caller's own are (a Deny of theirs that
covers it drops it). The parent is checked first. It answers only for a parent the caller may
derive from at `scope` (`_require_derivable`, whose refusal it keeps), may read
(`iam:GetPolicy`, so whoever edits an existing sub-policy sees what it may hold), or may update
one of its sub-policies owned at `scope` (`iam:UpdatePolicy` on it, `_edits_sub_policy_of`: a
workspace's admins edit their workspace's access policy within their organisation's, which
they may neither read nor derive from; what they learn is met with what they hold): what a
parent allows is said to no one else. With `derive=True` (`GrantableRequest.derive`, for a new
sub-policy), reading is not enough: `_new_chain`'s verdict, as `create_policy` gives it (the
derive rule, the owner within the parent's, the depth). A parent that does not exist is not
found, as one the caller may not read; a chain that cannot be read whole is
`IAMConflictError`. It is what the policy builder offers a sub-policy; `create_policy` and
`update_policy` still decide (`_require_held` with the chain).

**Writes made for no user.** A first-party account (`engine`, `api`) writing for no user is
not checked: each such write sits behind a route or a boot step that authorized what it
stands for. They are:

| Path | Why it may |
|---|---|
| Boot: `IAMService.bootstrap`, `register_kernel_catalogs`, Nexus `register_catalog` | The root of trust: the managed policies and the built-in accounts. |
| Companions: `builtin.platform.*` kept in step with roles, `claim_pending_grants` | They follow a role that was held when it was attached or invited. |
| The mirror below an organisation (`Memberships.mirror_org_wide`, `sync_org_wide_roles`) | It mirrors an org role the route just granted, checked as the user at the organisation itself, or the seeding below. |
| Seeding: `Memberships.seed`, `org_seed.sync_platform_admins`, the owner of a new org or workspace (`grant(by=None)`) | The configuration's `users:`, the migration of old memberships, and the creator of what `nexus:CreateOrganization` / `CreateWorkspace` let them create. |
| Placements (`put_placement`, `PLACEMENT_WRITER`) | They place resources; they grant nothing. |
| Each organisation's and workspace's access policy and default groups (Nexus `services/iam/container_defaults.py`) | Made with the container its creator was allowed to create, allowing nothing; the groups' members follow role changes that were authorized, or the configuration's seeds, as the org-wide mirror does. The upgrade's `move_policies` changes owners only. |
| Shared graph grants (`graph_grants.py`, `workspace.<ws>.graphs.*`) | Behind `nexus:UpdateResourceAccess` on the workspace, which offers only graphs the workspace holds, gives writing only to whoever may drop the graph, and sharing every graph only to platform administrators (`resource_access.py`). |
| `abi iam` | The operator holding the project's IAM store and config. |
| The move of the workspace feature overrides (Nexus `services/iam/feature_overrides.migrate_feature_overrides`, once at start) | Features an override gave every role of a workspace, kept for the people who held a role there then, so nobody's features change (a workspace policy attached at the workspace). |
| The move of the sets and the workspace toggles (Nexus `services/iam/policy_tree.migrate_sets`, once at start) | What the sets and the toggles let each person use becomes access policies and sub-policies of them, attached where the roles and policies that reached it were, so nobody gains or loses access ("Migrating an existing install"). |
| The move of the role features (Nexus `services/iam/role_features.migrate_role_features`, once at start) | The features each role had in each workspace, kept for the people who held that role there then, so nobody's features change ("Features of <role>", a workspace policy attached at the workspace). |
| Workspace snapshot import (Nexus `core/workspaces_import.py`) | An operator command run with the project's engine, never a route: it makes the owner of a workspace it creates, as creating one does. |
| `modules.auto_approve` | The `abi dev` overlay only: a module's manifest approved on submission. |

Invitations and IdP group bindings made from Nexus are written as `api` **on behalf of the
inviting person** (`invites/adapters/secondary/engine.py`), so they are checked like any
grant; their reads and withdrawals stay `api`'s own.

## Viewing as a principal

Seeing the product as another person, read-only, to check the access given to them (Nexus
asks; it adds no rule of its own). Core decides who may view as whom, and where, and nothing
else: no view is kept here.

- **The action and the name.** `iam:ViewAs` (level `admin`) on the type `view_as`, placed in
  containers, whose id is a principal id: `<container>/iam:view_as/<principal id>`
  (`view_as_resource(principal_id, container)`, beside `attachment_resource`). The container is
  the one the view is of, a registered container (a workspace); the platform is none.
- **Who holds it.** `builtin.admin` and `builtin.owner`, on `${scope}/iam:view_as/*`, in a
  statement of their own (`AdminIamViewAs`), so every other statement of the roles is as it
  was. Attached at a container they hold it there and nowhere else, not at a container above or
  under it; attached below one (an organisation's admins and owners) at every container under
  it, as for their other IAM actions. Viewers and members hold none of it. The platform admin
  holds it through `*`. `api` holds it too (`builtin.api`), as Nexus asks on behalf of the viewer,
  whose own rights bound the call.
- **The decision.** `iam.view_as_verdict(principal_id, container, groups=())` answers a
  `ViewAsVerdict`: `allowed`, or a `reason` and its `code`; `iam.require_view_as(...)` raises
  `ViewAsRefused`, a `PermissionDeniedError` whose message is the reason and `code` the code.
  `groups` are the person's identity provider groups (IAM group ids), taken with their stored
  groups; an id that is not an active group lends nothing. The caller is the call's user (`api`
  acting for a user: the user's rights, and `api`'s own, both decide), and a first-party account
  acting for no user is checked like anyone.
- **Refused**, in this order, each with its own message and code:

| Code | Refused when |
|---|---|
| `not_allowed` | the caller lacks `iam:ViewAs` on `<container>/iam:view_as/<person>`: it says no more, whoever the person is |
| `unknown_container` | the container is not a registered one, or is the platform (after the first: nobody learns which containers exist) |
| `unknown_person` | there is no such principal |
| `self` | the person is the caller |
| `not_a_user` | the person is a group or a service account |
| `inactive` | the person is suspended or deleted |
| `platform_admin` | the person holds `builtin.platform_admin`: nobody views as the platform admin, another platform admin included |
| `nothing_held` | the person holds nothing at that container |
| `holds_more` | the person holds more than the caller there |

- **The person holds no more than the caller.** What is checked is every attachment that
  reaches the container, for the person or for one of their groups: at the container, below
  it or below a container above it (`C/*` for `C` the container or above), at the platform
  (`abi:`), or unscoped; and an attachment at a container above it, not below it, when its
  policy may name something inside the viewed container (an Allow pattern, its `${scope}`
  filled and its other variables free, that shares a name with `<container>/*` among its
  actions' names as they can exist: `${scope}/*`, `${scope}/*/nexus:feature/chat`;
  `Holdings.may_name`; not proven is yes). A role there stays at its level and never does:
  an organisation's member role gives nothing in its workspaces, so it neither blocks the
  view nor, alone, makes the person viewable (`nothing_held` counts what the person holds
  *at* the container: at it, below it, at the platform or unscoped, not an attachment at a
  container above it alone). Each is held by the caller as `attach_policy` checks a grant
  ("Grant only what you hold", `_require_held`) at the attachment's own scope: its policy
  at that scope, and, for a sub-policy, within its chain. IAM's companions
  (`builtin.platform.*`) are skipped as `add_group_member` skips them (`_companions`, kept per
  holder), and `builtin.self`, which every user holds. A Deny of the caller that overlaps one
  refuses; the budget rules of "Grant only what you hold" apply, so what is not proven is refused
  ("too long to prove"). The message names the first attachment not held, in the order of the
  person's own attachments before each group's, then by policy id, then by scope: the policy,
  where it is attached (`at <scope>`, `below <container>`, `at the platform`, `unscoped`), and
  the group it came through. A scope of the grammar before container paths is not understood
  and is refused as unproven.
- **What that gives.** The platform admin views as anyone who is not a platform admin; an
  organisation's admin as the people of the organisation in its workspaces, as long as they hold
  nothing the admin does not; a workspace admin as the members of the workspace, there only,
  never as the organisation's admin nor as the workspace's owner, and not as someone given the
  organisation's access policy at the workspace unless the admin holds what it grants there.
- **In process only**, like `link_user`: Nexus calls it. The action has no subject: no NATS
  endpoint, no SDK operation, and a remote module cannot ask.

## Service API

```python
iam = engine.services.iam  # IIAMService, no dependency declaration needed

iam.require("triple_store:Query", name, not_found=lambda: GraphNotFound(iri))
allowed = iam.filter("triple_store:ListGraphs", names).allowed
iam.authorize(action, resource)  # Decision
iam.allows_every(action, "triple_store", "graph")  # a safe shortcut: False when unsure
iam.explain(
    action, resource, principal_id=...
)  # needs iam:Explain on the principal; IAM's id, or a user by Nexus's (user-...)
iam.grantable(scope)  # what the caller may grant there (needs no permission)
iam.grantable(scope, parent=policy_id)  # ... in a sub-policy of policy_id
iam.grantable(
    scope, parent=policy_id, derive=True
)  # ... in a new one (refused as create)
iam.list_resources(
    "triple_store", "graph", scope=container, text="sales", cursor=None
)  # ResourcePage: what the caller may list there (needs no permission)
iam.placement_of(
    service, canonical_id
)  # the covering placement, or None (serving engine)
# A module's declared action, named by IAM in the container of the call:
decision, resource = iam.authorize_declared(
    "acme_people:ExportReport", "report", ["q3"]
)
iam.require_declared(
    "acme_people:ExportReport", "report", ["q3"]
)  # PermissionDeniedError
```

`allows_every` is True only when nothing can deny: no seal on the type, no
narrowing token, no Deny naming the action, and on each side an Allow spanning
every container and id of the type (`engine` and `api` today). Services use it
to skip per-item work.

Administration (each needs its `iam:*` action): `ensure_user`, `link_user`
(`iam:LinkUser`, in process only: gives a user of the built-in login (issuer `urn:abi:nexus`) one more
identity, `iam_identity_links`, which `find_user` answers first, so its principal, roles, groups and keys follow it
to an identity provider; the user a first sign-in made for that identity is merged into it, retired, and one
holding keys refuses the link; `identity_at(principal, issuer)` names the subject by which a provider knows a
user, its own or linked), `create_service_account`, `get_principal`, `resolve_user` (the user a
call names by its principal id or, not yet linked, its Nexus id; over NATS only one the caller may
`iam:GetPrincipal`, else none), `list_principals`
(`text=`: only those whose id, name, email or display name holds it, in any case, the text
and each column folded by the same function: Python's `str.lower` in memory, SQLite's
registered `abi_lower` (every letter; its own `lower()` folds ASCII only), PostgreSQL's
`lower()` on the server, whose folding of non-ASCII letters follows the database's locale
(`LC_CTYPE`: ASCII only under `C`); `LIKE`'s wildcards taken literally: how the platform
finds a person; filtered by `iam:ListPrincipals`
like the list),
`suspend_principal`, `resume_principal`, `delete_principal` (keeps the id, drops
attachments and memberships), groups (`create_group`, `update_group` (a rename),
`add_group_member`, `map_idp_group`, ...; groups cannot contain groups; `create_group(name, scope=,
membership_of=, level=)`, its owner a container or the platform; `mark_group(group_id,
membership_of=, level=)`: both markers; `list_memberships(principal_id)`: its
`Membership(group_id, container)`s whose group the caller may `iam:GetGroup`;
`list_container_members(container)`: the members of its membership groups the caller may
`iam:GetGroup`; batch reads (#1789) `get_groups(ids)`, `get_principals(ids)`,
`list_groups_member_dates(ids)` and `list_memberships_of(ids)`: by id, what `get_group`,
`get_principal`, `list_group_member_dates` and `list_memberships` answer for each (an id
they would not find, unknown or hidden from the caller, left out; `PermissionDeniedError`
for one the caller sees but may not read), in a bounded number of store reads and one
authorization `filter` per batch in process; the port's defaults (the NATS client) ask the
singular reads one at a time; `add_audit_listener(listener)`: the audited level-group changes, in process; `list_principal_groups(principal_id)`: the groups a
principal is a member of, at every level, each kept only where the caller may
`iam:GetGroup` it, as reading its members takes, so it tells no one a membership they could
not read from the group: a principal the caller sees nothing of has none), policies (`create_policy(name, document, scope=, parent=)`
validated against the registered catalogs, `update_policy(expected_revision=, parent=)`,
`list_sub_policies`: "Sub-policies"; managed policies are IAM's alone), `attach_policy`/`detach_policy` (idempotent;
a policy naming `${scope}` needs a scoped attachment, and only a policy whose
every Allow resource pattern is `${scope}` or starts with `${scope}/` may be attached at a
scope, so whoever may attach at a scope cannot grant beyond it; `update_policy` refuses
to widen a policy attached at a scope, and evaluation enforces the rule anyway:
a statement reached through a scoped attachment keeps only those Allow patterns,
`policy.within_scope`), placements (`put_placement(service, id_key, container)`,
`placement_of`: exact key, then the longest prefix, else None; `resolve_placement`: its
container, else the platform), containers (`register_container`, `delete_container`,
`move_container` in process only, `container`, `list_containers`, `call_container`:
"Containers"),
`register_catalog` (highest
version wins; refuses dropping an action a policy names), listers (`register_lister`, in
process only; `has_lister`; `remote_listers`: "Publishers and listing").

Lists page after filtering. `list_policies(scope=S)` returns the policies `S` owns
(`iam:ListPolicies` on each), plus those of the containers above it (its organisation's,
the platform's) that are confined to a scope and that the caller may attach at `S`
(`iam:AttachPolicy` on `attachment/<policy>/*` there) and may know of: a customer policy
owned above `S` is listed only to whoever may list it at its owner (`iam:ListPolicies` on
`<owner>/iam:policy/<id>`: the platform admin, for a platform policy), or once it is
attached at `S` or at a container above it (an attachment at the platform `abi:` counts,
an unscoped one does not; an invitation, `create_pending_grant`, does not either;
`IAMService._unknown_at`, one store read, `attachments_of`, whatever the number of such
policies). The built-in roles are no one's and
are listed wherever they may be attached. A workspace admin is offered the roles below
owner and the organisation's policies attached at the workspace or the organisation (its
organisation admins see them all); an organisation's admin is never offered another
organisation's "<O> access". `get_policy` stays decided at the owner, and deriving
(`create_policy(parent=)`, `grantable(derive=True)`) at the caller's own attachments
(see "Sub-policies"), so neither names a policy that the list leaves out.
`attachable_policies(scope, principal_id=)` returns the policies the caller may attach at
`scope` (to `principal_id` when given, to anyone otherwise), paged: owned at `scope`'s
container or above it, written for it (confined to `${scope}`; unscoped, the platform's whose
chain never names `${scope}`), that the caller may attach there (`iam:AttachPolicy` on
`attachment/<policy>/<principal or *>`), with a Deny beyond `${scope}` only for whoever may
attach it unscoped too, and one owned above only where the list above knows it. For a
`principal_id` the attach refuses at `scope` (unknown, deleted, or a group owned where `scope`
is not, as `attach_policy` checks it) the list is empty: it offers nothing the attach refuses.
It needs no permission of its own, and no `iam:ListPolicies`: a right to attach at a level, without one
to list there, is offered that level's own policies. Nexus's `/attachable-policies` is this
call; the broker refuses it to a module, like the other lists.
`list_groups(scope=S)` returns the
groups `S` owns (`iam:ListGroups`), plus the groups of the containers above it but the
platform's, for whoever may list `S`'s attachments to them (`iam:ListAttachments` on
`attachment/*/<group>`); platform groups are not offered there. Without `scope`, a
list holds every policy or group the caller may list where it is owned. Reading one
(`get_policy`, `get_group`) is decided at its owner only.

**Lifecycle.** `delete_container(service, type, id)` (Nexus, when a workspace or an
organisation goes; a module, when its own container goes) deletes the container and those
below it, and the policies and groups they own: a policy with its attachments and
invitations, a group (marked deleted, its id kept) with its attachments, members and
mappings. Then it detaches every attachment left at them (below them included), whatever
its policy, so nothing grants at a container that is gone or comes back under the same id;
a user left with no attachment within the top container leaves its groups. It needs the
type's `deletes` action on the container.

**Moving a policy to another owner.** `move_policies({policy id: owner})` (in process only,
like `rewrite_names`: the module that owns a container moves what it made there; Nexus moves
each workspace's access policy from its organisation to the workspace once, Nexus
`services/iam/AGENTS.md`, "Access policies and default groups") gives policies other owners
as one change, in one store transaction (`IAMStore.move_policies`), each revision bumped. The
caller may update each where it is (`iam:UpdatePolicy`) and create it where it goes
(`iam:CreatePolicy` on its new name), a container IAM knows or the platform. Refused, nothing
moved (`ValueError`): a document not written for its new owner (`check_owned_document`); an
owner outside its parent's, as the parent will be owned after the move; a sub-policy, moved
or not, owned outside its parent's new owner (move it with it); an attachment or an
invitation beyond the new owner. A managed policy never moves (`IAMConflictError`). Nothing a
policy grants changes (no decision reads an owner), only who administers it. Not over NATS
nor in the SDK. No store schema change: the owner was a column already.

`view_as_verdict` and `require_view_as` ("Viewing as a principal", in process only like
`link_user`: no NATS endpoint, no SDK operation).

Names: `principal_resource`, `view_as_resource(principal id, container)`, `group_resource(id, owner_scope)`,
`policy_resource(id, owner_scope)`, `attachment_resource` (at its scope's container; at the
platform for a platform, an unscoped or a `${my workspaces}` one), `placement_resource`, `container_resource`,
`catalog_resource`.

## Tokens

The engine (IAM) signs every engine token with **ES256** (P-256), `services/iam/tokens.py`;
verification is `engine/nats_auth.py` (see `engine/AGENTS.md`). Modules never hold a
signing key. HS256 and `NATS_JWT_SECRET` are gone, with no dual mode.

- **Signing keys.** `kid` `<yyyymmdd>-<8 hex>`; private halves in the secret service
  at `iam/signing-keys/<kid>` (sealed to `engine`), public halves and schedule in the
  store. They rotate every `tokens.key_rotation_days` (30), checked whenever a token
  is issued or the JWKS read. The next key is published at least 15 minutes before it
  signs. A key retires 20 minutes after the next one signs, but its public half stays
  in the JWKS 169 hours more (`abi_retired_at`), so job triggers stored meanwhile still
  verify as of their stored time; a retired key is never accepted for a token presented
  later. Its private half is deleted at retirement.
- **Clock steps.** Key selection does not need a monotonic wall clock (#2058): when no
  key is active by the clock (an NTP correction stepped it back, or this engine lags
  the one that made the key), the newest key active within 30 seconds
  (`CLOCK_STEP_TOLERANCE`, the verifiers' skew) keeps signing, and the JWKS publishes
  keys made up to that far ahead. A new key signs at once only at first boot or when
  the private halves are gone. The scheduled switch to the next key is unchanged.
- **JWKS.** `abi.iam.v1.jwks` (request/reply, RFC 7517, no token needed); Nexus also
  serves it at `/.well-known/abi-jwks.json`. Verifiers cache it five minutes and refetch
  it at once on an unknown `kid`, unless a fetch of the last 30 seconds already missed
  one (a forged kid costs one fetch per 30 seconds); a verifier meeting a new `kid`
  while a fetch is under way waits for it. The issuer is
  `urn:abi:engine:<install id>` (the install id is generated at first boot and stored
  in IAM).
- **Claims.**

  | Claim | Meaning |
  |---|---|
  | `iss` | The engine issuer. |
  | `sub` | Principal id. For a delegated token, the user. |
  | `act` | RFC 8693 actor: `{"sub": "<sa id>", "name": "<account name>"}`. Present when someone acts for `sub`. |
  | `aud` | Exactly one audience. |
  | `kind` | `user` or `service_account`: the kind of `sub`. |
  | `grp` | Mapped IdP group ids (users only), only ids of active groups (`active_groups`): the id of a user or an account never lends its policies. |
  | `abi_scope` | Optional narrowing: a list of Allow statements. |
  | `idp` | `{"iss", "sub"}` of the source IdP identity (users only), for audit. |
  | `sid` | The Nexus session id, so a logout ends its exchanged tokens. |
  | `abi_since`, `abi_res` | Delegation start; the target resource of a delegation. |
  | `abi_iat_us` | The issue instant: an integer of microseconds since the epoch, read from the same clock reading as `iat` and inside `iat`'s second. Revocation compares it with floors. A token without it (signed by an engine before #872) is judged by `iat`. |
  | `iat`, `nbf`, `exp`, `jti` | `exp - iat <= 600`: verifiers refuse anything longer and allow 30 seconds of clock skew. |

  **No access token lives longer than ten minutes**, and the engine issues no refresh
  tokens: service accounts exchange their key again; Nexus sessions refresh at the IdP
  with the refresh token Nexus holds server-side, then exchange again.
- **Audiences.**

  | Audience | Issued for | Accepted by |
  |---|---|---|
  | `abi:session` | A Nexus session: a user, after the IdP sign-in | Every Nexus REST route and the WebSocket. Nothing else. |
  | `abi:nats` | Service accounts (key exchange); `api` and `engine` | Every kernel NATS endpoint |
  | `abi:host:<sa>` | A caller's identity addressed to one module host (below) | Discovery, as the caller a host forwards; the engine's job loader; the overflow host. Never a kernel service. |
  | `abi:delegated:agent` | A module acting for a user (`act` = the module's account); also what `api` and `engine` send the kernel for the user they serve | Kernel endpoints and module hosts, as actor plus OBO user |
  | `abi:delegated:app` | Opening a remote app or app-html link | Only the app routes, `discovery:OpenApp` on the app named in `abi_scope` |
  | `abi:delegated:preview` | App-project preview links | Only `/app-preview/…` for that project |
  | `abi:delegated:coding` | A coding environment's agent, for the user who owns the environment | Nexus's OpenAI gateway only, narrowed to the environment's workspace and repo |
  | `abi:delegated:api-key` | A personal API key | Nexus REST routes not marked session-only |
  | `abi:delegated:agent-session` | An agent session's key (only that key buys it: no session token, no vouched user), for the session's owner, bound to the session | Nexus's MCP route of agent sessions (`/api/agent-sessions/mcp`) only, and there only while the key is its session's current one |

  Delegated tokens are never a session: session-only routes (account, IAM
  administration, API-key management, logout) require `abi:session` exactly.
- **Revocation.** `revoke_tokens(principal)` sets a floor (`iam_token_floors`): every
  token of that principal issued at or before it is refused, by the verifier
  (`iam.verifier()`, `token_revoked`) and by the authorizer (a context whose
  `token_issued_at` is at or before it is `suspended`), and the principal's grants
  and the keys that end with its tokens (coding keys, agent session keys) are revoked
  (their personal API keys too with `include_keys`). A running agent session does
  not learn of it: its agent's ABI tools get 401 until its next key renewal or start
  of the agent.
  The rule: a token is refused when its issue instant (`abi_iat_us`; without it,
  `iat`) is at or before the floor of its subject or of its actor. The floor is the
  issuer's clock when the revocation ran, to the microsecond, and both are compared
  in whole microseconds. A token made after a revocation is past its floor by the
  clock itself: no `iat` is pushed and no revocation waits. Suspension
  and deletion deny a principal's tokens at once. `iam:RevokeTokens` is in `builtin.self`.

## Token exchange, personal keys and links

```python
issued = iam.exchange_token(
    TokenExchange(
        subject_token, subject_token_type, audience, resource=None, scope=None
    )
)  # IssuedToken, 10 minutes at most
iam.revoke_tokens(user_id, include_keys=False)
iam.create_key(
    user_id, audience=..., resource=..., scope=..., kind=...
)  # personal / grant
iam.identity_authenticator = ...  # engine wiring: IdP tokens (`IdentityAuthenticator`, services/identity/token_authenticator.py)
```

Token exchange (RFC 8693) is the one way a narrow credential is made: in process,
over NATS (`abi.iam.v1.exchange_token`) and, for scripts, through Nexus
`POST /api/iam/token`. The result is a token of at most ten minutes with one
audience, derived from an identity that was already verified; an exchange can never
add a permission.

- **Requester.** The caller needs `iam:ExchangeToken` on `abi:iam:audience/<audience>`
  (only `api` and `engine` hold it, through their enumerated policies); the user it acts
  for, when there is one, does not decide. A module renewing the delegation it
  holds needs nothing: it only keeps what it was given.
- **Subjects** (`subject_token_type`): `id_token` / `access_token` (an IdP's, only
  for `abi:session`, via `identity_authenticator`: `iss` matches a provider, the
  signature checks against its JWKS, `aud` is its `client_id`, `exp`/`nbf` hold; then
  IAM resolves or creates the principal, maps groups and refuses a suspended one);
  `…:jwt` (an engine token);
  `urn:abi:params:oauth:token-type:api_key` (`abi_pk_` or `abi_gk_`: IAM checks the
  hash, expiry, revocation and the owner's status; the token's `sub` is the key's owner
  and `abi_scope` the key's own narrowing);
  `urn:abi:params:oauth:token-type:session`: a signed-in user a **first-party**
  (`api`, `engine`) vouches for, the subject token being the user's principal id,
  plus `groups` and `session_id`. Nexus names its users this way, because its
  sessions are not engine tokens. Service-account keys (`abi_sk_`) are not exchanged
  here: they use `abi.iam.v1.token`.
- **Audiences.** `abi:session`, `abi:delegated:{agent,app,preview,coding,api-key}` and
  `abi:delegated:relying-app` (`nats_auth.EXCHANGE_AUDIENCES`). A relying app's token
  (#2046) is made only from a first-party vouching (`…:session` subject, so only for
  `api` or `engine`), with a `resource` (the app's id), a non-empty `scope` (the app's)
  and no `groups` (`TokenExchanger._check_relying_app`); it is not in
  `DELEGATED_AUDIENCES`, so no kernel verifier accepts it and an `abi:session` token
  (`…:jwt` subject) is never exchanged into it. Nexus honours it on its gateway and file reads only. Never back to `abi:session` (an IdP's token
  only); never from one delegated audience to another; an `abi:session` token goes
  to every delegated one; a key goes to its own audience only (a personal key to
  `api-key`, a coding-environment key to `coding`). Key exchange
  (`exchange_key`, `abi.iam.v1.token`) still issues `abi:nats` and host tokens
  only. A key may be exchanged with no audience (`audience=""`): the token is the one
  of the key's own audience; the requester then needs `iam:ExchangeToken` on every
  audience (`api` and `engine` do).
- **Agent tokens** (`abi:delegated:agent`): `sub` the user, `act` the actor with
  its account name, `abi_res` the target. The actor is the module that owns
  `resource` (a discovery module, agent, app, model or job, or the module's account
  `abi:iam:principal/<sa id>`; there, a work agent's account too, for its own person only: the
  subject must be the person who owns it), else the requester; never a request field. App,
  preview, coding and API-key tokens have no actor. Kernel
  endpoints accept `abi:nats` and this audience (`nats_auth.KERNEL_AUDIENCES`), and
  evaluate it as the module for the user: both sides must allow. The module's side
  of what it hosts is `builtin.module_bootstrap`'s `OwnHosted` / `OwnRuns`
  (`roles.DELEGATION_SIDS`), which `_derive` keeps out of its broker permissions.
  A module renews its delegation with its own token (same audience, `abi.iam.v1.exchange_token`
  is in `broker.IAM_ALWAYS`), an expired one too, until `abi_since` + 8 hours
  (`MAX_DELEGATION_SECONDS`); then it is refused. A delegation for a suspended user is
  refused at issue, and one already issued is denied at the next check.
- **Scope** (`abi_scope`, `tokens.normalize_scope`): a list of Allow statements (at most
  32, 64 patterns each). An exchange only narrows: the subject's own scope is kept,
  and a scope is not narrowed twice (a statement list has no intersection). The scope
  of the credential a call runs under travels with every delegation, so a key reaches
  no further over NATS than in process.
- **Personal keys** (`kind=personal`, user principals): `audience` `abi:delegated:api-key`
  (default; five active, a year at most, a year by default) or `abi:delegated:coding`
  with its environment as `resource` (fifty active; made for one environment, narrowed to
  its workspace and repo, revoked with the environment) or `abi:delegated:agent-session`
  with its session as `resource` (`agent_session/<session id>/<reference>`; fifty
  active; it always expires, in one day at most; made and revoked by the engine for the
  session's agent, narrowed to the session and its workspace; see
  `services/agent_session/AGENTS.md`). A personal key is a credential of the person who made it: it can never
  do more than they can, its own `scope` (full access, read only, or custom statements)
  narrows further, and it carries no IdP groups (a role held only through a mapped group
  claim does not reach the owner's keys until it is a stored membership). **Grants**
  (`kind=grant`, `abi_gk_`): `audience` app or preview, always expiring in 8 hours at most
  (a thousand live; `LinkLimitReached` beyond): the links of apps and previews, bound to
  what they open (`resource`) and narrowed to what opening needs (`scope`:
  `discovery:OpenApp` on that app, or nothing). Each request that presents one asks IAM
  again, so revocation is immediate; making one forgets the user's links expired or
  revoked more than a day ago. `iam.list_keys(owner)` lists every kind; callers filter.
  Users manage their own keys (`builtin.self`: `iam:CreateKey`, `ListKeys`, `RevokeKey` on
  `key/${principal.id}/*`), a user of the built-in login named by its Nexus id included
  (recorded on demand).
- **Where a key may be used** (Nexus side in Nexus's AGENTS.md): a personal key is accepted on
  Nexus `/api/*` but not on the account (`/api/auth/`) or key management (`/api/iam/`)
  routes, so a key can neither make another key nor widen itself, and not on the WebSocket;
  a coding key only at the OpenAI gateway; an agent session's key only on the agent
  sessions' MCP route. A link (`abi_gk_`) and its cookie open
  the `/app-html/` path the link names, nothing else (not a module route the engine guards). A service key serves
  its account over NATS only. No credential is shared by all callers of a deployment: the
  engine serves no invocation routes and reads no shared key (`apps/api/AGENTS.md`,
  "Decision: the engine HTTP API has no shared key"). Each caller uses its own:
  - an agent caller (script, MCP, demo): a personal key to Nexus `/api/v1/chat/completions`;
    its owner holds `module:UseAgent` on `${workspace}/module:agent/<module>/<agent>`;
  - a workflow or pipeline caller: a personal key to Nexus `/api/workflows` (a platform
    admin) or `/api/workspaces/{id}/workflows` (`module:RunWorkflow` or `module:RunPipeline`
    on `${workspace}/module:workflow/<module>/<name>` or `module:pipeline/...`), NATS mode only;
  - an app caller: a personal key with full access (no limits) calls Nexus
    `POST /api/apps/access-token`, which returns an `abi_gk_` link (8 hours at most);
    opening the app also needs `module:OpenApp`;
  - an engine process: its engine token.
- **Revocation**: see "Tokens". A password change or `revoke_all_user_tokens` revokes
  sessions, links, coding keys and agent session keys; API keys stay unless
  `include_keys`.

## Service accounts, keys, tokens and manifests

```python
created = iam.create_key(account_id, description="prod")  # CreatedKey: value shown once
iam.list_keys(account_id)
iam.revoke_key(account_id, key_id)
iam.rotate_key(account_id, key_id)
iam.exchange_key(value)  # IssuedToken (abi:nats, ≤ 10 min); KeyRefusedError
iam.issue_service_token("api")  # in process only: the engine's own accounts
iam.jwks()
iam.verifier()  # what every NATS primary verifies with
iam.submit_manifest(
    module_id, project, document
)  # ManifestSubmission(manifest, approved_now, in_force)
iam.approve_manifest(account_id, document=None)  # narrowed when a document is given
iam.reject_manifest(account_id, reason="...")
iam.broker_permissions(principal, key)  # records from authenticate_key; never cached
```

- **Keys.** `abi_sk_<key id>_<secret>` (service accounts) and `abi_pk_<key id>_<secret>`
  (personal): `key id` 16 lowercase base32 characters, `secret` 32 random bytes
  (base64url, no padding). Only `sha256(secret)` is stored (a fast hash suffices for 256
  bits of entropy), compared in constant time; the key is shown once. The value reaches
  a module as `ABI_SERVICE_KEY`. At most five active per account; `ci/*` and `machine/*` keys
  expire in 90 days by default (`_KeySpec.expiry`), `machine/*` keys never later, module keys never, personal keys within a year. Revocation takes effect at the next
  exchange and at the broker within seconds: the engine's connection warden ends
  the key's connections, and the callout refuses them when they reconnect. `rotate_key` gives the new key a fresh default life and, at the
  limit of five, revokes the old key first. `last_used_at` is written at most
  once a minute. SDK and core clients renew a token at half its life.
- **Exchange.** A service account exchanges its key over NATS at `abi.iam.v1.token`
  (request `{key}`, response an `abi:nats` token of at most ten minutes); scripts use
  Nexus `POST /api/iam/token` (`grant_type=client_credentials`, the key as `client_secret`).
- **Host tokens** (`abi:host:<sa>`). A call to a module host carries the
  caller's identity under the audience of that host, never its `abi:nats`
  token: a host reads the token of every request and `api` may do everything,
  and a token that named no host could be replayed at the others. Kernel
  primaries verify `abi:nats` only; discovery's `authorize_*` verifies the
  family (`for_audiences((), prefixes=(HOST_AUDIENCE_PREFIX,))`) and then
  requires the audience to be the calling host's own; the engine's job loader
  likewise for the engine; the overflow host accepts both. `exchange_key(key,
  audience)` and `issue_service_token(name, audience=...)` mint them
  (`nats_auth.host_audience(sa)`), `issue_host_token(principal, sa)` is what the
  broker control stores in a trigger (the job's host, else the engine). For a
  user `api` or `engine` acts for, it also stores the delegation the run
  executes with: a vouched exchange to `abi:delegated:agent` whose `resource` is
  the job, so the job's module is the actor (engine `AGENTS.md`, "Who a run runs as").
- **Module accounts** are `module/<project>/<module_id>` and start with
  `builtin.module_bootstrap` only: discovery `Register`, `Renew`, `Unregister`, `GetModule`
  on their own `module/<project>/<module_id>` and `iam:SubmitManifest` / `GetManifest` on
  their own manifest; `iam:RegisterCatalog` is refused. Approval writes the managed policy
  `module.<project>.<module_id>` (`${module.id}`, `${module.project}` and
  `${module.dataset_namespace}` bound), attaches it, and places the module's document
  namespace (its id) and dataset namespace (`modules.dataset_namespace`: an identifier
  from its project and id) at platform level. A changed
  manifest is a new pending version while the approved one stays in force; approving or
  rejecting without a version decides the pending one only; a superseded version submitted
  again (a rollback) is pending again.
- **One module id, one module.** A module's own namespaces (document namespace, secret
  prefix `<module id>/`, checkpoint scope, schema sources) are named by its module id,
  so the id is held by one account of the platform (`_module_id_refused`): submission
  and approval refuse (`IAMConflictError`), and the account holds nothing (its subject
  has no statements, its bootstrap included), when the id is reserved by the core
  (`modules.RESERVED_MODULE_IDS`: `default`, `naas_abi_core` and `naas_abi_core.*`, the
  engine's agent memory and activity log), when an engine module has it (its account
  `job/<module_id>` holds `builtin.job`), or when an older account
  `module/<other project>/<id>` holds it. Deleting that account frees the id. A module
  moved out of the engine frees it with no manual step: at each start the serving engine
  retires the jobs account of every module it no longer loads
  (`EngineJobLoader.retire_job_accounts`, #1676, ADR `20261223_engine_job_accounts_retired`):
  the account drops `builtin.job` and keeps its id, status and other attachments, and a
  module that comes back gets `builtin.job` again (`job_identity`), with its id the
  engine's again. The core's own document namespaces
  (`naas_abi_core.*`) are also sealed to the engine.
- **The manifest flow.** A module declares its permissions either in `permissions.yaml`
  beside its `BaseModule` (a policy document) or by defaulting them from
  `ModuleDependencies` (each declared service maps to its catalog's actions on the
  module's own namespaces, on the platform, never `abi:*/...`: `secret` is
  `secret/<module id>/...` only, `cache` and `keyvalue` keys `<module id>/...`,
  `object_storage` the prefix `<module id>/`, `vector_store` collections
  `<module id>/...`, `dataset` its own namespace (`${module.dataset_namespace}`, which
  `default` names for a module account, `DatasetService`), `email` is `Send` alone,
  `triple_store` is its own graphs (`http://ontology.naas.ai/graph/module/<module id>/...`)
  and views (`<module id>/...`), reading the schema graph, plus `LoadSchema` on its own
  ontologies (`schema/module/<module id>/...`; the triple store refuses direct writes to
  the shared schema graph to whoever may not load every schema), any other service
  what the platform holds; `dataset` denies `QueryUnchecked`, `source_control`
  denies `AddCollaborator` and `RemoveCollaborator`: no
  default grants an admin action, and a Deny is not overridden by an Allow of the same
  policy, so a module needing one writes its own manifest).
  1. Deploy tooling creates the account and a key (`abi dev up`, `abi deploy`, or
     `abi iam service-account create module/<project>/<id> --key`).
  2. At start the SDK calls `abi.iam.v1.submit_manifest` and waits for approval before it
     registers: an unapproved module does not show in discovery, and every other call
     fails with `PERMISSION_DENIED`.
  3. An admin approves as is, narrows (edits) or rejects: `iam:ApproveManifest` /
     `RejectManifest` on `manifest/<sa>`, from `abi iam module approve|reject` or the
     IAM admin UI.
  4. Discovery refuses a registration whose `module_id` and project differ from the
     caller's account name, which binds the logical module name to its principal.
  A manifest may carry the module's own catalog under `catalog` ("Module scopes"):
  checked at submission, registered at approval.
  `modules.auto_approve` approves on submission (the `abi dev` overlay only; fresh
  configs and the Docker templates keep `false`). A manifest whose bus topics sit under a
  reserved root (`abi`, `evt`, `_INBOX`, `triple_store`, `agent_session`, `$`, `_`) or
  nested in another approved topic is refused at submission and approval.
- **First-party modules.** `provision_first_party_module(project, module_id, key=,
  manifest=)` readies a module that ships with the engine, at boot, in process only
  (unchecked like `bootstrap`; no NATS endpoint). The engine calls it for the built-in
  IdP (`Engine.__provision_builtin_idp`, #1643):
  - the account `module/<project>/idp` is created when missing;
  - the hash of `IDP_SERVICE_KEY` (generated by `abi deploy` into `.env`) is stored
    for it (description `deployment key (registered at engine boot)`); a new value
    revokes the key seeded earlier, and a key made by hand is kept. A key of another
    principal, a forged secret or a revoked key is refused;
  - the manifest of the engine's own copy of `naas_abi_idp`, computed from the
    installed package and never received from the module, is approved (`decided_by`
    `engine (first-party module)`). Whatever else the module submits waits for
    review, and a version an operator rejected stays rejected.
- **Machine accounts** are `machine/<name>` (`machines.py`; an owner is optional). At
  creation they hold `builtin.machine` only (their own keys, for rotation). The broker gives
  them the "Always" subjects, IAM's key calls and their node's subtree
  `abi.node.<subject token>.>` (`broker.node_subjects`, publish and subscribe: the engine
  requests there and the node answers on reply inboxes), and never hosting subjects: a
  machine is not a module. An enrolled machine (`agent_session`'s `enrol`) is one of
  these, made by the engine with the code's owner as `owner_id`. Their keys expire in 90 days by default,
  and never later: a longer `expires_at` is refused, since a machine makes its own keys. The
  broker's WebSocket listener, the only way in from outside the host, admits machine keys
  only; the client port admits every service key (the listener rule, engine `AGENTS.md`).
  Operators run `abi iam machine create|list|revoke`: `create` shows the key once,
  `revoke` revokes one key or every active key and publishes the change notice, so a
  running engine ends the machine's connections within seconds.
- **Engine key.** `engine_service_key()` returns the key client-role engines
  exchange, kept in `IAMSecrets`; a lost one is replaced, not added to. The serving engine
  signs its own tokens and verifies against its own keys, with no NATS hop.
- **Logs hold no key.** `PresentedKey`, `NewKey` and `CreatedKey` keep the key out of
  their `repr`, and failing decisions are logged by exception type.

**Caching.** Effective statements per principal, policies, placements, the
principal and attachment records and who is in which group are cached (see
"Freshness": an unchanged subject
and the policies up to `subject_ttl_seconds`, the rest at most `cache_ttl_seconds`,
60), checked against the store's revision before they are read, and dropped on
every change made through the service. Listeners (`add_change_listener`) hear each new revision;
the NATS primary publishes it on `abi.iam.v1.changed` (`ChangeEvent`, a core NATS
fan-out with a monotonically increasing revision). An engine treats a change notice as a
hint: it reads the store's revision and drops its caches when that differs from the last it
saw, whatever the notice says (a forged or huge revision stops nothing; a restored store
counts too); a process that sees a revision gap drops its whole cache.

An in-process response cache can call `authorization_revision()` through
`IIAMService`: it reads the store on every call, refreshes stale local policies,
subjects and placements, and returns the revision it observed. Unlike the periodic
check it never skips a read; a failure clears authorization caches and propagates.
Consumers must check it before and after a cached read/fill and bind entries to
the same verified caller and narrowing. It does not authorize an unseen request:
only an answer already authorized at that unchanged revision may be reused.
The remote IAM facade does not implement this optional capability; consumers
must fall back to live authorization, never use a remembered revision.

## Broker permissions

The NATS auth callout (`engine/nats_auth_callout.py`, see `engine/AGENTS.md`) gives each
module connection the subjects `broker.py` derives from the account's approved policy
plus its bootstrap; the broker grants at the operation level, resource-level decisions
stay in the domain services. The module docstring of `broker.py` is the exact list. In
short:

| Source | Publish | Subscribe |
|---|---|---|
| Always | IAM's read-only and self-service operations (`broker.IAM_ALWAYS`: `token`, `exchange_token`, `jwks`, `submit_manifest`, `get_manifest`, `find_service_account`, `authorize`, `authorize_declared`, `filter`, `grantable`, and `register_container`, `delete_container`, `get_container`, which IAM decides with the container type's own actions: create, delete, and any action of the type for a read; never `abi.iam.v1.changed`), the engine's broker control `abi.broker.v1.*`, reply and stream inboxes (`broker.REPLY_INBOXES`, `STREAM_INBOXES`), `abi.rpc.overflow.>` | its own inboxes `_INBOX.<key id>.m.>` |
| Machine (`machine/<name>`) | its node's subtree `abi.node.<subject token>.>` (`broker.node_subjects`), and `builtin.machine`'s key calls | its own inboxes, and its node's subtree |
| Hosting | the completion notices of its own jobs' runs (`abi.jobdone.<project>.<module hash>.<job hash>`) | `abi.agent.<project>.<sa>.>`, `abi.mod.<project>.<sa>.>`; its jobs' consumers |
| `discovery:GetJobRun` on `job_run/<project>/<module>/...` | none | that module's (or job's) completion notices: a notice only wakes a waiter, which reads the run record again |
| Each action with an Allow (any resource) and no Deny on every resource | that action's catalog `subjects` (a stream action adds the service's transfer subjects); a service without a registered catalog grants its whole `abi.svc.<service>.v1.>` | none |
| `discovery:InvokeAgent`, `GetAgentRun`, `CancelAgentRun`, `ChatModel`, `OpenApp`, `TriggerJob`, `ScheduleJob`, `CancelJobRun` | the hosting subjects of the modules the resources name | none |
| `bus:Publish` / `bus:Consume` | the topic and its claim checks | the topic, its queue consumers |
| `event:Query`, `QueryStream`, `QueryForConsumer` on `abi:*/event:event_type/<type>` (a concrete type, in every container) | none: only the engine publishes live events | that type's live subject, `evt.<type hash>` (`broker.live_event_types`); a grant on fewer containers reads through the event service only, since a live subject carries every container's events of its type |
| Everything else | denied, `$SYS.>` and other `$JS.API.>` included | denied |

`<sa>` is the ULID part of the account's id: hosting subjects carry it as a whole token,
because NATS wildcards cannot match part of a token. A permission ending in `*` also
matches a client's literal `>` or `*`, so every grant keeps the account's own tokens before
its first wildcard. There are no response permissions (a module would mint one by sending
itself a message with the reply subject it wants). A module publishes to inboxes by their
shape: a module's connection names its inboxes `_INBOX.<key id>.m.<nuid>`, any other
`_INBOX.<nuid>`; it publishes to the reply subject of a request (`<response inbox>.<token>`)
and to stream inboxes (`<inbox>.stream.<secret>`, `naas_abi_sdk.messages.stream_inbox`:
pushed run updates, pulled bodies), never to a connection's own inboxes, which anyone who
saw one of its reply subjects predicts.
A machine account is not a module: it gets no hosting subjects, and holds no policy at
creation, so its connections get the "Always" row and nothing else (`machines_test.py`).
The broker's WebSocket listener admits it alone (the listener rule, engine `AGENTS.md`).
`_derive` keeps `roles.DELEGATION_SIDS` out of the derivation: the module's side of a
delegation opens no broker subject. Broker permissions lag policy by at most the callout
user's life (five minutes, ten at most); services enforce every change at once, so the
broker only narrows further. `broker_permissions` reads policies from the store, never the
cache.

## Enforcing in a domain service (`guard.py`)

```python
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.<name>.iam_catalog import CATALOG

class MyService(ServiceBase):
    def __init__(self, adapter):
        super().__init__()
        self._guard = ServiceGuard.of(CATALOG, self)

    def get(self, id):
        self._guard.require("Get", "thing", id, not_found=lambda: ThingNotFound(id))
        return self._adapter.get(id)
```

- **The owner checks, once.** The guard reads IAM from the services its domain
  service is wired with. Owners are always wired with IAM (in process and on the
  serving engine). NATS facades (the dependency container, a client engine) are
  not, so they check nothing and the owner they call checks the caller the
  request's credentials name.
- `name(type, parts)`: the canonical name, placed by `placement_of` (platform
  types are never looked up).
- `require` before the backend is touched; `allowed` without raising;
  `filter(action, type, items, parts)` for lists (limit after filtering).
- `create(action, type, parts)`: the create rule of "Placements". A name an existing placement
  covers keeps it, and the container of the call must be empty or match; otherwise the
  container of the call places it (`call_container` checks it is registered under that
  path; an unknown container is "not found"). Call `.record()` once the create succeeded:
  the placements are written as `engine`, so the caller never needs
  `iam:PutPlacement`. `place_new(type, parts, action=...)` places a resource whose
  id the backend chose (a sent message) once the caller may perform the create
  `action` on it as placed in the call's container; `require_new(action, type)`
  checks the same before the backend acts. `forget` drops a deleted resource's
  placements.
- Wire: a NATS primary maps `PermissionDeniedError` and `ResourceNotFoundError`
  with `authorization_error_code`; its client raises them back with
  `raise_authorization_error`. A service's own not-found keeps its own code.
- A kernel service's own audit events go through `EventService.emit`: stamped
  with the call's user, appended as `engine`. The caller was authorized for the
  operation, not for writing the event log.
- Boot (`Engine.load`) runs as `engine`. Code that runs for no caller uses
  `as_service_account`; anything else with no context is anonymous, and denied.

## Invitations and IdP group bindings

```python
grant = iam.create_pending_grant(
    "builtin", "bob@example.com", "builtin.member", "abi:acme:ws1"
)
iam.list_pending_grants(provider=None, email=None, policy_id=None)
iam.revoke_pending_grant(grant.id)
iam.claim_pending_grants(principal_id)  # the identity service, at a sign-in

binding = iam.bind_idp_group("acme", "Data readers", "builtin.viewer", "abi:acme:ws1")
iam.unbind_idp_group("acme", "Data readers", "builtin.viewer", "abi:acme:ws1")
iam.list_idp_bindings(provider=None, policy_id=None)
```

- **A pending grant** attaches a policy at a scope to an email on one provider
  before its user exists (`PendingGrant`; table `iam_pending_grants`, unique per
  provider, email, policy and scope; the email is lower case). It is claimed at the
  first sign-in of a user **of that provider whose record has that email verified**
  (`PrincipalRecord.provider`, `email`, `email_verified`, written by `ensure_user`
  from the token): never on another provider, never on an unverified address, and
  never from an email the caller supplies, since `claim_pending_grants` reads the
  user's own record. The claim is one store step per grant
  (`IAMStore.claim_pending_grant`: delete the grant and attach, so racing sign-ins
  attach it once) and keeps the companions of the roles in step (the platform ones), as
  attaching the role does. An invitation carries any policy beside the role, each its own
  pending grant at its scope: an invitee gets Nexus features only from a policy the
  invitation carries ("Features of member", say), claimed at the same first sign-in.
- **Authorized as the attachment it stands for.** Creating one needs
  `iam:AttachPolicy` and revoking one `iam:DetachPolicy` on
  `<scope's container>/iam:attachment/<policy>/pending:<provider>:<email>`, so a
  workspace admin invites to that workspace and no further, nobody makes an owner
  they could not attach, and the rules of `attach_policy` (a `${scope}` policy needs
  a scope, a scoped policy stays within it) hold. The inviting person holds what the policy
  grants there (see "Grant only what you hold"), as for a binding. Listing is filtered by
  `iam:ListAttachments` on the same names. `iam:ClaimPendingGrants` (admin on a
  principal) is the identity service's, as the engine.
- **A binding** gives the members of an IdP group a role at a scope: IAM finds or
  creates the ABI group `idp:<provider>:<claim value>` owned by the top container of the
  scope (its organisation for a workspace; the platform for a platform or unscoped
  binding), maps the claim to it and attaches the policy to it. Binding the same claim in
  another top container makes that one its own group, so a group never holds another
  organisation's attachments. The caller is authorized for the
  attachment alone (`attachment/<policy>/idp:<provider>:<claim value>`): creating
  the group and its mapping is part of that one operation, so a workspace admin never
  needs `iam:CreateGroup` or `iam:MapIdpGroup`. One group per org serves every binding of a
  claim value there; unbinding detaches at that scope only, and only from the groups bindings
  made (named `idp:<provider>:<claim value>`): a hand-made group that maps the same claim is
  never touched, nor listed. IAM's companions of the roles
  (`builtin.platform.*` on the group) are not listed as bindings.
- `claim_pending_grants` runs at every sign-in and refresh, so its common answer (no
  invitation for this person) costs one read of the store revision: the index of who has pending
  grants is rebuilt only when the revision changed. `get_pending_grant` finds one grant by id.
  `list_idp_bindings` still reads the mappings of each `idp:` group; a store query for them is a
  follow-up.
- A policy a pending grant names cannot be deleted. NATS: `create_pending_grant`,
  `list_pending_grants`, `revoke_pending_grant`, `claim_pending_grants`,
  `bind_idp_group`, `unbind_idp_group`, `list_idp_bindings`; the broker offers each
  with the action it needs (`AttachPolicy`, `ListAttachments`, ...).

## Enforcing in a data service (`enforcement.py`)

The data services use `ResourceGuard`, kept close to `ServiceGuard` above. A
domain service builds `ResourceGuard.of(CATALOG, self)`
(`ServiceBase.wired_iam`: the engine's IAM once the service is wired, else
None, and a service without IAM does not check: a library use, or a NATS
facade whose server checks). Then:

- `guard.require(action, type, parts, not_found=...)` before the backend is
  touched (`require_all` for a batch, one `filter`); `guard.name(type, parts)`
  places the name (`placement_of`, indexed by service).
- `guard.filter(action, type, items, parts_of)` for lists; `guard.id_prefixes`
  and `scan_allowed(...)` push the caller's prefixes down to a key scan and page
  after filtering; `guard.require_visible` checks a container before listing it.
- `guard.create(action, type, parts, container=..., exists=...,
  container_exists=...)` applies the create rule of "Placements" and returns `commit()`,
  which records the placement once the backend created the resource, compare-and-set:
  it raises `PermissionDeniedError` when another create placed the name first;
  `guard.forget` drops it on drop.
- A service's own storage in another service (the cache's entries, the activity
  log's and the agent memory's namespaces) is used through `own_storage(...)`,
  as the engine for no user and no target workspace.
- NATS primaries answer `PermissionDeniedError` as `PERMISSION_DENIED` and
  `ResourceNotFoundError` as `NOT_FOUND` (`authorization_error_code`); clients raise
  them back (`raise_authorization_error`); transfer streams map them for every
  service.
- Register the catalog: add it to `kernel_catalogs()`, which the engine
  registers at boot. Boot (`Engine.load`) runs as `engine`.
- Work that runs for no caller needs an identity, or every data service denies
  it: Nexus startup tasks and its chat ingestion jobs run as `api`, `abi chat`
  and `abi run script` as `engine` (`naas_abi_cli.cli.local_operator.as_local_operator`),
  and bus consumer threads, worker-pool jobs and the intent-index warmup as
  whoever subscribed, submitted or started them (they copy the context).
- Prove it with `tests/data_service_contract.py`: a subclass beside the domain
  service (`<Service>_authorization_test.py`) gives the hooks and the cases.

## Adapters and configuration

```yaml
services:
  iam:
    store:
      adapter: sqlite              # sqlite (default) | postgres | memory
      path: storage/iam/iam.sqlite
      # dsn: "postgresql://..."   # postgres: an existing database
      # schema: abi_iam
    authorizer: policy             # policy (default) | allow_all (explicit opt-out; warns at boot)
    modules:
      auto_approve: false          # true only in the abi dev overlay
    tokens:
      access_ttl_seconds: 600      # capped at 600
      key_rotation_days: 30
    cache_ttl_seconds: 60
```

- SQLite: WAL, a busy timeout, `BEGIN IMMEDIATE` for writes. The default for
  `abi dev`.
- PostgreSQL: SQLAlchemy on psycopg 3, tables in their own schema, created at
  boot. The Docker templates reuse the deployment's `POSTGRES_*` secrets
  (schema `abi_iam`); `services.iam.store.dsn` points elsewhere.
- Memory: tests.
- Schema 7 (SQLite and PostgreSQL, `iam_sql._migrate_memberships`): a group's markers,
  `iam_principals.membership_of` (indexed, `iam_principals_membership`) and `level_group`;
  a store of an earlier version gets them unset at its next opening.
- `allow_all` is selected only by writing it; `AllowAllAuthorizer` warns when built.
  Fresh installs enforce policies.

The engine loads IAM before every other service and bootstraps it
(`IAMService.bootstrap`: catalog, managed policies, the `engine`, `api` and `idp`
service accounts and their policies), then registers every kernel catalog
(`kernel_catalogs.register_kernel_catalogs`). A serving engine gives its modules the IAM
owner itself, never a NATS facade: a check reads the caller's `CallContext` in
this process. A client-role engine gets `IAMSecondaryAdapterNATSClient`.

## NATS and SDK

Proto `naas-abi-proto/naas_abi_proto/iam/v1/iam.proto`, subjects
`abi.iam.v1.<operation>`. `token` (key exchange) and `jwks` need no token;
every other operation authorizes its caller. The primary also listens to
`abi.iam.v1.changed` from other processes (`abi iam`, another engine) and drops
its cache. The engine's auth callout (`engine/nats_auth_callout.py`) admits
module connections with `broker_permissions`, without response permissions.
The engine's broker control (`engine/nats_broker_control.py`,
`abi.broker.v1.<operation>`) creates the streams and consumers modules use
and writes the jobs stream for them, checked against `broker_grants`:
modules never create or change a stream or a consumer. `broker.py` documents what each grant
reaches; a bus topic under `abi`, `evt`, `_INBOX`, `triple_store`, `agent_session`,
`notification`, `nexus`, `reaches; a bus topic under `abi`, `evt`, `_INBOX`, `triple_store`,  or `_` is refused at submission and approval (the platform's topics: the bus
checks no subscriber, so a granted platform topic would skip the owning service's
checks). A module's connection is offered `broker.IAM_ALWAYS`
only; the other IAM operations (every mutation, every list) need
the matching `iam:` action. Bus and event grants follow the action
(`bus:Publish` vs `bus:Consume`; `event:Append` publishes, the read actions
subscribe) and a Deny of an action on a topic is honoured. The secrets IAM keeps
(`iam/...`) are readable only by `engine` over the secret service's NATS
endpoint. Wire codes: `PERMISSION_DENIED`, `GRANT_NOT_HELD` (a
change would give more than the caller holds), `NOT_FOUND`,
`CONFLICT`, `REVISION_CONFLICT`, `INVALID_ARGUMENT`, `UNAUTHENTICATED` (a
refused key). Sub-policies: `CreatePolicyRequest.parent`, `UpdatePolicyRequest.parent`
(absent keeps it, `""` removes it), `Policy.parent_id` (empty: none), `list_sub_policies`
(`ListSubPoliciesRequest`, needing what the in-process call needs); `attachable_policies`
(`AttachablePoliciesRequest`: `scope` and `principal_id` absent for unscoped and for anyone),
offered by the broker to whoever may `iam:AttachPolicy`; `list_principal_groups`
(`ListPrincipalGroupsRequest`, `ListPrincipalGroupsResponse.groups`) and the search text of
`list_principals` (`ListPrincipalsRequest.text`, absent for every principal), each offered by
the broker as the other lists, to whoever holds its action (`iam:GetGroup`,
`iam:ListPrincipals`); membership and level groups: `Principal.membership_of` and
`Principal.level_group`, `CreateGroupRequest.membership_of` and `.level`, `mark_group`
(`MarkGroupRequest`, `iam:UpdateGroup`), `list_memberships` (`ListMembershipsRequest`,
`Membership`) and `list_container_members` (`ListContainerMembersRequest`, `principal_ids`),
both `iam:GetGroup` (IAM's catalog 11), and `DecidingStatement.membership_group`; the same refusals,
with the same codes and messages, in process, over NATS and through the SDK. There is no
set operation (the sets are gone: `get_set`, `effective_set`, `list_sets`, `put_set` and
their messages were removed; IAM's catalog 7 drops `iam:GetSet` and `iam:PutSet`). Containers:
`register_container`, `delete_container`, `get_container` (`ContainerRecord`; a read only for a caller allowed an action of the type on it); `put_scope`,
`delete_scope` and `workspace_org` are gone with the scopes (`iam:PutScope` and
`iam:DeleteScope` stay declared, deprecated: they authorize nothing). `Placement.container`,
`AuthorizeDeclaredRequest.container` and `common.CallContext.container` carry container
names; `common.CallContext.workspace_id` is refused when set (SDK 0.2, "Placements"). Listing:
`list_resources` (`ListResourcesRequest`, `ListResourcesResponse`, `ListedResource`), offered to every
module like `grantable` (`broker.IAM_ALWAYS`: it is filtered as the caller); `ActionCatalog.publisher`
(empty: the engine). A remote module's lister answers `discovery.v1.ListerQuery` with `ListerPage` on its
instance's `iam.list` subject, its types in `ModuleDescriptor.listers`. The SDK
facade is `engine.services.iam` (`naas_abi_sdk/services/iam.py`), reachable without a
dependency declaration; records are dictionaries. A module makes calls inside a container
with `call_context.inside(container)` (the SDK's `with engine.inside(container):`).

## Migrating an existing install

Fresh installs enforce from the start; `authorizer: allow_all` is the only opt-out and must be written down.
For an install that predates IAM, Nexus moves what it kept itself once, at start
(`libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam/bootstrap.py`, `migrate_role_data`; see the
AGENTS.md there), and IAM is the only record afterwards. An install from before IAM held any role (Nexus kept
every membership, its login decided the rest) upgrades in one start: its role data moves first, in the grammar the
moves below read (`migrate_role_data_before_names`), its role features come from its configuration, and every role
in a workspace keeps what the workspace had turned on:

| Before | In IAM |
|---|---|
| `workspace_members.role`, the `workspaces.owner_id` fallback | `builtin.<role>` attachments at `abi:<org>:<ws>` (the fallback becomes an explicit owner attachment) |
| `organization_members.role`, `organizations.owner_id` | `builtin.<role>` at `abi:<org>:-` |
| `users.is_superadmin`, `users[].is_superadmin` | `builtin.platform_admin` |
| The role features (`feature_flags.role_baseline`, `organization_overrides`, `organization_role_features`), and the `builtin.features.*` an older IAM generated from them | moved once by Nexus at start (`services/iam/role_features.migrate_role_features`, recorded in `iam_migrations` as `role_features_v1`), from what IAM has in force, never from the configuration: each role held at a workspace becomes that workspace's "Features of <role>" attached there; one held org-wide the organization's, attached org-wide (it still covers workspaces made later); each pending invitation to a role gets the matching pending grant. Every user's `UseFeature` decisions are the same at every step. Then `organization_role_features` is dropped and the `builtin.features.*` are retired (`retire_policies`); until then they stay in force. |
| Workspace graph policies and per-workspace prefixes and namespaces (object storage, documents, vectors, datasets) | placements (`iam:PutPlacement`), plus Allow statements in a workspace policy for shared graphs |
| Every other existing container (module and engine namespaces, collections, repos, graphs) | platform placements, so no workspace can claim a name inside them |
| Remote modules sharing `NATS_JWT_SECRET` | service accounts, keys and approved manifests (`abi dev up` regenerates them; deployed systems run `abi iam module approve`) |
| Nexus users of the old login | users of issuer `urn:abi:nexus`, linked to the built-in IdP at first sign-in (`link_user`) |
| IAM store schema 1 (no owner scopes) | schema 2, at the store's first open: every policy and group platform-owned, except the groups IdP bindings made (named `idp:<provider>:<claim>` and mapped from that claim, with an org) whose attachments are all under `abi:<org>:`, which belong to that org (`abi:<org>:-`). A binding group schema 1 shared with other orgs, the platform or an unscoped binding stays the platform's: owned by one org, its admins could add their users to what it holds elsewhere. Two processes may open the store at once (PostgreSQL adds the columns `IF NOT EXISTS`; SQLite serializes writes). The upgrade logs a warning for each stored customer policy whose patterns reached the platform's policies or groups as `abi:-:-:iam:…` (or `${scope}:iam:…` at `abi:-:-`) and no longer match them: rewrite them `abi:*:*:iam:policy/…`, `…:iam:group/…` |
| IAM store schema 2 (no sets) | schema 3: the table `iam_scope_sets`, created empty at the store's first open (PostgreSQL behind an advisory lock, so the engine and the API opening it together both start). Every org and workspace starts with everything. |
| IAM store schema 3 (no sub-policies) | schema 4: the nullable column `iam_policies.parent_id` and its index, added at the store's first open (PostgreSQL `IF NOT EXISTS`, behind the schema's advisory lock). Every existing policy has no parent. No foreign key: every write locks the state row (`iam_state`) before it checks anything (`IAMStoreSQL._change`; SQLite's `BEGIN IMMEDIATE` already serializes), so "the parent exists" and "the policy has no sub-policies" still hold when the write commits, and a delete and a re-parent racing on PostgreSQL run one after the other. |
| Per-workspace feature overrides (`workspaces.feature_overrides`, the deprecated `feature_flags.workspace_overrides`) | moved once by Nexus at start (`services/iam/feature_overrides.migrate_feature_overrides`, recorded in `iam_migrations`): a feature turned off leaves the workspace's feature set, kept in the move's report for the move of the sets below; one turned on, for each role whose defaults lack it, becomes a workspace policy for the people holding that role there then. No one's features change. The column is cleared. |
| IAM store schema 4 (sets) | schema 5, at the store's first open: `iam:GetSet` and `iam:PutSet` leave the customer policies that named them (a statement naming nothing else with them), their revision bumped; they authorized nothing but the sets. `iam_scope_sets` is no longer created; an existing one stays, read by nothing, until Nexus moved it (`legacy_scope_sets`, then `drop_legacy_scope_sets`, both in process only, `iam:DeleteScope` on each row's scope). |
| The sets of orgs and workspaces (`iam_scope_sets`), the roles that held every module scope (`builtin.admin`, `builtin.owner`), and what each workspace turned off (Nexus's `app_configs.enabled`, `agent_configs.enabled`, `workflow_visibility`) | moved once by Nexus at start (`services/iam/policy_tree.migrate_sets`, recorded in `iam_migrations` as `policy_tree_v1`, after the overrides' and the role features' moves): each org gets a platform-owned "<org> access" (its set's module items and features; everything without a set), each workspace an org-owned "<workspace> access", a sub-policy of it (its own set's items and features, the apps it had turned on, a Deny of what it had turned off). Who held `builtin.admin` or `builtin.owner` gets, where the role reached, a sub-policy of that place's access granting every module scope (the roles brought no feature, so not the access policy itself); a group like a person, a pending invitation to the role as a pending grant beside its own. A customer policy granting module scopes or features moves under the access policy of its owner (an org's or a workspace's), split from what else it grants; where that would not bound it as before (an org's policy attached in a workspace or org-wide, a platform policy) its attachment becomes, at each place it reached, one of a sub-policy of that place's access with the same statements. A service account, never bounded by a set, gets the same grants cut to each place, within what the workspace had turned off (Nexus refused that to every caller). An agent a workspace built and had turned off is denied, at the workspace, to who held a role there. What moves to the workspaces of today (a grant attached org-wide or unscoped) and wildcards spelled out are named in the report's notes. Every user's decision on every module item, declared action and feature is the same before and after (`policy_tree_test.py`, on the memory, SQLite and PostgreSQL stores), but the platform admin, who now reaches what a workspace had turned off. What cannot be kept exactly stops the move (logged, nothing recorded), and Nexus refuses every module scope and feature until a start moves everything. Then IAM's legacy sets and `workflow_visibility` are dropped. |
| IAM store schema 5 (names `abi:<org>:<ws>:<service>:<type>/<id>`, scopes, placements to an org and a workspace) | schema 6, at the store's first open: the table `iam_containers` and the column `iam_placements.container` (PostgreSQL `IF NOT EXISTS`, behind the schema's advisory lock). A placement of the old form reads as the platform when it was the platform's (`-`, `-`), else as `names.UNRESOLVED`, a container nobody registers, which only `*`-wide grants (the platform admin, `engine`, `api`) reach; an owner or a scope of the old form likewise; an old pattern matches no new name. So until the names are rewritten, an install narrows, never widens. The rewrite is the module's that defined the old fields: Nexus, once at start after the move of the sets (`services/iam/container_names.migrate_names`, recorded in `iam_migrations` as `container_names_v1`), registers its organisations and workspaces as containers and has IAM rewrite every stored name in one transaction (`iam.rewrite_names(rewriter)`, in process only, `iam:RewriteNames`): policy documents and their `${scope}:` patterns, owners, attachments, placements, the scopes (which become containers), keys' narrowing statements, manifests and their policies, pending grants and IdP bindings. An attachment or a pending grant held in both grammars (the new one written while the rewrite waited) is merged into the one made first, which keeps its id, date and author; the twin is dropped and named to the rewriter (`NameRewriter.merged`), so the module moves what it recorded of it (Nexus: its invitations' grant ids). Never a refused write that stops the move. It may run again: what is already a path is kept, and a placement the module names no container for (a workspace deleted since) is kept in the old form, read as `names.UNRESOLVED`, never written as a container it is not. Every user's decisions are the same before and after (`container_names_test.py`, on a store the code before the change made: `tests/artifacts/names_v1`). |
| Sessions, refresh tokens, app grants and preview tokens signed with `secret_key` | invalidated: users sign in again; workspace secrets get their own key (`secrets_encryption_key`) |

## Decisions

**Authorization is identity-based policies, denied by default.**
*Decision.* AWS-style policy documents (`Allow`/`Deny`, actions, resource patterns)
attached to users, groups and service accounts at an optional scope; no resource-based
policies; an explicit Deny wins; on behalf of a user both sides must allow; narrowed
tokens only narrow; actions are `<service>:<Action>` with an access level; resource names
are paths of containers, `abi:<service>:<type>/<id>/…`, with percent-encoded ids and `*`/`?` patterns,
never regular expressions; the container of a kernel resource comes from placements,
never from a request field; every service registers a catalog and policies are validated
against them; roles are cumulative managed policies generated from the catalogs; a few
resources are sealed in code; the authorizer port is shaped like OpenFGA.
*Consequences.* The check runs in the domain service, so Nexus REST, SDK modules over NATS
and in-process callers are authorized identically (the event, vector_store and cache NATS
adapters go through their services). Every operation needs a catalog entry before it ships.
Graph access needs the query dataset restricted by the triple-store adapters. Encoded ids are
hard to read by hand: use `names.py` (never string formatting) and the admin UI, which decodes them.
Per-object sharing beyond personal resources is only expressible by naming the object in a
statement.

**IAM is a kernel service with its own SQL store.**
*Decision.* `services/iam` in core, reachable in process, over NATS (`abi.iam.v1.*`), through
the SDK and through the auth-callout responder. The store is SQL behind `IAMStore` (SQLite
default, PostgreSQL, memory), not the Document Service: IAM authorizes the Document Service
(reading a policy would need a policy), needs unique constraints, joins and atomic approval
of a manifest with its policy, and sits on the hot path of every call. Private signing keys
stay in the secret service.
*Consequences.* Every kernel service depends on IAM at boot (IAM loads first, services register
catalogs before serving). The engine stores one more database (backups and Docker templates
include it). Suspensions and grants apply at once in process and within the change event over
NATS, bounded by the 60-second cache. An OpenFGA adapter can be added behind `IAuthorizer`.

**Engine-signed tokens, service accounts and broker confinement.**
*Decision.* ES256 tokens with a JWKS, one audience each, ten minutes at most; every module,
script and CI job is a service account with a hashed, revocable, rotatable key exchanged for
tokens; a module declares a permission manifest that an admin approves; the broker confines each
connection through the NATS auth callout; `CallContext` is filled only from verified credentials.
*Consequences.* No module can impersonate `api`, `engine` or another module; a leaked module key
exposes only its approved permissions, and revoking it ends access within the callout user's life
(suspension is immediate). Each deployment creates one account and key per module (`abi dev up`
does it) and approves manifests with `abi iam module approve` or the IAM UI. Hosting subjects carry
the account token. Remote modules must run the SDK of the engine's version: an older one reads
stream info, creates streams and publishes into the jobs stream (all refused), and sends its own token
to hosts, which discovery refuses.

**Delegated tokens replace the on-behalf-of header.**
*Decision.* One mechanism, RFC 8693 exchange in IAM, for every narrow credential (sessions of Nexus,
agent delegations, app and preview links, coding and API keys). A caller acting for a user sends an
`abi:delegated:agent` token; the `Abi-On-Behalf-Of` header is refused. The actor of a call to a
module is the module. A run outlives its token by renewing it through the module's key, up to eight
hours. Links are revocable IAM grants.
*Consequences.* Nothing that is not a session can be a session. A key's scope narrows every
IAM decision made for its owner, in process and over NATS. `api` and `engine` must keep
`iam:ExchangeToken`. No credential is shared by a deployment's callers: the engine's
invocation routes (`/agents`, `/pipelines`, `/workflows`, `/tools`) and its shared key
`ABI_API_KEY` are removed (#1354); agents, workflows and pipelines are called through Nexus
with a personal key, apps with a link, engine processes with their engine token (see "Where a
key may be used"). A delegation cache holds a token per user, scope and recipient for half its
life (2048 at most); a delegation that cannot be renewed fails the call rather than calling as the
account alone.

**First-party grants are enumerated; no transitional grant exists.**
*Decision.* `builtin.engine`, `builtin.api` and `builtin.job` are statement lists with a `sid` each.
The transitional policies of earlier stages are retired (`RETIRED_POLICIES`). A remote module holds
`builtin.module_bootstrap` then its approved manifest; a Nexus user holds the roles of its
memberships only. The one legacy kept is the issuer `urn:abi:nexus` for accounts of the old login
while they link to an identity provider.
*Consequences.* Zero trust is visible: a known principal with no policy is denied, and a remote
module is refused every IAM administration endpoint.

**Policies and groups are owned by the platform or a container.**
*Decision.* Each policy and group has one owner, the platform or a registered container, in
its record and in its name (`<owner>/iam:<type>/<id>`); the built-in roles give owners and
admins at a container that container's policies and groups, and viewers and members nothing
of IAM. An owned policy names only `${scope}` and `${scope}/…` resources, Deny included, and
is attached at its owner or below; an owned group receives attachments there and holds only
users of its top container. The platform's are named at the platform, and no `${scope}`
reaches them (an explicit rule since container paths; `%2A` names before). Deleting a
container deletes what it owns. IdP mappings stay the platform admin's.
*Consequences.* A workspace admin builds its own groups and policies with no platform
right, and nothing it writes reaches or refuses beyond its workspace, whoever it
attaches it to: a Deny outside `${scope}` would otherwise let it lock a user, the
platform admin included, out of everything. For the same reason a platform policy with
a Deny outside `${scope}` is attached at a scope only by the platform admin (see "Policy
language"): a scope's admin or owner could otherwise impose its Deny on anyone, in any
org, and the Deny would keep them from detaching it. Platform-scope roles (`abi:`) never
edit the platform's policies, some of which are attached unscoped. Members
and viewers no longer list their scope's attachments (who holds which role is
Nexus's members list, read as `api`). A user leaving an org leaves its groups, so a
group never keeps granting a former member. An existing store upgrades in place
(schema 2).

**Module scopes are a catalog of their own; no built-in role holds one.**
*Decision.* What modules expose is the `module` catalog, `module:<type>/<module>/<name>`
with `module_scope` types, placed in the container of the call; the module is named by
its stable identifier (an engine module's configured key, a remote module's id). The
built-in roles hold no module scope, owners included (`roles.py`: a policy grants each
one), with no migration grant. In Nexus, the access-level policies grant them ("Viewer
access": `OpenApp`; "Member access": `UseAgent`, `OpenApp`; "Workspace admin access":
agents, apps, workflows and pipelines; Nexus `services/iam/AGENTS.md`, levels table). Nexus decides a module's agents and apps with
it (`nexus:UseAgent` stays for agents a workspace builds itself; `nexus:UseApp` is
deprecated, still declared and asked by no route): one source of truth. Discovery keeps its platform
grants as the broker-side check. Members hold `TriggerJob` on module workflows only
(`workflow/<project>/<module>/<name>`, a second name discovery checks for a job of
kind `workflow`), as they hold `InvokeAgent` on agents: a workflow started from a
workspace runs for the user, so the host's check needs the user to hold it; a plain
job (maintenance, batch) is never a role's.
*Consequences.* After the upgrade, members and viewers use no module's agent, app,
workflow or pipeline (Abi included) until a policy grants it in their workspace. A
grant names one item or a module's (`.../acme.people/*`). The broker alone does not
tell items apart for a user: a client that reaches discovery directly with a member's
token reaches every module's agents, as before, and (new) every module's workflows,
never a plain job; Nexus and in-process agents check the scope. Bounding the broker
too would need the workspace in the trigger, which a stored trigger does not carry. A module identifier change (a renamed config key) is a new scope.

**A module declares its actions in a catalog of its own.**
*Decision.* An engine module ships `iam_catalog.yaml` beside its class, registered at
load; a remote module sends it in its manifest (`catalog`), registered at approval.
Its service is derived from the module's identifier and owned by it; reserved names
and another module's are refused. IAM names the resource of a declared action
(`authorize_declared`) in the container of the call, so a module never builds names.
*Consequences.* An admin approving a remote module approves its catalog with its
permissions, and a changed catalog waits for approval. A declared type is always a
module scope placed in a workspace: viewers and members need a grant, and the module's
own approved policy holds `<service>:*` so that the user's grant decides.

**A token carries its issue instant to the microsecond; a revocation compares with it and never waits (#872).**
*Decision.* A revocation floor is the sub-second instant `revoke_tokens` ran at, but `iat` is
whole seconds. #849 pushed the `iat` of a token made after a revocation to `int(floor) + 1`,
and made the principal's next revocation wait for that second to begin. That left a hole
across two principals: a module's account is revoked at S+0.1, a delegation for a user acted
by it is issued at S+0.3 with `iat` pushed to S+1, and the user is revoked at S+0.6. The
user's floor is earlier than S+1, so the delegation lived its ten minutes. A host token issued
on behalf of a user had the same shape. Now every engine token carries `abi_iat_us`, the
issue instant as an integer count of microseconds since the epoch (below 2^53, so exact in
JSON). `TokenIssuer.issue` reads the clock once and derives `iat` from the same reading
(`iat = abi_iat_us // 1_000_000`). `TokenClaims.from_payload` refuses an `abi_iat_us` that
is not an integer (a bool too) or that falls outside `iat`'s second. IAM refuses a token
when its instant is at or before the floor of its subject or of its actor, comparing whole
microseconds; the floor's microseconds are computed exactly from its `datetime`, not through
a float timestamp. `revoke_tokens` reads the clock once and writes the floor and the keys'
`revoked_at` with it. `issue_after_floor`, `min_issued_at`, the wait, its `sleep` and the
per-principal lock are removed.
Rejected:
- A millisecond claim. The instant must then be truncated, which fails closed: a fresh token
  issued in the same millisecond as a revocation is refused, and avoiding that needs a push or
  a wait again. Microseconds are the floor's own precision.
- A pushed `iat` (#849). It moves a token's instant past the clock, so another principal's
  later floor in that second misses it.
- Waiting until a pushed second begins (#849). It covers one principal only, and not two
  processes revoking it at once.
- A monotonic issuer clock. After a clock step it puts instants ahead of the clock, the drift
  this decision removes.

*Consequences.*
- A tie (a revoke and an issue in the same microsecond, with a store write between them) is
  refused: it fails closed.
- Concurrent revocations of one principal need no lock: the store keeps the later floor
  (`set_token_floor` only moves it forward), and it covers everything issued before either.
- Another principal's floor never changes a token's instant. With one clock (the process that
  revokes is the process that issues), no `iat` or stored floor is ahead of the issuer's clock.
- With two clocks, the result fails closed. A floor is the clock of the process that revoked,
  and an issue instant is the clock of the process that issues. When the issuer's clock is
  behind the revoker's (skew between hosts, or a clock that steps back after a revocation),
  each fresh token for that principal is refused until the issuer's clock passes the floor.
  Under #849, `issue_after_floor` read the stored floor and prevented this. Clamping
  `abi_iat_us` to the floor is rejected: it is a push again, and it opens the #872 hole again,
  as wide as the skew. See "Known limits and open questions".
- A token without the claim, signed by an engine before this change, keeps the whole-second
  comparison until it expires (ten minutes at most). Older verifiers ignore the claim: only the
  engine parses engine-token claims, and the SDK reads only `aud`, `sub` and `act` from an
  unverified delegation. But an engine before this change still compares
  `iat <= floor.timestamp()`, and the new issuer does not push `iat`. So during a mixed
  deployment, an old engine refuses a new token issued in the second of a revocation, after
  it: a token issued at S+0.5 after a floor at S+0.3 has `iat = S`. This fails closed, and it
  stops when every engine runs this change.
- During a mixed deployment, an old engine's pushed token can outlive a new revocation: see
  "Known limits and open questions".
- `CallContext.token_issued_at` widens from `int` to `float`: the instant in seconds, to the
  microsecond (`abi_iat_us`, else `iat`). There is no new field, so core works with any
  installed SDK and no `naas-abi-sdk` bound moves; the context never crosses NATS (the
  receiver re-verifies the token). A double holds epoch microseconds exactly enough to recover
  the integer by `round(x * 1_000_000)` until 2106, and IAM converts back before comparing.
- The delegation cache (`engine/nats_credentials`) asks `token_revoked`, the rule of every
  verifier: it checks the floor of the user and the floor of the actor (`api`, `engine`, or the
  module of the call's recipient). The source's own token gets the same check. A token made
  again in the second of a revocation is past the floor to the microsecond, so it is used again,
  not made again on every call. A source that gets its token from a key exchange
  (`service_key_source`) cannot ask the floors yet (#1461).
- A clock that steps back can let a token outlive a revocation, and an issuer clock behind
  the revoker's refuses fresh tokens for a while: see "Known limits and open questions".

**Grant only what you hold; existing grants are not checked again.**
*Decision.* IAM refuses creating or editing a policy, attaching one, adding a group member,
an invitation, an IdP binding and a manifest approval when the result would give, at a
scope, more than the caller holds there (see "Grant only what you hold"). The caller is the
call's user, never the first-party account acting for them; a narrowed credential narrows
what it may grant; Denies need no cover; what cannot be proven is refused. A grant already
made is not checked again when its granter later loses a permission: narrowing the parent
of a sub-policy narrows it at the next decision, whoever made it. `engine` and `api` writing for no user are not checked, each behind a route
or boot step that authorized what it stands for (the table there).
*Consequences.* A scope's admin can no longer make itself owner through a policy or a group,
nor an owner give a feature it does not hold. Wildcards are expanded against the catalogs
registered when the grant is made: an action a catalog adds later reaches an existing
wildcard grant (as it reaches the generated roles) without its granter's being checked. A
grant whose containment takes more than `grants.STATE_BUDGET` states, or a change whose
searches take more than `grants.CALL_BUDGET` together, is refused even if it is covered. Revoking a granter's role leaves what they gave: take it back explicitly.
Invitations and bindings from Nexus now need the inviting person to hold the role's grants.
`grantable` may under-report a holding whose pattern straddles the scope's fields.

**A policy is held where it applies, not wherever it might.**
*Decision.* "Grant only what you hold" checks a written policy at its owner (a container,
or the platform, `abi:`, and unscoped for the platform's), at each scope it is attached or
invited at, and each policy below it at its own (`_written_for`, `_held_scopes`). A
platform policy is no longer also checked below the platform (`abi:*`), as if attached in
every container: that made a Deny the writer holds in any workspace refuse the policy
wherever it applies. After the upgrade from sets and toggles every workspace's "<W>
access" denies the agents it had turned off, so the platform admin, holding those Denies
as an owner of some workspaces, could grant no module's agents to any new organisation
(#1519). The alternative, the platform admin not bound by a workspace's Denies when
granting, would have exempted one caller from the rule, where this reads it the same for
everyone.
*Consequences.* A policy that applies nowhere yet grants nothing: whoever attaches,
invites or binds it later is checked there, as before. A Deny of the writer where the
policy applies still refuses it (in a workspace of the organisation it is attached below).
A platform policy written by hand and attached nowhere is no longer refused at its
creation for what its writer lacks in some container; the refusal comes with the
attachment, at that container. No decision changes: only which writes are refused.

**The catalogs say what the roles leave out; core's roles name no service.**
*Decision.* What the built-in roles hold is generated from the catalogs by level, and what
they leave out is flagged in the catalog that declares it: `policy_only` on a type no role
holds, `owner_only` on an admin action no role below owner holds, and `platform_access` for
the platform-level rows a first-party catalog's resources add to the platform companions.
`roles.py` names its own kernel services' platform rows and no other service, Nexus
included; `builtin.api`, Nexus's own account, keeps its enumerated statements. IAM generates
no feature policy: `put_feature_policies`, `builtin.features.*` and their companions are
gone. The stored ones stay in force until Nexus has moved them into policies, then go
(`retire_policies`); a stored catalog older than the flags holds nothing for the roles until
it is registered again (`format`).
*Consequences.* Nexus's features are a `policy_only` type: no role brings one, owners and
admins included, and a member of a new workspace uses none until a policy grants it (Nexus
moved what each role had into workspace policies once, so nobody's features changed). A
module's catalog cannot declare `platform_access`: what it publishes reaches its users
through policies only. Removing a flag is a catalog change like any other: the roles are
regenerated at the next registration.

**Policies are the one place access is decided.**
*Decision.* The organisation and workspace sets and their evaluation step (`outside_set`) are
gone, with their store table, their `iam` actions and type, their NATS operations, SDK calls
and proto messages; so is Nexus's workspace on/off switch. No built-in role holds a module
scope type, admins and owners included. What an org or a workspace may use is a policy: an
access policy per org and per workspace (a sub-policy of its org's) that the upgrade made
from the sets, and what is granted below them is their sub-policies, narrowed live.
*Consequences.* Narrowing what an org uses is editing its access policy: every sub-policy
below it narrows at the next decision. An admin or owner of a workspace with no policy uses
no agent, app, workflow, pipeline, declared action or feature there; a new workspace grants
nothing to its creator until a policy attached there, or above, does. Core IAM holds no
feature logic: `nexus:feature` is a `policy_only` type of Nexus's catalog like any other. A
module installed later is in no access policy until someone adds it.

**A sub-policy narrows its parent, read live.**
*Decision.* A policy has at most one parent (`parent_id`). What it grants is its own Allows
intersected with what its parent grants through its own chain, and the chain's Denies apply
to it; IAM reads the chain from the policy cache at each decision, filling the parent's
variables from the sub-policy's attachment, and copies nothing. A cycle, a chain deeper than 8,
a missing parent and a managed child are refused; a sub-policy is owned at or below its
parent's owner; a caller derives only from a policy attached to them or their groups at the
sub-policy's owner or above (the platform admin from any); "Grant only what you hold" checks
the intersection; a parent with sub-policies is not deleted.
*Consequences.* Narrowing a parent narrows every sub-policy below it at the next decision, in
process and over NATS, with nothing to rewrite; widening it widens them, so a change of a
parent is checked for each policy below it. A decision reads up to eight policies per
attachment, all cached. Store writes are serialized on the state row, so IAM's own checks
keep chains whole; one broken by a write that bypasses IAM grants nothing rather than
something, and grants of it are refused until it is repaired. A re-parent that brings a
Deny beyond `${scope}` is checked as attaching would be, so it never imposes that Deny
where its holder could not attach it. What a caller holds through a sub-policy counts in grant checks only where it is
shown without a search, so such a caller may be refused a grant they could prove the hard way.
A parent's Deny beyond `${scope}` makes each sub-policy a policy that only the platform admin
attaches at a scope.

**Every catalog names its publisher; a listing is the caller's.**
*Decision.* A catalog says who publishes it (`ActionCatalog.publisher`: the engine by default,
`naas_abi` for Nexus's, a module's key for its own), and the `module` catalog's resources belong to the
module their id names. A resource type may have a lister, which returns candidates and decides nothing:
in process for the engine's services and modules, over NATS for a remote module (the SDK serves it, its
types in discovery), IAM itself for containers (its registry) and singletons. `list_resources` keeps what
the caller may list (the type's `list` actions, else any of its actions, through `filter`), within the
scope, searched and paged by name, and needs no permission, like `grantable`.
*Consequences.* The policy builder can offer, per publisher and type, only what the caller may grant
(`publishers.by_publisher` over `grantable`) and the existing resources they may list, with nothing
listed beyond it. A lister may read unchecked: what it returns is filtered before anyone sees it, and
what falls outside the query (another type, container, order) is dropped. A lister that fails, times out
or is gone leaves its type offered as wildcards and is logged, never failing the call. A remote lister
answers as its module, reachable by the engine alone (no action names its subject); a remote
module's container type is listed from IAM's registry, never from the module. One call examines at most
`MAX_EXAMINED` candidates and `MAX_SECONDS`, so a caller who may list few of many, or a slow
lister, pages through short pages and never holds a worker for long.

**A list at a container names another container's policy only where it is known there.**
*Decision.* `list_policies(scope=S)` lists a customer policy owned above `S` (the platform's,
or a container's above `S`) only to whoever may list it at its owner, or when it is attached
at `S` or at a container above it. Being attachable there (`iam:AttachPolicy` on
`attachment/pol_*/*`, which every admin holds) is no longer enough. The access policies the
upgrade makes stay owned by the platform, so an organisation's admin still cannot widen the
bound their organisation's policy sets. The attach list is IAM's too
(`attachable_policies`), with the same rule for what is owned above, and Nexus's parent
picker is the policy list. A flag on the upgrade's access
policies was the alternative: it would have covered those policies only, and left the same
disclosure for any platform policy written for one organisation.
*Consequences.* An admin of organisation O2 no longer sees "<O1> access", or any other policy
written for O1, in O2's lists or parent picker. O1's admins and those of its workspaces still
see "<O1> access" where it is attached, so they derive from it as before. A platform policy
meant for every organisation (a shared reader) is offered at a container only once the
platform admin attaches it there or above; attaching it by its id, as before, needs no listing.
A workspace admin no longer sees the organisation's policies that are attached nowhere at
the workspace or above. The built-in roles are listed as before. An invitation
(`create_pending_grant`) does not make a policy known at its scope: a policy offered only
through an invitation there is not listed there until someone claims it. A sub-policy's
parent can drop out of the list: an "<O> access" attached nowhere at O or above (no admin
at the upgrade, or their attachments detached since) is no longer listed to O's admins,
while the "<W> access" sub-policies they manage still name it as their parent. Nexus shows
such a sub-policy at the top of the tree, as a sub-policy of the parent's id; opened, it names
the parent (name and owner, read as Nexus, never its document), and deriving from that
parent is decided by the caller's own attachments as before. Attaching it again at O, or
the platform admin listing it, brings it back. Deciding the rule takes one store read per
page of a list (`attachments_of`), whatever the number of organisations.

**A sub-policy naming what its chain allows nowhere is refused, not a silent no-op.**
*Decision.* Writing a sub-policy (create, or an update changing its document) whose
statement names, with no wildcard, an action or a resource that a policy of its chain
allows nowhere is refused with `ValueError`, naming the statement, what it names and the
policy above (`_require_within_chain`). Issue #1413 asks that what is denied upstream
"fail clearly (disabled control or explicit error, never a silent no-op)": the builder
already offers only what the parent allows (`grantable(parent=)`), and an API caller now
gets the error instead of a policy that grants less than it says. Refusing every pattern
that overlaps nothing of the chain would need an automaton product per pattern, and the
`within_chain` meet says less than the truth, so it would refuse what is valid: only what
is written out is refused, which is what a person writes by hand.
*Consequences.* A wildcard is still bounded silently (`${scope}/module:agent/*` under a
parent of two agents grants those two), as before. An edit is checked for what it adds
only: a parent narrowed since never blocks its sub-policies' edits, and the `%00`
sentinel of an access policy that allows nothing never blocks its first widening. A
change of parent is checked whole, as a create. A platform admin writing a sub-policy
is refused too. Narrowing a parent never refuses what is below it, so a sub-policy may
come to name what its parent no longer allows; it grants nothing of it, as before. The
upgrades' moves, written as a first-party account for no user, are not checked. Nexus
answers the refusal with 422 and IAM's words (`iam_admin`).

**The editor of a sub-policy is offered what it may hold within its parent.**
*Decision.* `grantable(scope, parent=P)` also answers a caller who may update a
sub-policy of `P` owned at `scope` (`_edits_sub_policy_of`), besides one who may derive
from `P` or read it. A workspace's owners and admins edit "<W> access", owned by the
workspace and a sub-policy of "<O> access" (Nexus), which they may neither read (the
platform's) nor derive from (attached below the organisation, to its admins). The answer
is met with what the caller holds, so it tells them nothing of the parent beyond that.
*Consequences.* The builder works at a workspace for "<W> access" and anything else of
the workspace below a policy owned above it. A new sub-policy (`derive=True`) is decided as
before, by `create_policy`'s own rule.

**Policies move between owners in process.**
*Decision.* `move_policies` re-owns policies, checked as an update where they are and a
create where they go, refusing any result `create_policy` and `attach_policy` would refuse
(the owner within the parent's, sub-policies within their parent's, attachments within the
owner). In process only: the module that defines a container moves what it made there
(Nexus moves the sets' move's "<W> access" from the organisation to the workspace).
*Consequences.* No decision changes: evaluation never reads an owner. Who administers the
policy does (a workspace's admins manage what their workspace owns). No SDK or NATS
operation, so `make demo-sdk` is unchanged.

**Viewing as a person is IAM's decision, in process, and no one views as more than they hold.**
*Decision.* `iam:ViewAs` (admin level) on `<container>/iam:view_as/<person>` says who may view
as whom, where; `builtin.admin` and `builtin.owner` hold it at their container, at every one
under it below one, the platform admin through `*`. A view is refused when the person holds
more than the caller at the container (each attachment that reaches it, one above it too
when its policy may name something inside, checked as `attach_policy` checks a grant), when they are the caller, a group, a service account, not
active, a platform admin (another's included), or hold nothing there. `groups` bring the person's
identity provider groups into the check. The decision is on `IAMService` and the port, in
process only: no NATS endpoint and no SDK operation.
*Consequences.* A workspace admin cannot view as the organisation's admin or the workspace's
owner, nor as someone with an organisation policy at the workspace they do not hold; an
organisation's admin views as people of its workspaces; the platform admin as anyone but a
platform admin. Nexus keeps the view and adds no role check of its own. `builtin.api` holds
`iam:ViewAs` so that Nexus may ask for the viewer. IAM's catalog is version 9; the roles are
regenerated and keep every other statement as it was.

**Membership groups and `${my workspaces}` (#1583, #1584).**
*Decision.* "Where" and "what" are two groups: a membership group of a container (W's
"<W> workspace") and a level group holding a generic level policy at `${my workspaces}`.
IAM resolves that scope when it decides, from the person's membership groups (one indexed
read, cached with the subject), within the owners of the policy and of its holder. The
platform companion of a role reached so is derived, not stored. Attaching there is named at
the platform; a level group is marked by the platform's grants, and joining or leaving one
is allowed to the admins of any of the person's containers without the held check of its
`${my workspaces}` policies, audited.
*Consequences.* One source of truth (the groups), and `explain` names both groups. A
policy at `${my workspaces}` is checked where it reaches when it is attached and when a
membership is made; a check that cannot know the containers holds it below every one.
A person whose only tie to an organisation is a membership group belongs to it.

**Bounds and the first tie (#1585).**
*Decision.* What a membership group holds at its own container is that container's bound:
it grants nothing, and it bounds the customer policies its members reach there through
`${my workspaces}` (built-in roles excepted), as a parent bounds a sub-policy. A first-party
account acting for no user may add someone who belongs to nothing yet to a membership group.
*Consequences.* "<W> workspace" holding "<W> access" is the intersection the ADR asked for:
a Member uses at W only what W offers, a Viewer only what the Viewer level and W's offer both
allow. No stored field, no new scope: the rule reads `membership_of` and the attachment's
scope. A grant to all of W's people (a shared graph) is attached to "<W> workspace" elsewhere
than at W (unscoped). Nexus makes a person's first membership itself, after authorizing it.

## Known limits and open questions

- **JetStream answers with fixed content where a module asks.** The server answers a module's
  JetStream requests on the reply subject the module chose, with no permission check, and a stream
  captures what lands on its subjects. With direct gets taken away, what a module can still aim that
  way has content it does not choose (a pub ack, an empty acknowledgement, a fetch from its own
  consumer): another topic's queue can still store a pub ack or an empty message, and bus messages
  are not authenticated. The JetStream API ignores such deliveries; a job host drops a trigger or
  cancel that is not sealed (`engine/AGENTS.md`). Proposed, not built: NATS accounts for modules.
- **Quotas.** `ABI_CLAIM_CHECKS` has no size limit beyond its seven-day age, and the overflow host's
  64 sessions and 1 GiB have no per-caller share: one module can fill either for everyone.
- **Revocation reads the wall clock twice.** A floor and an issue instant are two readings
  of a wall clock: the clock of the process that revoked, and the clock of the process that
  issued. Both directions have a result:
  - *Fails open.* If the clock steps back between a token's issue and a revocation, the
    token can outlive the revocation (for its ten minutes at most).
  - *Fails closed.* If the issuer's clock is behind the revoker's clock (skew between hosts,
    or a clock that steps back after a revocation), every fresh token for that principal is
    refused until the issuer's clock passes the floor. With skew between hosts, that is the
    size of the skew after each revocation.

  A monotonic issuer clock was rejected: after a step it would put instants ahead of the
  clock. Clamping `abi_iat_us` to the floor was rejected too: it is a push, and it opens
  the #872 hole again, as wide as the skew (#872).
- **Rolling upgrade past #872: an old engine's pushed token can outlive a new revocation.**
  Condition: engines from before #872 and after it share one IAM store. An old engine still
  pushes `iat` to `int(floor) + 1`, with no `abi_iat_us`, and a new `revoke_tokens` does not
  wait for that second. Example: bob is revoked at S+0.1; an old engine issues a token for
  bob at S+0.3 with `iat = S+1`; a new engine revokes bob at S+0.6. The token is not refused
  (`(S+1) * 1e6 > (S+0.6) * 1e6`) and lives its ten minutes. This is the same-principal hole
  #849 closed. It stays open for the length of the mixed deployment plus ten minutes (the
  last pushed token expires). In the other direction it fails closed: an old engine refuses
  a new token issued in the second of a revocation (see the #872 decision).
- **The `engine` broker login** may use every subject but `$SYS.>`: the API, Nexus and jobs run on it.
  It is not narrowed to the kernel subjects.
- **Per-object sharing** of single conversations or files beyond personal resources is the
  relationship-based (OpenFGA) question: placement and identity policies cover workspace-level
  access; sharing one object means a statement naming it.
- **Policy conditions** (`conditions`, reserved): IP ranges, time windows, MFA claims. Not needed yet.
- **Federation.** Every ABI server trusting the same IdP issuer is enough for login; cross-server
  service accounts are not designed.
- **No SCIM, no token introspection**: access tokens live ten minutes at most and suspension is
  immediate.
- Alternatives rejected: roles only (cannot say "an IdP group reads one graph and writes another",
  nor confine a module); OpenFGA now (heavier to run without Docker, a new model per service);
  resource-based policies (two evaluation paths, "what can X do" becomes expensive); the workspace
  from `CallContext.workspace_id` (any member could address another workspace); encoding the
  workspace in every data id (migrates all data); raw ids in names; regular expressions in patterns;
  HS256 with per-module secrets (each verifier would need every secret); IAM on the Document Service
  (circular).

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/iam -q
uv run pytest libs/naas-abi-core/naas_abi_core/engine/engine_configuration/EngineConfiguration_IAMService_test.py -q
IAM_TEST_POSTGRES_DSN='postgresql://localhost/test' uv run pytest libs/naas-abi-core/naas_abi_core/services/iam -q
```

PostgreSQL tests use `IAM_TEST_POSTGRES_DSN` (or `DOCUMENT_TEST_POSTGRES_DSN`),
create a random schema and drop it; without either they skip. NATS tests need
`nats-server` on `PATH` and skip otherwise.

## Adding a new adapter

A store: implement every `IAMStore` method, subclass `IAMStoreContract` with a
`store` fixture, run it against a real backend, then add it to
`IAMStoreConfiguration` and this guide. An authorizer: implement `check`,
`filter` and `explain` of `IAuthorizer`, keep `visible` and the prefix hints
meaningful, and wire it through `IAMFactory.authorizer_factory`.
