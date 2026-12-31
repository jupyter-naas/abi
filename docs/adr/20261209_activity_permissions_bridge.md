# Activity ↔ Permissions: every IAM action an ontology process type

- **Status:** Accepted (modelling, IRI scheme, levels and emission point agreed on
  2026-12-09; implemented in S3, whose in-process cost is below; the volume and the deployed
  path's cost are measured with the #1794 load)
- **Date:** 2026-12-09
- **Relates to:** epic #1862, S1 #1863. S2 #1864 (one correlation key, one actor naming), S3
  #1865 (logging at enforcement), S5 #1867 (coverage gate), S6 #1868 (its gaps), S7 #1869 (the
  UI). Performance budget: epic #1794, [20261207_activity_log_batches.md](20261207_activity_log_batches.md),
  [20261207_document_put_batch.md](20261207_document_put_batch.md).

## Context

Permissions and Activity describe the same operations with two vocabularies that share no key:

- **Permissions** grant IAM actions (`<service>:<Action>`): 227 actions in the engine's 18
  catalogs (IAM's own, 16 kernel services, `module`) and 219 in Nexus's `nexus` catalog.
- **Activity** records `abi:LogProcess` subclasses through the `EventService`: 48 classes in 12
  core services, each published by hand, plus `http.request` in the activity log.
- Nothing links them. `keyvalue:Set` ↔ `KeyValueSet` holds by naming only; reads are never
  events; `document`, `discovery`, `identity`, `iam`, `model_registry` and the Nexus domain
  publish no events; IAM enforcement sees every call and its decision and records none.

The epic wants every process on the platform recorded under a type the ontology knows, and that
type to be the action Permissions grants, checked in CI so the taxonomy and the code cannot drift.

## Decision

1. **An IAM action is a class, a BFO process type.**
   - `abi:ActionType` (`naas_abi_core/services/iam/ontologies/modules/ActionOntology.ttl`) is a
     subclass of BFO `process` (`BFO_0000015`). It is a class family of its own, in its own
     `modules/` file, beside IAM, which owns the actions; ABIOntology is untouched.
   - Every registered action is a subclass of it, named
     `abi:action/<service>/<Action>`, i.e. `<http://ontology.naas.ai/abi/action/keyvalue/Set>`.
     The service and action names are the catalog's, so the IRI is the policy name with `/` for
     `:`. Each class carries `rdfs:label` and `abi:iamAction` (the qualified name,
     `keyvalue:Set`), `abi:actionLevel` (`list`, `read`, `write`, `admin`), a generated
     `skos:definition` and the action's description as `rdfs:comment`.
   - Each time the action runs, that run is an instance of its class. The logged
     `abi:ActionPerformed` of S3 is typed with it (`rdf:type abi:ActionPerformed,
     <…/action/keyvalue/Set>`), so the logged process *is* the action's run.
   - An action is not an individual: a class lets each run be an instance, lets SPARQL group runs
     by action with `rdf:type`, and keeps the action classes in the T-box beside the event types.
   - No `abi:` term collided: `ActionType`, `realizesAction`, `iamAction`, `actionLevel`,
     `ActionOntology`, `EngineActionTypes`, `NexusActionTypes` and the `abi:action/` namespace
     were unused.

2. **`abi:realizesAction` is an `owl:AnnotationProperty`, from an event type to an action type.**
   - `kv:KeyValueSet abi:realizesAction <…/action/keyvalue/Set>, <…/action/keyvalue/SetIfNotExists> .`
     Meaning (its `skos:definition`): every instance of the event type is a run of one of the
     action types it names, a part of one, or the record of its failure. Several values are a
     disjunction.
   - `*Error` event types name every action whose failure they record (`KeyValueError`: the four
     key-value mutations; `TripleStoreError`: the ten triple-store operations that publish it,
     the failed reads `Query`, `QueryStream`, `QueryView` and `Export` included).
   - Why an annotation:
     - **An object property between classes** would need OWL 2 punning: the classes become
       unrelated individuals for a reasoner, and the T-box and A-box mix. Rejected.
     - **An `owl:someValuesFrom` restriction** (`E ⊑ ∃realizesAction.A`) needs an
       instance-level relation to a *second* individual, while the logged process is the run
       itself (decision 1). And an event type that realizes one of several actions would need
       `owl:unionOf` lists (separate restrictions would say it realizes all of them at once),
       which SPARQL reaches only through `rdf:rest*/rdf:first`. Subclassing (`E ⊑ A1 ⊔ A2`) is
       false for the `*Error` types and the parts of a run (agent steps), which are not runs of
       the action. Rejected.
     - **An annotation** is legal OWL 2 DL on a class with an IRI value, asserts nothing a
       reasoner could get wrong, is one triple per link, and is queried in both directions with
       one triple pattern. The event ontologies need not import the 446 action classes: an
       annotation value is just an IRI. Its cost: a reasoner draws nothing from it, so the
       links are kept true by tests (point 4) and the S5 gate, not by inference.
   - A precise axiom (`E ⊑ A1 ⊔ A2`) can be added later for the event types that are whole
     runs, without changing the annotation.

3. **The reverse link is in code: `ActionSpec.events`.**
   - An optional tuple of `LogProcess` class IRIs, written in each catalog
     (`event_types(EVENTS, "KeyValueSet", "KeyValueError")`). In the catalog format as `events`
     (left out when empty, so what a module manifest hashes does not change), in the stored
     form, and on the wire (`ActionSpec.events`, field 9 of `iam.v1`). Validation refuses an
     event that is not an IRI.
   - IAM keeps the highest version and replaces a same version, so no catalog version is bumped:
     the stored catalogs get their events at the next registration.

4. **The action types are generated from the catalogs and committed; tests keep them true.**
   - `naas_abi_core.services.iam.action_types` renders the catalogs into Turtle, sorted, so the
     file is stable. `python -m naas_abi_core.services.iam.action_types` writes
     `ontologies/modules/EngineActionTypes.ttl` (IAM's own and the kernel catalogs: 227
     classes); `python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_types` writes
     Nexus's `services/iam/ontologies/modules/NexusActionTypes.ttl` (219 classes). Both take
     `--check`.
   - `action_types_test.py` (core and Nexus) fails when a committed file differs from its
     catalogs, so CI catches a new or renamed action that was not regenerated.
   - The core test also loads `ActionOntology.ttl`, the engine file and every
     `*EventOntology.ttl` into one graph, and proves both directions in SPARQL: for every
     registered action, the event types that name it are exactly its `ActionSpec.events`; for
     every `LogProcess` class, the actions it names are exactly those whose `events` list it. It
     lists the event types that realize no action yet (point 6).
   - Rejected: generating the classes at start-up. A committed file is reviewed in the pull
     request that changes a catalog, diffs readably, and is what CI can check.
   - A module's `iam_catalog.yaml`: none is in this repository. The renderer takes any catalog,
     so a module can commit its own file beside its ontologies; the module tooling may do it
     (follow-up).
   - No Python is generated from the action-type files: they are a taxonomy, and S3 instantiates
     `abi:ActionPerformed` typed by IRI. `ActionOntology.py` is generated by onto2py as usual.

5. **The links of the 48 kernel event types** (44 linked, 4 not yet):

   | Event types | Realize |
   |---|---|
   | `CacheSet` / `CacheDeleted` / `CacheError` | `cache:Set`, `SetIfAbsent` / `Delete` / all three |
   | `KeyValueSet` / `KeyValueDeleted` / `KeyValueError` | `keyvalue:Set`, `SetIfNotExists` / `Delete`, `DeleteIfValueMatches` / all four |
   | `SecretSet` / `SecretRemoved` / `SecretError` | `secret:Set` / `Remove` / both |
   | `ObjectPut` / `ObjectDeleted` | `object_storage:PutObject`, `PutObjectStream` / `DeleteObject` |
   | `EmailSent`, `EmailError` | `email:Send` |
   | `WorkspaceProvisioned`, `WorkspaceProvisionFailed` / `Started` / `Stopped` / `Deleted` / `AccessGranted` | `coding_environment:Provision` / `Start` / `Stop` / `Delete` / `GetAccess` |
   | `ProposalOpened` / `ReviewSubmitted` / `ProposalMerged`, `ProposalMergeBlocked` | `source_control:CreateProposal` / `SubmitReview` / `Merge` |
   | `TriplesInserted`, `TriplesRemoved`, `GraphCreated`, `GraphCleared`, `GraphDropped`, `SchemaLoaded` | `triple_store:Insert`, `Remove`, `CreateGraph`, `ClearGraph`, `DropGraph`, `LoadSchema` |
   | `TripleStoreError` | those six, and the failed reads `Query`, `QueryStream`, `QueryView`, `Export` |
   | `CollectionEnsured`, `CollectionDeleted`, `DocumentsAdded`, `DocumentUpdated`, `DocumentsDeleted` | `vector_store:CreateCollection`, `DeleteCollection`, `StoreVectors`, `UpdateVector`, `DeleteVectors` |
   | `VectorStoreError` | those five |
   | `DatasetCatalogPressure` | `dataset:InlinedRowCount` (the check counts with it, then records the pressure) |
   | The 7 agent event types | `module:UseAgent` and `discovery:InvokeAgent` (they are parts of an agent's run, started either way) |
   | `BusMessagePublished`, `BusMessageEnqueued`, `BusError` | none: the bus has no catalog (an internal transport, not enforced) |
   | `SchemaRemoved` | none: no action guards `TripleStoreService.remove_schema` |

   The four unlinked ones, and the Nexus actions and identity events, are for the gate (S5) and
   its gaps (S6).

6. **What is logged at enforcement (S3 implements it).**
   - **`abi:ActionPerformed`**: every successful `write` and `admin` action, typed with its action
     class (decision 1).
   - **`abi:ActionDenied`**: every denial, reads included. A denial is an enforcement that
     refuses the call (the guard raises `PermissionDeniedError`, or answers not found to hide
     the resource). A permission probe (`allowed`, `decide`, `explain`) and the items a listing
     filters out are not denials. A denied action did not run, so an `ActionDenied` is IAM's
     refusal, a process of its own: it is **not** typed with the action class, and names the
     action it refused (its qualified name and class IRI as data).
   - **Allowed reads and lists are not logged as actions.** They stay in Requests
     (`http.request` in the activity log).
   - **Not logged**: the log's own writes, `event:Append` and `activity_log:Record`, which would
     log themselves without end.
   - Each record carries the S2 correlation key (`trace_id`) and actor naming, so an
     `ActionPerformed` joins its request in Requests and the service's own event (`KeyValueSet`)
     of the same run.

7. **Where it is emitted: at IAM enforcement (S3 implements it).**
   - The enforcement points: `ResourceGuard` (`enforcement.py`, data services), `ServiceGuard`
     (`guard.py`, runtime services), `IAMService.require_declared` (a module's own actions,
     `Module.require_action`) and Nexus's `authz`. They know the action, the resource, the
     principal and the decision.
   - A denial is recorded where the guard refuses. A performed action is recorded once the call
     it authorized has returned without error: the guard notes the allowed `write` and `admin`
     actions in the call's context, and the call's boundary (the NATS dispatch, the HTTP
     middleware, an in-process call's guard scope) records them on success.
   - **Batched** like the activity log: a per-process queue sent by a flusher in one call and one
     transaction per batch (`record_many`, `put_batch`), never on the request's path, within the
     #1794 budget.

## Consequences

- **Volume** (estimate, to measure in S3 with a counter at the emission point before enabling it):
  - Reads are most of the traffic and are not logged. Writes and admin actions are about a tenth
    of the requests, and a write request enforces a few write actions (Nexus's, then the kernel
    services it calls), say three.
  - At the 150-user load of #1794 (about 100 requests/s with four API workers), that is about
    30 `ActionPerformed`/s at peak and under 1 `ActionDenied`/s in normal use: about a third of
    the `http.request` volume the activity log already carries, and far below what a batch store
    takes (about 2,000 events/s over NATS since `put_batch`).
  - In a day, about 1,000 actions per active user (a few hundred writes, three actions each):
    about 150,000 records for 150 users, some 100 MB at under 1 KB each. Retention is S3's to set.
  - The largest unknown is the engine's own writes (cache fills, schema loads at boot): S3 measures
    them first and may leave the engine's cache fills out if they dominate (to confirm then).
- **Maintenance:**
  - A new or renamed action needs its file regenerated; the failing test says how.
  - A new event type needs `abi:realizesAction` in its ontology and the action's `events` in
    its catalog; the core test fails until both agree.
- **Compatibility:** the proto field is new (9); an older reader ignores it. A catalog registered
  by an older client has no events until it is registered again.
- **In the triple store (S3):** the core services' ontologies (every
  `services/*/ontologies/modules/*.ttl`: `EventOntology`, the `*EventOntology` files,
  `ActionOntology`, `EngineActionTypes`, `ActionEventOntology`) are loaded into the live schema
  graph at start, before the modules' own (`EngineOntologyLoader.core_ontologies`); Nexus's
  `NexusActionTypes` is one of the `naas_abi` module's ontologies. Loading is idempotent: the
  store's `load_schema` skips a file whose content it already holds, and a path listed twice is
  loaded once.
- **Event ontologies:** each linked one imports `abi:ActionOntology` directly. The coding
  environment and source control ones gained the `owl:Ontology` header they lacked. Their
  generated Python is unchanged (onto2py ignores class annotations).

## Implementation (S3, #1865)

- **Records.** `ActionEventOntology` (`services/iam/ontologies/modules/`) declares
  `abi:ActionPerformed` and `abi:ActionDenied` (`abi:LogProcess`), with the action as data
  (`actionName`, `actionClass`, `accessLevel`), the resource, the outcome (`performed`, `denied`,
  `not_found`), IAM's reason, the deciding statement (`policyId`, `statementIndex`,
  `statementSid`, `decidedBy`, `policyScope`), the principal and the actor (S2's naming), the
  trace, and `durationMs` (the call's, or the refusal's decision). IAM's `Decision` now carries
  its deciding statement (proto `iam.v1.Decision.statement`, field 4, new), so a refusal names
  the policy that refused it in every process.
- **Emission** (`services/iam/action_log.py`). `IIAMService.require` and `require_declared`,
  the guards' own refusals (`guard.py`, `enforcement.py`: an unknown or mismatched container, a
  lost placement race) and Nexus's `authz.require`/`require_scope` call `action_log.allowed` or
  `action_log.denied`. An allowed action is noted in the call's `action_scope` (a context
  variable), recorded once per action and resource when the scope closes without error, merged
  into an enclosing scope when nested, and recorded at once when no boundary is open (an
  in-process call, a streamed transfer). Boundaries: the NATS dispatch
  (`DomainRPCDispatcher.call`) and Nexus's `ActionScopeMiddleware` (one per HTTP request; a
  status of 400 or more drops what it noted). The engine's own service account is skipped by
  default (its bookkeeping: cache fills, schema loads), which answers the volume unknown above.
- **Batching.** A `Batcher` (`utils/Batcher.py`, the activity log's, moved to core) per process
  takes the records off the call; its flusher builds the events and sends a batch with
  `EventService.publish_many`: one `append_many` (one transaction, one NATS request from a client
  process: `abi.svc.event.v1.append_many`). The flusher runs as the engine's service account;
  `event:Append` covers both subjects.
- **Configuration** (`services.iam.action_log`): `enabled`, `levels` (default `[write, admin]`),
  `denials` (default true), `read_sample_rate` (0 to 1, default 0), `skip_service_accounts`
  (default `[engine]`), `max_batch`, `interval_seconds`, `max_queue`. A full queue drops the
  oldest records with a warning, never blocks the call.
- **Heartbeats are not recorded** (`ActionSpec.heartbeat`, set on `discovery:Renew`): a lease
  renewal every few seconds per module instance made 99.7 % of `ActionPerformed`, about 22 a
  second on an idle stack (~1.9 M a day, ~13 M rows over the log's 7-day retention). IAM still
  checks each one and records its refusals (`ActionDenied`); `ModuleRegistered` and
  `ModuleUnregistered` record the membership.
- **Cost** (in process, `python -m naas_abi_core.services.iam.action_log_benchmark`): a few
  microseconds added on the call for a recorded write or a refusal (a `require` costs some 13 to
  35 µs), and about 40 µs of the flusher's CPU per record, off the call, in batches. The
  deployed path (HTTPS → API → NATS → engine) is measured with the #1794 load before the epic
  merges.
- **The Events inspector** heads an action record with its action, outcome and policy, and
  shows a refusal as an error.

## Implementation (S4, #1866): IAM and system administration changes in the event log

Decided on 2026-12-09 (#1866): migrate the history rather than dual-write, keep the
fail-closed guarantee, and let Access › Audit read the event log.

- **Types.** One `abi:LogProcess` type per kind of change, each a subclass of
  `abi:AdminChange`, which carries what a record holds:
  `abi:operation` (the page's name for it: `attach_policy`, `workspace-offer.files`,
  `trigger`…), `abi:phase` (`requested`, then `succeeded` or `failed`), `abi:targetService`,
  `abi:resourceId`, `abi:detail`, `abi:errorType`, `abi:via` and, for a copied row,
  `abi:auditLogId`. The administrator is the event's `actor_id` (S2). `abi:AdminChange`
  itself realizes no action and types no new change: it is the "Other change" of a row
  copied from `audit_logs` whose operation no type names (see the copy below).

  | Type | Defined in | Operations | Realizes |
  |---|---|---|---|
  | `abi:iam/PolicyChange` | core `IAMChangeEventOntology` | `create_policy`, `update_policy`, `delete_policy`, `feature-access.*`, `workspace-offer.*`, `access-levels.*` | `iam:CreatePolicy`, `UpdatePolicy`, `DeletePolicy` |
  | `abi:iam/PolicyAttachmentChange` | core | `attach_policy`, `detach_policy` | `iam:AttachPolicy`, `DetachPolicy` |
  | `abi:iam/GroupChange` | core | `create_group`, `update_group`, `delete_group`, `ensure_capability` | `iam:CreateGroup`, `UpdateGroup`, `DeleteGroup` |
  | `abi:iam/GroupMembershipChange` | core | `add_group_member`, `remove_group_member`, `map_idp_group`, `unmap_idp_group`; the joins and leaves made for someone (`memberships`) | `iam:AddGroupMember`, `RemoveGroupMember`, `MapIdpGroup`, `UnmapIdpGroup` |
  | `abi:iam/ServiceAccountChange` | core | `create_service_account`, `create_key`, `rotate_key`, `revoke_key` | `iam:CreateServiceAccount`, `CreateKey`, `RevokeKey` |
  | `abi:iam/PrincipalChange` | core | `suspend_principal`, `resume_principal`, `delete_principal` | `iam:SuspendPrincipal`, `ResumePrincipal`, `DeletePrincipal` |
  | `abi:iam/ManifestApproval` | core | `approve_manifest`, `reject_manifest` | `iam:ApproveManifest`, `RejectManifest` |
  | `abi:iam/ViewAsSession` | core | `view_as_start`, `view_as_stop`, `view_as_open_app` | `iam:ViewAs` |
  | `abi:iam/AccountChange` | Nexus `accounts/ontologies/modules/AccountEventOntology` | `invite_user`, `rename_user`, `grant_platform_admin`, `revoke_platform_admin`, `suspend_user`, `resume_user`, `delete_user` | `nexus:InviteUser`, `UpdateUser`, `SuspendUser`, `ResumeUser`, `DeleteUser` |
  | `abi:sysadmin/ResourceChange` | Nexus `sysadmin/ontologies/modules/SysadminEventOntology` | `create`, `replace`, `delete` (kernel service data) | `nexus:ManageSystem` |
  | `abi:sysadmin/ResourceReveal` | Nexus | `reveal` | `nexus:ManageSystem` |
  | `abi:sysadmin/JobChange` | Nexus | `trigger`, `cancel`, `pause`, `resume` (service `jobs`) | `nexus:ManageSystem` |
  | `abi:sysadmin/AgentRunChange` | Nexus | `cancel` (service `agents`) | `nexus:ManageSystem` |
  | `abi:AdminChange` ("Other change") | core | an earlier release's operation no type names, copied from `audit_logs` only | none |

  - A type that realizes a core action is core's (the core test proves both directions over
    the core files only); one that realizes a `nexus` action is Nexus's. The actions name
    them back in `ActionSpec.events` (`iam_catalog.py`; the `nexus` catalog's `users.py`
    and `platform.py`, through the DSL's new `events`). No catalog version moves (point 3).
  - The IRIs put the IAM changes under the `iam` service and the System app's under
    `sysadmin` in Activity's Service facet, by the existing rule (first segment), with no
    `SERVICE_OF_TYPE` entry. `abi:AdminChange` has no service segment: its copied records
    fall under `platform`; it is one of the registered types Activity lists.
  - The tests: core's `action_types_test` now counts every `LogProcess` transitively (59,
    52 linked; `AdminChange` is the one that realizes none); Nexus's `action_types_test` proves both
    directions for the `nexus` catalog and its own event ontologies
    (`nexus_event_ontology_files`), and that the module loads them into the schema
    (`naas_abi.NEXUS_EVENT_ONTOLOGY_FILES`). Both `--check` commands are unchanged: the
    rendered action types do not carry `events`.
- **Writing: synchronous and fail-closed.** The domain keeps its port (`AdminAuditLog`,
  `run_audited`: `requested` before the call, then the outcome); its adapter is now
  `EventAdminAuditLog` (`sysadmin/adapters/secondary/event_audit_log.py`) instead of the
  SQL one. `record` publishes the event with `EventService.publish` on the call's path, as
  Nexus's `api` account (an administrator may not hold `event:Append`), never through
  S3's batch. It raises `AuditUnavailable` (the change is refused, 503) when there is no
  event log, when the operation maps to no type (`event_class`; a test reads every audited
  call in the code and maps it), or when the store refuses. A failed outcome record is only
  logged, as before (the change has run and its request is on record). The joins and
  leaves made for someone (`audit_group_change`) are recorded the same way after the
  change, never failing it, as before.
- **Reading.** `history` reads, in one query (`$type` IN, plus the service and resource
  filters), its prefix's types and the other changes, or the `types` asked among every
  administration change type (`audit_types`), newest first by time (a copied row came in
  after newer ones), and names the administrators from Nexus's users. The System app's
  histories (Data, Jobs, Agents) read the `sysadmin` types. Access › Audit reads both
  families, as `audit_logs` held them both: the IAM types, the `sysadmin` types, then
  `abi:AdminChange` named "Other change" (`audit_types`, `audit_labels`), of every service.
  `GET /api/iam-admin/audit` keeps its gate (`require_superadmin`), gains `type` (one of
  those types; any other is a 422) and answers each item's `type` and `service` and the
  `types` to choose from, with their names; the page shows a Type and a Service column and
  a type filter. Making Audit a saved view of Activity is #1875.
- **The history: copied once** (`audit_logs_migration.py`, `audit_events_v1`). At start, one
  API process (`run_claimed("audit_history.copy")`) copies the rows `iam.*`, `sysadmin.*`
  and `group_member_added` / `group_member_removed` of `audit_logs` into the event log as
  their types, with their time, administrator, phase (from `details`, else `success`),
  error, detail and `via`. Each event's id is the row's (`abi:audit_logs/<row id>`) and the
  row id is kept: a copy interrupted half way skips what it already copied. An operation
  no type names any more is not guessed: the row becomes an `abi:AdminChange` ("Other
  change"), its operation (`put_set`), service and detail kept as data, and is counted in
  the report (`other`, by `iam.<operation>` / `sysadmin.<operation>`); Access › Audit lists
  it. Once done it is recorded in `iam_migrations` with its report, like
  the other one-time moves; without an event log it waits for a later start.
- **`audit_logs`** stays, read only for the administration changes: nothing writes them
  there any more. Sign-ins, sign-outs and token revocations still go there
  (`services/audit.py`); the table is dropped in a later release once they have a home.
- **Consequences.** A deployment without an event service can no longer make an
  administration change (every one is refused, as when the table was unreachable).
  The records are rare (a few per administrator action), so the synchronous append costs
  one event-log write per phase on an administrator's request.

## Implementation (#1875, S5 of #1870): Access › Audit is Activity's Events view of the changes

- **One page implementation.** Access › Audit (`/settings/access/audit`, same gate) renders
  Activity's Events database (`ActivityDashboard`, `eventsOnly`) at scope `audit`: the same
  bar, Table / List / Graph views, facets, inspector and Live, with no tabs and no header of
  its own (its Live goes to the Access header, beside Refresh). Its views are saved apart
  (`nexus.activity.events.views.v1.audit`) and start as an audit's table, newest first by
  time (time, type, actor, service, changed service, operation, resource, outcome), with a
  list by service. The former table page and its client (`IamAdminApi.audit`) are removed.
- **Restricted on the server.** The page reads `/api/admin/audit/events/{types,summary,recent,stream}`,
  the Activity routes with a scope (`event_log/scope.py`, `EventScope`): every read is
  AND-ed with `$type IN audit_types()` (a type or filter the browser asks only narrows
  within it, an `event_class` outside it reads nothing), and the types list only those
  types, named by `audit_labels()` ("Other change"). The routes keep the audit's gate
  (`require_superadmin`); nothing widens who reads the changes.
- `GET /api/iam-admin/audit` stays for API clients; no page reads it any more.

## Implementation (S5, #1867): the coverage gate

- **The rules** (core, `services/iam/action_coverage.py`, `coverage()`), over a set of
  catalogs and a graph of event ontologies:
  - every `write` and `admin` action names a domain event type in `ActionSpec.events`, or
    is exempt with a reason. S3's `abi:ActionPerformed` and `abi:ActionDenied` do not count
    (`GENERIC_RECORDS`): they record every action, so counting them would empty the gate;
  - every `abi:LogProcess` class (its subclasses' subclasses included) and every event type
    published from code only declares `abi:realizesAction`, every value a registered
    action, or is exempt with a reason;
  - an action naming an event type that no loaded ontology defines is a gap;
  - an exemption is stale, so a gap, when it names no registered write or admin action, no
    known event type, or something covered or linked now; an empty reason is a gap.
- **What it reads** (naas_abi, Nexus's `services/iam/action_coverage.py`): only naas_abi
  reaches every catalog. The catalogs: the engine's 18 (`engine_catalogs`), `nexus`, and
  the `iam_catalog.yaml` the modules of the installed `naas_abi` and `naas_abi_marketplace`
  packages declare (`find_module_catalogs`, none today), each with the
  `ontologies/**/*EventOntology.ttl` beside it. The event types: the `*EventOntology.ttl`
  of the kernel services, of Nexus's services and of those modules, plus the types Nexus
  publishes from code with no `abi:LogProcess` class in an event ontology
  (`published_event_types`): the 18 identity and access events (`identity_events`,
  `nexus:IdentityAndAccessProcess` subclasses of NexusPlatformOntology, typed
  `abi:Process` there) and the tracker's `AnalyticsEventRecorded`. A new code-only event
  type is added to that list (the gate cannot find a Python class nobody imports).
- **The exemptions: one YAML registry**, Nexus's
  `services/iam/action_coverage_exemptions.yaml`: actions by service (`<Action>: <reason>`),
  event types by `abi:` / `nexus:` name (`<type>: <reason>`), sorted (a test keeps them so),
  a duplicate key refused. Chosen over an `exempt_reason` on `ActionSpec` because:
  - event types need exemptions too, and they live in Turtle: a field on `ActionSpec`
    would cover half the gate and put the other half elsewhere;
  - an exemption is a review decision about coverage, not a property of the action: on
    `ActionSpec` it would travel in the catalog format, on the wire and in what a module
    manifest hashes;
  - one file, one line per entry with its reason, reads in one diff.
  The list of unlinked event types in core's `action_types_test` (and its 59 / 52 counts)
  is removed: the registry is the one place.
- **The reasons.** Every reason starting `S6 #1868:` is a gap #1868 closes (a domain event,
  a link, or a lasting reason instead): #1868's work list is exactly those entries. The
  others are lasting: the log's own writes (`event:Append`, `activity_log:Record`, decision
  6) and its cursor (`event:SetCursor`); service lifecycle (`vector_store:Initialize`,
  `Close`, `activity_log:Shutdown`); deprecated actions that authorize nothing (six of
  `nexus`); S3's generic records, S4's "Other change", the bus (no catalog) and the
  frontend tracker's analytics (no action authorizes it). Sixteen **reads levelled
  `admin`** (`cache:Describe`, `coding_environment:ListAllEnvironments` and fourteen
  `nexus` `Get…`, `List…`, `Preview…`, `Read…Analytics`) are exempt as changing nothing and
  flagged in their reason; their level is not changed here (it decides who holds them).
- **Today** (`python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_coverage`):
  251 write and admin actions checked (117 of the engine, 134 of `nexus`), 62 covered by a
  domain event, 189 exempt (161 tagged S6, 28 lasting); 83 event types checked (64
  `abi:LogProcess` classes, 19 published from code), 57 linked, 26 exempt (19 tagged S6,
  7 lasting).
- **No link added in S5.** Within S4's rule (a type realizing a core action is core's,
  one realizing a `nexus` action is Nexus's), no existing event type records an uncovered
  action. The candidates need a decision first and are #1868's: the 18 identity
  events (their Turtle classes are `abi:Process`, outside the event ontologies), and the
  `nexus` actions whose call records a core event type (`iam/PolicyChange` for the offer
  and feature-access edits, `ObjectPut`, `CollectionEnsured`…).
- **CI.** No workflow ran the action-type tests before. `pull_request.yml` gains the job
  `iam-activity-coverage` (every pull request into `main`): both `--check` commands, core's
  `action_types_test` and `action_coverage_test`, Nexus's `action_types_test` and
  `action_coverage_test` (the gate), then the report.

## Implementation (S6 #1868, core services): the kernel services' domain events

Decided on 2026-12-09 (#1868): a domain event where it carries value, a permanent reason
where the change is internal bookkeeping. Each type is an `abi:LogProcess` subclass in its
service's `*EventOntology.ttl`, names the actions it realizes (`abi:realizesAction`), is
named back in their `ActionSpec.events`, and is published with `EventService.emit` (S2's
actor and trace, appended as the engine, never failing the change) once the change succeeded.
Payloads hold names, ids, counts and outcomes: never rows, document bodies, file contents,
comment bodies, tokens or emails.

| Service | Event types (new) | Realize |
|---|---|---|
| dataset | `DatasetCreated`, `DatasetWritten` (mode, row count, snapshot, streamed), `DatasetDropped`, `DatasetMaintained` (flush or compact), `DatasetError` (the exception's class only) | `Create`; `Write`, `WriteStream`; `Drop`; `Flush`, `Compact`; all six |
| document | `CollectionEnsured`, `CollectionDropped`, `DocumentsPut`, `DocumentsDeleted`, `DocumentStoreError` | `EnsureCollection`, `DropCollection`, `Put`, `Delete`; all four |
| discovery | `ModuleRegistered` (a new instance only), `ModuleUnregistered` (cause `unregistered` or `evicted`), `JobRunChange` (operation `trigger`, `schedule`, `cancel`; written by the engine's broker control) | `Register`; `Unregister`, `Evict`; `TriggerJob`, `ScheduleJob`, `CancelJobRun` |
| agent | `AgentRunCancelled` | `discovery:CancelAgentRun` |
| module | `RunStarted` (`ModuleRunEventOntology`, under discovery: kind, module scope, run id; when a job host accepts a run) | `module:RunWorkflow`, `RunPipeline`, `RunJob` |
| source_control | `RepoChange`, `BranchChange`, `FilesCommitted` (a count, no content), `CommentAdded` (no body), `GitTokenMinted` (never the token) | `EnsureRepo`, `DeleteRepo`, `AddCollaborator`, `RemoveCollaborator`, `SetBranchProtection`; `CreateBranch`, `DeleteBranch`; `UpsertFile`, `UpsertFiles`; `AddComment`; `MintGitToken` |
| email | `EmailDeleted` | `DeleteSent` |
| triple_store | (`SchemaRemoved`, `TripleStoreError` linked) | `RemoveSchema`, a new admin action that now guards `remove_schema` |
| identity | `identity:SignIn`, real sign-ins only: an interactive sign-in (a code exchanged, the built-in login's email code included), succeeded, failed (with its OAuth or token-check code) or refused to a suspended/deleted user, and a refresh refused to such a user (provider, subject, IAM user, method `code`/`refresh`, outcome, reason). A token verification, IAM's token exchange and a successful refresh record nothing: the volume follows sign-ins, not requests | `Authenticate`, `SignIn` |
| iam | `TokenRevocation`, `ManifestSubmitted` (`IAMEventOntology`); `PrincipalChange` gains `create_user`, `update_user`, `link_user`, published by IAM itself | `RevokeTokens`; `SubmitManifest`; `CreateUser`, `LinkUser` |

- **No loop.** The activity log and the engine's agent memory are stored through the
  document service in the core's sealed namespaces (`naas_abi_core.*`): the document
  service publishes nothing for them. The event log is never stored through it.
- **Services that are not a `ServiceBase`** (discovery, the broker control, the job host,
  IAM, identity) take an emitter (`emit`); IAM and identity, loaded before the event log,
  fall back to the process's event service (`engine.context`).
- **Permanent exemptions** (the registry's reasons): `dataset:QueryUnchecked` (engine-only
  maintenance SQL), `discovery:Renew` (heartbeat), `coding_environment:EnsureUser` and
  `source_control:EnsureUser` (idempotent provisioning), `triple_store:HandleViewEvent`
  (view maintenance), `identity:ProvisionUser`, `UpdateProvisionedUser`,
  `DeleteProvisionedUser` (called as api inside an audited `AccountChange`), and
  `iam:ExchangeToken` (per request), `ClaimPendingGrants`, `PutPlacement`,
  `DeletePlacement`, `PutScope`, `DeleteScope`, `RewriteNames`, `RegisterCatalog`.
- **The gate** after the core half: 252 write and admin actions (`RemoveSchema` added),
  100 covered, 152 exempt (108 tagged S6, all `nexus`, and 44 lasting); 107 event types, 82
  linked, 25 exempt (the 18 Nexus identity events tagged S6, 7 lasting); 0 gaps. No core
  entry is tagged S6 any more; the Nexus half closes the rest.

## Implementation (S6, #1868): Nexus's write actions name their events

- **The identity events get their classes.** `identity_events/ontologies/modules/
  IdentityEventOntology.ttl` makes each of the 18 `nexus:` identity and access events an
  `abi:LogProcess` and links it to the actions whose call commits it (`CreateUser` ←
  `InviteUser`, `InviteOrganizationMember`, `InviteWorkspaceMember`; `DeleteWorkspace` ←
  `DeleteWorkspace`, `DeleteOrganizationWorkspace`; `ConfigureWorkspaceAgent` ← the agent
  actions and `CreateWorkspace`…). They leave `published_event_types`, which keeps the
  tracker's `AnalyticsEventRecorded` only. Five are exempt as never published:
  `AddUserToWorkspace`, `ChangeWorkspaceMemberRole` and `ChangeOrganizationMemberRole` (the
  memberships are IAM's since #1583, recorded as `iam/GroupMembershipChange`),
  `ConfigureOrganizationRoleFeatures` (IAM policies now) and `ConfigureWorkspaceApp` (boot
  seed only).
- **Every route behind a linked event writes through the ORM.** The accounts' rename,
  platform role and deletion were bulk statements the capture cannot see: they are ORM
  writes now, and a row retired (`deleted_at` set) is a `DeleteUser`, not an `UpdateUser`.
  Bulk writes left, none behind a linked action: the organization lock (a no-op on each
  organization deletion), the undo of a failed invitation and an account's activation
  (`people`), the sign-in writes (`oidc`), the feature overrides' text SQL, and the
  database's `ON DELETE CASCADE` of a workspace's agent and app rows. All moved to the
  ORM by #1956 (below).
- **Personal values stay out of the log.** As for a user and an agent, an identity event
  of an organization names its changed contact and address fields (`contact_email`,
  `website`, `address_line1`, `address_line2`, `postal_code`, `city`, `country`) and of a
  member's organization profile (`name`, `avatar`, `organization_name`, `service_line`,
  `country`, `interest`, `job_title`, `bio`) but never logs their values in
  `changes_json`.
- **(B) A Nexus action names the engine event its call records.** S4's rule (a type
  realizing a core action is core's) is relaxed for links only: a `nexus` action whose call
  goes through a kernel service names that service's event, and the link lives on Nexus's
  side, in `iam/ontologies/modules/NexusActionEventOntology.ttl` (triples only, no class):
  `ObjectPut` / `ObjectDeleted` ← the file actions, `CollectionEnsured`,
  `CollectionDeleted`, `DocumentsDeleted` ← the vector actions, `iam/PolicyChange` ←
  `AssignOntology`, `UpdateMapsAccess`, `UpdateResourceAccess`, and
  `iam/GroupMembershipChange` ← the six member actions. The core test still proves its own
  links over the core files; Nexus's test proves an event a `nexus` action names is defined
  by Nexus or the engine, both ways.
- **New types, all `abi:AdminChange` recorded first through `run_audited` (fail closed: no
  record, 503, nothing changed)** through `services/audit.audited_change`:

  | Type | Defined in | Operations | Realizes |
  |---|---|---|---|
  | `abi:settings/ConfigurationChange` | Nexus `settings/ontologies/modules/SettingsEventOntology` | `create_secret`, `update_secret`, `delete_secret`, `import_secrets`, `create_server`, `update_server`, `delete_server`, `create_abi_server`, `update_abi_server`, `delete_abi_server`, `update_provider_model`, `set_default_repo` | the matching `nexus` actions |
  | `abi:organization/DomainChange` | Nexus `organizations/ontologies/modules/OrganizationEventOntology` | `add_domain`, `verify_domain`, `update_domain`, `remove_domain` | `nexus:Add`, `Verify`, `Update`, `RemoveOrganizationDomain` |

  They are audit types (prefixes `settings.` and `organization.`), so Access › Audit lists
  them. A record names the field changed, never a secret's value or a key.
- **A project sent for review** is an `abi:apps/AppProjectSubmitted` (`abi:LogProcess`,
  `apps/ontologies/modules/AppProjectEventOntology`): the branch, target path, commit and
  review link, emitted once the branch is open (best effort: the review branch is never
  undone for a lost record), through the service's `AppSubmissionLogPort`.
- **Lasting exemptions.** Content authoring (38: what a member writes in the workspace,
  its record is the content itself, `ActionPerformed` records each run); high volume (4:
  chat messages, model calls, files read into a conversation, skills marked used);
  ephemeral (6: caches refreshed, presence, a project runtime started or evaluated);
  deprecated (5 more: the app actions, `UpdateRoleFeatures`, `UpdateWorkflow`);
  `SetSearchScope` gone (410); `UpdateBilling` not implemented (501: its type comes with
  billing); `SetVectorCollectionModel` (the collection's model, a property the vector store
  keeps with the collection).
- **Today**, with the core half (both halves of #1868): 252 actions checked, 152 covered,
  100 exempt; 110 event types checked, 98 linked, 12 exempt. No reason is tagged S6 any
  more: every exemption left is a lasting one. Gaps: 0.

## Implementation (S7, #1869): the bridge in the pages

- **Access › Core Services and Modules show what each action emits.** One read per page,
  `GET /api/admin/events/emits?service=…` (`event_log/bridge.py`, `emits`): the actions of
  the page's services with the event types their catalogs name (`ActionSpec.events`), read
  from the catalogs only. The chips carry no count: counting means a `GROUP BY` over every
  stored event (0.6 s at 2.1 M events, growing with the log), too costly for each opening of
  an Access page; Activity › Types has the counts. Core Services lists each action, unfolded
  under its level, with its types as chips (`ActionEmitsChips`, the kit's `Badge`); Modules
  shows, in each kind's row, the action an offer grants (`module:UseAgent`, `RunWorkflow`…)
  and its types. Each chip opens Activity narrowed to the type
  (`/settings/activity?view=events&type=<IRI>`). An action with none says why: an allowed
  read is not recorded; a write or admin action is recorded as `ActionPerformed` only.
- **Activity's inspector shows what authorized an event.** `GET
  /api/admin/events/authorization?trace_id=&span_id=&event_type=&at=` (and
  `/api/admin/audit/events/authorization`, for an administration change only) reads IAM's
  records of the event's trace in one query (`$type IN (ActionPerformed, ActionDenied)`, the
  trace, an hour either side of the event, at most 200) and ranks them: an action the event's
  type realizes first (`match: action`), then one of its span (`span`), then the rest of the
  call (`trace`). The Fields tab opens on "Authorized by" (or "In the same call" when no record
  names its action): the action, the decision, the policy and statement that matched, linked
  to the policy's page (`/settings/access/policies/<id>`) and to the Simulator filled with the
  principal, action and resource (`/settings/access/simulator?principal=&action=&resource=`,
  which the Simulator now reads; the question is asked when submitted). An action record
  answers from its own fields. Without a record (an allowed read, the engine's account, a
  record sampled out, an event older than S3) or without a trace, it says so.
- **Who sees it.** The routes keep Activity's gate (`require_superadmin`): the counts and the
  records are the platform's log. The pages read them only for a platform administrator; for
  anyone else Core Services and Modules show what they did before.
- **Catalogs read.** The engine's and Nexus's, imported in process (`platform_catalogs`). A
  module's own `iam_catalog.yaml` (none in this repository) is not walked on a request.

## Implementation (#1941): sign-ins, sign-outs and token revocations, off `audit_logs`

Decided on 2026-12-09 (#1941): batched and best effort, like S3's `ActionPerformed` (an
unavailable event log never blocks a sign-in or a sign-out); reuse #1868's types where they
fit; one new type for the sign-out; copy the history idempotently; after it nothing writes
`audit_logs` (dropping the table is left to a later release).

- **Writers found.** One: `services/audit.py`'s `log_audit_event`, through `log_login`
  (the OIDC callback, success and failure) and `log_logout` (`POST /logout`);
  `log_token_revocation` had no caller left. All four are removed; a test reads the Nexus
  API's code for any statement writing the table (`audit_test.py`).
- **Types.** No double recording: a sign-in, and a failure of the code exchange, are
  already core's `identity:SignIn` (published by `IdentityService.exchange_code` in the
  engine that serves it), so Nexus does not record them again. Nexus publishes
  `identity:SignIn` (`failed`, method `code`, its own code as `reason`) only for a refusal
  the identity service never saw: before the exchange (`expired_request`,
  `browser_mismatch`), after it (`email_in_use`, a linked account `suspended`: the service
  recorded a sign-in Nexus then refused, so the two records tell both sides), or an
  exchange that never reached it (unknown provider, an IAM refusal, no identity service:
  `OidcLoginError.recorded`). The sign-out is a new core type, `identity:SignOut`
  (provider, IAM user id, method `session`), in `IdentityEventOntology` beside `SignIn`;
  it realizes `identity:SignIn`, the action that guards `revoke` and `end_session_url`,
  whose `ActionSpec.events` names it (no catalog version moves). A revocation of every
  token stays IAM's `iam:TokenRevocation` (`IAMService.revoke_tokens`): Nexus adds nothing.
  Activity's Service facet files them under `identity` and `iam` by the existing rule (no
  `SERVICE_OF_TYPE` entry); Access › Audit is unchanged (it lists `TokenRevocation`, not
  sign-ins or sign-outs, which are not administration changes).
- **Writing** (`oidc/sign_in_log.py`). Each record is stamped in its request (core's new
  `EventService.stamp`: its time, actor and trace) and queued on core's `Batcher`; a
  flusher thread appends batches as `api` with `publish_many`. A missing or failing event
  log drops the batch with a warning; the app's shutdown sends what is left. Volume: one
  record per sign-out and per refused sign-in, as `audit_logs` had; sign-ins themselves
  were already core's.
- **The history** (`oidc/auth_logs_migration.py`, `auth_events_v1`). At start, after
  `audit_events_v1` and under the same claim, `login` rows become `identity:SignIn`
  (outcome from `success`, the row's `method` and failure `reason`), `logout` rows
  `identity:SignOut`, `token_revocation` rows `iam:TokenRevocation` (the reason as its
  label), each with the row's time and its person as actor, ids `abi:audit_logs/<row id>`:
  a rerun skips what is there. Only ids and codes are copied (never the address, IP or
  user agent a row held). Rows of the old built-in login's other kinds (`register`,
  `token_refresh`, `password_change`) are not guessed: counted in the report (`skipped`)
  and left in the table. No row is deleted.
- **Gate:** 252 actions checked, 152 covered, 100 exempt; 111 event types checked, 99
  linked, 12 exempt; 0 gaps.

## Implementation (#1956): every identity write captured, with the right type

The writes S6 left outside the ORM capture (`identity_events/capture.py`), and the events
it labelled loosely, fixed before the epic goes to main.

- **A read writes nothing.** `GET /workspaces/{id}/background-image/current` answered a
  wallpaper still in `.home/background-img` by pointing the workspace's row at it again
  (an `UpdateWorkspace` on a GET). It now answers the same URL from the file and leaves
  the row as it is; the pointer is set only when an admin commits or removes a wallpaper.
- **The organization lock is a lock.** `lock_organization` keeps its `SELECT ... FOR
  UPDATE` (PostgreSQL). Its no-op `UPDATE`, needed on SQLite only (no row locks: a write
  takes the database), now runs only there and on the connection, not as an ORM
  statement: no event and no bypass warning on each organization deletion.
- **A workspace's agents and apps are deleted with it, each logged.** `WorkspaceModel`
  has `agent_configs` and `app_configs` relationships (`cascade="all, delete-orphan"`), as
  for its members: deleting a workspace deletes them through the ORM first, and each is a
  `ConfigureWorkspaceAgent` / `ConfigureWorkspaceApp` deletion beside the
  `DeleteWorkspace` (the foreign keys' `ON DELETE CASCADE` stays as a safety net).
  `DeleteWorkspace` and `DeleteOrganizationWorkspace` name both events, and
  `ConfigureWorkspaceApp` is linked to them: it is no longer exempt.
- **The people and sign-in writes go through the ORM.** The undo of a failed invitation
  (`DeleteUser`), an activation (`people` and `oidc`: `UpdateUser`, `status` and
  `activated_at`), a legacy account linked to its identity and the provider's email and
  name at sign-in (`UpdateUser`, the email and name named, never logged). The
  conditional updates ("once", "only if not linked") read their row `FOR UPDATE`: of two
  sign-ins racing, the second waits, then sees the first one's change. The feature
  overrides' move clears `workspaces.feature_overrides` through the ORM: one
  `UpdateWorkspace` per workspace that had some.
- **The right type.** An organization's admins setting the group of several workspaces
  (`POST /organizations/{id}/workspaces/bulk-update`, action `UpdateOrganization`)
  change workspace rows: each is an `UpdateWorkspace` (`workspace_group`, the
  organization named), and `UpdateOrganization` now names `UpdateWorkspace` among its
  events. An `UpdateOrganization` would say the organization's own record changed, which
  it did not. A workspace's move to another organization stays an `UpdateWorkspace`: the
  row is kept, only `organization_id` changes (from and to in `changes_json`, the new
  organization in `target_organization_id`); no process type of NexusPlatformOntology
  names a move, and the move route's two actions (`DeleteWorkspace`, `CreateWorkspace`,
  as IAM's `move_container` requires) are not what the row did.
- **The real role.** The profile row an organization keeps for a person (made on the
  first edit of their profile or avatar, or by an invitation with a profile) keeps the
  organization role its person holds then, given by its writer: the directory's (IAM's)
  for an edit, the invitation's `org_role` when it is claimed, the grant's for the people
  flows (`admin`, else the level asked for in "<O> people"). Its `AddUserToOrganization`
  names it. Someone with workspace access only holds no organization role: the row keeps
  the column's default (`member`, the column is `NOT NULL`).
- **Today**: 252 actions checked, 152 covered, 100 exempt; 110 event types checked, 99
  linked, 11 exempt. Gaps: 0.
