# Work Service - AGENTS.md

## Purpose

ABI's one task system: projects, workflows and their stages, the board (tasks, events, notes, files, links), runs as a
stage engine, landing, schedules, coordinators, waits and the Masters. A run starts an agent session of the
`agent_session` service; the work service keeps what the board shows and moves tasks from stage to stage.

Concepts:

| Concept | In the work service |
|---|---|
| Organisation | The top scope: its instructions reach every project; the organisation coordinator of each person with a role there spans its workspaces |
| Workspace | A group of projects: its workflows, its settings, each person's coordinator of it |
| Project | A `work:project` in a workspace, and the partition of its documents |
| Person | A principal who owns tasks (`owner_id`): each person has a chain of coordinators of their own, which act on that person's tasks alone. Every person with a role in the organisation (at it, or in one of its workspaces) has their own organisation coordinator and Master there (`builtin.self`, `roles.PERSONAL_PLACED`): it helps them manage their own workspace and project coordinators, within their own rights. The service keeps them to those people, named through a workspace of their own (`_member`): anyone else gets 404. A person's own check (an agent's tools, the rights check each minute, which stops their organisation coordinator and Master) is read in their own context and needs an IAM in this engine: with one elsewhere it fails closed |
| Actor | Who did something by hand: an ABI principal id and the name it had then (`actor.py`) |
| Run | One agent session of a stage on a task |
| Sandbox | One per task, holding its checkout |

The engine serves it when `services.work` is configured (see "The service and its host"). Nexus's feature key `work`
ships off. Over NATS, a client engine and the SDK's `services.work` call it (see "NATS"); Nexus's routes `/api/work`
call it (the Nexus `AGENTS.md`, section "Work").

**The feature key and the cap.** The service does not check the feature key `work`: it gates only Nexus's routes and
their change stream (Access › Features). A client over NATS (the SDK, a module) is not stopped by "Nobody" in
Workspace settings › Features. To stop every caller, over HTTP and NATS, cap `service:work` on Access › Services: the
service checks each `work:<Action>`, and the cap holds on both. A check of the feature key in the service too (as
`agent_session` checks the caller's use of its feature) would be a change of its own.

## Layout

Each domain is hexagonal:

```
<domain>/
  domain/                  rules and services; no ABI service import
  ports.py                 the domain's ports (Protocol classes)
  adapters/secondary/      in_memory_*, document_* and adapters that join two domains
  adapters/contracts/      generic contract tests of each port
```

| Path | What |
|---|---|
| `WorkPorts.py` | The primary port `Work` (sync), its plain models and errors, and the `History` port |
| `WorkService.py` | `Work` and `WorkSchedules` in the process that holds the work lease: the IAM checks, then the domains on the host |
| `WorkScheduleJobs.py` | The kernel job `work_schedules`: the schedules' tick each minute (see "Schedules on jobs") |
| `iam_catalog.py` | The `work` action catalog: its types, actions, levels, NATS subjects and audit events |
| `ontologies/modules/WorkEventOntology.{ttl,py}` | The audit events: one event type for each write and admin action, and the operations that record each |
| `adapters/` | `Work` over NATS: the contract and its error codes (`work_nats_contract.py`), the models on the wire (`work_codec.py`), the primary adapter (`primary/`) and the client (`secondary/WorkSecondaryAdapterNATSClient.py`) |
| `host/` | The host: the composition of a workspace (`composition.py`), the work lease (`lease.py`), the loop, the adoption, the sweeps and the schedules' tick (`host.py`), `History` adapters (`history.py`), the agents' accounts, their consent and delegation (`agent_accounts.py`), the composition of an organisation's coordinators, waits routing and Masters (`organisation.py`, `organisation_adapters.py`), who each agent call runs as (`agent_acting.py`), the work API in process (`work_api.py`), the coordinators' offers, approvers and secrets (`coordinator_bindings.py`) and the places of the "Needs you" items (`needs_you_places.py`) |
| `store/change_events.py` | The change event of each write of a project's or a workspace's documents, and of an organisation's documents of one person |
| `actor.py`, `branches.py`, `sizes.py` | Shared kernel: the actor, task branch names (`work/<number>-<slug>`), file sizes |
| `store/documents.py` | `WorkStore`: the work service's documents on the document service |
| `store/ops.py` | Op ids of the stage-change protocol |
| `workflows/` | Workflows of a workspace, the seeded Standard workflows, validation |
| `projects/` | Projects of a workspace, their instructions, branches and repository |
| `runs/` | The stage engine (`domain/service.py`): what starts an agent session at a stage, what it is told (`briefs.py`, `moves.py`, the operation table `operations.py`), and what moves a task on; recipes, the join briefing, and the run, brief, recipe, landing and pull request repositories. Landing: `landing.py` (the landing of each task in the column that lands), `pull_requests.py` (the pull request opened at QA), `pull_landing.py` (Done merges it on the forge), `retarget.py` (a started task's work moves onto another branch), `scan.py` (what a branch adds, for the secret scan), and the `source_control` adapters (`adapters/secondary/source_control_landing.py`; see "Landing on `source_control`"). `lander.py` and `retargeter.py` are git steps that no host binds |
| `protection/` | The branches where tasks land, and their protection on the forge (`domain/service.py`): see "Protection of the landing branches" |
| `board/` | The board of a workspace: tasks, their history, notes, files and uploads, links across projects, subtasks, the agents' operations, the board's settings |
| `schedules/` | Schedules of a workspace: a task template, a cron expression in a time zone (read by the standard library), files for each run's task, and the run of each due time |
| `coordinators/` | The coordinators of an organisation, one chain per person: their agent sessions, chats and threads, what wakes them, waits routed and escalated to them, requests to their person, proposals, quiet tasks, secrets by name, and the ops their briefs name |
| `approvers.py` | Shared kernel: who may settle a coordinator's or a Master's request (`RequestApprovers`, `Approvers`, `InMemoryRequestApprovers`) |
| `waits/` | What waits on someone now (the inbox rules), its history and the KPI stats |
| `needs_you/` | The "Needs you" items of an organisation (`NeedsYou`): its waits on a person, its coordinators' requests and its Masters' write requests, in the inbox of the people who answer them (see "The waits' documents") |
| `master/` | The Masters: one per person per organisation and one per coordinator, their agent sessions (`MasterAgent`), `master.*` (`Master`), write requests that their person (or a request approver) approves, git through `MasterGit` |
| `conftest.py` | Test fixtures: document roots on SQLite and PostgreSQL, object storage on the file system |

## The service and its host

**The service layer.** `WorkPorts.Work` is the one interface of the service: projects (list, get, create, update,
delete), the board (read it by workspace, project and stage; a task with its notes, files, links, history and runs;
create, update, move, archive, unarchive, delete, add a note, add, read and remove a file (`AddFile` removes one), link,
unlink, approve a stage), runs (start, stop) and workflows (list, get, create, update, delete, set the default).
`WorkPorts.WorkSchedules` has the schedules' operations (list by workspace or project, get, create, update with a move,
pause, resume, delete, run now, hand over, add, remove and read a file, preview): a port of its own until the NATS
client binds them too. Both are sync and their models hold plain values, so the NATS adapter, the routes and an SDK
client can carry them. `WorkService` binds both.

**Coordinators and Masters.** `WorkPorts.WorkCoordinators` has a person's operations on their own coordinators and
Master, and Settings › Coordinators; `WorkService` binds it with `CoordinatorOperations`
(`WorkCoordinatorsService.py`), on the organisations the host composed (`host.organisation`). The person is the
call's (`call_subject`), never a request field. A coordinator is named by its key, `<kind>:<id>` (`project`,
`workspace`, `organisation`); `<kind>:<id>:<person>` names the caller's own, another person's is `WorkNotFound`.

- **Operations.** Coordinators: list (the caller's own of a workspace: its projects', the workspace's and the
  organisation's, with on/off, live, unread), get, configure (on, off, its recipe), read the log (a page before an
  entry; the read mark), mark read, talk (a message, in a thread or not), wake. Threads: list, open, close. Proposals:
  list a coordinator's open ones. Requests: list (the caller's own coordinators' and those that name the caller as a
  request approver), approve, decline. Masters (one per person and organisation, named by a workspace of it): get,
  start, new, stop, list its write requests, approve, deny, read a request's output. Settings › Coordinators: get and
  update (the version read; `WorkConflict` when they changed since).
- **IAM.** A coordinator is `<its place>/work:coordinator/<person>/<kind>%3A<id>` (its place: its project's container,
  the workspace's, or the organisation's); a Master is `<organisation>/work:master/<person>`; the settings are
  `<organisation>/work:coordinator_settings/-`. `GetCoordinator` reads, `TalkToCoordinator` talks (a thread, a wake, the
  read mark, a Master's start and stop too), `ConfigureCoordinator` switches on and off, `ApproveRequest` settles a
  request, `UpdateCoordinatorSettings` (admin) reads and writes the settings. A refused write on a coordinator the
  caller reads is `PermissionDeniedError`; one they do not read is `WorkNotFound`. A request is settled by its
  person (`ApproveRequest` on their coordinator or Master) or by a request approver it names (`Approvers`: a person
  who holds each action it needs on its project, `ApproveRequest` there); anyone else gets `WorkNotFound`. A
  coordinator's Master's requests are its person's through that coordinator (`GetCoordinator`, `ApproveRequest` on it),
  and a person's own requests are theirs through a workspace of their own (or the organisation) alone. A
  person may decline their own request that needs a right they do not hold, never approve it (`PermissionDeniedError`
  saying why). An update of the settings checks the Masters' part before it saves anything. A request gives its
  coordinator's workspace (`workspace_id`; None for the organisation's): a settle is recorded there, whichever
  workspace of the organisation named it. A Master's request list reads the caller's own latest before its limit
  (`RequestLog.latest_of`). An organisation coordinator's switch-on reaches the home project: read on the host's loop,
  its IAM container named off it.
- **History.** Each change is recorded as `work.<operation>` (`configure_coordinator`, `talk_to_coordinator`,
  `wake_coordinator`, `open_coordinator_thread`, `close_coordinator_thread`, `approve_coordinator_request`,
  `decline_coordinator_request`, `start_master`, `new_master`, `stop_master`, `approve_master_request`,
  `deny_master_request`, `update_coordinator_settings`).

- **IAM.** Each operation checks the caller's `work:<Action>` with the call's `CallContext`, before it reads or
  writes, on the stored resource: a project is the IAM container `.../nexus:workspace/W/work:project/P` of the
  workspace its stored document names; a task is `<its project>/work:task/T` of the project its stored card names; a
  schedule is `<its project>/work:schedule/S` of the project its stored document names (a schedule file is checked on
  its schedule's); a workflow is `.../nexus:workspace/W/work:workflow/F`. A request gives ids only. A list gives what the caller may
  list. A create is checked on `.../-` in its container. A project is registered as an IAM container at its create
  (undone when that fails: the caller gets the IAM error, even when the undo fails too, which is logged) and its
  container is deleted with it; a project with tasks or schedules (paused ones too) is not deleted (`WorkInvalid`). A
  change of a project and of its workflow is
  one write, while the workflow is kept (`WorkflowCatalog.kept`: no delete or change of it until the write ends): a
  refused change of the project stores none of it.
- **Approvals.** A move over a `you` edge at or after the first column that builds (QA to Done, on Standard) approves
  a stage: it needs `ApproveStage` (admin) as well as `MoveTask`, and so does a run start that moves the task over
  one. One gate is not like the others: the move into the column that lands, of a task that lands in a repository,
  needs the right to merge there instead ("The right to merge is the right to land"), since who may merge by hand
  approves the same work. A create in a `stage` needs `ApproveStage` on `.../work:task/-`, over HTTP and NATS, when a
  move there from the first column of the workflow the task follows (its `workflow_id`, or the project's) approves a
  stage, or when it is the column that lands, whatever edges lead there (`workflow.creates_past_a_gate`): so does each
  task made in Done. A refused create makes nothing (a repeat of a keyed create is checked the same way). Ready to
  In progress starts the work: `MoveTask` (or `StartRun`, or `CreateTask` for a task made in In progress) is enough.
  A move leaves from the stage its check read (`expect`), and so does a run start (one host operation,
  `RunService.start(expect_stage=)`): a task that moved meanwhile gives `WorkConflict`.
- **Idempotency keys** are kept per project (`project/<id>/<key>`), and the task that comes back must be in the
  call's project: a key never finds a task of another project.
- **Schedules.** Schedule and file ids count on the platform: each id is checked on the stored schedule's project
  (`ListSchedules` per schedule, `GetSchedule` to read it and its files, `UpdateSchedule` for an edit, a pause, a
  resume, a run now, a hand over and a file added or removed, `DeleteSchedule`), never on a request's: an id of a
  schedule the caller may not see is `WorkNotFound`. The check and the change are on the same project: each operation
  gives the domain the project its check named (`project_id=` of `edit`, `pause`, `resume`, `run_now`, `hand_over`,
  `delete`, `add_files`, `remove_file`, `read_file`), and the domain refuses a schedule moved meanwhile while it holds
  the lock of the change (`_edits`; the run lock for a run now), so a move that saves first is never followed by a
  change in the new project (`WorkConflict`; the host operation's first look gives the stored version). A read checks
  the project of the schedule it read. The only project a request names is the target of a create
  or a move: `CreateSchedule` on `.../work:project/P/work:schedule/-` (a move needs `UpdateSchedule` on its stored
  project too, and a target in the same workspace: a project of another workspace is `WorkNotFound`, as one that does
  not exist). An edit may carry the version the caller read
  (`WorkConflict` with the stored version). A create's owner is the caller; a hand over checks that the new owner works
  on the project (`OwnerAccess`, `work:CreateTask`), else `WorkInvalid` says why. Run now is admin, as its task is the
  schedule owner's. A preview needs `ListSchedules` on `.../nexus:workspace/W/work:schedule/-`, or, with `project_id`
  (a project of the workspace, else `WorkNotFound`), on `.../work:project/P/work:schedule/-`: a person with a role on
  one project only gets the preview there. A run now while the task of the last run is open is `WorkBusy`, with that
  task's id. A run now that the board refuses is recorded (its last run, and `work.run_schedule` with `failed`), then
  `WorkInvalid` says why.
- **History.** Each change is recorded after it is done (`work.<operation>`, with the ids it names): the activity log
  (`ActivityLogHistory`) once the engine wires the service.
- **Errors.** `WorkUnavailable` (retriable: this process does not serve now, and did nothing), `WorkUnknown` (not
  retriable as is: the call began, but it did not answer in `CALL_SECONDS`, or a fence cancelled it; it may be done,
  in part or in full), `WorkNotFound` (or the caller may not see it), `WorkInvalid` (the rules refuse the request),
  `WorkConflict` (changed since read); IAM's `PermissionDeniedError` for a refused action on something the caller
  sees; `WorkBusy` (a schedule's run now while its last task is open, `task_id`). The NATS adapter, the routes and
  the SDK client keep `WorkUnknown` apart from `WorkUnavailable`: a client
  that repeats a call after `WorkUnknown` reads the resource first, as `add_note`, `add_file` and `create_task`
  without an idempotency key make a copy when they are done twice.

**The composition** (`host/composition.py`), one per workspace: the document adapters on one `WorkStore`
(`WorkStore.on(root, OutboxChangeEvents())`: the work namespace, used as the service itself) and object storage, with
the adapters that join two domains: `CatalogProjectDirectory`, `CatalogWorkflowSource`, `CatalogWorkflowDefaults`,
`CatalogProjectWorkflows`, `BoardTaskPlaces`, `BoardTasks`, `CatalogProjects`, `CatalogRunWorkflows`,
`RunsColumnSessions`, `RunsLandingStatus`, `RunsTargetRules(tasks=)`, labels over every workspace the host
composed, and the workspace's `Schedules`: `DocumentScheduleRepository`, `NativeCron`, `BoardTaskMaker` (the
workspace's board), the owner check (`IAMOwnerAccess`, from the work service's IAM; none without IAM) and the due index
(`DocumentScheduleJobs`); `workflows.SchedulePlaces` is `SchedulesSchedulePlaces` on it. The stage engine hears the board: creates, moves, workflow changes, links, deletes, archives, halts, and the
links that let a build start; `TaskBoard.on_stage_ops_leaving(RunService.mark_real)`. A workspace is adopted before
it serves: its Standard workflows are seeded once, then `RunService.adopt()` and `TaskOrder.adopt()` finish before
any start or resume.

**What runs where.** `services.work` (`EngineConfiguration_WorkService.py`) builds the service in every engine that
loads its services; it serves only once started. In NATS mode the serving engine starts it (and a standby once it
takes over); without NATS, the API process does (`Engine.serve_work`, as `serve_agent_sessions`). A client engine has
no work service yet. The engine stops it before its own lease goes, which releases the work lease. A fenced engine
(NATS out of reach) stops it too, as the work lease is in the document store that it may still reach: the engine
that serves now serves the work service too. A restored engine starts it again, and a lost one stops it before the
process ends. The lease callbacks do not wait for these starts and stops: one background thread of the engine does
them, in order (`Engine.__switch_work`). The engine lease's renewals wait for each callback, and a stop can wait for
the calls in flight for longer than the engine lease lasts: a fence that waited would let the engine lease expire,
where the engine could have been restored. A restore starts the host after the stop that the fence began has ended.
A lost engine gives the host 2 s to end its calls and waits at most 10 s for the release, then stops the process (the
work lease expires anyway). Shutdown stops the host after what the callbacks queued.

**The work lease** (`host/lease.py`): a CAS document `work_lease/work` in the work namespace, platform partition,
with its holder, how long the lease lasts, and whether it was released. Only the holder serves: in any other process
each call raises `WorkUnavailable`. The holder renews it once a third of it is gone (a new version each time), and
counts its time from before its write. Another process takes it when it was released, or when its version did not
move for the lease's time since it first read that version, on its own clock: the hosts' clocks are never compared.
Each take starts a new term. The holder loses it only when another process wrote it first (a version conflict), or
when it runs out on the holder's clock. A read or a renewal that gets no answer (a timeout, a dropped connection, a
short database fault) keeps it while its time lasts; a renewal written whose reply was lost is found at the next
renewal: the stored lease with this process's `owner` is its own, at whatever version, and is renewed there (a
release too).

**The host** (`host/host.py`). The domains run on the host's own event loop, in a thread of its own; each operation
runs there with the caller's `CallContext` (`WorkHost.run`). One task renews the lease, and it never waits for the
other work: the adoption and the sweeps run in a task of their own, and stop between two workspaces when the lease
(of the term they began in) is gone. Once it holds the lease, the host composes and adopts each workspace that has
projects, then serves; a workspace it meets later is adopted at its first call. While it serves, it runs the sweep
rules every `sweep_seconds`: `DocumentTaskRepository.sweep`, `DocumentTaskFileRepository.sweep` (with the uploads
idle for `IDLE`) and `TaskBoard.sweep_history`, per project.
- **Fenced.** A host whose renewal is refused, or whose lease runs out before a renewal (a timer, so a hung renewal
  does not hold it back), stops serving at once: it cancels every task on its loop (the calls in flight, the
  adoption or the sweep, the domains' background work such as `RunService`'s polls) and forgets its compositions. A
  call that began and is cancelled raises `WorkUnknown` (it may have written part of its work); one that did not
  begin raises `WorkUnavailable`. The host adopts again when it takes the lease back.
- **Stopped.** `stop` refuses new calls, waits for the calls in flight, the adoption or the sweep, and the domains'
  background work (at most `timeout` seconds) while it still renews the lease, then cancels what still runs, and
  only then releases the lease. Work that does not end once cancelled keeps the lease to its expiry.
- In a handover the new engine serves only after the old one released the lease, or after it expired. So the
  in-process locks, `CatalogWorkflowSource`'s cache and `still()` stay correct: one process writes the boards.
- **Projects.** A task's create and its project's delete hold the project's lock (`WorkspaceWork.project_lock`): no
  task is added between the delete's check that the project has none and the delete. The delete also holds the
  schedules' changes (`Schedules.still()`): no schedule is made in the project, or moved to it, between its check that
  the project has none and the delete. A project's IAM container is
  deleted after its documents; when that fails, the container stays (logged). It gives access to nothing: project
  ids come from the platform's counter and are never used again.

**Change events** (`store/change_events.py`). Each write of a project's or a workspace's documents puts one `publish`
event (`work.changed`) in the document outbox, in the batch of its writes: the workspace, the project (None for a
workspace's own documents) and each document written (collection, id, and the version the write makes, or
`deleted`). Ids and versions only, at most 64 KB: above, `documents` is empty and `all` is true. The event counts in
the batch's limits (100 entries, 2 MB). A write sent one document at a time puts the event of each partition with its
last write there; a refused write puts none. Counters and the platform make none. A collection that belongs to one
person (`Collection.person`: the coordinators' configs, sessions, chats, read marks, threads, proposals and requests,
the Master sessions and the Master requests) names that person (`person`, an IAM principal id) on each of its
documents. An organisation's write makes an event only for those documents (`organisation` is its key, `workspace`
and `project` are None); its other documents (the settings, the counters, the "Needs you" items) are never in one.
The relay publishes it on `outbox_topic("naas_abi_core.services.work")` with the partition as the routing key.
- **Who reads them.** Each Nexus API process: one bus subscription (the hub of
  `apps/nexus/apps/api/app/services/work/adapters/primary/work__primary_adapter__changes.py`) gives each event to the
  SSE streams of its workspace (`GET /api/work/workspaces/{id}/changes`). A stream sends only the documents the board
  reads, each when the caller may list it: a task's documents with `ListTasks` on the task's own name (the task is
  the document's id, or its first part `<task>:...`), a project with `ListProjects`, a workflow with
  `ListWorkflows`. A document of a person goes only to that person's streams (`GetCoordinator` on their own
  coordinator or Master), and a coordinator's or a Master's request also to who may approve it there
  (`ApproveRequest`); an organisation's event goes to the streams of its workspaces. Other collections (settings,
  waits, ...) are never sent: a new collection that a page must hear is added to that list, with its check. So a board in a browser changes when a write is made
  through any process. Delivery is best effort (at most once to a stream; the relay may publish an event again) and
  has no replay: a browser reads the board again after each connect, and on `event: reset` (a slow client, a bus
  subscription lost and back, a failed IAM check). Never use a gap in the outbox `seq` to find a lost event: the `publish` and `enqueue` events
  of a partition share it. The Nexus `AGENTS.md` ("Work") describes the stream.
- **Limits of the one-at-a-time path.** When a write of a partition is refused before that partition's last write,
  its earlier writes are committed without an event. When the last write of a partition is a delete of a document
  that is gone already, the event has no write to go with (the port takes no batch without one): it is not sent,
  and the earlier writes of that partition have no event either. A reader that must not miss a change also reads
  the documents again from time to time.

**Audit events** (`ontologies/modules/WorkEventOntology`, catalog version 8): each write and admin action names one
event type in `ActionSpec.events` (`EVENTS_OF`), and that type names the action back (`abi:realizesAction`). The
operations that the action authorizes record it, with `operation` naming which (`OPERATION_EVENTS`):
`WorkService._record` emits the event of each operation it records in the history, by the call's subject; a
coordinator's checked write for its person (`CheckedTaskAgents`) emits `coordinator_<write>` (a move, a create, a
subtask, a note, a link, a reminder, a landing); a step of an approved request (`OrganisationRequestTasks`) emits
`request_<step>`, by its approver; a run's agent's write on its own task (`agent_task`) emits
`agent_<operation>`, the event of the action that guards it, by its owner; a coordinator's settled proposal
(`OrganisationProposalTasks`) emits `proposal_file`, `proposal_subtask` or `proposal_note`, with the proposal's id and
the person whose agent proposed it; a work agent's tool call that writes emits
`call_tool` with the tool's name (`TalkToCoordinator`). Ids only: never a title, a description, a note's or a message's text, a file's
content or a tool's arguments. A refused call emits nothing, and an event that fails never undoes its operation.
`ImportProject` names `WorkProjectImported`: its operation is not served yet, and records it when it is. `scan_branch`
(the engine's secret scan of a landing) authorizes no work action and records no event.
- **A start** (`WorkRunStarted`) is recorded where it takes place, whoever asked for it (`RunService._audited`, through
  `WorkService._audit_run`): once the session of a new start exists (`start_run`), once a session goes on (`resume_run`), and once
  a session that stopped by itself goes on for its person's message. So a direct start, a start by a move, one that
  waited for a place and a new one after a lost sandbox each give one event, by the person whose call caused it; a
  work agent's call gives `coordinator_…` (with its key or its thread) or `master_…`. A start that is refused, or never
  gets its place, gives none; so does one whose answer never came, as nobody knows then. The history has the request.
  A session that was made, or that took its resume, and whose agent then does not start keeps its record: its own
  events and its run say why.
  A start that takes the task from Ready into its column also gives that move (`start_move`).
- **A stop** (`WorkRunStopped`) is recorded in the same way, once an agent was stopped (`RunService.stop`). A stop of a
  start or a resume that only waited for a place stops no agent: the history alone has it.
- **A move over a gate** that needs `ApproveStage` gives two events, `WorkTaskMoved` and `WorkStageApproved`, whatever
  the operation (a move, an approval, a start, a step of a request); a task made past a gate gives
  `WorkStageApproved` beside `WorkTaskCreated`. A move that lands the task on the right to land alone approves nothing.
- **What did not take place** gives none: an agent's vote that moves nothing yet, a create sent again with its key,
  another place in the same column (the history has it).
- **No request that can only be refused**: only its person prompts a session. When another person moves the task, its
  helper is stopped without the request to clean up, and a task sent back gets a new session, not a resume.
Tests: `tests/work_audit_records_test.py` (one task from Ready to Done, exactly its records and no refusal) and
`tests/work_audit_catalog_test.py` (each action does record what it promises; an action added without a step fails).

**The IAM catalog** (`iam_catalog.py`, service `work`, version 8, subjects `abi.svc.work.v1.<operation>`): `project`
is a container in `nexus:workspace` that takes its workspace's roles (`parent_roles`): a Viewer of the workspace
reads the board, a Member creates and moves tasks and starts runs, a Workspace Admin manages projects, edits
workflows and approves stages. Tasks and schedules are placed in their project, workflows in their workspace.
Kernel catalog (`kernel_catalogs.py`, the broker's
`KERNEL_SERVICES`, `roles.py`), and a group of Nexus's Access › Services ("Work"): a workspace can cap it.

- **A coordinator is personal**, as an agent session is: `coordinator/<person>/<key>` (path), placed in its project,
  its workspace or its organisation; a person's Master is `master/<person>`, placed in its organisation. The person
  of the call is its owner, never a request field; a person's role reaches their own only (`${principal.id}`), so
  nobody else reads them. `GetCoordinator` (read) and `TalkToCoordinator` (write) on a coordinator or a Master;
  `ConfigureCoordinator` (write) switches one's own coordinator on (the consent) or off and sets its profile.
  `ApproveRequest` (admin) answers a request: a person holds it on their own coordinator and Master through
  `builtin.self` (IAM's `roles.PERSONAL_PLACED`), whatever their role; on a project it is the approvers' (Workspace
  Admins by default) for the steps a person may not do. `UpdateCoordinatorSettings` (admin, on
  `<organisation>/work:coordinator_settings/-`) is Settings › Coordinators: an Org Admin's.
- **The agents' accounts** (`host/agent_accounts.py`, `AgentAccounts`; the form and the policy are IAM's,
  `services/iam/AGENTS.md`, "Principals"). Each coordinator, each thread's agent and each Master has its own service
  account (`coordinator/<org>/<person>/<key>`, `thread/<org>/<person>/<key>`, `master/<org>/<person>`), owned by its
  person and acting on their behalf. `switch_on(name, reach)` makes a coordinator's at the first switch-on and makes
  it active again at the next: only its person, in their own call (`in_person`: their own session, or Nexus for them
  as they are signed in; never code that acts for them, a work agent's account, a module, the work service or the
  engine), as the consent is theirs. `open_from(name, reach, consent)` makes a thread's agent's or a Master's from
  the consent of the coordinator it serves, as stored: no consent of its own is given or recorded. `switch_off`
  suspends it (the consent is revoked); `follow` moves a thread's reach to the projects of its tasks; `delete(name,
  why)` deletes it with its coordinator (its project deleted, its person no longer in the organisation), and records
  the consent revoked only if it was still given. These three check nothing: the caller checked
  `work:ConfigureCoordinator` on that coordinator as its person, or the cause is the system's. IAM does each as
  `work`, the only account that may. Each change and each consent goes to the history: `work.agent_account_created`, `_resumed`,
  `_suspended`, `_reach`, `_deleted` (with `why`), `work.coordinator_consent_given`, `_revoked`.
- **Who a coordinator acts as.** For each background action and each tool call, `acting(name, consent)` mints in
  process a delegation from the coordinator's stored consent (`abi:delegated:agent`: the account as the actor, the
  person as the user), as a job run for a user does (engine `AGENTS.md`, "Who a run runs as"), and runs the block
  under it. It is never stored; a call over NATS sends it (`NatsRPCClient`; a stream keeps it for its frames, the
  engine's source renews it at half its life, the next host sends it on: engine `AGENTS.md`), never the engine's own
  delegation for the person, and an account's context without one calls nothing over NATS. IAM checks both the
  account's policy and the person's rights. No consent, a consent of another person, an account switched off or
  deleted, a person suspended or deleted: `NotActing` (a `PermissionDeniedError`), whose `reason` and message say
  why, for the chat. A thread and a Master act from the consent of the coordinator they serve. Only a host with no
  IAM at all (tests, a single-user engine) acts as the engine for the person; with an IAM that is not in this engine,
  no delegation can be made, and each call is `NotActing` (`iam_not_here`): never the engine's, whose rights the
  account's narrow policy and its Deny would not bound.

**Runs on agent sessions** (`runs/adapters/secondary/agent_session_runs.py`). `WorkService._build_host` binds
`runs.Runs` to the engine's `agent_session` service (`AgentSessionRuns`) when it has one, else `RefusingRuns` (each
start and resume fails with "agent sessions are not available"); `WorkHost(..., sessions=...)` takes it.
- **Who acts.** A start, a resume and a prompt are the caller's: the session belongs to the person the run acts for,
  and is placed under the task's project (`.../nexus:workspace/W/work:project/P/agent_session:session/<owner>/<id>`).
  `work:StartRun` also needs `agent_session:StartSession` there, as the caller (`WorkService._require_session_start`),
  and the `agent_session` service checks it again with `UseProfile`, the offer of the project's workspace and the
  caller's own use of the feature (`OfferCheck.caller_may_use`: a level or a Deny that keeps a person from agent
  sessions keeps them from a run's session too, started by hand or by a move; the run is `failed` with the refusal,
  and the board still reads). A resume and a prompt are checked so too. A cancel, a stop and a
  read of the state are the work service's account's (`work`, policy `builtin.work`): `GetSession`, `ReadEvents` and
  `Cancel` on the sessions under a `work:project`, and no other `agent_session` action. Only the session's owner
  prompts it or answers its requests.
- **A move is not checked for `StartSession`.** A move into a column whose agents start on entry needs only
  `MoveTask` (and `ApproveStage` where it approves): a person who may move tasks but not start sessions there moves
  the task, and the run of that column's agent is `failed` with the `agent_session` service's refusal. The move is
  the person's to make; the run says why its agent did not start.
- **A stop** is the `agent_session` service's `stop`: the turn is cancelled, the agent ends and its place among the
  live agents is free at once. The session is `stopped`: its sandbox and its conversation stay, and a resume loads it
  again. A terminal that the session's owner holds goes on. In a process that does not run
  the agent (no runner) the `agent_session` service refuses the cancel: the stop is `WorkUnavailable` (`SessionUnavailable`)
  and the run is unchanged, so the user sees the true result. So is a stop where the session's state cannot be read
  (a service that does not answer): `state` raises `SessionUnavailable`, never "nothing to stop". An agent session is
  never deleted, so a stop whose read of the session is refused for the `work` account (IAM's refusal, or "no such
  session", which IAM gives a caller that may not see it: a session not under a `work:project`, or no `builtin.work`
  on the account yet) cancels nothing and is not "stopped": the stop says "Couldn't stop it: ..." (`SessionFailed`).
  A refused read of the state is `SessionUnavailable` (no telling), and only "no such session" reads None. With the work lease,
  the serving engine runs both the work host and the `agent_session` runner, so a stop through the API reaches the
  engine that runs the agent. An automatic stop (a task that leaves a column, is archived or deleted, a base refused)
  that this process cannot do keeps the run live, with `error` "Couldn't stop it: ..." (logged) and `stop_due`: its
  kind (`StopKind`: `gone`, `column`, `base`), its reason and the task as it was then (`task_stamp`: stage, time in
  it, landing, hold, archive, workflow). Each follow-up (each adoption and sweep, `RunService.follow_up`) tries it
  again in the background (`_retry_stop`, once at a time for a run), only if it is still due: `gone` while the task is
  deleted, archived or off the run's board (in another project); `base` while the run is live and holds that due
  (the run then fails, as `_reject_base` ends it; a run that ended meanwhile keeps its own end); `column` while the
  run is out of its task's column (or its agent out of that column's agents) or the task has not changed since the
  stop was decided (a task back in its column keeps its run). A `column` stop waits for the agent's turn as the first
  stop did (`_stop_once_done`). A stop that cannot be done now keeps (or sets) the due: no agent runs here
  (`SessionUnavailable`), the session is still starting, or another stop of it is in flight (`_NotNow`). A stop, a
  resume, a lasting refusal of the stop (`RunRefused`, `RunNotFound`), or a follow-up that finds it no longer due
  clears it; a refusal clears only the due that was tried again. A state that cannot be read (`SessionUnavailable`)
  counts as busy: the agent gets its `stop_wait` before the stop. A helper that is asked to wind down and whose state
  cannot be read is not taken to have its note: its wait goes on. Leaving a column, the helper's wind-down and the
  stop of each session share one deadline, `stop_wait` after the move (`_stop_on_leaving`): an agent that keeps its
  turn is cancelled then, not after a wind-down and a stop that each wait `stop_wait`.
- **A start with no free place waits** (`runs/domain/places.py`, `StartQueue`: one per host, for every workspace). The
  engine runs `max_live_agents` agents at most. A start or a resume that the `agent_session` service refuses for that
  (`CapacityError`, `NoPlace` here) leaves its run `waiting`, and the run starts by itself later: the oldest first
  (`PlaceWait.since`), whatever its project or workspace. No agent is stopped for it, an idle one neither. While one
  waits, a new start goes behind it with no try of its own. A place is looked for after a stop, when an agent's
  process ends (`AgentSessionRunEvents.follow(freed=)`, `WorkHost.place_free`), and every `places_every` seconds
  (30), as such a report can be lost. The pass tries the oldest; `NO_PLACE` or an `agent_session` service that does
  not serve ends the pass and keeps the order.
  - *Only a full engine makes a start wait.* With a place, a start that fails (the gateway does not answer) is
    `failed` with its reason, also from the queue: the next one is then tried. An error of a read before the start
    call (`NotAsked`) decides nothing: the run keeps its position for the next pass.
  - *For whom.* The person of the start, kept on the run (`CallActing.acting_for`): their rights are checked at each
    try, and a right they lost makes the run `failed` with the reason. A start or a resume that a person or their
    coordinator asked for by hand (not `PlaceWait.entry`) also needs `work:StartRun` again at each try, with or without
    a login (`SessionStart.ask_right`, `may_start`, `MAY_NOT_START_IT`). One that follows a person's own move did not
    need it with no wait, and does not after one. A right that can't be read keeps the position (`NotAsked`).
  - *With which limits.* A wait gives a start no more rights than its own call had (`Acting.caller`, `PlaceWait.caller`).
    A call with a scope (a personal API key that allows some actions only) never joins the queue: its start is tried at
    once in that call, also while others wait, and with no free place it is `failed` (a resume: ended as before) with
    `NO_WAIT_FOR_A_KEY`. A start that a service account asked for (a coordinator) is tried as that account for its
    person, with a new delegation (`WorkHost(delegation=)`), so what the account may never do (`NEVER_ACTIONS`) and a
    coordinator switched off meanwhile count. Limits that can't be read start nothing (`CALLER_NOT_READ`). The move of a
    task's own agent has no scope any more (`_past_the_key`): its starts wait.
  - *On which login or key.* As the call with no wait would have started it. A start that joins the queue keeps who
    asked for it (`Runs.asker`, `PlaceWait.asker`): the person themselves, with the kinds of login of their own that
    could run it, or the account of their coordinator. None: an agent of the task on the organisation's key, or the
    service. The call made later gives it back (`SessionStart.asker`, then `SessionCredentials.asked_by`). A login that
    is gone since makes the run `failed` with that reason, never a start on another key. Only an `agent_session`
    service in this process can be told: with one in another process, such a start counts as the service's. When who
    asks can't be read, the start fails and says so (`ASKER_NOT_READ`): it never waits for nobody.
  - *After the move of a task's agent.* `agent_task` makes the change inside `Runs.follows(session)`: each start, resume
    and second round that follows, with or without a wait, is asked for by the person whose login that session runs on
    (`AgentSessionService.agent_asks`), and runs on that login (`Asker.login`). A chain of agents thus counts on the
    subscription of the person who started it. The session's own record names the person and the login: no tool, module
    or request does. After an agent on the organisation's key, the starts run on that key: the call keeps its audience
    (`_past_the_key`), so it is never its person's own. A person's own move runs on that person's own login. Such a
    start also needs the person's right to start runs on the task as it is then (`may_start`, `work:StartRun`): without
    it, nothing starts and the run says so (`MAY_NOT_START`).
  - *The end of a wait.* The task leaves the column, is held, archived or deleted, gets an open link or subtask
    that holds it, or you stop the run. A first start then leaves no run; a resume is the ended run that it was
    (`RunEnd`), with its keys. A resume by hand is refused by its try only, as with no wait (`_check_resume`), and says
    why: the builder of a split task and an agent that the workflow lost are resumed. A resume of the service whose
    recipe or build changed meanwhile gives a new agent, and its old run gets no error. The brief, the branch and the notes are read at the start, not before the wait.
  - *What it shows.* `Run.ahead` is how many starts are before it (0: it is the next), saved on the run, so each
    change reaches the boards. A waiting resume keeps its `session_id` and its `ended_at`: read the status.
  - *A restart.* The adoption puts the waiting runs back in their order, and the queue opens once every workspace is
    adopted. A run whose start call was in flight (`PlaceWait.calling`) follows the rule of a start cut short. The queue
    opens before Nexus registers its offers (some seconds later): the `agent_session` service then answers `UNAVAILABLE`
    (`SessionUnavailable`), and the pass ends: each start keeps its position. An offer that can't be read is of one
    workspace (`OFFER_NOT_READ`, `OfferNotRead`): that start, or resume, keeps its position, and the pass goes on to the
    next one (`Tried.UNREAD`). A check that says no is a refusal.
  - *The feature.* A try is a call of `engine` for the person, and `engine` holds no feature: the `agent_session` service
    checks `nexus:UseFeature` as the person. `tests/landing_world.py` asks IAM so too (`WorkspaceOffers`), as a real
    server does: a check that always says yes hides what the queue may not do.
  - A chat that a person starts, a coordinator and a Master do not wait here: they get the refusal.
- **A session that fails before it works.** `Runs.failure` reads the session's last `error` event: the run is
  `failed` with it. For a resume (`SessionFailure.not_resumed`: `resume_failed`, a lost conversation, or no login or key
  it may run on, `REFUSED_STARTS`) the run goes back to its end, with "Couldn't resume it: ...", and can be resumed
  again. Not for `usage_limit`: that session goes on by itself at the reset, unless a stop ends its wait. A login taken
  from an agent that runs is no failed resume (`at_start`).
- **Profiles.** `services.work.profiles` (`EngineConfiguration_WorkService.py`) gives the `agent_session` profile of
  each agent provider; a provider it does not name is a profile id itself. The configuration always maps `claude` to
  `claude-code`, Claude Code's built-in profile, unless it names `claude` itself (`DEFAULT_PROFILES`,
  `workflows/domain/standard.py`): Standard is seeded on a profile that is there, and a recipe saved before recipes
  named profiles (`claude`) runs on it. It is the one map from providers to profiles: the runs start sessions with
  it, and the recipes are checked with it (`ProfileNames`, `workflows/domain/recipes.py`). The workflow editor reads
  it as `providers` (`GET .../workflow-options`) to show such a recipe on its profile.
- **Profiles in the runs.** The runs domain reads a recipe's `provider` with the same map (`RunService(profiles=)`,
  `StageRecipes(profiles=)`, given by `compose` from `RecipeBinding.names`): the agent provider of a profile is the one
  the map sends to it (`provider_of` in `runs/domain/providers.py`: `claude-code` is Claude's). So a session on
  `claude-code` resumes as Claude's do (`resume_blocker`), and Claude's efforts are checked on it (`validate_preset`).
  Two presets start the same agent when their profiles, models and efforts are the same (`same_agent`): a session
  started on `claude` resumes after its workflow is saved again on `claude-code`. A task's choice, or a project's own
  recipe, that starts the agent it runs already (its recipe, the task's current choice) is accepted as it is: the
  workflows domain checked that profile. A profile that the map does not give has no known provider: its sessions
  are not resumed by the work service (a new one starts), and a new choice of it is refused.
- **Recipes on agent profiles.** A workflow agent's `Recipe.provider` names an `agent_session` profile (by id, or by
  an agent provider that the map names). `WorkService` binds `workflows.RecipeCheck` with `RecipeBinding`
  (`host/composition.py`): `ProfileRecipeCheck` over `AgentSessionProfiles`, the profiles of the workspace as the
  caller reads them on the engine's `agent_session` service (in a worker thread, inside the workspace's IAM
  container). A save refuses (`InvalidWorkflow`, with the agent as its `element`): a profile that is not there; a
  profile the caller may not use (`agent_session:UseProfile`) when the recipe chooses it newly; a newly chosen model
  that is not the profile's own (a profile runs one model) or that the workspace does not offer (the message names
  the model and says to ask the workspace's administrators); a newly chosen effort the profile's program does not
  take (the efforts of the agent provider whose id, or whose mapped profile, is the profile's or its program's); a
  prompt over 10,000 characters. A profile kept from before is checked for its existence only: who may start it is
  checked again at each run's start. Profiles that cannot be read are `ProfilesUnavailable` (`WorkUnavailable`, 503).
  `ProfileOfferedModels` (`RecipeBinding.offered_models()`) is the adapter of `runs.OfferedModels` on the same
  profiles (the profile's model when the workspace offers it, else none); no consumer is composed with it yet: its
  consumer is the runs' `ModelCatalog` in `StageRecipes` (a project's own recipe, a task's choice), and no host
  composes `StageRecipes` (no route sets either yet), so the stage engine runs each agent's workflow recipe with
  the task's choice (`RunService(recipes=None)`). Compose `ModelCatalog(offered_models())` with `StageRecipes`. The
  work service never reads an offer itself: the `agent_session` service asks the `OfferCheck`
  that Nexus registers at its start. Without the `agent_session` service, `InMemoryRecipeCheck` accepts the agent
  providers and the profiles of the map. Standard is seeded with the profile the map gives `claude`
  (`SeedData.agent`).
- **States.** `stopped` and `closed` are an ended session to the stage engine (`SessionState.CLOSED`), `failed` is
  `FAILED`. A session whose agent the engine brings up again (a resume, a prompt on `stopped`) reads `starting`
  (`AgentSessionService.get`), though the store says `stopped` until the agent is up: a resumed run is not ended by
  its own catch-up, a late report or a sweep.
- **RunEvents.** `AgentSessionRunEvents` subscribes once per process to the `agent_session` bus topic (every routing
  key) and gives the session id of each `status` event, and of each request and answer event (`permission`,
  `question`, `permission_answer`, `question_answer`), to `WorkHost.session_reported`, from the bus's thread: a
  request that opens on a session that already waits, or an answer that leaves another request open, changes no
  state, but changes which of its open requests the work service took (`Runs.taken`), which the host reads again at
  each report of a waiting session. The host reads each report in its own background on its loop (`_report`):
  `settled` and `stop` wait for it, as for the read of a session it now follows. The host
  follows the sessions its workspaces started or resumed (`_Followed`; `Runs.resume` takes the run's `task_id` for
  that) and calls `RunService.report` (as the engine) for each: it reads the session's state then and acts on it
  (`session_changed`). A report of a session it does not follow yet is dropped, so the host reads each session once as it
  starts following it (`_followed`, as a report): the agent may ask before its start returns to the host (a busy
  loop), and then reports nothing more while it waits. While a run start or resume is in flight, the answer whether
  the work service takes a request's wait (`takes_session_wait`) waits for it, at most `FOLLOW_SECONDS` (1.5 s,
  under the agent sessions' own `TAKE_SECONDS`), so that the wait is its coordinator's. Each sweep also reads every
  followed live session again for the waits (`_see_run`), also one it read before: a lost report (for example the
  one after the person answers a request) leaves the waits on the old state only until the next sweep. The waits read
  again when a state read differs from the last one, when a session is read for the first time, and when a session is
  no longer followed (its wait closes). A report and a sweep can read one session at the same time: each read takes a
  number as it starts, and a read older than the last one written changes nothing (`_read_run`), so a sweep's slow
  read of a request never writes over the report of its answer. Once it took a request's wait, the host reads the session itself until it sees it wait with
  its requests taken (`_see_taken`: at most `TAKEN_READS` reads, `TAKEN_READ_SECONDS` apart): its coordinator is
  woken then even when the bus's report of the request is lost or late. Delivery is at least once, in no set order, and a message can be lost, so each handler acts
  on the state it reads then and is idempotent: a report of a state the run has already changes nothing, and a run
  still `starting` is left to its start. `report` reads and changes one session at a time, so that a change is never
  made from a state older than the last one read. `RunService._catch_up` reads the state once after a start or a
  resume goes live (a report before the run names its session is lost), and `RunService.follow_up`, at each
  adoption and each sweep, reads every live run's session again: a run that fails to read is logged and the others
  go on, and a project that fails is logged too. The host then forgets the sessions it followed before that read
  whose runs ended, and only after a read of every project: a session started or resumed during the read stays
  followed, and so does one started or resumed since the last read (`WorkHost._fresh`) that no run of its task
  names yet, once: a start writes the run's session after it returns, so a read in between does not find it.
  Forgotten, it would lose its waits (its request's wait, taken for its coordinator, would reach no one).
- **A session that comes back.** An agent that ends its turn on a question to its person stops at the idle limit of the
  `agent_session` service: its run is `exited` and its task has no agent. The person's answer starts the same session
  again, with its conversation, and its run goes on (`RunService._come_back`): live again, linked for the stay it was
  asked for, and followed by the host (`on_back`). Only while the task is in that stay of that column (the rule of
  `check_agent_writes`), on a workflow that has this agent there, and while no other agent took its place: one linked
  by hand since, a live run of the same agent, or a later one that had a session (`_why_not_back`). And only when a
  start or a resume of it would not be refused now (`_refused_now`, the same checks): not a builder while a subtask
  has to land or a starts-after link holds the task, not a landing agent unless the landing failed, not a helper when
  the result is elsewhere. Both are asked again once it is linked: a change made meanwhile stops the live runs, and may
  have missed this one. A run that was stopped, by a person or by the service, never comes back this way.
  `RunService.away` keeps the ended sessions that may come back: a run's end adds one, and each follow-up puts it right
  from the runs it reads, with no read of those sessions. The host takes the reports of these sessions too, and a
  request of one brings its run back before the host says who takes its wait (`WorkHost._takes`). When the report is
  lost, a later one or the agent's first tool call does it (`bring_back`). It is done under the task's lock, so a start
  of another agent and a return never both win. A state that can't be read decides nothing: the call says to try again.
  A return that an error or a cancel interrupts is undone in the background, and one that can't be undone is gone on
  with by the next report, sweep or tool call (`_half_back`): a run never stays live with no agent on its task.
  When the answer finds the conversation lost (`conversation_lost`), the run may be live for that moment and is then
  `exited` again, with no agent on its task. Nothing starts another one by itself, nor closes the old session: the
  session says why, and its person starts an agent on the task. Each later answer there ends the same way.
- **The events of a run** are its session's while the run had it: `Work.run_events(task_id, run_id, after_seq)`
  checks `work:GetTask` as the caller and reads them as the `work` account (`WorkHost.session_events`,
  `AgentSessionRuns.events`), from the run's last start or resume (`Run.asked_at`, on the wire `TaskRun.asked_at`)
  to its end and the end of the turn that ran then (`host/run_events.py`, `RunEventStream`). What its owner does with
  the session after the run ended is not given. The stream reads the run again as the caller at most once in 2 s
  (`RUN_CHECK_SECONDS`): an event newer than its last read waits for the next read, and is given only if that read
  shows it in the stay (an event given with no read could be the owner's next turn). So a live run's events can come
  up to 2 s late, and each open stream (of every API process, up to 256) reads the run at most once in 2 s, on the
  serving engine's host loop. That read is light (`_run_of`: the task's card, the `GetTask` check, the task's runs;
  not `get_task`'s notes, files, links and history). A run being resumed (live, still with the old stay's
  `ended_at`) is read as ended at `ended_at` until a read shows its new stay; a read that shows a new stay moves the
  stream on to it, and the events in between are not given. An event read before a read of the run that shows the
  same live stay is given whatever its time (the `agent_session` runner of the serving engine stamps the events, also
  of a session on a machine, so the times are of one clock). The stream ends when the run is not live and the turn
  that ran at its end ended (or after 10 s), or when the run is gone or the caller may no longer read the task
  (`WorkNotFound`, `PermissionDeniedError`). A live run on another session is not an end: `read` raises
  `WorkUnavailable` (that cannot happen now: a run keeps its session for life; an adapter that moves a run must make
  its readers start again from seq 0 on the new session, see `host/run_events.py`). Any other failure of that read
  (`WorkUnknown`: a late host call, or a fence at a handover; `WorkUnavailable`; a fault) is raised by the stream's
  `read` and does not end it (the event waits for the next read, 2 s later): the reader opens it again after the
  last `seq` it got. A stream that starts after a `seq` reads the 64 events before it
  again (`REPLAY_EVENTS`), for the turn in progress only, and gives none of them: a client that connects again
  during the last turn gets its end, and a start point in the owner's later use gets nothing. The `seq` of the
  events given can skip. The serving engine applies these rules for every reader: in process (Nexus's
  `GET /api/work/tasks/{task_id}/runs/{run_id}/events` on the serving engine) and over NATS (`run_events`, see
  "NATS"), so a client engine's route gives the same events.
- **The task's clone.** With `repository_of` (`AgentSessionRuns(..., repository_of=...)`: the project's
  `source_control` repository id; `WorkService.agent_sessions` binds it to `Project.repository`), a run on a branch starts its session with the repository cloned into its sandbox on
  `SessionStart.branch`: checked out when the remote has it, else cut from the first branch of `cut_points(spec)` that
  the remote has (the `family` branch, then `new_from` when `new_branch`, else `base`); none of them fails the start.
  A build always names that branch (`RunService._cut_from`): the one the task recorded, else the one it chose, else the
  project's, else the default branch of the repository, which the start then asks the forge for (`runs.DefaultBranches`,
  only in that last case, five seconds at most, as it holds the task). The board records it, so the pull request, the
  landing and the changes stay on that branch when the forge's default becomes another one. A forge that does not
  answer, or names none, or a repository with no branch yet: the build fails, once, with the reason and what to do, and
  nothing is recorded as the base; a new start asks again. A build that waits for a place fails only when the forge
  answers that there is none (`NoDefaultBranch`): with no answer, or a refused read, it keeps its position in the queue.
  It reports the base it asked for (`SessionStarted.base` and `made_from`), as `InMemoryRuns` does (both pass
  `StartContract`). A subtask's base is its family branch, where it lands, also while the forge has none;
  `family_base` is where that branch is cut from, and the board records it on the parent. `cloned` says that a
  repository was cloned: the run keeps it (`Run.cloned`), from just before the start call (`Recipient.clones`), so a
  start whose result is not known counts as one that cloned. A repeat of the start gives the same report. The agent commits and pushes the branch from
  its sandbox, with the git credential of the repository's forge (`coding_environment/AGENTS.md`, "Git on each
  forge"). Each session has a sandbox and a clone of its own, so the next agents see only what was pushed: a build's
  brief, and what a build is told when its task comes back, ask for the push before the move (`briefs.PUSH_ASK`). A
  reviewer or a helper that resumes first brings its clone to the pushed branch (`Changes.fetched`), and the briefs
  compare with the branch of `origin` the work was cut from (`builds.cut_from`, in the order of `cut_points`), since a
  clone has most branches only so: for a subtask the family branch, else, while the forge has none (no subtask landed
  yet: the first one that lands makes it), where that one is cut from, both named in the text; for a new branch the one it is made from, as the forge
  gets the new branch only in QA, at the task's own head. The sandbox of each agent that reads the branch (a reviewer, a
  helper, the landing agent) has the same cut points (`SessionStart.cut_from`): it starts also when the build pushed
  nothing. `Stay.clone`, `Changes.clone` and
  `Family.clone` say that the project has a repository. A project with no repository, or a run with no branch, starts
  with no clone, and its briefs ask for no push. A brief alone is not enough: the agent's own move checks it (see
  "The call for agents"). The first prompt of a start with a clone
  asks the agent to run the project's setup command first (`SessionStart.setup`, `_first_prompt`), before the brief:
  the agent runs it, not the platform, so nothing waits for it, and no start fails on it. When the command fails,
  only an agent that builds (`Phase.BUILD`) is asked to correct the cause: a reviewer or the landing agent, which may
  change no file of the work, says so in a note and goes on. A start with no clone, or a
  project with no command, has no such text.

**The organisations: coordinators, waits and Masters.** Beside the composition of each workspace, the host composes
one per organisation (`host/organisation.py`, `compose_organisation` → `OrganisationWork`) when it is given an
`OrganisationBinding` (`WorkHost(organisations=)`, `bind_organisations`; the work service gives one,
`WorkService.organisation_binding`): every person's chain of coordinators (`Coordinators`), routing of the waits to
them (`WaitRouting`), their threads, requests, proposals, quiet projects, thread news, conversations, ops and secret
ops, the organisation's `MasterAgent` and `Master`, on the work service's `WorkStore`. Without a binding, none is
composed (the host tests that need none).

- **Life, on the lease.** At its adoption, once each workspace is composed, the host composes and adopts each
  organisation of them (`OrganisationWork.adopt`: `Coordinators.adopt`, `MasterAgent.adopt`, `Master.adopt`, then
  `WaitRouting.start`, which reads the routed waits kept and hands those a stopped process never handed), then starts
  the platform's waits, then each organisation's loops (`OrganisationWork.start`: the coordinators' looks, the
  requests' tick with its sweep first, the proposals', the quiet projects', the Masters' idle stop, the expiry of
  their requests, and the check of each coordinator's right), on the host's loop. A workspace composed later is
  attached to its organisation (composed then if it is new). A fence drops them with the workspaces and cancels their
  tasks; a stop closes them (`OrganisationWork.close`, `Waits.stop`) before the lease goes. So two processes never run
  them at the same time, in a handover too: their agent sessions keep running, and the next holder adopts them.
  `WorkHost.organisation(org)` composes one at its first use; a call during its composition waits for it, and gets
  `WorkUnavailable` if it failed (what its adoption started is closed: the next use composes it again). Nothing the
  composition calls goes through `organisation()`: each organisation's agents read its home project from their own
  composition. One organisation never stops the host: its composition, the waits' start and each organisation's
  start fail alone (logged); an organisation whose composition or start failed is composed or started at a later
  sweep.
- **The waits read whole boards,** so they read 3 s after a change (`WAITS_READ_AFTER`), when its caller and the open
  boards have their answers, and then rest 4 times as long as the read took (`REST`), 10 s at most. So an item of
  "Needs you" opens and closes about 3 s after the report of an agent that stopped working (`changed(soon=True)` cuts
  the rest), and up to 10 s after another change of the board while changes go on, each time plus the read itself.
- **A turn between two reads is not missed.** The host says at each report that an agent works, or did until now
  (`WorkHost._run_worked`, `Waits.worked`): the quiet time of a person's coordinator counts from it. The history has only
  what the reads saw: a wait or a turn shorter than the time between two reads is not in the KPI.
- **The waits are the platform's.** The wait history is platform-wide (`DocumentWaitHistory.open_waits` reads every
  open span), so the host keeps one `Waits`: its facts are every composed workspace's (`HostWaitFacts` over each
  `BoardWaitFacts`), the live agent sessions of the runs it follows (their state read once per report), and each
  organisation's live coordinators and Masters. Each open wait is routed by its workspace's organisation
  (`OrganisationWork.route`); each organisation's routing observes only its own waits. A workspace whose facts fail
  to read gives its last facts read (none before its first read), so it neither stops the others' waits nor closes
  its own. A run session whose state or owner fails to read is left out of the facts until the next report: the
  waits never stop a run's report or the host's follow-up of the sessions.
- **The boards of an organisation.** Its ports read the boards of its workspaces through `Scope`
  (`host/organisation_adapters.py`): each call goes to the board of the task, the project or the run's session it
  names, in that organisation alone (another organisation's task is no task here), and a call that spans boards reads
  each. The board of each workspace hands its owner changes (`BoardHandOvers`) and its agents' new tasks
  (`BoardTaskProposals`) to the coordinators; its changes, its links' and its runs' read the waits again.
- **Where the agents run.** A project coordinator's session is placed in its project, a workspace coordinator's in its
  workspace, an organisation coordinator's and a Master's in the home project of Settings › Coordinators
  (`AgentSessionAgents`, `runs/adapters/secondary/agent_session_agents.py`). The offer of that place's workspace
  applies: the `agent_session` service checks it at the start.
- **Who acts.** Each call of a coordinator, a thread's agent or a Master on the `agent_session` service runs as its
  account on behalf of its person (`host/agent_acting.py`: `ActingCoordinatorLauncher`, `ActingAgentLauncher`, with
  `AgentAccounts.acting`): a coordinator from the consent its person gave at its switch-on; a thread's agent and a
  coordinator's Master from their coordinator's consent; a person's own Master from its start by that person. A
  thread's account and a Master's are opened (made, or made active again, with their reach) at their start only:
  their other calls mint a delegation and never change the account. No delegation (`NotActing`, or IAM refusing it:
  the person suspended or deleted, a place gone): a start is refused with the reason, a prompt not delivered. A stop
  the account can no longer make is the work service's account's (it stops the agents of sessions under a
  `work:project`). The delete of a project closes the sessions of its coordinators (each person's, with their threads'
  agents) once the project is gone and before its IAM container goes (`OrganisationWork.project_deleted`): after that
  no account may read or stop a session placed in it. They close at the same time, and the delete waits 45 s for them
  (`AGENTS_END_SECONDS`; over NATS, the whole call waits `DELETE_PROJECT_SECONDS`, 170 s). While a session is left,
  live or stopped, the container stays: the host's check each minute (`OrganisationWork.check_projects_gone`) closes
  it, then removes the container. A stop gives the agent's place back at once and keeps its session, for a resume. A person's switch is
  `OrganisationWork.switch` (in their own call: the account made with its reach, the consent stored); the operations
  of `Work` that call it come with the routes.
- **Their tools.** A coordinator, a thread's agent and a Master call their operations as MCP tools on ABI's MCP route
  (`runs/domain/agent_tools.py`: the names and texts of `runs/domain/operations.py`, `coordinator_status`,
  `master_api`...; the briefs name them so). Their profiles name the tool groups `coordinator` and `master`
  (`services.work.coordinator_profile` and `master_profile` choose those profiles). The route asks
  `Work.agent_tools(session_id)` for the tools of a session (none unless it is a live coordinator, thread or Master of
  the caller, the session's owner) and calls `Work.agent_operation(session_id, tool, arguments)`: the host finds the
  agent (`host/agent_tools.py`, `found`), the service checks the caller's own right on it with the call's context
  (`GetCoordinator` for the list, `TalkToCoordinator` for a call, on the coordinator or the person's own Master; a work
  agent's own account as the actor is refused), then the host checks the tool's group and its arguments and runs the
  operation as the agent's account on behalf of its person, as above; a write is recorded (`agent_tool_called`). Over
  NATS: `agent_tools` and `agent_operation` (`TalkToCoordinator`; a call waits `AGENT_OPERATION_SECONDS`, 125 s, and is
  sent again only while no engine answers). The refusals name the tools as the agents call them (`coordinator_show`
  takes a task number, like `coordinator_show(task=44)`). `coordinator_session` shows each open request of a run's
  session with its id, and `coordinator_answer` names the request it answers (`request`): a request that is not open
  any more is refused, so an answer never goes to a request that opened after the read. The route and the key:
  `agent_session`'s `AGENTS.md` (Work tools).
- **The call for agents.** A run's agent calls the operations on its own task (`AgentTaskOps`, composed in each
  `WorkspaceWork` as `agent_ops`: on the board, with `AgentUploads` over the task file repository, the `TaskOrder`,
  `RunsLandingStatus`, and `RefusingLandings`) through `WorkService.agent_task(session_id, container, op, args)`. It is
  in process only (sync, as the other operations; no NATS operation): ABI's MCP route runs on the serving engine and
  calls it with the session of the key, as the session's owner. `container` is the session's container from the
  `agent_session` service, never a value the agent gives: the `work:project` that is it or holds it, which must be the
  stored project's IAM container. The task is the one linked to the session (`TaskBoard.linked_task`, the board's
  `AgentLink`), in that project; else `WorkNotFound` "No task is linked to this agent." A run's agent has its brief a
  moment before its run links its session: while a run of the project may be starting or resuming it
  (`RunService.may_be_starting`), the link is read again, for 10 s at most (`LINK_SECONDS`), less and less often (0.1 s,
  then twice as long each time, up to 2 s). A run that works on without its link never gets it back: its session is
  refused at once. A session that ended by itself and came back has its task again (see "A session that comes back"),
  at this call when no report did it. One that may not is told why in words, and what its person can do
  (`RunService.why_no_task`: its task left the column, came back to it, landed or is archived, another agent took its
  place, its run was stopped, or a start of it would be refused now), when its owner may still read that task; else the
  words are those of a session with no task. With the call's context
  (the owner, narrowed by the key's scope), the owner's `nexus:UseFeature` on `<workspace>/nexus:feature/work` is
  checked first, before the link is read. Then the owner's action (`AGENT_TASK_ACTIONS`): `GetTask` for `show`,
  `family`, `files`, `file` and the `workflow` list (`show` with `id`: on that task); `AddNote` for `note`, `note_at`
  (`note_to`: on the target task). The other task of `show` and `note_to` is checked only when it is in the session's
  project: the board refuses any other one with the words of a missing id, so an agent learns no task id of another
  project; `UpdateTask` for
  `describe`, `summary` and a change of workflow; `MoveTask` for `move` and `approve`, never `ApproveStage` (the board
  gives an agent the edges of agents only, so a gate of `you` stays a person's); `AddFile` for the uploads;
  `CreateTask` on `<project>/work:task/-` for `create_task`, `add_subtask` and `split` (`split` also `UpdateTask` on its
  own task). `land`, `secrets` and `secret_values` are refused (landing and the secrets of agents come later), as is
  an unknown operation. A change that these checks let through then runs as the same person without the key's scope:
  what follows from it (the next column's agents start, a landing) is what follows from that person's own move, and a
  key of one session holds no right to start another. So a `move` or an `approve` that lands the task needs the
  owner's right to land, as their own move there: `LandTask` and the right to merge into the repository. The move itself asks for it (`_agent_change`): the board asks `entering` (`TaskBoard.agent_take`) under its
  lock, once the votes are counted, just before the task leaves its column. A move that would land the task stops there
  with nothing saved, the right is asked for the place it lands in, and the move is made again; it goes through only
  when it lands in a place that was checked (after 3 other places, `WorkConflict`). So a vote or an approval that leaves
  the task where it is needs no right to land, and the vote that ends a dispute into the column that lands does.
  A build moves on only with its work on the forge (`_require_pushed`): with the session's clone (`AgentClone`, given
  by ABI's MCP route), a forward `move` or an `approve` of the task's build is refused, before the board is asked,
  while the forge lacks its branch (`RunService.work_to_push`) or the commit its clone is on (`check_pushed`). The
  refusal says to commit, push and move again. The forge is read as the owner without the key's scope, 20 s at most
  (`ROUND_HEAD_SECONDS`), never under the board's lock. A forge or a clone that can't be read stops nothing: a note of
  the work service says so to the next agents, once a stay. So does a branch that the owner may not list
  (`source_control:ListBranches`): the forge's list hides it, so its absence says nothing. A person's move is not checked, nor a move back, a session
  with no clone, or a project whose repository changed since the clone. Files not committed are not seen. The
  board's refusals are `WorkInvalid` or `WorkNotFound` with its words; each change is
  recorded (`agent_<op>`: `agent_move`, `agent_note`...), with the target of `note_to` (`target`) and the tasks that
  `create_task`, `add_subtask` and `split` made (`made`; a proposal's id as `proposal`), never a read nor a staged part
  of an upload. The writes go through the board, so the
  document outbox, the board's stream and the stage engine hear them (a move ends the run and starts the next
  column's agents). A secret's value in a text is not checked yet: no `ProjectSecrets` is composed.
- **Needs you.** Each organisation's `NeedsYou` (`needs_you/domain/items.py`) hears its open waits
  (`OrganisationWork.waits_changed`), its requests (`Requests.on_change`) and its Masters' requests
  (`Master.on_change`), and keeps the items of its people's inbox in step (see "The waits' documents"). It is adopted
  with the coordinators and started with their loops. `WorkHost.takes_session_wait` (async: the caller's loop
  waits on the host's loop with `asyncio.wrap_future`, never blocked) answers the `agent_session` service when a
  request of a run's session opens (`OrganisationWork.takes_wait`, `WaitRouting.would_take`). The host keeps no
  answer: the agent sessions record it with the request, and the host reads it with the session's state
  (`Runs.taken`, `AgentFact.taken`, `Wait.taken`).
- **Reports.** The host gives each report of the `agent_session` bus topic (`session_reported`) for a coordinator's or
  a Master's session to its organisation (`Coordinators.sessions_changed`, `MasterAgent.sessions_changed`).
- **History.** Each start, stop and prompt of a coordinator, a thread's agent or a Master is recorded
  (`coordinator_started`, `coordinator_stopped`, `coordinator_prompted`, `thread_*`, `master_*`) with its account and
  its person, beside the accounts' own records.
- **Labels.** A coordinator's label, and the title of each of its sessions, name its workspace by its id
  ("Coordinator · ws-1/web"): the work service keeps no workspace's name. Nexus's routes show the name instead, with
  one rule for the coordinators panel and the Agents page (`apps/nexus/.../work/coordinator_labels.py`). The Agents
  page names only the session's own workspace (`name_own`): a session's owner chooses its title, and a session runs
  only in a workspace its start was allowed in.
- **Names in the briefs.** A fresh brief of a coordinator, a thread's agent and a Master names its person ("I'm
  "<name>": my messages to you come marked "From <name>:""), so that it acts on their messages: the name IAM keeps for
  them (`WorkService._person_label`), quoted, on one line and cut at `MAX_NAME` (the chat's `MAX_AUTHOR`), as the
  chat marks their messages. It names each workspace where
  its person has a role (in the workspace or org-wide) by its name, and any other by its id
  (`WorkService._workspace_label_for`), so an agent never learns the name of a workspace its person can't see. The
  names come from the host (`WorkService.use_workspace_names`: Nexus gives its own at start,
  `coordinator_labels.install_workspace_names`). A name or a role not read keeps the id: a name never refuses a
  start. The labels keep the ids (above).
- **A right lost.** At each adoption (before the coordinators adopt), each minute, and on demand
  (`OrganisationWork.check_rights`), each coordinator switched on is checked: its account acts for its person, and its
  person has a role where it is (`_member` for them: in its workspace or org-wide for a project's or a workspace's, in
  the organisation for the organisation's) and holds `work:ConfigureCoordinator` on it. If not, it is halted
  (`Coordinators.halt`): its session and its threads' stop, its state's error says why, and nothing starts it again (a
  look, an adoption's restart of a cut start) while the reason stands; what woke it waits. Its open
  requests go stale with the reason (`Requests.stale_of`; each tick settles any left), so nothing of them runs and
  their "Needs you" items close; a halted coordinator is not woken by their outcome. An approval asks again the
  person's part alone (`OrganisationBinding.person_rights`: a role where it is, the right; never the account's state,
  as the steps run as the approver, so a coordinator switched off since does not stop it) before any step runs: a
  request approved between the role change and the next check goes stale too. The same check closes the open requests
  of a coordinator it did not check (switched off, or halted before) whose person may no longer have it act for them.
  A Master's pending request whose person has no role left, or whose coordinator is halted or may no longer act for its
  person, is denied with why (`Master(gone=...)`, at an approval and by `Master.close_gone` at each check). A wait on a
  person with no role where it is (its workspace, or org-wide) goes to the request approvers of its project, never to
  them (`NeedsYou(member=...)`).
- **A right back.** A coordinator stopped for its person's right alone (`PersonsRightLost`: they are suspended, have no
  role where it is, or no longer hold the right to it) works again when the right is back, with no switch
  (`Coordinators.lift`). Each check reads the right of such a coordinator again, and so does a wake, at once: it goes
  on, or says why as it is now. Its agents that the halt cut are kept `owed` and `cut` (`CoordinatorSession`, saved, so a
  restart changes nothing, also when the right comes back while no engine runs), and start again with what waited, else
  with what they still hold (`BACK`); with neither, it sleeps until the next wake. A start ends the mark: a later stop
  says nothing of the halt. What woke one asleep between the loss and the check waits too: a start that failed is `owed`
  when the right is then read lost, or can't be read, and so is a wake whose start had failed when the halt comes.
  It resumes its conversation, or starts a new one when its sessions were closed because its person had no role left.
  Its person's own Stop stands, and a switch-off ends the halt. One halted for another reason (its account, its
  consent) stays off until its person switches it on: only that gives a consent and makes the account active.
- **An account not suspended at a switch-off** is suspended again at each check, until it is or its person switches the
  coordinator on. A switch and such a suspension of the same account never run at the same time
  (`OrganisationWork._switching`), so a check never suspends the account of a coordinator that is on.
- **A read error decides nothing.** Each of these checks raises when IAM, the store or the work API can't be read, and
  then changes nothing: the check skips that coordinator or request until the next one (it neither halts nor brings
  back); a wake of a halted coordinator is refused this time, and says so; an approval is refused this
  time only (`RightsUnread`, the service's `WorkUnavailable`), and the request stays open or pending, also when the
  task it names can't be read (`Master._handed_over`); a wait's item stays where the last answer read put it. Only a
  Master's life has a count: it stops when the role is not read at `ROLE_UNREAD_CHECKS` checks in a row (below), and
  can be started again. A halt is in memory: each adoption checks the
  rights again before anything starts. It halts only the config it read (`halt(..., read)`): one its person switched
  again meanwhile runs on. The same check stops a live Master that is no longer its person's to run: every Master
  (a person's own, and each of their coordinators') of a person with no role left in the organisation
  (`OrganisationBinding.members`, read in that person's own context), or whose role could not be read at
  `ROLE_UNREAD_CHECKS` checks in a row (a principal deleted), and a coordinator's Master whose coordinator is halted.
  These only stop: a stop can be started again, so a read error ends nothing for good. Only when IAM answers that
  the person has no role left (`NOT_A_MEMBER`) does a Master end. A Master of a person with no role left ends (`MasterAgent.end`): its agent session closes, not only its turn, so its
  agent and its sandbox stop and it never resumes; a Master its person stopped before, whose session still waits idle
  for a resume, is closed too, and so is one whose session the agent session service stopped when idle (`stopped`:
  the work service reads it as ended, but its sandbox stays for a resume). So the close is asked of the agent session
  service, which reads the session's own state, not of `seen` (`AgentLauncher.close`, `SessionCloser.close` say
  whether they closed one still open). The close is the Master's account's, else the work service's own (`CloseSession` for
  the owner, on a work project's sessions only): the account of a person who left may no longer act. Its account may
  still be minted, but no longer read the session: the agent session service answers that refused read as a session
  it does not know, and the close closes nothing, with no error. So a close by the account that closed nothing is asked
  again as the work service (`_stop_as`), and `MasterAgent.end` returns what the close did. One that does not close
  is asked again at the next check. One ended is remembered by its session (`_masters_ended`): later checks neither
  read its person's role for it nor close it again, and a new start of it is checked again. The log says why.
  The same check closes the agent sessions of every coordinator of a person with no role left (`NOT_A_MEMBER`), its
  main session's and its threads', live or not (`Coordinators.end`, `CoordinatorLauncher.close_session`, the same
  fallback to the work service): their agents and sandboxes stop, and no session is kept to resume, so later checks
  have nothing to close. A halt or a switch-off of a person who keeps a role, and a role not read, only stop them, as
  before.
- **New closes the earlier conversation.** A person's New (`MasterAgent.new`) closes the earlier session of their
  Master, live or stopped, so its sandbox goes; a close that fails is logged, and the fresh one starts all the same.
- **A session started again from outside.** A prompt to a stopped session on the agent sessions page makes the agent
  session service resume it; its agent lists its tools as it starts, and keeps that list for the life of its process.
  So the organisation follows the reports of its saved sessions that are not live too (`OrganisationWork.knows`), and
  `sessions_changed` takes such a Master or coordinator back as live (`_back`): only when the service says its agent
  starts (or runs again, for a session the service had stopped itself), never one the work service is starting, and
  never a coordinator halted, switched off or of a thread closed (`_wanted`), nor a Master ended because its person
  left (`MasterAgent.revivable`, set by the host). Each of its tool calls is still checked as before.

**Not composed yet**, each with what binds it later:

| Port | Now | Later |
|---|---|---|
| `board.ArchiveRules` | `InMemoryArchiveRules` on an engine with no `source_control` (nothing lands, so a final task archives); `LandingArchiveRules` with it (see "Landing in the host"): `auto_archivable` for the work service's own sweep, `finished` for a subtask that leaves with its parent | - |
| `board.Landings` (the agents' landing tools), `runs.TaskIssues` | None | The agents' task tools; the issue sources |
| `runs.OfferedModels` | Composed for the coordinators' and Masters' recipes only (`OfferCoordinatorModels`, `OfferMasterModels` on `ProfileOfferedModels`) | The stage recipes' model catalog |
| `runs.RecipeSource` (`StageRecipes`, `runs.RecipeRepository`) | None: each agent runs its workflow recipe, with the task's choice | The routes of a project's own recipes and a task's choices; `ModelCatalog` on `ProfileOfferedModels` |
| `workflows.SeedSource` | `InMemorySeedSource`: the Standard defaults | Workspace settings |
| `runs.SecretSource`, `board.ProjectSecrets`, `board.TaskSecrets` | None | The secret service |
| The operations of coordinators, waits and Masters | Composed and run by the host (see "The organisations"); no operation of `Work` reaches them | Their own operations of `Work`, and the agents' tools |
| `coordinators.CoordinatorSecrets` | `NamedCoordinatorSecrets` lists none: the secret service has no levels yet; it never gives a value | The secret service's levels (organisation, workspace, project) and descriptions |
| A land in a request (`RequestTasks.land`) | Refused: landing has no service yet | Landing |
| The conductor of split tasks | Not composed | Its own subtask |
| The schedules' sweep (`DocumentScheduleRepository.sweep`: a stopped move's copy, orphan bytes) | Not run: a stopped move's copy is harmless (the older document counts) | A sweep of the platform's schedules once, not per workspace (its object listing is the platform's) |
| The routes | None | They call `Work` |

## Schedules on jobs

ABI jobs fire the schedules: one kernel job reads a due index each minute. The domain's 5-field cron and its daylight
saving rules decide what is due (precision: one minute). A fire is safe to repeat: one task per due time, and none
while the last one is open (`Schedules.fire`, "The schedules' documents").

- **The tick** (`WorkHost.tick`): it reads at most 500 due entries of the due index (`next_check` not after now, or
  after the time the tick was due when this clock is behind it), oldest first. For each one it calls `Schedules.fire`
  of the entry's workspace, then writes `next_check = Schedules.next_run(schedule)` by CAS on the version it read, or
  removes the entry (by CAS) when the schedule is gone or paused. A fire that raises keeps its due time (the domain
  records nothing), and its entry's next check moves back by CAS, as the entry counts it (`failures`): the tick's
  minute plus 1 minute (the next minute's tick), then doubled at each failure in a row, at most an hour
  (`failed_retry`). So entries that fail each time never fill a tick
  (500) and hold the others back. It is logged with the schedule id, and the other schedules still fire (8 at a
  time). A fire that works starts the count again, and so does a `register` (an edit, a resume). A schedule
  whose next due time cannot be read (a zone the machine's data lost) is checked again after an hour. One tick at a
  time in a process: a tick while one runs does nothing (`Ticked.busy`; the job's run ends SKIPPED).
- **Where it runs.** Only in the process that holds the work lease, and on the host's own event loop: the schedules'
  locks (`asyncio.Lock`) belong to that loop. A tick asked from another thread (`WorkHost.run_tick`, through
  `WorkService.tick_schedules`) runs there with `run_coroutine_threadsafe`. In NATS mode with jobs
  (`nats.jobs.enabled`), the kernel job `work_schedules` (`WorkScheduleJobs`, owner id `naas_abi_core.work`,
  `Cron("0 * * * * *", time_zone="UTC")`, `skip_if_running`, `max_concurrency` 2, a timeout of 4 minutes) asks for it:
  `Engine.job_owners` hosts it when the engine owns the work service, and it runs as the engine. In an engine without
  the work lease its run ends SKIPPED (`ctx.skip`). A run is due at the minute its trigger was stored in, on the
  broker's clock (`JobContext.fired_at`, `due_minute`): a run that starts late, a retry or a clock behind the broker's
  names that minute, and no run is due before its trigger fired (this clock's minute when the job host gives no time).
  The work lease holder's own loop ticks too, at each minute on the wall clock, next to the sweeps
  (`WorkHost.tick_in_loop`, `WorkService.start`, `Engine.__start_work`): at the minute's start without NATS (or
  without jobs), and 15 seconds after it with the job (`WorkService.start(job_ticks=True)`,
  `TICK_AFTER_JOB_SECONDS`). Why both: the job host gives each trigger to one replica of a durable consumer that
  every engine shares, so with two engines (replicas, or a deploy handover) about one trigger in two reaches the
  engine without the lease, which skips it. The loop's tick fires that minute's schedules then, in their minute. When
  the job's run reached the lease holder, the loop's tick finds nothing due (or another tick runs: `busy`). The loop
  looks at its tick at each renewal of the lease (every 5 seconds), so a tick is late by 5 seconds at most. The tasks
  a fire makes belong to each schedule's owner.
- **The due index** (`DocumentScheduleJobs`, the `schedules.ScheduleJobs` adapter): `schedule_jobs/<schedule>` in the
  platform's partition, with `schedule_id`, `cron`, `timezone`, `workspace` (whose `Schedules` fires it) and
  `next_check` (an indexed `datetime`), and `failures`, the fires in a row that raised (absent: none). `register` puts
  the entry with `next_check` = now: the tick reads the true next
  due time from the stored schedule and its cursor. `remove` deletes it (a missing entry does nothing); `jobs()` lists
  every entry of the platform, by schedule id. A `register` during a tick wins: the tick's CAS fails and the entry
  stays due now. An entry belongs to one workspace: a schedule moves only within its workspace.
- **`sync_jobs`** puts the index right (a stop between a schedule's save and its entry): once the host serves after
  its adoption, in the adoption's task, so the calls do not wait for it. The host reads every entry of the platform
  once, gives that list to each adopted workspace's `Schedules.sync_jobs(jobs, others=False)` (it registers and
  removes the entries of its own schedules only), then reads the numbers of every schedule on the platform once
  (`schedule_numbers`) and removes the entries whose schedule is gone everywhere. A workspace whose adoption failed
  is put right when a call composes it. A call during the sync is safe: the tick fires what the stored schedule says,
  and drops the entry of a schedule gone or paused. `Schedules.sync_jobs()` alone (one workspace) reads by id only
  the entries whose schedule is not in its own list.
- **The owner check** (`IAMOwnerAccess`): a schedule's owner works on its project while they hold `work:CreateTask`
  there, asked of IAM's authorizer with a `CallContext` built for the owner (`IAuthorizer.check`). A fire of a
  schedule whose owner lost it pauses it with the reason (`paused_reason` "owner lost"); after its fires, the tick
  starts a check of the schedules paused so (a find on the indexed `paused_reason`) in a task of its own, when IAM's
  authorization revision (`authorization_revision()`) moved since the last check, and drops the reason when the owner
  is back: the schedule stays paused until a person resumes it. The fires never wait for that check; it has 2 minutes
  at most, and one check at a time runs. When IAM gives no revision (it raises, or there is none), or a check of the
  last scan failed or ran out of time, the scan runs again each 10 minutes, not at each tick. The project's name is
  built as the caller's checks build it (`_project_name`): a project that IAM has no container for is named under
  its workspace (`IAMOwnerAccess.in_workspace`); one whose workspace IAM does not know either is one that no one works
  on (the schedule pauses at its next fire, it does not raise at each tick). A hand over and a move check the owner on
  the project they go to: a
  move to a project where the owner can't create tasks is `WorkInvalid`. Capping `service:work` below `write`
  denies `CreateTask` too: the workspace's schedules pause at their next fire.
- **Limit of the owner check.** IAM decides with what it stores: the owner's policies, its groups and the workspace's
  roles. A right that comes only from groups a live sign-in brings (an identity provider's groups in the call's
  `Principal.groups`) is not seen: such an owner does not work on the project, and their schedules pause. The owner
  id names a user, unless it is a service account's (`sa_...`, a built-in account's name, `module/...`).
- **Change events.** Each schedule write is a write of the work store, so it puts one `work.changed` event in its
  batch (see "Change events"): the workspace, the project, the collection `schedules`, the document id
  `<project>:<schedule>` and its new document version, or `deleted`. A move to another project is a write across
  partitions: one event in each, with its write there (the new document in the new project, the old one `deleted`).
  The due index is the platform's: its writes make no event. Nexus's change stream sends a `schedules` document to
  who may `ListSchedules` on that schedule (Nexus `AGENTS.md`, "Work").

## Asked again right before

An act that waited is checked again right before it is done, for the person it acts for (`host/clearance.py`,
`IAMClearance`; the port `runs/ports.py`, `Clearance`):

| Act | Asked | No | Not read |
|---|---|---|---|
| A start from the queue, and a resume from it | the stop of all agents, the `work` feature, one of `StartRun`, `MoveTask`, `CreateTask`, `ApproveStage` on the task | the run fails with the reason; the next one is tried | the run keeps its position |
| A schedule's fire | the stop of all agents (once for the tick); the owner's `work` feature and `CreateTask` (`IAMOwnerAccess`) | stopped: the whole tick is held (`Ticked.held`); the owner may not: the schedule pauses, as for an owner who left | the tick is held, or that fire is tried again |
| A merge | the stop of all agents, the `work` feature, `LandTask` on the task; the merge itself asks for the right to merge | the landing fails with the reason, nothing merged | the landing waits and asks again each `HELD_EVERY` (30 s) |

- **While all agents are stopped** (`agent_session`'s `stop_all_agents`) the queue, the ticks and the merges are held, not
  lost. Once a person allows agents again, the queue goes on in its order, a due schedule fires once (not once for each
  time it missed), and a held landing merges. The sessions that were stopped stay so.
- **A restart while stopped.** A landing that waits with a pull request waits again. One with no pull request (it merges a
  branch directly) fails with the reason, for a Retry.
- **Limits.** A right that a person has only by a group of their sign-in is not stored, so it does not count for a start
  from the queue nor for a landing after a restart. A merge that a person makes by hand on the forge is not ABI's.
  A task that lands on a new branch, moved into QA again, puts its branch onto its own new branch with no question
  (`PullRequestService._push_and_open`): that is the person's own move, and nothing reaches the target.
  A right taken away in the moment between the question and its act is seen at the next one; the stop of all agents has
  no such moment for a start, since the runner refuses it too. The `work` feature is Nexus's: on an engine without
  Nexus nobody has it, so a schedule pauses there, as no agent starts there either.

## Landing in the host

On an engine with `source_control` (`WorkService.landing_binding`, a `LandingBinding`), `compose` binds the landing of
each workspace (see "Landing on `source_control`" for the adapters): `PullRequestService` and `LandingService` (with
`PullLanding`) on `SourceControlForges`, `SourceControlLands` (with the scan) and `DocumentPullRequestRepository`;
`RetargetService` on `SourceControlRetargeting`; the board's `LandingArchiveRules` and `RunsRetargets`; the stage
engine's `landings` and `pulls`; `RunsLandingStatus` with the pull requests; the catalog's `SourceControlBranchLister`.
With no `source_control`, none is bound: no task lands, no pull request opens, and the landing operations are
`WorkInvalid`.

**Listeners** (`_follow_landing`). A move: `PullRequestService.task_moved` (entering the column that opens a pull
request, QA on Standard, opens or updates it) and `LandingService.task_moved` (entering the column that lands, Done,
lands it). A delete forgets both. A task's landing switch: `LandingService.landing_chosen` and the stage engine's. A
lifted `lands` link: `LandingService.links_lifted`. The landing tells the stage engine when it starts and when it fails
(`landing_started`, `landing_failed`), and the links when a task landed (`TaskOrder.task_landed`). Each listener runs
in the move's own call, and what it starts in the background copies that call's `CallContext`: the pull request opens,
and the task lands, as the person who moved it (for an agent's move, its call's). A pull request with `pull_requests`
off: Done opens it and merges it at once.

**Times.** `LandingBinding.stop_wait` (120 s) goes to the stage engine and to the landing: the engine stops the agents
of the column a task leaves (a QA helper's wind-down included) by `stop_wait` after the move, and a landing waits
`stop_wait + stop_grace` (30 s, for the cancel and its record) for the task's agents to stop before it fails with "An
agent session still works in its sandbox". With no binding, the engine keeps its own `STOP_WAIT` (120 s).

**The right to merge is the right to land.** Who may merge into a repository lands its tasks, and who may not lands
none, by any way. A move, an approval or a run start (of an agent of that column) into the column that lands, of a task that lands in a repository, needs
`MoveTask`, `LandTask` (write: a Member has it) and `source_control:Merge` on the repository's pull request (its own
when it has one, else `proposal/<repo>/-`), and no `ApproveStage`: the move is the approval. So do `land_task`,
`discard_landing` and `open_pull_request`, and the steps `land`, `landing:on`, `landing:off`, `git` and
`approve:<the column that lands>` of a coordinator's or a Master's request, for the person who approves it. A move
that goes over another gate on its way needs `ApproveStage` for that one. It is refused before the move (a 403 with
its reason in Nexus), never after, and the refusal names the right to merge and who can give it.

| The task | What the move into the column that lands needs |
|---|---|
| It lands in a repository | `MoveTask`, `LandTask`, `source_control:Merge` |
| Its project names no repository, its landing is off, it landed already, or it is made in the column | `MoveTask`, and `ApproveStage` (admin) when the move goes over a gate of a person, as any gate |

**An agent takes no approval of a person away.** On some workflows agents land a task with no approval of a person
after the build (`workflow.agents_land_alone`: Standard subtasks, whose tasks land on their family's branch). An agent
may not put its task on one when its present workflow waits for a person (`workflow.agent_may_choose`, `InvalidTask`):
else it lands on the project's branch with the right to merge of its person, who approved nothing. A present workflow
that lands nothing counts as one that waits, so two changes don't go around it. `task_workflow` says which ones the
agent may choose (`choosable`). A person chooses any of them for a task they make, and its agents then land it.

No other way goes around it: see "Protection of the landing branches".  Each landing records whom it acts for (`TaskLanding.acting_for`,
from `runs.Acting`, bound by `CallActing` to the call's user). After a restart, a landing that waited for the checks of
its pull request goes on as the engine acting for that person (`on_behalf_of`): their rights decide, and a person who
is no longer active is refused. One with no person fails, for a Retry. A move into Done of a task that landed already
lands nothing, and needs no `LandTask`. `Task.lands` says whether the move would land the task, so a page asks for the
same right as the service.

**Protection of the landing branches** (`protection/`). A landing is a merge that ABI's own forge account makes for a
person who may merge. So nobody else pushes to a branch where tasks land, or merges into it on the forge, an
administrator of the repository neither: people merge in the Code app or in Work.

- *Which branches* (`LandingBranches`, the collection `landing_branches`, one record for each project, repository and
  branch): the project's default branch (`default_branch`, else the forge's), and each existing branch that an open
  task chose to land on or recorded when it was built (`branch_chosen`): the branch it was built on stays protected
  when the project's default, or the forge's, becomes another one. Not a branch that a task makes itself, nor the
  branch of a split task's family: agents push there.
- *On the forge*: `source_control.set_branch_protection(service_only=True)`, as the `api` account. The approvals and
  the checks that a protection asks for stay as they are.
- *In `source_control`*: a write on such a branch (a file, a new branch of that name, its deletion) also needs
  `source_control:Merge` (it asks `WorkService.tasks_land_on` at each write, also before the host starts). This is for each caller: the
  Code app, NATS, the SDK, an API key, an agent. The platform's own publishing (Slides, Documents, Apps) runs as `api`
  or `engine`, which hold that right. While the forge has not named a repository's default branch, each branch may be
  the one; when the records can't be read, the write is refused for now (503).
- *When*: a project gets its repository or another branch (with the branches its open tasks chose), a task chooses a
  branch, records the one it was built on (`TaskBoard.on_base`) or comes back from the archive, and each adoption of
  the workspace, so a project from before gets its protection at the first start. The record is stored before the forge is asked, in the background: no move waits for it.
- *When it is there*, the project says it (`Project.protected`): the forge took it for the project's present default
  branch, and for each other branch kept for its repository. With neither `protected` nor `unprotected`, the first
  answer is not there yet: a reader must not say that the branch is protected. The answer of a write says neither.
- *When it fails*, the project says it (`Project.unprotected`, the Projects page), and each sweep tries again. A failure
  before the record, or the forge's answer, is stored (the document service is away) is one too: the project says that its
  branches could not be checked, and the next sweeps read the projects and their tasks again and ask the forge for each
  of its branches, until each answer is stored. Until then `source_control` doesn't know a new branch. A branch that is
  not on the forge yet gets no protection there (Forgejo, GitHub): the project says so, and it gets it at the first sweep
  after it comes. A branch that has its protection is checked again each hour (`CHECK_EVERY`), with a full read of the projects
  and the tasks, so what somebody took off comes back.
- A branch that is not on the forge any more (deleted, or renamed as the default one was) loses its record at the first
  check that finds no open task and no project default with its name. While one names it, the project says that it is
  not there. A branch that is there keeps its record.
- A project that leaves its repository, or is deleted, gives up its records. The protection on the forge stays: a
  forge administrator removes it there.

Limits:
- The approvals and the checks that a protection asks for hold for ABI's own merge too: a landing waits for them on the
  forge, and fails without them. `service_only` never lets ABI's account go around them.
- When a branch has a rule of its own on Forgejo, a later change of the pattern that held it does not reach it.
- On Forgejo 11, a branch that an older pattern of the repository holds (`release/*`) can be renamed by who may write:
  the project says so, until a forge administrator deletes that pattern and makes it again.
- GitLab applies the most permissive of the rules that hold a branch. ABI does not change a pattern (`release/*`) or a
  rule of the group: the project says which rule lets others in.
- `Task.lands` reads the project's repository only. When a project drops its repository while a task has a pull request,
  the page says that the task lands nowhere, and the server still asks for the right to merge.
- GitHub with `auth: app`: an agent's token is a token of the App, which is the account the protection lets through.
  So there GitHub does not stop a push of an agent to a landing branch. Use a forge where people and agents have their
  own accounts (Forgejo, GitLab) when that matters.
- The check in `source_control` reads the records of the work service in the same engine. An engine that serves
  `source_control` without the work service does not know the landing branches: the forge's protection is then the only
  one.
- GitHub gives a protected branch to one account only in a repository of an organisation, and on a plan that has
  protections: else the project says why.

**A project with no repository.** A task that enters the column that lands finishes with nothing to land when its
project names no repository now, no review started, and no build of it cloned one (`builds.cloned`; for a parent, none
of its subtasks' builds either). Its landing is `landed`, so its links lift and its parent goes on, with
`TaskLanding.nothing = "no_repository"`, and one note says it. `nothing` is None for any other landing and for one
stored before the field. The only copy of the work is in the task's sandbox and files, so that sandbox stays (see
"When the sandbox of a run goes"). It is decided after the task's agents stopped, on a new read of the project
(`LandingService._land_at`); a read that fails finishes nothing, and a Retry tries again.

| The task | Its landing |
|---|---|
| No repository now, and no build cloned one | `landed`, `nothing` = `no_repository` |
| No repository now, and a build cloned one | `failed`: the work may be on a branch there |
| No repository now, and a review started | `failed`: only the head that was reviewed lands |
| A repository, and the branch is not on it | `failed`: the agent did not push its branch |
| Its landing is off | `not_landed`: the work is kept |

The board is not told that such a task landed (`Task.landed` stays False: that mark says that the work is on a branch
for good, and a move into Done of a task that has it asks for no right to land). When the project names a repository
later, the task can land there, with the rights of a first landing.

**Decision: how long such a finish lasts.**
- While the task stays in the column, it stays finished: what came after it goes on, also when the project names a
  repository later, so that naming one does not take back each task that finished before. But it is no longer done for
  good (`builds.landed_for_good`, the one rule of the landing service): with its landing turned off its work is kept
  and can be discarded. A Retry is refused, with what to do, and the finish stays: no build has a clone, so the landing
  would only fail, and what waits for the task would no longer go on. When a build of it cloned the repository since,
  the Retry (`LandTask`) lands it. A read of the project that fails changes nothing.
- When it leaves the column, it is no longer finished: its landing record goes (`_left_done`, or `adopt` after a stop),
  so no reader says "nothing to land" of a task that is worked on. It goes also while the note of the finish is still
  written: the task is not `_at_work` once the finish is saved. The column that lands decides anew.
- A repository named while a landing waits for the task's agents fails that landing (`NAMED_MEANWHILE`): its move asked
  for no right to land, and the Retry does. With no clone behind the task, the reason says to have it built again.
- A session gets its clone only when it starts. So once the project names a repository, an agent whose last session has
  no clone starts a new one, not a resume (`RunService._lacks_its_clone`), and a new build says it in a note
  (`BUILT_ANEW`): the old sandbox keeps what the last build made. A task that goes to the column that lands with no new
  build fails, and the reason says to have it built again (`builds.has_no_clone`). It names the column where the
  workflow builds, not the one of the run it lands: a parent with no build of its own lands its family branch, which a
  reviewer or a helper opened, or no session.
- `TaskLanding.nothing` alone does not tell if a sandbox may go: a landing that failed, or that was turned off, after
  the project named a repository has none, and the old sandbox still holds the only copy. A build with `Run.cloned`
  False says it, and `closing.fate` reads that.

**Decision: who archives the only copy.** `ArchiveRules.auto_archivable` says no for such a task, and for each task with
a run whose session is not closed yet, as its sandbox may hold work that is nowhere else: the work service
never archives it by itself, alone or with its parent. A person can. `ArchiveRules.finished` is the other question,
whether a subtask leaves with a parent that a person archives: it does, also when it holds the only copy of its work.
The pages say it before the person confirms (`check_sandboxes` looks into each sandbox for it).

### When the sandbox of a run goes

A session is only stopped between columns: the next round goes on in it, with its conversation. It closes for good,
and the `agent_session` service deletes its sandbox, once the work of its task is settled. `runs/domain/closing.py`
does it, and `fate` there is the one rule (`closing_test.py` has a test for each row):

| The task | The sandbox of its run |
|---|---|
| Archived or deleted | Goes |
| Landed, or discarded | Goes |
| Landed, by another build than the run's own, in another sandbox | Goes once a look finds nothing in it that is not on the forge |
| Nothing to land, in a project with a repository | Goes once a look finds nothing in it that is not on the forge |
| Nothing to land, as the project has no repository (`no_repository`) | Stays: it is the only copy |
| Landing failed, in conflict, turned off, or in progress | Stays |
| Not finished | Stays: its next round goes on in it |

- **What closes.** Each session that a run of the task started, live or stopped, a helper's too. Never one that a person
  linked by hand (`Origin.LINKED`). `Run.closed_at` records it: such a run never resumes, its reason says so (`CLOSED`),
  and a task that comes back from Done starts a new session.
- **When.** At the event (a move, an archive, a delete, a landing that ends), again after 5, 30 and 120 s, and at each
  sweep of the host while something is left. The sweep also closes the sessions of tasks settled before this rule. A
  project is deleted only once its sessions are closed, else the delete is refused (`WorkUnavailable`). The close reads
  the task again under its lock, and holds only for what the first read said: a task taken back from its archive while
  the close waited gets the look that the archive did not need.
- **No clone.** A build with no clone (`Run.cloned` is False) keeps its sandbox whatever the landing's record says, but
  for a discard: its project named no repository when it ran. An agent that works on no branch (Scoping) has no clone in
  any project: the record alone decides. A run that ended before its sandbox came has none to keep, and closes. A build
  stored before `Run.cloned`, with no base, is looked into, whatever landed since.
- **An older build in a sandbox of its own.** A task can go on in a new session (another person moved it, or the old
  session was lost): that one starts from what was pushed. When its work lands, the landing says nothing of what the
  older build did not push, so its sandbox is looked into. A build in the session that landed goes with it.
- **What counts as work** (`EngineRunSandboxes.look`): commits on no branch of the forge (of the branches, and of the
  head of each work tree), files that are not committed (also one that git ignores, once it was added with `-f`),
  stashes, and a nested repository that can't be read. Not work: files that git ignores, tags, and files outside the
  clone. With no clone, every file of the home but the agent's own (`AGENTS_OWN`). The look runs in the sandbox as the
  engine, with a git that starts no program of the clone or of a repository nested in it: no hook, filter, monitor or
  helper, and no remote. A sandbox that holds work is looked into again after its agent ran, or after 6 hours. One that
  could not be read is looked into again after a minute, then twice as long each time, an hour at most. The answer is
  records that each end with a NUL: a name of a folder can hold any other byte. One with no clear answer is not read.
- **Limits of the look.** A branch that was pushed, then deleted at the forge, still counts as on the forge: the clone
  has its remote reference. What was only staged (its file is gone since, or is another now) is not seen. In a sparse
  checkout, the files left out look deleted: the sandbox stays, and a take-over would commit their deletion.
- **A look at a stopped sandbox** starts it (`CodingEnvironmentService.borrow`), and stops it again only when no other
  look, take-over or agent uses it. An agent that resumes meanwhile keeps the sandbox.
- **The task page says what stays, and why** (`TaskDetail.kept`, `KeptSandbox.why`): `only_copy`, `unpushed`, `unread`,
  `landing`, `failed`, `conflict`, `not_landed`, `in_work`.

**A person who left the workspace** (no role left in it: each workspace on its own). The host checks the people of the
runs every `rights_every` (60 s). Their agent stops, then the engine takes away each key, login and git token of the
sandbox and revokes the token at the forge (`RunSandboxes.strip`), again at each check until all are gone
(`Run.stripped`). It does so as itself, not for the person: IAM gives no identity to one who is suspended or deleted. A
git token that the forge did not revoke is named in the log and in the refusal of a take-over (`KeysStay`). Each run ends by itself, so a sandbox that does not answer holds up no other person, and what becomes
of the sandboxes is settled after, in the background. The sandbox goes by the table; not settled, it stays. Its runs start and resume for nobody. A person
who comes back has their runs back. The threads of their coordinators are marked closed in `coordinator_threads`, also
those of a person who left before the records said it.

**Taking the work over** (`take_over_work`, IAM `TakeOverWork`, level `admin`). A workspace administrator gets the work,
never the session, its chat or its logins:

- With a clone: the sandbox is held (`coding_environment.hold`): it stops and starts again, so no process of the person
  is alive, and nobody but the engine uses it until the push ended. Everything that is not committed goes in one commit of the
  administrator on top of the last commit, and it is pushed to the task's branch with a git token of the administrator
  for this push only. All that is read of the clone is read before the token comes in (`PREPARE`), and the push goes from
  a repository of its own (`SAVE`): no git command reads the settings of the clone while the token is there. No program
  of the clone runs in either. The branch is never forced: when the forge has commits that the sandbox does not have, the
  take-over is refused. The head of the branch is then read at the forge before anything goes.
- With a clone in a sandbox made before ABI chose the main process of its sandboxes: its start can run a file of the
  person (`~/.profile`), so no token goes in it (`PushUnsafe`). The commit that the push would make goes in the task's
  files as a git bundle, `task-<id>-work.bundle` (`save_as_bundle`), and the note says how to get it. It has the commits
  before it too, but for those that the forge confirms on the task's branch, on the run's base or on the default branch
  (`BranchHeads.holds`): the clone alone is not believed. Files that git ignores are not in it. What it does not have is
  named and keeps the sandbox, as after a push. The same work gives the same bytes. When the forge has all of it, there
  is no file.
- With no clone: the work folder goes in the task's files as `task-<id>-work.tar.gz`, without the agent's own hidden
  folders. Over 25 MB it is refused, and the sandbox stays.
- The commit and the note name the administrator as the commits of their own agents do (`git_identity`): no email in the
  name.
- The task is then the administrator's, a note says who took it over and where it is, and the next run is a new session
  that starts from the branch. What could not be saved is named, and keeps the old sandbox.
- While it runs, nothing else touches the sandboxes of the task (`Closing._taking`): no check of the people takes the
  token of the push away, no look starts, no session closes. If ABI stops in the middle, the next check takes the token
  away (`Run.stripped` is False). Until then the person can't use the sandbox, also if they came back: their run is
  given back only after that.
- Saved, but the task could not change hands (the store failed): the page says so, and the next try ends it. It finds
  the commit on the branch, or the same archive in the files, and adds no second one.
- A push that the forge refuses says why, in the words of the forge.
- A call answers within 20 s. A take-over that takes longer goes on: `kept` says `taking`, then why it did not end
  (`Run.not_taken`). Started again after its answer was lost, it finds its own commit on the branch.

**A read error decides nothing.** The task, its runs and its landing are read again under the engine's lock just before
a close. A failed read of the store, of IAM, of the forge or of the `agent_session` service closes nothing, takes
nothing away, and gives nothing back; the next check tries again. A look that fails keeps the sandbox (`unread`).

**Decision: a task that lands once its links lift.** A task moved into Done while a `lands` link holds it lands when
the link lifts, for the person whose move put it into Done (`TaskSource.moved_in`: the newest move into its column in
its history, made by hand), never for the caller that lifted the link (the refresh, as `work`, when a pull request
merged by hand; another person who landed the task it waited for; a person who changed a link, with `LinkTasks`
only). That person's rights stand for the landing their held move asked for, and for nothing more
(`LandingService._lift_refusal`):
- A landing that started since that move (it ran, failed or kept the work) stays as it is: a lift changes nothing,
  and only a Retry (`LandTask` and `Merge`, as the person who asks) lands it. So a link added and removed on a task
  whose landing failed lands nothing.
- A lift by a link made after that move (`TaskLink.created_at`, given to `on_lift` listeners) lends no one's rights:
  it fails for a Retry.
- A held task (`hold_reason`: a hold only the owner lifts) fails for a Retry, as `land(allow_held=False)` refuses it.
- No person (an agent or the work service moved it in): it fails for a Retry.
Removing the link that held the task at the move lands it for the mover: that move asked for its landing, and the
link only put it off.

**Decision: the secret keys of a scan.** The scan's keys are the names of the secrets the agent sessions of the
branch's runs got (`RunSecretKeys`): each launch of a session's agent records the names it gave on the session
(`Session.keys_given`): on its person's own login, not the organisation's key that the login replaces, and only keys
the session's owner may `Use`, recorded before the delivery (a key the delivery refuses before it sends anything is
never recorded; a restart in the middle keeps one that may have been sent). A new session starts with none; one stored
before the names were recorded starts, at its first launch since, from every filled slot of its profile that its
owner may use, as an earlier launch may have given any of them. Where the session records none (stored before and not
launched since, on an enrolled machine, read over NATS, whose message does not carry the names, or not read), each
run's names from its start (`Run.secret_keys`, from the session's copy of its profile, or the profile as its starter
reads it) count only for the keys its starter (the session's owner) may `Use`, checked for them as the delivery checks
it (`RunSecretKeys.usable`): a slot naming a key they may not use was refused, never sent, and the work service never
scans it. With no starter known (a session not read, or a run with no session that recorded nothing), the keys are
checked for the person who moves the task, and a key they may not use stops the landing by its name.

A run with no session is not proof that no key was given, so each run records it (`Run.secret_keys`, `Run.person`), and
the rule is the session's: record first, then start. A run is created with `()`: nothing was given. Immediately before
the start call, and in the same call context, the stage engine records the person it starts for and the keys they could
get (`Runs.recipient`: the filled slots of the profile, read as that person, that they may `Use` in the project's
container); keys it cannot read are None. If that record is not saved, the start call is not made. Then:
- The start is refused (`SessionFailed`, with no branch cut): back to `()`. The scan takes no key from that run, and
  reads no profile for it, so a refused start blocks no landing.
- The result is not known (any other error, such as a timeout over NATS, or a restart of the work service meanwhile):
  the record stays. A session may run with those keys, so the scan takes them as recorded. It asks no right of the mover
  or of the person, and does not read the profile again: a right lost or a profile edited since removes no key.
- The start works: the keys its session got, as above.
So an adapter of `Runs` raises `SessionFailed` for a start only when it knows that no agent was launched. A start that
waits (in a queue, for a free place) keeps `()` while it waits: it records its person and their keys immediately before
its start call, in the context of the same person. A resume that waits keeps the keys its session got. A run stored before the person was recorded keeps the rule of a
starter not known.

What stops the scan says who can go on, by reason (`Unopened`, `scan.unscannable`): the secret service cannot scan a key
(an admin of the secret), it is not known whether a run got a key that the mover cannot use (a person who may use it),
or the profile was not read (a person who may read it). The runs of a branch: each task with a run on it, and the tasks
cut from those (a subtask lands onto its family branch). So a profile deleted later, or a personal profile of another
member, stops no landing: the lander reads no profile. A run with no keys recorded (started before they were, or a
start that could not read them) has its profile's as the lander reads it now; a profile not read then stops the
landing by its name, and the way out is a Retry by someone who may read it, or the profile made again with the same
id and slots. Not in the keys: the bot token of a forge that mints no repository token (`coding_environment`'s
`token_secret`).

**In the holder of the work lease only.** The adoption of a workspace adopts its landings (`LandingService.adopt`:
it reads the board of each project; a landing cut short fails for a Retry, one waiting for checks goes on). Then the
pull request refresh starts (`PullRequestService.start`, every `REFRESH_EVERY` seconds, the projects side by side,
each project's records one by one) as the work service's account (`work`): `builtin.work` gives it
`source_control:GetProposal`, `ListChecks`, `ListBranches` and `GetDiff`, and nothing more. A pull request merged on
the forge moves its task into Done (as the account); its branch delete is then refused, and becomes a note: the branch
stays on the forge until a person deletes it. In process and over NATS alike, where the account's calls carry its own
token. A read that IAM refuses is an answer, not a forge that does not answer (`_unreachable`): `PullFailed`, with its
reason on the record, and nothing else changes; the next read that works clears it. `stop`
ends the refresh, and cuts the landings waiting for checks (`LandingService.stop_waiting`: their records stay, and the
next adoption goes on with them); a fence cancels all of it. A workspace composed while the host stops starts no
refresh, and its landings stop at their wait.

**Decision: the reads of the work account, and who sees a pull request.** `builtin.work`'s four `source_control`
reads are on every resource (`"*"`): the repository of a project is set at run time, and IAM has no condition that
names "a repository placed in a workspace". The account reads only, and only the refresh acts as it; a placement
condition in IAM would let the policy name placed repositories only. `get_landing` gives each reader of the task
(`GetTask`) the state of its pull request and its checks, also one who may not read the repository: they are part of
the task's landing, as its board shows it. Who may not see them may not read the task. The landing's wait for checks is its own
(`runs.LandingWait`, the domain's `_Wait`).

**Operations** (`Work`, NATS, the SDK and Nexus): `get_landing` (`GetTask`: the task's `Landing` and `PullRequest`,
whether one is on its way, and `lands`: whether its landing is on), `land_task` (`LandTask`: land, retry, or with `reopen` reopen and retry),
`discard_landing` and `open_pull_request` (open or update it again, in the background), each with the same rights. Each
starts the work and answers at once; the records change as it goes, and each change is a `work.changed` event of
`task_landings` or `pull_requests` (the change stream sends them to who may list the task). A project's `repository`
(`NewProject`, `ProjectChanges`: empty clears it) needs `UpdateProject` (or `CreateProject`), and the caller must list
its branches in `source_control`; a repository of a named forge must also be placed in the project's workspace
(`iam:PutPlacement`, a platform admin's). An update that sends the stored repository again checks nothing. `pull_requests` turns on and off with `UpdateProject` too.

**Notes for a host.** GitHub's "Automatically delete head branches" deletes a task's branch when its pull request
merges by hand: a new-branch task then finds no branch at Done. A landing with `pull_requests` off, and a family
landing, merge with `LandingBinding.merge_method` (`merge` by default): give the method the repository allows when it
allows only squash or rebase. A project with a repository on an engine whose `agent_session` runs in no sandbox fails
each run at its start (`AgentSessionRuns`: a clone needs a sandbox).

## NATS

**The contract.** `naas_abi_proto/work/v1/work.proto`: one request and one reply for each operation of `Work` and
`WorkSchedules`, on `abi.svc.work.v1.<operation>` (`OPERATIONS` in `adapters/work_nats_contract.py`; the subjects of
each action in `iam_catalog.py`). The caller is the call's `CallContext` (its token): never a field of the message.
A file's bytes (at most 25 MB) travel on the transfer stream `abi.svc.work.v1.transfer`, operations `add_file` (an
upload; the service checks `AddFile` at the open, before a byte is spooled) and `read_file` (the file, then its bytes
in 1 MB frames). A workflow's `definition` is one JSON object (`JSON_OBJECT_FIELDS`): integers stay exact.

**Schedules over NATS.** Each operation of `WorkSchedules` but the files' bytes is a request and a reply (`list_schedules`,
`get_schedule`, `create_schedule`, `update_schedule`, `pause_schedule`, `resume_schedule`, `delete_schedule`,
`run_schedule`, `hand_over_schedule`, `remove_schedule_file`, `preview_schedule`). A request names a schedule by its
id; the service checks the action on the stored schedule's project, as in process. `ScheduleChanges.links` is wrapped
(`LinkList`) so that "keep" and "clear" differ; `clear` is a list of field names; `UpdateScheduleRequest.version` unset
is no check; `PreviewScheduleRequest.count` unset is 3, and `project_id` set checks the preview on that project. A
schedule's files go on the same transfer stream, with the
same limits (25 MB a file, 32 transfers on the engine, 8 for one caller): `add_schedule_file` (an upload, metadata
`AddScheduleFile`; the open checks `UpdateSchedule` on the schedule, `check_add_schedule_file`, before a byte is
spooled; one frame back, the `ScheduleFile`) and `read_schedule_file` (metadata `ReadScheduleFile`; frames: the
`ScheduleFile`, then its bytes). In `iam_catalog.py`, `UpdateSchedule` names the stream's subjects with the upload's
`write`, `GetSchedule` without it. The client's `check_add_schedule_file` opens an upload and closes it unstarted, as
`check_add_file` does.

**Coordinators and Masters over NATS.** Each operation of `WorkCoordinators` is a request and a reply
(`list_coordinators`, `get_coordinator`, `configure_coordinator`, `read_coordinator_log`, `mark_coordinator_read`,
`talk_to_coordinator`, `wake_coordinator`, `list_coordinator_threads`, `open_coordinator_thread`,
`close_coordinator_thread`, `list_coordinator_proposals`, `list_coordinator_requests`, `approve_coordinator_request`,
`decline_coordinator_request`, `get_master`, `start_master`, `new_master`, `stop_master`, `list_master_requests`,
`approve_master_request`, `deny_master_request`, `read_master_output`, `get_coordinator_settings`,
`update_coordinator_settings`). A request names a coordinator by its key and a workspace by its id; never a person.
`list_coordinator_requests` takes `answered` (0 when unset, `MAX_ANSWERED_REQUESTS` 50 at most): after the open
requests come the ones answered last, of the caller's own coordinators that they may read alone, the last answered first
(`CoordinatorRequests.settled`, by the index of `settled_at`). The access is asked before the read, so the number counts
only what is shown. An engine from before the field gives the open ones alone.
A log entry's `details` and a Master request's `action` are JSON objects (`JSON_OBJECT_FIELDS`). The messages of a
request are `CoordinatorRequestEntry` and `MasterRequestEntry` (a `...Request` message is an operation's).

**A run's events** travel on a transfer stream of their own, `abi.svc.work.v1.events` (`EVENTS_PREFIX`), operation
`run_events` (metadata `ReadRunEvents`: the task, the run, `after_seq`). `GetTask` names its subjects (no `write`).
The open checks `GetTask` as the caller and that the run has a session (`NOT_FOUND` else). The producer
(`follow_frames`, shared with `agent_session`'s follows) reads `Work.run_events` as the opener on a thread of its own
and sends `agent_session`'s `FollowFrame`: events in `seq` order, which can skip; the last frame has `end` once the
stay's last event is sent, or the caller may no longer read the task. A failed read of the run that is not a refusal
(`WorkUnknown`, a fault) fails the transfer without `end`: the client opens it again. Its limits are those of `agent_session`'s
follows (long reads): 256 streams on the serving engine, 32 for one caller (`RUN_EVENTS_MAX_SESSIONS`,
`RUN_EVENTS_MAX_CALLER_SESSIONS`); the file transfers keep theirs (32, 8). When the engine drains
(`stop_accepting`), each stream ends without `end`. The client (`WorkSecondaryAdapterNATSClient.run_events`) reads
it as `agent_session`'s client follows a session (`FollowStream`, with `gaps=True`): a reading thread and a bounded
buffer; the first open in the call, sent again on `UNAVAILABLE` as a call is, so `WorkNotFound` or
`PermissionDeniedError` is raised there; a stream that ends without `end` (a drain, an expired transfer) is opened
again after the last `seq` it got, on the next serving engine; a refusal then is raised to the reader, and after
`reconnect_seconds` (60) with no engine, `WorkUnavailable`. The SDK's `services.work` has no `run_events` yet.

**Errors.** Each reply has `error` (a `CallError`) and, for a conflict, `conflict_detail.stored_version`;
`update_workflow`'s refusal also gives `invalid_element`, the part of the workflow it names (`WorkInvalid.element`:
`column:<id>`, `agent:<id>`, `edge:<from>:<to>`, `workflow`):

| Code | Error | Retryable |
|---|---|---|
| `NOT_FOUND` | `WorkNotFound` (also what the caller may not see) | No |
| `PERMISSION_DENIED`, `UNAUTHENTICATED` | `PermissionDeniedError` | No |
| `INVALID_ARGUMENT`, `PAYLOAD_TOO_LARGE` | `WorkInvalid` (also a call that names a workspace and no container: an old SDK) | No |
| `VERSION_CONFLICT` | `WorkConflict`; its `version` is the stored version, when the service knows it. An edit conflict of `update_task` is a field's (`Task.edits`): no version | No |
| `UNAVAILABLE` | `WorkUnavailable`: this engine does not hold the work lease, or no engine answers. Nothing was done | Yes |
| `RESULT_UNKNOWN`, `INTERNAL` | `WorkUnknown`: it may have been done. An `INTERNAL` reply says "internal error" only; the log has the cause | No |
| `BUSY` | `WorkBusy`: a schedule's run now while the task of its last run is open; `busy_detail.task_id` is that task. Nothing was done. No other code fits: the request is right, and it is right again once that task is closed | No |

**The engine.** The engine that has `services.work` serves it: `EngineNATSLoader` starts
`WorkPrimaryAdapterNATS` on it. Each engine answers, and only the holder of the work lease does the work: the others
refuse with `UNAVAILABLE`. A client engine (an API process without the work service) gets
`WorkSecondaryAdapterNATSClient` as its `services.work` from `EngineNATSDependencies.build_clients`. The client sends
a call again while it is refused with `UNAVAILABLE` (0.05 s, doubled, at most 1 s, for `unavailable_seconds`,
default its timeout), never after a timeout. After an upload's start the service may have added the file: only its
own refusals that prove it did nothing keep their class (`PERMISSION_DENIED`, `INVALID_ARGUMENT`, `PAYLOAD_TOO_LARGE`,
`VERSION_CONFLICT`, and `UNAVAILABLE`, sent again); any other (`NOT_FOUND` too, which the transfer host gives for a
session that is gone) is `WorkUnknown` (`NOTHING_DONE_AFTER_START`). A read's refusals keep their class. Its `check_add_file` opens an upload and closes it
unstarted: the service's `AddFile` check, before a route reads an upload's body, and nothing added. A module calls it through the SDK's `services.work`
(`naas_abi_sdk/services/work.py`), which does the same.

## Storage rules

- **Only ABI services.** Documents in the document service, file bytes in object storage. No SQL, no `sqlite3` or
  `psycopg` import, no Nexus migration, no new dependency.
- **Domain code imports no ABI service.** Only `store/` and the `document_*` secondary adapters import the document
  service.
- **One namespace,** `naas_abi_core.services.work`, used as the service itself (`WorkStore.on(root)`). The service
  checks its own `work:*` actions before it reads or writes.
- **Async.** The document service is sync: `WorkStore` calls it with `asyncio.to_thread`, which keeps the
  `CallContext`.
- **The partition.** Each document holds its partition, set at create and never changed (`Partition`): its project,
  else its workspace, else its organisation, else the platform. A project's own document lives in its workspace's
  partition. It holds the named field (`project`, `workspace`, `organisation`) that finds filter on, and
  `_partition`, the partition key of each collection (`CollectionSpec.partition_key`). A move to another partition is
  a create, then a delete. A read gives the partition (`Stored.partition`), and a `Delete` names it.
- **Ids are unique across partitions by construction:** a platform counter, or the partition (or its organisation) in
  the id. The SQL adapters refuse a write of an id that another partition holds: `PartitionMismatch`, or
  `VersionConflict` for a create-only put. A partition key goes into ids, so it is printable ASCII without a space,
  `/`, `\`, `?`, `#` or `%`.
- **Unique fields apply per partition** (the document port's rule for a collection with a partition key).
- **Schemas.** Each document holds `_schema`. A collection names its current shape and the upcasts from older shapes
  (`Collection.upcasts`); reads upcast at the adapter boundary. A new field needs no migration.
- **CAS replaces locks.** Writes use `if_version` (0: create-only). A model read from a store carries the version it
  was read at (`version`, ignored by equality); a save of something changed since is refused. This holds for workflows,
  projects, workspace settings and organisation settings (`WorkflowChanged`, `ProjectChanged`, `SettingsChanged`). A
  domain that writes for no one reads again and writes again on a conflict.
- **A read asks for each document once.** An operation that only reads runs in `one_view()`: a `get` or an `all` it
  repeats is answered from the first one. Each write of the same view forgets what it read (`WorkStore._change`), and a
  loop that reads again to see a change calls `look_again()` first. A view that waits for a lock reads nothing before it
  has it, nor side by side with it: a task's page reads `board.view` first, alone, then its other parts. The port of the
  board gives the tasks of one project (`tasks(project_id)`): a whole board reads its projects side by side.
- **One read for all who ask at once** (`host/shared_reads.py`). After a change, every open board reads the same. Who asks
  while a read runs waits for the next one, so no answer is older than its question. It runs as the engine: it decides
  nothing for a person. What each caller may see is filtered after it (`WorkService.board`).
- **A task's text is kept** in memory (`_Bodies`, 16 million characters for each `WorkStore`: all workspaces of the
  host together): a body never changes under its id.
- **A check reads the card alone:** `get_task(task_id, card_only=True)`, not the task's page.
- **Counters.** One document per partition and name, moved by CAS (`WorkStore.next_number`). Workflow ids count per
  workspace; project, task and file ids count on the platform; note ids count per project.
- **Idempotency keys.** A task made by a schedule fire, a proposal or a coordinator carries a key with a sparse
  `unique` (`idempotency_key`, or `schedule_id` with `scheduled_for`): a repeat finds the task. The board finds it in
  any project first; the `unique` holds per project only (the task's partition), so two creates with one key at the
  same time in two projects can both go through. For a schedule fire, that would be two fires of one due time at the
  same time, one before a move of the schedule to another project and one after it. With the work lease, that cannot
  happen: only its holder fires, and two fires of one schedule never run at the same time in it (the schedule's run
  lock). A fire after the move finds the task the first one made (`host/schedules_tick_test.py`).
- **Unique names.** A copied `name_lower` field, unique together with its scope (`workspace`), in the scope's
  partition: projects and workflows live in their workspace's.
- **Files.** Bytes go to object storage first, then the metadata document. A sweep removes orphan bytes.
- **Large fields** that a list view does not need are documents of their own (a task's body, a coordinator's output).

## The board's documents

The board of a workspace reads its projects one by one (`ProjectDirectory.ids`): no read takes every task of the
platform. Task ids, file ids and project ids are unique on the platform (counters `tasks`, `files`, `projects`); note
ids count per project.

| Collection | Id | What |
|---|---|---|
| `task_cards` | `<task>` | What the board shows, about 1 KB: stage, rank, title, agents, `stage_ops`, `family_ops`, the body it names. Its version is the task's version. Unique: `idempotency_key`, and `schedule_id` with `scheduled_for` |
| `task_bodies` | `<task>:<nonce>` | Description, summary, choices, `after`, stays, edge counts, votes. Never changed: a save writes a new body, then the card naming it, then deletes the old one |
| `task_agents` | `<agent session>` | The task an agent works on. Written before the card that names the agent; counts while that card names it, and for `LEASE` (60 s) after it was written, since its card may be on the way. Only the writer that made it undoes it (its nonce) |
| `task_events` | `<task>:<seq>`, or `<task>:<version>:<op>:e<n>` | A task's history. An event of a change is written create-only and marked real after the card. A move that sends the task back to its build column is a review round: `sent_back`, the round's `note_id`, and the `head` of its branch, written once after the move (`_schema` 2; a shape-1 event reads as no round) |
| `task_notes`, `task_note_comments` | `<project>:<note>`, then `:<n>` | A note with its comments; above 1.5 MB, the comments are documents of their own, written first. `key`: the idempotency key of the send-back that wrote it, found again by `of_key` (`_schema` 2; a shape-1 note has none) |
| `task_files`, `task_uploads` | `<file>`, `<upload>` | File metadata; an agent's upload. Bytes in object storage: `work/files/<project>/<file>`, parts `work/uploads/<project>/<upload>/…` |
| `task_links` | `<task>` | A task's own links to the tasks it comes after (at most 10), with `comes_after_ids` and `after_projects` for reads the other way |
| `board_settings` | `<workspace>`, `platform` | A workspace's board settings, over the platform's defaults |

- **A family change** (a split, a family archived or unarchived, a retarget) stages each subtask's change in its card,
  then commits by CAS on the parent's card (`family_ops`), then settles each subtask. A reader shows a staged change
  only once its op is in the parent's `family_ops`: never half a family.
- **History** follows the stage-change protocol below for every change written with events: moves, edits, archives.
  The board keeps the real events (`TaskEvent`), and its sweep rule (`TaskBoard.sweep_history`) marks real or deletes
  the others. An edit of a title or description carries the version of the field it started from (`Task.edits`).
- **Access.** A task, a file or an upload is read by its id, in any project: links reach tasks of other workspaces, and
  the board reads them to name them. The board checks that a file belongs to the task asked for; `WorkService` checks
  the caller's `work:*` action on each task it reads or changes, on the task's own project, never on a request's.
- **The card's state.** A board read (`Work.board`) gives, with the tasks, one `TaskState` per task, in the same
  order: `held` (why the service no longer starts its agents by itself: its `hold_reason`, read with the workflows as
  saved now), `after` (the tasks it comes after that have not landed) with `after_hold` (what they hold back now: its
  build, `starts`, or its landing, `lands`), and `runs` (the newest run of each agent of the column the task is in,
  newest first; no time tells a run of this stay in the column from a run of an earlier stay there). The runs are read
  once per project (`project_sessions`), not per task. An archived board gives empty states and reads no runs. The
  state is what a card shows; the task panel reads the whole task.
- **A board read of named tasks.** `Work.board(task_ids=...)` (at most `MAX_BOARD_TASK_IDS`, 100) gives only those
  tasks, within the other filters, in id order, with their states: each task's family is read
  (`TaskRepository.of_family`: the owner, then its subtasks by the indexed `parent_id`), and each task's links
  (`TaskOrder.state`) and runs (`RunService.sessions`), never the rest of its projects. A task that does not exist, of
  another workspace (whoever reads), or that the caller may not list, is left out. As a whole board read, it does not wait for the board's changes in
  progress (`TaskBoard.views`; `view`, for the task page, does). The live board reads its cards again this way after
  a change.
- **`fixed` of a few tasks reads their families.** `TaskBoard.fixes` learns whether a task has subtasks from its
  family (`of_family`) for up to `FIND_ONE_BY_ONE` tasks, and from their projects only for more. A run's task
  (`BoardTasks.task`), a card's runs and the work after a move read one task's: never its whole project.
- **A family change is done once committed.** After the parent's CAS, each subtask is settled and each old body and
  reservation cleaned on its own; a conflict there (a subtask saved from its committed state) is left to the sweep.
  A subtask whose earlier family change is committed but not settled is staged from that change's state.
- **A commit of an upload** records its plan first (file ids, names, the files it replaces, time, signer): a repeat
  commits the same files and never forgets one the first attempt attached. The bytes of a planned commit are not
  orphans for the sweep.
- **Reads of file bytes.** The object storage port has no ranged read: a read of a chunk opens the object's stream
  and seeks to its offset; on a store whose stream doesn't seek (S3), it reads and skips the bytes before it. An agent
  that reads a 25 MB file in 512 KiB chunks then downloads about 625 MB from such a store. A ranged read in the port
  (or a read of the whole file per agent request) fixes this.
- **Sweep rules** of the document adapters: `DocumentTaskRepository.sweep` (staged family changes, orphan bodies and
  reservations) and `DocumentTaskFileRepository.sweep` (idle uploads, bytes and parts no document names). A loop that
  runs them comes with the API.

## The schedules' documents

| Collection | Id | What |
|---|---|---|
| `schedules` | `<project>:<schedule>` | A schedule with its template, times, last run and file metadata (`files`, `file_ids`). Its `revision` is the schedule's version. Bytes in object storage: `work/schedules/<schedule>/<file>`. `paused_reason` is indexed (the tick's owner check) |
| `schedule_jobs` | `<schedule>` | The due index, in the platform's partition: one entry per active schedule, with its workspace and `next_check` (see "Schedules on jobs") |

- **Ids** count on the platform (counters `schedules`, `schedule_files`). The schedules of a workspace are read
  project by project (`ProjectDirectory.ids`); a schedule or a file is read by its id in any project. A find by file
  id uses `contains` on `file_ids`, which can scan the collection.
- **Bytes first, then the schedule**; a delete removes the schedule, then its bytes.
- **A change of project** writes the schedule in the new project's partition with the same schedule id, then deletes
  the old document by CAS (`must_exist`). While both exist, the older document counts. A move whose old document
  changed meanwhile deletes its copy and is refused (`ScheduleChanged`); one whose schedule was deleted meanwhile
  deletes its copy too (`LookupError`), so a deleted schedule never comes back.
- **A fire** (`Schedules.fire`, what a schedule's job calls, at least once for each due time) skips while the latest
  task it made is open, looks for the task of its due time, else makes it: the board holds `schedule_id` and
  `scheduled_for` unique together in a project, and finds them in any project first, so a repeat finds that task.
  Two fires of one due time at the same time, on the two sides of a move of the schedule to another project, could
  both make a task; the work lease keeps them apart (see "Idempotency keys"). Then it records the run on the schedule by CAS, on top
  of what another process saved meanwhile (the newer latest task stays). A refusal of the board (`RunFailed`) is
  recorded; when the board or the store does not answer, or the schedule changes while its owner's access is checked,
  `fire` raises, records nothing and leaves the due time, and the job fires again. `fire(at=…)` takes the time the job
  was due: a job that fires early by this process's clock still runs.
- **Jobs.** A schedule's job is registered after the schedule is saved, and removed when it is paused or deleted,
  from the schedule as stored then, while changes are held. `Schedules.sync_jobs` puts right what a stop between the
  two left, and drops the reason of a schedule paused for its owner once the owner is back (a paused schedule has no
  job to fire it): the host runs it at the work lease start, and the tick starts its owner part when IAM changes (see
  "Schedules on jobs").
- **Sweep rule** of the document adapter: `DocumentScheduleRepository.sweep` (the copy a stopped move left, and bytes
  no schedule names).

## The runs' documents

Runs are read by task or by project: no read takes every run of the platform.

| Collection | Id | What |
|---|---|---|
| `runs` | `<task>:<run>`, or `<task>:<version>:<op>:run` (`<run>` alone for the older ones) | One agent session of one agent on a task, for one column. A run that starts with a move of its task holds the move's `op` and the card's `task_version`, and is `real` once the card is saved |
| `run_briefs` | `<task>:<session>` | The join brief of an agent session you linked by hand, saved by CAS |
| `project_recipes` | `<project>` | What a project's tasks run for each agent of its workflow, instead of its recipe: one document per project, saved by CAS |
| `task_landings` | `<task>` | The task's latest landing, or what became of its work with landing off: one document per task, saved by CAS |
| `pull_requests` | `<task>` | The task's pull request as the forge last answered, or why it has none: one document per task, saved by CAS; `open` is indexed for the refresh |
| `landing_branches` | `<project>-<digest of the repository and the branch chosen>` | A branch where the project's tasks land, whether the forge protects it (`protected_at`, `checked_at`) and why not (`error`). `key`, the repository's lower-case id, is indexed: `source_control` reads the branches of a repository over every workspace |

- **The stage engine** (`RunService`) starts, prompts, resumes, cancels and stops agent sessions through the `Runs`
  port, and follows the board (its listeners) and the agent sessions (`session_changed`, the `RunEvents` port). A
  run's agent session id is its only link to the agent: the sandbox, its checkout and the agent's events are the
  `agent_session` service's. Only a link made by hand (`AgentStay.by_hand`) becomes a run of origin `linked`
  (`agent_linked`): a session the engine started has its run already. That run may have stopped before the link is
  heard (the task left the column while its agent started), and a `linked` run made from it would keep the next
  column's agents from starting.
- **A start from Ready.** You start an agent of the next column while the task waits for you: the board moves the task
  and calls back between the move's events and its card (`TaskBoard.begin`'s `in_flight`), where the engine writes the
  run create-only with the move's op. Each attempt of the move writes its own run; the engine marks real the one the
  card names and deletes the others, also when the move fails after its card is saved. Readers take a run as real
  only when it is marked real or its `<op>@<task_version>` is in its card's `stage_ops` (`is_real_run`):
  the engine, `RunsColumnSessions`, and `RunsTargetRules` (which reads the cards from the board's task repository).
- **Entries that leave `stage_ops`.** Before a card drops its oldest entry, the board marks real its events and, through
  `TaskBoard.on_stage_ops_leaving` (bound to `RunService.mark_real`), its runs.
- **Adoption at start** (`RunService.adopt`), project by project: a STARTING run becomes FAILED (a start) or STOPPED (a
  resume), but one that waits for a place goes back in the queue; a run of a move its card names is marked real; every other run of a move is deleted, whatever the card's
  version: at start nothing is in flight, as one engine writes the runs of a board.
- **One engine per board.** A task's starts and resumes are decided one at a time within one process (`_task_lock`);
  runs are saved by CAS. Two processes that run the engine for the same board could both start the same agent: the
  API's composition runs one.
- **Landing.** `LandingService` lands a task that enters the column that lands (Done, on Standard): with git through
  `Lander`, or through its pull request (`PullLanding`) when its project has a forge and pull requests on. Entering
  QA opens or updates the pull request (`PullRequestService`); a refresh reads the open ones project by project. Done
  merges only the head that was reviewed at QA (see "Landing on `source_control`", "The head that Done merges"). Each
  service keeps one lock per task within a process, and reads a record under that lock before it saves it. A landing
  or a record saved by another process since it was read is not overwritten (`LandingChanged`, `PullRequestChanged`):
  the service logs it, and a caller that would go on with the saved record stops there. A Retry or a discard is
  refused ("saved elsewhere meanwhile"), a failure whose end is lost is not heard, and the next event reads the record
  again. An error that no step names (the store, a forge or git adapter failing in a way it doesn't say) ends a
  landing failed (`LAND_BROKE`) and a discard not landed (`DISCARD_BROKE`), never left running until a restart.
  "Where each task's work stands" (`RunsLandingStatus`) reads the runs, the landings and the pull requests of the
  tasks' projects, one read of each per project, and applies the rule for readers to the runs.
- **The forge stays behind ports.** Landing is forge only: `Lands`, `Forges` and `Retargeting` are the project's
  repository on `source_control` (see "Landing on `source_control`"). The git ports (`Landing`, `BaseUpdates`,
  `RetargetGit`) and the git steps over them (`Lander`, `Retargeter`) stay, but no host binds them. `Lands` raises
  `GitRefused` (a branch the agent did not push) and `LandingFailed` (with the forge's reason); `Forges` raises the
  `Pull*` errors. A change of branch gives the board each refusal as `RetargetRefused` (InvalidTask on the board). A
  task that has a pull request lands through the repository on its record, whatever became of the project's.
- **Briefs name operations, not commands.** Each operation an agent is told to run is a name of `runs/domain/
  operations.py` (`task.move`, `coordinator.escalate`…), which the agent has as a tool of the MCP server `abi`: its
  name with `_` for `.` and `-` (`task_move`). A fresh run brief says so once (`briefs.OPERATIONS_ARE_TOOLS`). The
  tools and their arguments are one table, `runs/domain/agent_tools.py`: `TOOLS` (the coordinators' and the Masters'),
  and `TASK_TOOLS` (a run's agent's, which ABI's MCP route carries out over `WorkService.agent_task`). So a run's
  brief names only operations with a tool (a test reads every one). Landing has none: a landing agent whose way is clear
  writes a note and stops, and a person who may land it (who may merge into its repository) lands the task again with
  Retry. `secret.run` and `secret.list` have none for a
  run's agent yet: its brief lists the project's secrets by name and says to ask. The board's refusals to an agent name
  the tools too. The grant of a secret to one sandbox is the `agent_session` service's.

## Landing on `source_control`

Landing is forge only: no git runs in the work service. The agent commits and pushes its task's branch from its own
sandbox; QA opens a pull request on the forge, and Done merges it. No sandbox has to be alive at QA or at Done, and that of a
task goes once its work landed ("When the sandbox of a run goes").

**The head that Done merges.** Done merges only the head that was reviewed: the first head of the task's branch read
in the task's last stay in the column that opens its pull request (QA on Standard). The record holds the review as a
fact, not only as `pushed`: `PullRequestRecord.review_entered` (the stay started a review) and `reviewed` (the head it
read; None until a read finds the branch). `pushed` stays the lease of the next push. The guard fails closed:

- Each entry into the column (`PullRequestService.task_moved`) starts a new review: it saves `review_entered` and
  forgets the old `reviewed` before anything is pushed. The first head that the stay reads becomes `reviewed`, whatever
  comes of it: a pull request, nothing ahead of the target, no target on the remote, or a failed open after the read
  (`Lands.push` gives the branch's head with `nothing` and `unpushed` too). An entry that failed before any read (the
  push step itself failed, or the branch is missing) leaves `reviewed` None: the next `open` or `retry` in the same
  stay reads the head, and it becomes `reviewed`. The reviewed head is the head the stay read, also when the pull
  request could not be updated at it: the reviewer sees the branch in the Changes tab, which reads the branch, not the
  forge's pull request. An entry that gives the task no pull request (the project names no
  repository, pull requests are off, a subtask, landing off) starts no review and forgets both, unless the record has a
  pull request the work service follows.
- A re-open in the column (`open`, `retry`) never moves a `reviewed` that the stay already read: a branch at another
  head fails the record with the reason, and nothing is opened or updated. The refresh never changes it either: a push
  during QA shows as the record's `head_commit`.
- Done reads the branch's head again (`Lands.push`), right after the secret scan and before "nothing to land" or "not
  pushed". A record that started a review, or has a pull request the work service follows, needs `reviewed` equal to
  that head. Otherwise nothing merges: the landing fails with "PR #N's head moved after the review at <sha>: it is <sha>
  now, so nothing merged", "The task's branch moved after the review at …" (no pull request yet), or "… has no head
  that was reviewed" (`HeadNotReviewed`). Nothing is published, so `pushed` and `reviewed` do not change. A branch put
  back onto its target before the task entered the column again was read there, so it ends as "nothing to land", as
  before. The pull request on the forge follows its branch, so it shows the new head (and `read_for_landing` keeps it
  as `head_commit`): a person could still merge it there by hand.
- `PullLanding.takes` treats a record that started a review as taken, even with no pull request number: it never
  falls back to a merge of the branch as it is now (`Lands.land`), even when pull requests were turned off or the
  project names no repository after the review. The landing fails with the reason, and the text says to fix it (the
  target branch must exist), then Retry, or to move the task to QA again.
- The merge is pinned to that head (`merge(head_sha=...)`): a push between Done's read and the merge is refused by the
  forge, and the landing fails with "PR #N's head moved after it was read at <sha>". A forge that still shows another
  head after `head_tries` reads fails the same way (a Retry helps only if the forge was slow). A record with no head
  that the work service pushed merges nothing.
- After a failure a Retry refuses again, since the record still holds the head that was reviewed. The text says what
  to do: move the task back to QA (or send it back), which reviews the new head, then move it to Done again. A task
  with a pull request whose project turned pull requests off, or names no repository, gets no new review in QA: its
  text says to turn them on again (or name the repository again) first.
- Only a task that never started a review (`pull_requests` off at QA, or QA skipped) has no head that was reviewed:
  Done opens the pull request and merges it at once, but only at the head that its landing was approved at
  (`TaskLanding.approved`, below). A branch pushed to, put back or deleted since, or a head that was not read, opens and
  merges nothing, and the record keeps no head: a person's Retry takes the new one. Done saves the head as `reviewed`
  when it opens the pull request, so a Retry (failing checks, a slow forge) or a resume after a restart merges only it.
  A record from before repositories (a
  number, no repository) counts as none. A record of shape 2 reads with `reviewed` = `pushed` (`_reviewed_as_pushed`).
- A task that lands on a new branch: QA puts its branch onto the new branch (`SourceControlLands._put`), so `reviewed`
  is the new branch's head, a merge commit after the first round. The record also keeps `reviewed_from`, the head of
  the task's own branch read with it (`PushResult.branch_commit`; the same commit as `reviewed` for any other task).
  - A re-open in QA pins the push to it (`PushSpec.pin`): a branch with work at another head is put nowhere
    (`HeadNotReviewed` before `_put`), and the record fails with the reason, as above.
  - Every landing in a repository also keeps the head that its branch had when it was approved (`LandSpec.approved`): a
    branch pushed to since lands nothing. The board reads that head just before it saves the move into the column that
    lands (`TaskBoard.read_landing_heads`, `LandingService.head_now`), not under its lock, and keeps it on the move's
    event (`TaskEvent.head`, `MovedIn.head`). So a landing that a link holds lands, when the link lifts, the head of the
    move and not a later one. The landing keeps it too (`TaskLanding.approved`), for a restart and a retry.
  - Only a person's Retry takes the head that the branch has now. A retry by an agent (`task.land` of a landing agent,
    `coordinator_retry_landing`) lands the head that was approved last, and fails again when the branch moved.
  - A head that was not read (the forge did not answer, or the move is older than this rule) fails the landing for a
    person's Retry (`NO_HEAD_KEPT`). The move itself is not refused.
  - Each merge also names the branch it is for (`target_branch`). One that went into another branch all the same fails
    the landing, which says that the code is on that branch (`ProposalMergedElsewhereError`).
  - Done lands such a task through `Lands.land`, its pull request left open, as before, but pinned
    (`PullLanding.reviewed`, `LandSpec.pin`): a task branch at another head, gone, or put back onto the new branch,
    merges nothing and fails with "The task's branch moved after the review at …" (`HeadNotReviewed`, before "nothing
    to land"); one that started a review and read no head fails with "… has no head that was reviewed", before
    `Lands.land` reads anything. The merge onto the new branch is pinned to that head (`head_sha`), and a push between
    the read and the merge fails the same way. Pull requests turned off after the review change nothing of this.
    Only a new-branch task that started no review lands its branch as it is now: one that never entered QA, or
    whose origin branch the work service doesn't know (no `made_from`, no `new_from`), as QA opens no pull request for
    it and starts no review.
  - The git `Lander` (not bound) can't hold a landing to a head: it refuses a pinned `LandSpec` or `PushSpec`
    (LandingFailed), so a composition that binds it never merges an unpinned head.
  - A record of shape 3 reads with `reviewed_from` = `reviewed` (`_reviewed_from_as_reviewed`): for a new-branch task
    whose new branch took the work as a merge, the branch is not at it, and Done lands nothing until QA again.

**The repository.** `Project.repository` is the `source_control` id of the repository the project's tasks land in:
`acme/app` on the default forge, `github:acme/app` on a named forge. None: it names none, and nothing of it lands.
The catalog checks its shape only (`repository_ok`); the service layer checks that the caller may read it. The shape is
`coding_environment`'s rule (`CodingEnvironmentPorts.repository_ok`), copied, since the domain imports no service: a
project names only a repository a build can clone. `projects/domain/repository_id_test.py` and
`coding_environment/tests/repository_id_test.py` hold the same cases. A project
document of shape 1 (a forge detected from its git remote, its reason, its time, the host confirmed for its token)
reads as one with no repository (`_schema` 2, `upcasts`). `ForgeInfo` and `PullRequestRecord.forge` hold the repository
id (`ForgeInfo.forge_name`: the named forge, None for the default one). A pull request record of shape 1 reads with no
repository and no number (`_no_repository`): its pull request is none the work service follows, so nothing reads,
merges or closes it, and its reason keeps its link. `PullLanding` also lands a record with a number and no repository
as one with no pull request.

**The bound ports** (`runs/adapters/secondary/source_control_landing.py`, `projects/adapters/secondary/
source_control_branch_lister.py`, `runs/adapters/secondary/secret_service_scan.py`):

| Port | Adapter | What it does |
|---|---|---|
| `runs.Forges` | `SourceControlForges` | `detect`: the project's repository, or "no repository" with the reason. `open_or_update`: the open proposal for the same head and target, else `create_proposal`; `update_proposal` when the title or the body changed. `pull_request`: `get_proposal` (its `head_sha`) and `list_checks`, as the forges' adapters map check states (a success whose conclusion is `skipped` or `neutral` is SKIPPED). `mergeable` is True when the forge says it merges, else None, never False: `source_control`'s False is a conflict or much else (a pipeline running, approvals missing, a draft, a forge still checking), so the refresh never sends a task back for a conflict it can't tell; Done's merge does (`MergeConflictError`). `merge`: a failing check is named first, then `merge(head_sha=...)`: `ProposalHeadChangedError` is `PullHeadChanged`, `MergeConflictError` is `PullConflict`, `MergeBlockedError` is the forge's reason. `close` (its comment first, best effort), `reopen`, `set_base`: `update_proposal` |
| `runs.Lands` | `SourceControlLands` | `push`: the head of the task's branch (`list_branches`); none is `unpushed` ("the agent did not push its branch"); nothing ahead of the target (`get_diff`) is `nothing`; a value of a secret is `secrets_found`. A new-branch task's work goes to its new branch: made at the task's head when the forge lacks it, else, while it is where the work service put it (`lease`), the task's branch merges into it through a proposal pinned to the head (with `pin`, only while the task's branch is at that head: else `HeadNotReviewed`, and nothing is put there); `branch_commit` is the head of the task's branch it read; the new branch is never deleted, as it is the head of the task's pull request, which GitHub and Forgejo close when its head branch goes. A conflict there is git's refusal (merge the new branch into the task's branch, push again), and the proposal that tried it is closed. `land` (Done with pull requests off, a subtask onto its family branch, a new-branch task onto its new branch): a base the forge lacks is made from `create_from` (`create_branch`; for a family branch, what the parent's work is cut from, `builds.whole_cut_from`: a parent's new branch is not on the forge before the parent's own review), then a proposal is opened and merged at once with `head_sha`; with `pin`, a task's branch at another head, or gone, lands nothing (`HeadNotReviewed`, before "nothing to land" and before a branch the agent did not push is git's refusal), and a push between the read and the merge is `HeadNotReviewed` too; a conflict is `conflict`; the task's branch is deleted after. `merged`: deletes the task's branch (gone already is fine), unless it holds more than what merged or someone pushed to it since. After a merge (and when there is nothing to land), a branch the forge does not delete (protected, a delete the caller may not make, no answer) is a note on the landing, never a failure: the work landed, and a Retry would fail the same way. `discard`: deletes the task's branch, and a new branch that holds nothing its origin lacks; the landing service closes the pull request |
| `runs.DefaultBranches` | `SourceControlDefaultBranches`: the default branch of a repository that has one (`list_repos`), read as the protection reads it, as the `api` account |
| `protection.LandingBranchRepository`, `protection.BranchProtection`, `protection.ProjectPlaces` | `DocumentLandingBranches`; `SourceControlBranchProtection`, as the `api` account; `BoardProjectPlaces` over the projects catalog and the board |
| `runs.Retargeting` | `SourceControlRetargeting` | The new target must be a branch of the repository (`list_branches`), or, for a new branch, is made from the old one. An `origin/` before either name is dropped: the forge has branches, not remotes. The runs and the landings record it; `PullRequestService.rebase` moves an open pull request onto it (`set_base`), and one the forge does not move keeps why on its record until the next push moves it |
| `runs.SecretScan` | `SecretServiceScan` | The secret service's scan (`Secret.scan`) of the texts, with the keys of the secrets given to the project's agents |
| `projects.BranchLister` | `SourceControlBranchLister` | The repository's branches (`list_branches`); `fetch` reads nothing more |

**The caller.** Each `source_control` call and each scan runs with the `CallContext` of the work operation: the adapter
calls the sync service in a worker thread (`asyncio.to_thread` copies the context). The domain holds no context. No
token passes: `source_control` holds each forge's login, and IAM decides each step (the person who moves a task to
Done needs `source_control:Merge` on the repository). On the default forge, when it has user accounts (Forgejo),
`source_control` opens each pull request of a landing as the forge user of the person who moved the task, also when an
agent's account acts for them. Else the forge's own account opens it, and `source_control` ends the pull request's text
with "Opened for <name>." (`source_control/AGENTS.md`, "Who opens and merges a proposal"). **The forge's own account
merges it**: the branches where tasks land are protected, and only that account merges there. It merges for the person
who moved the task to Done or asked for the landing (`TaskLanding.acting_for`), who needs the right to merge; the
task's history names them, and the forge names its own account. Where the protection is not in place yet, or could not
be made, the merge is the person's on the forge. `SourceControlForges.open_or_update` keeps that line when the task's title or text changes. A
forge or an IAM that does not answer never changes who opens or merges: the step fails, for a Retry. A close, a reopen,
a comment and a change of the base stay the forge account's. The scan is the one exception: it is the work service's own check,
so each call of `Secret.scan` runs as the work service's account (`work`, which holds `secret:Scan` and no `Get` or
`Use`), and the person who moves or lands the task needs no `secret:Scan`. Only the landing path asks it (before a pull
request opens and before anything lands), over the files the branch brings, for the keys the task's runs got: only
keys their starters may `Use` (see "the secret keys of a scan"), never from the caller: no route, tool or request
gives a scan its keys or its texts. So the work service never tests a branch for a key that the people involved could
not hand to a sandbox. Each scan is recorded with the person
who moved the task (`scan_branch`: the keys, those found, those not scannable; names only). A finding gives the key, the
commit and the file, never the value. A scan that fails opens nothing and lands nothing. A person's direct call of
`Secret.scan` still needs their own `secret:Scan`.

**The scan.** Before a pull request opens and before anything lands, the lines each changed file adds since the target
(the patch's `+` lines, or the whole file at the branch's head when the forge gives no patch, or a patch with no hunk,
such as git's "Binary files … differ") go to `SecretScan`. Each path is read once: Forgejo's compare lists a file once
for each commit that changes it, with no patch, so a path with more than one entry is read whole at the head. A file
that is not at the head (added, then removed or renamed) lands nothing and is skipped. The forges give a missing file as
a missing repository (`RepoNotFoundError`), so the adapter skips it only once the root of the head answers: a missing
repository or head still stops the landing. A file the forge gives with a size but no text and no bytes (GitHub's blob API can) can't be
scanned: it stops the landing, by its path. A file list the forge cut (`Diff.truncated`: GitHub at 300
files, GitLab's overflow) stops it: nothing opens and nothing lands, as a file left out could hold a value. A
found key stops it: the result names the secret and the file, never the value, and the task goes back to its builder.
The agent pushed the branch before the scan, so the value is on the forge already, in the branch and in an open pull
request of the task (a rewrite does not take old commits off the forge: GitHub keeps `refs/pull/N/head`). The note says
so, names the pull request, asks for the secret to be rotated first, and tells the builder to rewrite the branch in its
sandbox and push it again (`--force-with-lease`).
No secret value enters the work service: the secret service compares. A key it cannot scan (gone, or not the caller's
to scan) stops the landing too, by name (`SecretsUnopened`). The scan takes at most `MAX_SCAN_KEYS` keys and
`MAX_SCAN_CHARACTERS` characters a call: the adapter sends the keys in batches, and the texts in pieces of half that
size, a long text in pieces that overlap. The secret service scans for a user only: a landing with no person in its
`CallContext` (the engine alone) scans nothing, and stops by name.

**A conflict** on the forge merges nothing: the landing ends `CONFLICT` and the task goes back to its builder, with a
note to rebase the branch onto the forge's target in its sandbox and push it again (`--force-with-lease`). The note
gives what the forge said of the conflict (`PullConflict.detail`, `LandResult.conflict_detail`, on one line and at most
`CONFLICT_DETAIL` characters): Forgejo names the paths changed on both sides. It is not a git refusal: no landing agent
starts.

**Not bound** (forge-only landing does not use them): `runs.Landing`, `runs.BaseUpdates`, `runs.RetargetGit`, and the
git steps `Lander` and `Retargeter` over them.

**Removed:** `runs.ForgeTokens` and the token argument of every `Forges` call (`token_secret`, `token_goes_to`, the
tokens' uses), `runs.ProjectSecrets` and `SecretMasks` (the values a scan looked for), `projects.ForgeDetector`,
`ProjectForge`, and a project's `forge_reason`, `forge_detected_at` and `forge_trusted`. The board's own
`board.ProjectSecrets` (the upload scan) stays as it is.

**Tests.** The `Forges` contract runs on `InMemoryForges` and on `SourceControlForges`; the `Lands` contract on
`SourceControlLands`; both on `source_control`'s own service over its in-memory adapter, on the default forge and on a
forge named `github` (`runs/adapters/secondary/in_memory_source_control.py`: file contents by commit so that a diff has
patches, checks, conflicts, merge refusals, cut file lists, a diff with each commit's files as Forgejo gives it, file removes and renames, binary patches, proposals the forge does not call mergeable,
protected branches, a proposal closed with its head branch), behind one `SourceControlService(default, forges={"github": ...})`, which routes `name:owner/repo` ids. The `SecretScan` contract runs
on `InMemorySecretScan` and on `SecretServiceScan` over the secret service. `runs/domain/landing_scenario_test.py` runs
the board, the landing and the pull requests on these adapters, on both forges.

## Changes and review rounds

People read a task's changes on the forge, and send the task back to its builder with line comments, one round at a
time.

**A round** is a move of the task back into a column of its workflow that builds, from a column after it (by a person,
by an agent, or by a send-back). The board marks the move's event (`sent_back`) and names the round's note (`note_id`):
the note given, else the newest note the same person or agent wrote in the column it leaves. No forge call runs under
the board's lock. The stage engine hears the move (`task_moved`), reads the head of the task's branch on the forge as
the mover (`runs.BranchHeads`, bound to `SourceControlBranchHeads`: `list_branches`, at most `ROUND_HEAD_SECONDS`), and
records it on the round (`runs.RoundRecords`, bound to `BoardRounds`: `TaskBoard.record_round_head`, written once) before
the builder starts or resumes. The round is the one of that move: the listener passes the task's new `stage_since`, and
the move's event has the same time, so a slow read never writes its head on a later round between the same columns.
The builder's brief and resume note say the round's head (`round_head`); the next reviewers read `git diff <head>..HEAD`
first (`since_round`). A head is told only while the branch the brief names still holds it (`BranchHeads.holds`): after
a rebase, or on a new branch of a new build, the brief names none. A head that can't be read (no repository, no branch
on the forge, no answer) leaves the round with none: the reviewers read the whole diff. `Work.list_rounds` gives each round's
number, who sent the task back and when, its head and its note.

**A send-back** (`Work.send_back`, `AddNote` and `MoveTask`) writes one note with its `LineComment`s (the rules of
`board/domain/comments.py`; `end_line` defaults to `line`) and moves the task into the column its workflow builds in
(`TaskBoard.review(..., send_back=True)`). With an idempotency key (kept per project), the note carries the key and the
move takes an op id made from it: a repeat finds the note (`of_key`) and the move done, and writes nothing; a repeat
after a lost move moves the task with the same note, unless the task changed since the first call (it entered a
column after the note, or was saved after the lost move's events read it): that later change wins. A repeat that does
nothing gives `SentBack.repeated` (`Reviewed.repeated` on the board): the service records no audit and the route
announces no change. A comment with no side (proto3's empty string) is on the new side. A comment the board refuses
writes nothing and moves nothing.

**The changes** (`Work.get_changes`, `GetTask`): the runs domain gives where they are (`changes_place`: the build's
branch, or the family branch, and the branches it was cut from, `builds.cut_from`, as the briefs of its reviewers have
them); the project's repository says which forge. `host/task_changes.py` reads
the branches and the diff through `source_control` in the caller's thread, as the caller (`source_control` checks
`ListBranches` and `GetDiff`). The base is the first of these branches that the forge has: for a subtask the family
branch, else, while no subtask landed, the branch that one is cut from; for a new branch the one it is made from, never
the new branch (the forge gets it only in QA, at the task's own head: the diff would be empty). `TaskDiff.base` names
the one used. A failed read is an error and never selects the next one, but the forge's list hides a branch the caller
may not list: a subtask is then compared with the next one, and its diff can show the siblings that landed. The diff
goes from the head of the base branch now (an `origin/` before it is dropped; not the commit
the task was cut at: the forge compares from the merge base, so the diff is the same until the branch merges its base
again), or, with `since`, from that round's head (which needs none of the branches),
to the head of the task's branch. Since a round, the branch must
still hold that head (`holds_commit`: the reverse compare, from the branch's head to the old head, lists no file).
Forges keep the commits a rebase leaves, so without that check a diff from the old head would succeed and show the
base's changes as the round's. Each file gives its path, old path, status, additions,
deletions and patch. The limits (`runs/domain/changes.py`): `MAX_FILES` (300) files, then `truncated` (also when the
forge cut its own list); `MAX_FILE_PATCH` (256 KiB) of one file's patch and `MAX_PATCHES` (2 MiB) of all of them, in
UTF-8 bytes: a file past a limit has no patch and `too_large`. A binary file (git's "Binary files … differ" or "GIT
binary patch" line, no hunk) has no patch and `binary`. GitHub's compare gives no patch at all for a binary file: there
it has neither a patch nor `binary`, as a file whose patch GitHub left out. Nothing to show gives `nothing` with its reason: `NoChanges`'
kinds (`nothing`, `landed` with its commit, `gone`, `no_repository` for a task that finished with nothing to land), `no_repository` (the project names none) and `unpushed` (the
forge has no such branch). A repository the caller may not read, a forge with none of the branches
the work was cut from (the error names each), a round with no head or one the
branch no longer holds (a rebase, or a branch made again) are `WorkInvalid`; a forge that does not answer is `WorkUnavailable`; a refused
`GetDiff` is IAM's `PermissionDeniedError`.

**Tests.** `board/domain/rounds_test.py` (the rounds on the board, the keyed send-back), `runs/domain/rounds_test.py`
(the head read and told), `runs/domain/changes_test.py` (the limits), and `WorkService_changes_test.py` (the service on
`InMemoryRuns` and the in-memory forges, both forges, SQLite and PostgreSQL: a diff, a diff since a round, a diff since
a round the branch was rebased after, each limit, a send-back whose builder is told the note and the head, a repeat that
records nothing, and the IAM checks). `runs/domain/changes_place_test.py` has the branches each task was cut from,
`host/task_changes_test.py` which of them is the base, and the scenarios of `tests/landing_world.py` read the changes of
a subtask, a parent and a task on a new branch, in Review and in QA (`shows`).

## The coordinators' documents

A coordinator is an agent session that keeps watch on a scope for one person: a project, a workspace, or an
organisation (every workspace of it). No coordinator spans organisations: one `Coordinators` service serves one
organisation, and each document holds an indexed `organisation`. Numbered ids count per organisation and hold it
(`<org>:<n>`).

**One chain per person.** Each person has a coordinator of each project, of each workspace and of the organisation
(`CoordinatorKey(kind, id, person)`, as text `project:3:<person>`), each off until that person switches it on. Its key,
and each document id that holds its key, holds the person: a principal id as `call_subject()` gives it and a task's
`owner_id` holds it (IAM's `usr_<ulid>`, `sa_<…>`), short ASCII with no space, `/`, `\`, `?`, `#`, `%` or `:`
(`valid_person`). A thread keeps its coordinator's key.

- **Scope.** A coordinator follows its person's tasks alone (`owner_id`): a project coordinator, its person's tasks of
  its project; a workspace's, its person's tasks in the workspace's projects; the organisation's, its person's tasks in
  the organisation. `status`, `show` and every operation of `coordinators/domain/ops.py` refuse a task outside that
  scope, saying "not in its scope" (`NOT_THEIRS`), and act only on its person's own agent sessions
  (`SessionView.owner`, `TaskView.linked_owners`): `remind`, `restart`, `resume` and the agent ops never reach another
  person's session, even on their person's task. Settling a proposal into a task (`fold`, `subtask`) takes a task of the
  proposal's project that is its person's (`ProposalTasks.owner_of`). A thread follows only tasks of its coordinator's
  scope. A task with no owner is no coordinator's.
- **The person of the call.** Each domain call that a person makes takes that person, and refuses another
  (`OutOfScope`): `Coordinators.configure(config, by)` and `stop(key, by)`, `Conversations.message(..., by)` and
  `mark_read(key, up_to, by)`, `Threads.open` (an opener of no known person opens none on a coordinator),
  `message(key, thread, author, text, by)`, `close(key, thread, author, by)` and `mark_read(key, thread, up_to, by)`,
  `MasterAgent.stop_for(key, by)`. The service layer gives the caller's
  `call_subject()`, never a request field. `Conversations.wake` and `Coordinators.wake` take no person: no person calls
  them; the work service wakes the coordinator that a wait, a quiet project or a request of its person's chain goes to
  (routing, quiet, requests). A person wakes their coordinator by writing to it.
- **Hand-over.** `TaskBoard.hand_over` tells its `on_owner_change` listeners; `BoardHandOvers` binds them to the
  coordinators: routing drops what the old owner's coordinators and threads held of the task's waits
  (`WaitRouting.handed_over`), each thread of theirs that followed the task stops following it with a line in its log
  (`Threads.handed_over`), and the task's own waits go to the new owner's chain.
- **Messages go down one person's chain.** A person writes to their own coordinators alone (`Conversations.message`
  takes `by`), their Master to their own coordinators alone (`from_master`), an organisation coordinator to its
  person's coordinators below it, a workspace's coordinator to its person's coordinators of its projects.
- **Switches.** `Coordinators.configure(config, by)`: only its person switches a coordinator or sets its profile; a
  switch-on records their consent (`Consent(by, at)`), a switch-off drops it. Settings → Coordinators
  (`coordinator_settings`) stays per organisation, an Org Admin's, with the home project where the coordinators run
  (`home_project`).
- **Quiet** is per person: a project is quiet for a person when no agent of that person's tasks there works
  (`Waits.working_people`, `last_worked_people`), and the candidates are that person's tasks.
- **Proposals.** A run agent's `task.new` goes to the project coordinator of its session's owner (`ProposedTask.session_id`,
  resolved by `BoardTaskProposals`' `session_owner`), when that owner owns the task it came from too
  (`ProposedTask.origin_owner`): what its coordinator files is then its person's task. Else (another person's agent on
  the task, a session with no owner, an owner that can't be read, which is logged), and when that coordinator is off,
  the task is filed in Incoming as before.
- **A conversation that can't run again.** A coordinator resumes its last agent session on its next start; when the
  service refuses because the session is closed or failed (`SessionClosedError`: `SessionGone`, `ResumeRefused`), it
  forgets that session and starts a fresh one at once. A session "not found" is no proof alone (IAM says so too to a caller
  who may not read it): the `work` account, which reads every session under a project, reads it again, and only when
  it finds none either is the session gone (a store reset, a move to another store). A work agent's session may be
  in a workspace's container (a workspace coordinator's), which that account does not read: it is gone only when the
  agent's own account finds none either (`AgentSessionAgents._gone`). That read is in the resume's own context: it
  tells a transient "not found" from a lasting one, not a missing right from a missing session. A coordinator whose
  account lacks the read for longer starts a fresh conversation; that case is accepted, as the rights check halts it
  (`check_rights`). Otherwise the start fails with
  the reason and the conversation is kept. A switch-off and on never brings back
  a session that is closed or failed.
- **A session that stopped, and why.** For a stopped session, `SessionFailures.failure` gives the last `error` event
  that came after its agent was last up (`AgentSessionAgents.failure`): an older one, or an error in a turn that did not
  end the agent, says nothing of the stop. What the stop says of itself decides first (`CLEAN_STOPS`: idle, an engine
  restart or shutdown, a takeover, a machine offline): the offer that refuses a prompt writes an error with no status
  while the agent stays up, and the idle stop that comes later is a normal one. The service answers a resume before it writes that the agent starts, so for
  that time (`RESUME_GRACE`) the session counts as starting, and the earlier error does not count twice. Then, for a
  coordinator, a thread's agent and a person's own Master alike (`_reconcile`):
  - *No error* (an idle stop, a restart): as before, the next start resumes it.
  - *An error that is no loss* (the sandbox gateway down, the agent's exit, a usage limit, a login gone): its
    conversation is kept, never forgotten nor closed. A coordinator's and a thread's next start resumes it, after the
    waits of a start that fails (below); its state shows the reason (`CoordinatorState.stopped`). That is no failed
    start: the coordinator goes on by itself, so its waits and its proposals stay with it, and a short outage hands
    nothing to its person. A long one does: each wait still reaches them at the waits' timeout. The prompt that the
    stop cut has left the queue: with none waiting, what the coordinator or the thread still holds (`OpenItems`: waits,
    messages with no reply, proposals) goes in as a reason of its own (`GO_ON`), after a loss too. Once
    (`_Runtime.going_on`): when it stops on an error again before it ends a turn, nothing starts it by itself any more,
    its state says so and its waits go to its person, so an agent that breaks on what it holds makes no loop. A clean
    stop never does this. A refusal that only a change clears (a login gone) hands the waits over at once, as a start
    that fails does. A Master waits for its person's Start; a fresh one after a loss that stops on an error too (a usage
    limit), and its panel still says what was lost. A session that the service continues by itself (a usage limit that ends) is taken back live (`_back`), with no reason left.
  - *A lost conversation* (`conversation_lost`: `SeenAgent.lost`): no resume can bring it back. The session is
    forgotten, and one fresh session starts by itself, as a first start does, with its brief, the tools of its profile,
    the effort of its recipe and the reasons that wait, after the
    same waits: 30 s first, longer each time that fresh start fails. A person's own Master does so too, for the person
    it runs for (`MasterSession.by`, `_start_owed`), until the wait is at its limit: then only its person's Start starts
    it. A loss is no refusal: the waits of a coordinator's tasks stay with it, and do not go to its person.
  - *The lost session is closed* only when the event says that its sandbox is `replaced`: nothing is left in it. When it
    says `kept`, or nothing, the session stays stopped with its sandbox, and its person closes it: its files that were
    not pushed may still be there. A close that fails is logged, and the fresh start goes on.
  - *Its person is told, once.* A `lost` entry in the coordinator's chat or in the thread (`Conversations.lost`, with
    the session and whether its sandbox was replaced; it counts as unread, and is nothing the agent has to answer), and
    the Master's `notice` in its panel (`MasterState.notice`, `kept_session_ids`), which stays while the fresh one runs
    (it says what comes next as it is now: a start by itself, or its person's Start) and goes at New, or at the first Start after the fresh one ran and did not stop on an error. A second loss before
    that keeps the session of the first one named: its files may still be there. The end of a Master whose person left
    (`end`) closes its last session only, and keeps the kept ones named. A Master's also asks for the last message again, which it does not keep.
  - *That a start by itself is owed is saved* (`CoordinatorSession.owed`, `MasterSession.after_loss`), so an engine
    restart during the wait changes nothing: the next look tries at once. It is set when the session ends by itself,
    stays while a start of it is asked for, and also when the service refuses that start, and goes once a start is live
    (a Master's: seen up). Its person's Stop clears it, and so do a switch-off, a halt, `end`, and a
    project or workspace that is gone: the agent then sleeps,
    after a restart too, until a wake or a Start.
  - *A Master's live session is read again at each look until its agent was seen up* (`_Runtime.unsettled`): the offer
    may refuse a resume with an error and no status, of which no report comes.
  - *A read that fails decides nothing* (the session, why it stopped, what is still held): no fresh start, no close, no counted failure. The next look (`tick`) reads
    again.

  A coordinator's Master never resumes: any stop ends it (`MasterEnd.GONE`), and its coordinator's next request starts a
  fresh one.
- **A start that fails.** A session whose agent never started (`FAILED`) is seen with why (`SessionFailures`: its
  last `error` event, read as the caller; `SeenAgent.error`, `lasting`), and the coordinator, a thread's agent or a
  coordinator's Master forgets it (its next start is fresh) and shows that reason. A refusal that a retry cannot clear
  (`LASTING_FAILURES`: `no_credential`, logins not offered or not usable: no login of its person, a program that takes
  none) stops every start by itself: a change starts it again at once (the person adds a login or one gets room again
  in this process, `LoginService.on_logins_changed`; the settings change), and so does the person's own act, in person:
  their message, thread message or Wake (an agent's session key or a personal API key acting for them is not their
  act), their approval of a coordinator's request for a Master. A change this process is not told of (logins offered
  in the workspace, the profile, logins in another process) is checked every 30 minutes (`LASTING_RECHECK`): one start
  by itself, with reasons waiting, or the coordinator's next request for a Master. A message of another agent (the
  person's Master, a coordinator above, a notice) only queues. `login_not_in_person` is not lasting: it says who made
  the call, not what the person has. Any other failure waits before the next start by itself: 30 s, doubled each time,
  at most 30 min (`RETRY_FIRST`, `RETRY_LIMIT`). The count goes back to 0 only once an agent really started (ready, at
  work, waiting or idle: `SeenAgent.up`), never for a session still starting, which a real launcher reports first. A
  person's own Master that failed to start says why, and Start starts a fresh one.
- **Tools from the start of a resume.** The agent of a resumed session may list its MCP tools before the service's
  answer to the resume reaches the work service: the session a start resumes is the coordinator's or the Master's
  (`live_sessions`, `sessions`) from the start of the resume, so its tool list is never empty. It is marked under the
  chat's lock as the start is decided; a resume that fails gives it up, and so does a stop (a switch-off, a halt, a
  thread's end), and a halted coordinator's is never listed: its agent then gets no work tools.
- **Requests.** `RequestApprovers` (`approvers.py`), asked per step, gives who may settle a request: its person, and
  the project's holders of `work:ApproveRequest` too when a step needs a right the person doesn't hold (then only they
  approve it); the organisation's holders when the project has none. IAM lists the holders by their principal ids;
  `WorkService.organisation_binding` gives each by the id that calls use (`IAMService.user_name`: the Nexus id of a user
  of the old Nexus login), as they are compared with callers and name inboxes. A read of the records that fails raises.
  A request that nobody could approve is refused
  when it is asked (`Approvers.nobody`), never left open until it goes stale. The request records `by`, and each step runs as the approver (`RequestTasks` gets their `Actor`), never
  as the coordinator. A request needs the rights of its person's own action: a move over a gate
  (`board.domain.workflow.crosses_a_gate`) needs `approve:<column>` (`work:ApproveStage`) as
  well as `move:<column>`; a move into the column that lands while landing is on lands the
  task (so does a Master's run start of an agent of that column), so it needs `land`
  (`work:LandTask` and `source_control:Merge` on the repository) and no approval of that column, as the person's own
  move there does (`request_models.step_rights`), but only when the
  task would land, as the person's own move reads it (`RequestTask.landable`, `host/landing_rules.py`: a landing
  service, a repository, not landed, not archived). `landing:on` and `landing:off` need `land` too: they
  decide whether the task lands, and off keeps a failed landing's work (a discard needs `LandTask`). So the request of
  a person who may merge is theirs to approve, and one of a person who may not goes to those who may. The request's
  task gives its gates (`RequestTask.gates`), and a request of more than one step counts each move from where the step
  before left the task, and each `landing:on` or `landing:off` for the moves after it. A `land` step and a move that
  lands run the workspace's landing service (`organisation_adapters._land`, `LandingService.land` with the request's
  `expect`) in the approver's call: each forge call is the approver's. Before such a step changes anything, the
  approver's `source_control:Merge` on the task's repository is checked (`OrganisationBinding.merge_rights`,
  `WorkService._require_merge`), as their own move or Land checks it up front: without it the step is refused
  (`failed`, saying why). Without a landing service (no `source_control`) a `land` step is refused, saying why. Each step is checked again for its approver just before
  it runs (`approvers.lacking`): a right they lost, or never held, stops the step and the rest (`failed`, saying which
  right). A step that names a task is checked on that task's own resource (`work:task/<id>`), as the person's own
  action on it is: a Deny on that task alone counts.
- **A coordinator's own writes are its person's actions.** Its ops on the board (`move`, `new`, `add-subtask`,
  `restart`, `resume`, `remind`, `note`, `after`) and its proposal settles (`file`, `subtask`, `fold`) run on the
  domains in process, so the host asks IAM first, in the tool call's context (the agent's account for its person: the
  account's policy and the person's rights), with the action the person's direct call needs (`MoveTask`, `CreateTask`,
  `StartRun`, `AddNote`, `LinkTasks`; `IamActionRights`, `CheckedTaskAgents`, `Proposals(rights=)`). A refusal says
  which right, and nothing changes. Its `retry-landing` and `reopen-pr` (a failed landing, a pull request closed on
  the forge) are checked for `work:LandTask` on the task, as the person's own Retry and Open again are. The agent's
  account never holds `work:LandTask` (`iam/agent_accounts.NEVER_ACTIONS`), so with IAM both are refused for every
  person, admins too, and the refusal says to ask a request with a `land` step: its approver lands the task. They are
  bound to the landing and pull request services all the same, so that a check without IAM (no IAM in the engine)
  runs them; a held task's landing is never retried (only its owner lifts a hold); without those services (no
  `source_control`) both are refused, saying why. If an agent's account is ever given `LandTask`, a landing it starts
  must record that account as whom it acts for (`runs/domain/landing.py`), not the person. The work service's own filing of
  a proposal (its fallback) is not checked so. A request whose task was handed over goes stale. A coordinator's Master request is the step
  `master`.

| Collection | Id | Partition | What |
|---|---|---|---|
| `coordinator_settings` | `<org>` | The organisation | Settings → Coordinators: recipes, wait timeout, idle stop, quiet time, open threads, home project |
| `coordinator_configs` | `<key>` (`project:3:<person>`, `workspace:w1:<person>`, `organisation:o1:<person>`) | The coordinator's | Its switch and recipe, its person's, and their consent while it is on (`consent_by`, `consent_at`) |
| `coordinator_sessions` | `<key>`, or `<key>:thread:<n>` | The coordinator's | Its agent session (or a thread's): saved with its `run_id` before the start, so a restart asks again with the same id |
| `coordinator_reasons` | `<org>:<n>` | The coordinator's | What woke it, waiting to go in |
| `coordinator_log` | `<org>:<n>` | The coordinator's | Its chat and its threads' logs, with copied `by_you` and `addressed` fields |
| `coordinator_log_reads` | `<key>`, or `<key>:thread:<n>` | The coordinator's | The read mark: unread is a count of the entries above it |
| `coordinator_threads` | `<org>:<n>` | The coordinator's | A thread: its projects, tasks and state |
| `coordinator_task_marks` | `<org>:<thread>:<task>` | The task's project | What a thread last read of a task: a fixed id, so a repeat writes the same document |
| `coordinator_routed_waits` | `<org>:<wait>` | The wait's project (`project`), else the platform | Which coordinator or thread a wait went to |
| `coordinator_requests` | `<org>:<n>` | The coordinator's | A request to you (steps, a Master, a secret), its answer and the follow-ups it still owes |
| `coordinator_proposals` | `<org>:<n>` | The project | A task an agent filed for its session owner's coordinator to settle, with that `person` |

- **Settings save by CAS.** `configure_settings` and `configure` save over the version they read
  (`SettingsChanged`).
- **Ask for steps** settles the open request by CAS (replaced, naming the new one), then creates the new one
  create-only: a stop between them leaves no open request on the task.
- **Approve steps** saves the answer with the follow-ups it owes (a task note, a chat entry, a wake) in the same
  write; each follow-up is marked done as it runs. A sweep (`Requests.sweep`, on the tick) runs what a stop left,
  after a delay. A follow-up runs at least once.
- **Proposals and coordinator-made tasks carry an idempotency key** (`proposal:<organisation>:<id>`, and
  `coordinator:<coordinator>:<key>` for the coordinator's create, whose coordinator key names its project, workspace or
  organisation): settling the same proposal twice makes one task (or one subtask). The key is looked up first: a
  repeat gets the task where it is now, takes no slot of the cap, logs nothing and wakes no one, and a key that made a
  task of another project (or a subtask of another task) is refused. A repeat never deletes a task. A repeat of a
  subtask from a proposal gets its subtask also once the parent is archived. Known limit: two `new --key k` at the
  same time both miss the key, and both take a slot of the cap. The board makes one task and gives it to both, but
  the second also logs "Created" and wakes the project coordinator again. The slot comes back when the cap's window
  goes by.
- **Escalation** (the person's project coordinator → their workspace coordinator → their organisation coordinator →
  the person, each step only to a coordinator that is on; the timeout does not change) is ordered writes, safe to
  repeat: the log entry, then each moved wait, then the wake.
- **Threads** are read in two reads (the open ones, then the ended ones it lists).
- **Agent sessions.** A coordinator, a thread's agent and a Master start through the `Runs` port (`Phase.COORDINATOR`,
  `Phase.MASTER`, no task). Their briefs name operations of `runs/domain/operations.py`.

## The waits' documents

What waits on someone now (the inbox rules, `waits/domain/rules.py`, cases in `waits/domain/wait_cases.json`), its
history and the KPI stats. An agent's wait is `agent:<session_id>`; a task's is `task:<id>:<kind>`. A coordinator's
own wait is placed by `coordinator_of`: its project, its workspace, or none for the organisation.

Each wait is on one person (`Wait.person`): a run session's wait on the session's owner (`AgentFact.owner`), a task's
own wait (an approval, a landing failed, a hold) on the task's owner (`TaskFact.owner_id`). Routing sends it to that
person's chain alone, and only when the task is that person's (`Wait.task_owner`): a task with no owner has no
coordinator, and its waits stay with "you". The holder of a routed wait names its person (`Holder.person`).

| Collection | Partition | What |
|---|---|---|
| `wait_spans` | The project, else the workspace, else the platform | One wait, open then closed. `open_id` is a sparse unique field, so a wait opens once; a close or a hand-over is a CAS on the span |
| `wait_work_spans` | The project | Work time of a task, with `open_task` as a sparse unique field |
| `wait_uptimes` | The platform | The time the service ran; `n` counts each run |

- Ids come from platform counters named after the collections. Range reads use the `opened`, `closed`, `start`, `end`
  and `alive` fields, never a full scan.
- `BoardWaitFacts` reads the board, the runs, landings, workflows, projects and the live agent sessions
  (`agent_fact`): an agent session that ended is no live agent.

**"Needs you" items.** A wait that is on a person, a coordinator's request and a Master's write request are items
in the people's "Needs you" inbox: the notification service, with its producer contract
(`services/notification/AGENTS.md`). Each organisation's `NeedsYou` (`needs_you/`) sends them through the
`Notifications` port, bound to `NotificationServiceNotifications`. That adapter calls `notify` and `close` as `engine`,
in a worker thread. It never raises: a failure is a warning with the key alone, and the next sync tries again.

- **Who gets them.** A wait on you (routing gave it to no coordinator; or it reached you from the top of your chain,
  by an escalation, by the timeout, or because a coordinator is off) goes to its person: the run session's owner, or
  the task's owner. A wait on a task with no owner goes to the holders of `work:ApproveRequest` on its project, else
  in the organisation. A coordinator's request and a Master's write request go to its person. They also go to the
  request approvers of the project when a step needs a right that the person does not hold. The recipients are the
  ids that `call_subject()` gives. The first answer settles a request, and its key closes every recipient's item.
- **A landing goes to who may land it.** Some waits are for the landing of a task: its agents are done where a person's
  approval leads to the column that lands (`ready`, `vote`, `ended`), or its landing failed (`landing`). Such a wait
  goes to its person alone when they may land it. When they may not, the same item also goes to each member of the
  project, its workspace or the organisation who sees the task (`GetTask`) and may land it (`MoveTask`, `LandTask` and
  `source_control:Merge` on its repository; for a project with no repository, `ApproveStage`), and its text says so.
  `LandingGates.landing_steps` (`OrganisationStageGates`) gives the steps, `RequestApprovers.able` the members. When a
  read fails, the item keeps the recipients it has; a new one goes to its person.
- **One item per wait.** The wait of the open requests of a run's session has one item. When a request opens, the
  `agent_session` runner asks the host (`WaitNotifier.taken`, bound by `WorkService.organisation_binding` to
  `WorkHost.takes_session_wait`; async, at most 2 s). If a coordinator or a thread of the owner holds the wait or
  takes it now (`WaitRouting.would_take`), the work service takes it. The runner records the answer with the request
  (`Session.taken_requests`): that record is the one answer, which both services read. `agent_session` opens no item
  for a request recorded as taken. The host reads the record with the session's state (`Runs.taken`: each open
  request recorded as taken), into `Wait.taken`, and `NeedsYou` opens an item for a `blocked` wait only when it is
  taken, once the wait reaches the owner. Else the wait keeps `agent_session`'s own item, and `NeedsYou` opens none
  for it: also after a restart, on another engine, when the answer came too late (recorded as no), and when one open
  request of the session was not taken (a coordinator switched on between two requests). A wait of one request after
  another on the same session is one wait while the session stays waiting.
- **Keys.** `work/<organisation>/wait/<n>`, `work/<organisation>/request/<id>` and
  `work/<organisation>/master-request/<id>`. `n` comes from the organisation's counter `needs_you_items`; request ids
  are never used again either. So a key is never used again: a wait that is open again, or that goes to another
  person, is a new item with a new key.
- **Text.** Fixed text only: `Task <n> waits on you`, the project's name and the kind of wait, and how it reached you
  (`Your coordinator escalated it to you.`, `It waited on your coordinators for too long.`,
  `Your coordinator could not hold it.`); `Request <id> on task <n> waits for an answer` and the steps as the rules
  say them (`move it to Done`); `Master request <id> waits for an answer`. Never a reason, a title or a path that an
  agent wrote.
- **Link and container.** A wait's link opens the task's page (`/workspace/<ws>/work/tasks/<n>`). A request's opens
  the coordinators panel of its own workspace on that request (`/workspace/<ws>/work/coordinators?request=<id>`), a
  Master request's on it (`/workspace/<ws>/work/coordinators?master-request=<id>`). An item of no workspace (an
  organisation coordinator's request, a Master's request with no workspace) opens the web app's home page (`/`):
  never another workspace, which a recipient may not be a member of. The container is the project's,
  else the workspace's (`CatalogItemPlaces`).
- **Closed by key** at the answer, at the wait's end, when a request goes stale or expires, and at a switch-off that
  hands the wait to the person (the person's item then opens). Each sync computes what is due now (at each change of
  the waits, the requests and the Masters' requests, and every 30 s), closes what is no longer due and opens what is
  new. The items open are kept, so a restart closes the items whose wait or request ended while it was down. An item
  is kept before it is sent; without the notification service it stays unsent, and the next sync sends it.
- **Each item alone.** A sync brings each item up to date alone: one that fails (its approvers, its place, the
  store, the inbox) is a warning with its ref only, and the next sync tries it again; the others go on. After
  `NeedsYou.close`, nothing starts a sync.
- **Recipients change.** Each sync reads a request's recipients again. New ones get the open item: a `notify` of
  the same key, which adds them and sends nothing again to the others. When one no longer answers it (no longer an
  approver), its key closes for everyone and the item opens again for the others, with the key
  `work/<organisation>/request/<id>/<n>` (`n` from the counter): the notification service takes no recipient away
  from an open key.

| Collection | Partition | What |
|---|---|---|
| `needs_you_items` | The organisation | One open item: its ref (`wait:<id>@<began>:<who>`, `request:<id>`, `master-request:<id>`), its key, its recipients, its text, and whether the notification service took it. The organisation's counter of the same name gives the waits' numbers |

## The Master's documents

| Collection | Id | What |
|---|---|---|
| `master_sessions` | `person:<org>:<person>`, `project:<id>:<person>`, `workspace:<id>:<person>`, `organisation:<id>:<person>` | One Master per key, in the key's partition (a person's own: its organisation's), with an indexed `organisation`; saved before its start with its `run_id`, so a restart asks again with the same id. From shape 2, `by`: whom it runs for; a conversation is picked up again only for them, and a restart asks again for them |
| `master_settings` | `<org>` | The Masters' project and recipe, per organisation (organisation partition) |
| `master_requests` | `<org>:<n>` | A Master's write request and its decision, with a copied `has_output`; `n` counts per organisation (counter `master_requests`). From shape 2, `running_until`: the hold of the process that runs an approved request. From shape 3, an indexed `person` (of the Master that asked): a person's latest requests are read before the limit (`RequestLog.latest_of`); one stored before it and never saved since has none stored, and `latest_of` reads those apart, by the `person` a read gives them from `master` |
| `master_request_outputs` | `<org>:<n>` | What an approved request printed: read only when asked for |

- **One Master per person per organisation** (`person_key`), and one per coordinator, keyed as the coordinator is
  (its person too). A Master acts for its person alone: `master.tasks` lists their tasks, `show`, `git` on a task and an
  `api` path that names a task refuse another person's task (`NotMine`), an `api` read of a board keeps their tasks
  (and their tasks' `states`, `sessions` and `waits`),
  and its `coordinator-*` reach their coordinators alone. The `api` rules read the route a path reaches (`route_of`:
  decoded, normalised, in small letters), never the raw path: `/api/work/%74asks/44` is task 44's. The segment after
  each `tasks` segment names a task by ASCII digits alone (`_tasks_named`): the API reads `+46`, `46.0`, `4_6` or
  ` 46` as task 46 too, so any other form is refused for every method, and the owner check, the project's approvers
  and the hand-over check at Approve each find the task the API acts on. A read of
  everyone's tasks (a path with a `tasks` or `changes` segment that names no task, and is no board) is refused.
  Its other reads (projects, workflows, schedules, a project's settings) hold no task, and the domain filters none of
  them: IAM covers them, as the Master's account reads what its person reads. A write on a task that went to another
  person after it was asked never runs: Approve denies it and says why (`HANDED_OVER`). Its write requests are answered by the same approvers rule as
  a coordinator's request (`Master.approvers`): its person, and the project's request approvers when the write needs a
  right the person doesn't hold. A `POST .../move`, or a `POST .../runs` that moves the task, over a gate needs
  `approve:<column>` too (`StageGates`, bound to the organisation's boards: `OrganisationStageGates`). A create
  (`POST /api/work/projects/<id>/tasks`) is on that project, and with a `stage` past a gate it needs `approve:<stage>`
  (`StageGates.create_gate`). The body is read as the API reads it (`str(...)`). A gate that can't be read counts as
  one, so the approvers settle it; it never fails another request's list or approval. Each write is
  checked again for its approver as it runs, a `master_git` one too. `master_settings` stays per organisation, an Org Admin's: its project is the home
  project.
- A Master's write is a `work` API call through the `ApiDispatcher` port; it never writes a document itself. Its
  routes are `api_routes.ROUTES`: its brief lists them, and `GET /api/work/routes` gives them to it; a test compares
  each with the dispatcher and the web API's router. A `PATCH` that names a field it does not change (`stage`,
  `column`, `archived`...) is refused with the route that changes it (`unknown_fields`), in the dispatcher and the
  web API alike.
- The work service makes a person's forge user before their session clones a repository (a build run, a Master), as
  the web app's direct session start does: with IAM's email and name for them, for them, vouched by the `api`
  account (`WorkService._ensure_forge_user`), when they have none: the forge user bound to them is read from the forge at
  each clone (`SourceControlService.own_forge_user`), never kept in the process, and never renamed here, so a rename by
  the web app is followed and a name another principal took since gets nothing. Then, at each clone, it gives that user
  the access IAM lets the person
  themself have on the project's repository, by `source_control`'s one rule (`repo_access.grant_repository_access`:
  write, or read when they may only read, granted as `api`); a person who may not even read it gets no access, and
  the start fails saying so. Nothing takes the access away when the right is lost (see `source_control`'s AGENTS.md).
  The forge user is bound to the id of the call, as the web app binds it: for a user of the old Nexus login, their
  Nexus id (`user-…`). `IAMService.get_principal` finds principal ids alone, so read the record of a person that a call
  names with `person_record` (`WorkCoordinatorsService.py`: `resolve_user`, else `get_principal`).
- Approve, deny and expire are a CAS on the request's version: a request is answered once across processes. A save
  with an output writes the output, then the request, through `WorkStore.write`.
- One `MasterAgent` per organisation writes its `master_sessions` (no CAS on them).
- The process that approves a request runs it and holds it (`running_until`, `RUN_LEASE`, renewed every quarter of
  it). A start (`Master.adopt`) and the expiry loop stop only an approved request whose hold went past: one that
  another process still runs goes on there. When the process that ran it lost its hold meanwhile (another process
  stopped it, or a renewal was written without an answer), it reads the request again and saves what the request did
  over the STOPPED: the action ran once, and its outcome is kept.
- **Clocks.** A hold (`running_until`) is written by one process and compared with the clock of another. The clocks
  of the processes must be synchronized (NTP), with a skew much smaller than `RUN_LEASE` (2 minutes): with a skew
  larger than that, another process stops a request that still runs. The other leases (the sweep of stage changes
  that are not real, the sweeps of requests and files) have the same rule.
- A Master's git write commits as the sandbox's owner, the Master's person: `AgentSessionSandboxes.identity` reads their
  name and email from IAM (`agent_session/git_identity.py`) for each write and gives them in git's own variables, which
  win over the configuration of the repository and the sandbox. While they can't be read (three more tries), the write
  doesn't run (`GitUnavailable`); a read of git needs none. Every write needs it, `push` and `merge --abort` too: which
  git commands commit isn't guessed.
- The briefs that lead to a commit say so too (`briefs.COMMIT_AS_ME`): git's user stays as it is, no co-author line, no
  AI tool named in a commit or a pull request.
- A Master's git read runs with `--no-ext-diff --no-textconv`, `--no-show-signature` (log, show, reflog) and
  `--ignore-submodules=all` (status, diff, log, show), and with `-c log.diffMerges=separate -c core.fsmonitor=false`
  (`READ_CONFIG`): the repository's config chooses no program, no signature check and no submodule walk.
- A read names no path outside the work tree: an absolute path (`/dev/null` too), a `~` path or a `..` part makes
  `status`, `diff`, `log`, `show` or `reflog` a request (`git_policy._outside`). Without this rule, `git diff /dev/null
  <path>` would compare any file that git can read, in no-index mode, which git turns on by itself. The `MasterGit`
  adapter runs a read only in a git work tree, with no filter and no file system monitor (`MasterGit.run`).
- `SandboxMasterGit` keeps these rules in the sandbox: a read runs only when `git_policy.is_read` takes it, and only
  where `git rev-parse --show-toplevel` is the clone's folder; `GitRun.config` goes as `-c name=value` before the
  subcommand; each `filter.<name>` that the repository's configuration names is emptied (`clean`, `smudge`,
  `process`) and made optional, with `gpg.*program=false`, `diff.ignoreSubmodules=all` and `protocol.allow=never`,
  through `GIT_CONFIG_COUNT` (a filter's name may hold a `=`, which `-c` would split); `GIT_NO_LAZY_FETCH=1`. A read
  whose filters cannot all be listed does not run. Every run gets `core.fsmonitor=false`, no prompt, no editor and no
  pager, and its stdin closed. A write runs only once approved, with its approver (`MasterGit.run(by=)`).

## The multi-document write

`WorkStore.write(writes)` is the one function through which every write of more than one document goes. Every write
is safe to repeat:

- a put without a version replaces what is there;
- a put with a version whose check fails counts as done when the document holds exactly that data;
- a delete of a document that is gone counts as done, except a `Delete` with `must_exist` (the old document of a
  move): it is refused, so a move does not bring back a document that another process deleted.

**All or none.** When the writes are more than one, in one partition, fit one batch (at most 100 documents and 2 MB
of JSON, each document once) and have no `must_exist` delete, `write` sends them as one batch of the document port
(`WorkStore.batch`): all of them or none, and a refusal writes nothing. When the batch is refused because a write
holds its result already (a repeat, or a reply that was lost), the writes that hold their result are dropped and the
others are sent again as one batch; a refusal of another write raises, and writes nothing.

**Not all or none.** Else `write` writes one document at a time, in the order given, and stops at the first refusal:
the documents before it stay written. That is a write across partitions (a schedule moved to another project: the
port has no transaction across partitions), a write past the limits (a split that replaces many subtasks, large
bodies), and a move's `must_exist` delete. Two calls of `write` are never one batch: an operation of several calls,
or of several ports (the stage change: events, run, card; the family change: staging and commit, then each subtask
settled), can stop between them. So the caller still orders the writes so that each prefix is a state that readers
accept, and a repeat of the same writes after a stop completes them.

A refusal raises the port's exception (`VersionConflict`, `UniqueViolation`, `PartitionMismatch`) with `index`, the
position of the refused write in `writes`.

**`WorkStore.batch(partition, writes, events=())`** is the batch itself, for writes that must be all or none, and the
change events that go with them (`Event`, in the document outbox in the same transaction). A write of another
partition, more than 100 entries (writes and events), more than 2 MB, or a `must_exist` delete without `if_version` is
a `ValueError` before any I/O. It repeats as `write` does. When every write holds its result already, it returns the
versions and does not send the events again (the port takes no batch without a write). So a caller gives events that
its writes make sure of: data that only this change writes (its op id in it), so that writes that hold their result
mean that this change's batch, events included, committed. When another writer can write the same data with other
events or none, this call's events can be lost. A consumer accepts a repeat of an event (delivery is at least once).
Do not use a gap in an event's `seq` to find a lost event: one partition's `publish` and `enqueue` events share one
`seq`.

**The stage-change protocol** (until the stage change is one batch): a change gets an op id (`store/ops.py`) and
keeps its chosen target. It writes the event, then the run (create-only, ids from the task, the card version and the
op), then the card with CAS and `<op>@<version>` added to `stage_ops` (the last 16), then marks the event and the run
real. Readers take an event or a run as real only when it is marked real or its entry is in the card's `stage_ops`; a
sweep removes the others after a lease.

**Seeding** writes fixed ids, then a marker last, and checks the marker only. The workflows catalog refuses a seed whose ids hold other
workflows before it moves any project.

**A write that is undone.** When the second write of an operation can't be repeated to the end (a workflow added as
the default, whose workspace document fails after its CAS retries), the first write is deleted, so that a repeat of
the operation starts afresh.

## Tests

```bash
make test-work-core
DOCUMENT_TEST_POSTGRES_DSN='postgresql://localhost/test' make test-work-core
make test-work-core-parallel                       # the same tests, with 3 workers
make test-work-core-parallel WORK_TEST_WORKERS=2   # 1 to 4; a larger number gives 4
make test-work-core-parallel WORK_TESTS=tests      # tests/ only; `others`: all that is not in it
```

- `make test-work-core-parallel` runs the tests in two steps: with workers (`pytest-xdist`), then those marked `alone`
  with none. Both steps always run, and it fails when one of them does. The workers share the PostgreSQL database: each
  test has a schema of its own.
- Mark a test `alone` (`@pytest.mark.alone`, or `pytestmark` for a file) when other tests at the same time can change
  its result: a host's lease shorter than 5 s, or an upper time limit of 5 s or less.

- Async tests run on asyncio through anyio's pytest plugin: each test module sets `pytestmark = pytest.mark.anyio`.
- Each contract runs against the in-memory adapter and against the document adapter. A test that asks for
  `work_store` (or `document_root`) runs once on SQLite (a temporary file) and once on PostgreSQL
  (`DOCUMENT_TEST_POSTGRES_DSN`: a throwaway schema, removed after; skipped when the variable is not set; failed when
  it is set but the database does not answer).
- To bind a contract: subclass it, and give its fixture from an in-memory adapter in one test class and from
  `work_store` in another.
- Domain tests use the in-memory adapters.
- PR CI runs `make test-work-core-parallel` with 4 workers on Python 3.11 and 3.12 with a PostgreSQL 17 service (the
  `work-tests` jobs of `pull_request.yml`, one for `tests/` and one for the others). They have no `nats-server`: the
  tests that need one skip there. The job "Work service over real NATS" of `standalone_sdk.yml` runs `tests/` and
  `WorkScheduleJobs_test.py` with one, with no workers, and fails a skip.
- The host also reads a session on its own, not only on a report, and `run_settled` does not wait for these reads:
  - Its first sweep comes about a second after its start. A test world with real runs starts its host with
    `start_unswept` (`tests/unswept_host.py`), so that no sweep comes at a random point of the test. The landing's
    world (`tests/landing_world.py`) does not: its host sweeps each second (`Times.sweep_every`), because only the
    sweep tries an agent's stop again that missed its wait (`stop_wait`) on a loaded machine.
  - It reads a session whose request wait it took again, 0.25 s later (`_see_taken`). A test that loses the reports
    (`drop_from_now`) and checks that nothing read the session waits for these reads first (`_taken_reads_ended` in
    `tests/work_needs_you_test.py`).
- A test with one work host gives it a lease of 10 s. Each renewal goes through the store's threads: on a loaded
  runner, a 1 s lease runs out before its renewal, and the host stops serving (`WorkUnknown`). Only the tests of a
  handover between hosts, and those of the host's own tick loop (`host/schedules_tick_test.py`), keep short leases.
- `host/landing_host_test.py` runs the landing in the host through `WorkService`, with IAM and `source_control` over
  in-memory forges (the default one and `github`): QA opens the pull request and Done merges it, pull requests off,
  whom a landing acts for and its restart while it waits for checks, a Member who may merge landing by each way, a
  person who may not refused by each way (an administrator too), the landing branches protected on the forge and in
  `source_control`, a read-only cap, a repository its admin reads and one of a named forge placed in the workspace, and the refresh as the
  `work` account (it reads, and may not write). The Nexus routes do the same on a serving engine and a client engine
  (`work__primary_adapter__FastAPI_landing_test.py`).
- **The landing from end to end.** `tests/landing_world.py` wires the work host as the engine does (`AgentSessionRuns`
  with `repository_of`, `SourceControlBranchHeads`, `LandingBinding`), with IAM and the `agent_session` service on the
  fake ACP agent. Its sandboxes run no git: each records what it clones, and the build's push is a
  `source_control.upsert_files` on the task's branch, as the person its session is for, while its turn holds
  (`hold`). QA has its helper, which starts on entry: the fake agent holds its turn on the word "wait" of the
  helper's notes, until leaving QA stops it. The scenarios:
  - `lands_after_a_review_round`: Ready → In progress (the build pushes; the agent moves the task to Review) →
    Security → QA (the pull request opens at the pushed head) → a send-back with a line comment (the round records
    the head; the builder is told the note, the comment and the head) → a new push (the changes since round 1 are
    that push) → QA (the same pull request, at the new head) → Done (one merge as the mover, pinned to the new head,
    the head that was reviewed; the branch is deleted; the task has landed).
  - `lands_once_the_qa_helper_stopped`: the QA helper's turn still runs at the move to Done. Leaving QA stops it
    `stop_wait` after the move at most; Done waits for that and lands the task, with no Retry, and merges only
    once the helper stopped.
  - `a_push_after_the_review_merges_nothing`: a push after QA and before Done. Done finds a head that was not
    reviewed, nothing merges, and the landing fails with "PR #N's head moved after the review at …". A Retry refuses
    again. Back to QA (the pull request is updated at the new head), then Done lands the new head.
  - `a_push_after_the_read_merges_nothing`: a push after the landing read the head and before its merge. The forge
    refuses the merge pinned to the old head, nothing merges, and the landing fails with "PR #N's head moved after
    it was read at …". A Retry refuses (the push was not reviewed); back to QA, then Done lands the new head.
  - `a_new_branch_task_with_a_push_after_the_review_merges_nothing`: a task that lands on a new branch (chosen on
    the board, `choose_target`, as the service has no operation for it yet). QA makes the new branch at the task's
    head and opens its pull request into main. A push after QA: Done merges nothing onto the new branch and fails
    with "The task's branch moved after the review at …"; a Retry refuses again. Back to QA (the new branch takes the
    new head, pinned to it), then Done lands it, with the pull request left open for others.
  - `a_split_task_lands_through_its_family_branch`: two subtasks, the second after the first, then the parent (a
    person moves it), on `main` or on a new branch. The first subtask makes the family branch from `main`, the second
    is cut from it, and the parent lands both files. On a new branch, that one is not made before the parent's QA, and
    its pull request stays open. The family branch is deleted.
  - `lands_where_it_was_built_after_the_default_changes`: a project that names no branch. The forge's default becomes
    another branch after the build: the pull request and the landing stay on the first one, and both are protected.
    With `World.names_branch` off, the other scenarios run on such a project too: a task alone, a split task, and a
    task on a new branch that nobody chose the origin of.
  - `with_no_repository_tasks_finish_with_nothing_to_land`: a task alone, and a parent with two subtasks, the second
    after the first: each finishes with the reason and one note.
  - `a_first_subtask_is_reviewed_before_its_branch_is_pushed`: the reviewer's sandbox starts with neither the branch
    nor the family branch on the forge. The sandbox double fails, as the real clone, when the forge has none of the
    branches it is given.
  - `a_parent_whose_project_names_a_repository_later_is_built_again`: a family finishes with nothing to land, its
    project names a repository, and Done fails with the column where the parent is built. A new build starts there, and
    its work lands.
  - `a_repository_named_later_takes_the_work_of_a_new_build`: a task that finished with nothing to land goes back to
    In progress once its project names a repository. A new build clones it, and its work lands.
  - `a_review_compares_with_what_its_build_was_cut_from`: a subtask before any sibling landed, and a task that lands
    on a new branch: the Review agent is told to compare with what the build's sandbox was asked to cut from, in the
    same order, and `get_changes` compares with the first of them that the forge has.
  - `a_branch_its_owner_may_not_list_stops_no_build`: the build's move goes on, with a note, when the person may not
    list its branch (`source_control:ListBranches`): the forge's list hides it without a word.
  - `a_build_moves_on_once_its_work_is_pushed`: the build's own move (`agent_task`, with its session's clone) is
    refused while the forge lacks the branch, then while it lacks the clone's last commit; then it goes on.

  `host/landing_end_to_end_test.py` runs them on the in-memory forges (the default one and `github`), on SQLite and
  PostgreSQL, in CI. `host/landing_live_test.py` runs those that land a task on a forge (not the push check, the hidden branch,
  the compare branch and the one with no repository) on live scratch repositories: Forgejo as the default forge,
  GitHub as the named forge `github` and gitlab.com as the named forge `gitlab`, each beside an in-memory default
  forge. Each runs only when the variables of its adapter's own live test are set (see the file), and skips
  otherwise. Each run writes its own file on a branch of its own, and closes its pull request and deletes its branch
  when it fails.
- `tests/work_contract.py` is the generic contract of `Work`: `tests/work__service__generic_test.py` binds it to the
  service in process and to the NATS client over a local `nats-server` (skipped without one; CI's job "Work service
  over real NATS" runs it, and fails a skip).
- What the work service asks of the others, over NATS as a serving engine wires it (`tests/nats_engine.py`: the real
  loader and dependencies, tokens signed by IAM): `tests/work_calls_nats_test.py` (a Master's read of a task's changes,
  the check of a project's repository, the refresh of a pull request as `work`, a secret that only the upstream has, an
  inbox item's `container` and its close by its recipient, the reports of agent sessions on the bus), `tests/work_landing_nats_test.py` (a landing with IAM: the
  review round, a leaked secret, a named forge, a moved head, a merge by hand, a refused read, a split task) and `tests/work_store_nats_test.py` (each
  contract that builds on `work_store`, on the document client: a new document adapter must have one).
- `tests/work_nats_test.py` checks the error
  codes, the caller, IAM and a workspace's cap over NATS; `tests/work_sdk_test.py` the SDK's `services.work`, its
  schedules too. The contract has the schedules' operations (a run now and `WorkBusy`, a conflict with the stored
  version, a file's bytes, a preview); `tests/work_schedules_nats_test.py` checks over NATS each schedule refusal's code
  (`BUSY` with the open task), `UNAVAILABLE` from an engine without the work lease, a caller without the action, ids
  of another workspace, the cap at `read` on each schedule write, a 25 MB schedule file, and a client engine's
  `services.work`.
- Schedules: `host/schedules_tick_test.py` (the tick: one task per due time, the same due time again, "skipped: #N
  still open", a new task once closed; the loop without NATS; no fire without the work lease, and after a handover;
  a fire during a move; a tick from another event loop's thread; `sync_jobs` at the lease start, other workspaces'
  entries and a workspace composed late; an owner check that hangs and fails while the due schedules fire; a fire
  that raises, tried again at the next minute's tick, while the others fire; the loop's tick times, with the kernel
  job and without it),
  `WorkScheduleJobs_test.py` (the kernel job on a real `nats-server` and the engine's job host; two engines that host
  it, one with the work lease: each due minute fires in its minute, also when its trigger reached the other one).
  These tests run the host on a fake clock, months ahead of the store's own times (`updated_at`): they wait for the
  host's first sweep before they start (`served`), as a sweep during a task's create would take the new task's body
  for one that a stopped write left (it keeps a body that no card names while it is younger than a minute, by those
  times),
  `WorkService_schedules_test.py` (IAM: each operation without its action, ids of another workspace, a move, a hand
  over, the owner on a move's target project, a project IAM has no container for, nor its workspace, the
  `service:work` cap at `read`, an owner who loses and gets back `work:CreateTask`, a project's delete while it has
  schedules, a move that saves while a delete waits for the lock, a run now that the board refuses, a preview of a
  project), `schedules/domain/schedules_test.py` (each change refused once a move saved first),
  `host/schedules_change_events_test.py`, and the adapters' contracts (`document_schedule_jobs_test.py`,
  `iam_owner_access_test.py`).
- The agents' accounts: `host/agent_accounts_test.py` (a switch-on by its person alone, in their own call, never by
  code that acts for them; a thread and a Master from the coordinator's consent; the history of each change and
  consent, a delegation from the consent in its scope only and never kept, no consent or another's, a switch-off that
  stops a delegation made before, a person suspended or deleted, a delete, no second revocation after a switch-off, a
  thread that follows its task; over NATS: the delegation as it is, a stream read in another thread, the next hop, a
  renewal past half its life); IAM's side in `services/iam/agent_accounts_test.py`, `agent_session`'s in its
  `tests/agent_session_agent_accounts_test.py`.
- The organisations: `host/organisation_test.py` (in memory: a wait on a person's run wakes their coordinator, in
  their chain alone; an adoption after a restart that neither wakes it again nor drops the wait it holds; a fence
  that stops the coordinators; a handover where the coordinators' loops of two hosts never run at once; a coordinator
  whose person lost the right stops with the reason, and stays halted after a restart; an organisation whose start
  fails, started at a later sweep; an organisation whose composition fails, composed at a later sweep; a run session
  the waits cannot read, whose report still reaches its run; the hosts' lease is 5 s, for loaded CI runners),
  `tests/work_coordinators_test.py` (IAM and the `agent_session` service with the fake ACP agent: a switch-on in the
  person's call, a wait on their run routed to their project coordinator, whose session is theirs, started by its
  account, in the project; a person who left the workspace: their coordinator stops with the reason; a person
  suspended: their coordinator and its thread's agent both stop, as the work service's account; an organisation
  coordinator whose start a restart cut starts again at the adoption, in the home project), `host/work_api_test.py`
  (another organisation's task named in a body, the waits on the board), `host/organisation_adapters_test.py` (a
  workspace whose wait facts fail), `host/agent_acting_test.py` (a refusal to delegate says why; a fault says it too
  and is logged with its trace), `host/coordinator_bindings_test.py`.
- A person's coordinators and Masters: `tests/work_coordinators_contract.py` (in the generic contract: in process and
  over NATS: a switch-on, a key named wrong, a message, a log page and its read mark, a thread, the proposals, the
  requests, a Master and its requests, the settings and their version), `tests/work_coordinator_operations_test.py`
  (IAM: a switch-on by its person alone, the keys, a recipe, the organisation coordinator and its reach of the home
  project, the Masters' requests behind 60 of another person, a request approver who settles only
  a request that names them (also one whom calls name by a Nexus id), the Masters' requests, the
  settings for an organisation admin and not a Member, the
  `service:work` cap at `read` on each write), `tests/work_nats_test.py` (their refusal codes; a Member who switches on
  their own coordinator alone, the settings of an organisation admin, the cap over NATS) and `tests/work_sdk_test.py`.
  The person each of their documents names in a change event: `coordinators/adapters/secondary/document_people_test.py`
  (each collection of a person, and those of no person) and `store/change_events_test.py` (an organisation's event
  names only the documents of a person; a person that cannot be read names no one).
- The "Needs you" items: `needs_you/domain/items_test.py` (in memory: who gets which item, their keys and fixed text,
  the closes, a key never used twice, a send or a close that failed and is tried again, a restart, an item that
  fails and stops none of the others, recipients read again, no sync after the close),
  `needs_you/adapters/secondary/*_store_test.py` (the store's contract, its partition and counter),
  `tests/work_needs_you_test.py` (with `work_coordinators_test.py`'s world and a real notification service
  (`NEEDS_YOU_INBOX = True`): one item for the wait a coordinator escalates and none while it holds it, the chain to
  the timeout, a request that needs an approver's right, a task with no owner, a request not taken that stays one
  item after a restart, an answer past the time, a request taken after one that was not, which gets its item once
  the first is answered, with the session waiting all along), `runs/adapters/secondary/agent_session_runs_test.py`
  (`Runs.taken`: two requests, one taken; the events that report a change), `agent_session`'s `tests/agent_session_waits_test.py` (a wait the work
  service takes, recorded with its request; a taker that fails or is late; the runner's loop free while it waits;
  two requests of one session with the coordinator switched on between them) and, over ABI's MCP route on SQLite and
  PostgreSQL, Nexus's `agent_sessions__primary_adapter__MCP_work_test.py` (the escalation of the wait, its one item
  and its close; a Workspace Admin's coordinator that does not list another person's task, and is refused on it).
- A run's events: `host/run_events_test.py` (the rules of a run's stay, the replay before a start point) and
  `tests/work_run_events_test.py` (with `work_runs_test.py`'s world: in process, and over a local `nats-server` from a
  client: a reader of the task, a start point, `GetTask` refused, the owner's later use not given, a drain that moves
  the stream to the next engine, a failed read of a live run that does not end the stream (late, fenced, a fault;
  over NATS it is opened again) while a run gone or refused ends it).

## In-memory only

These ports have an in-memory adapter and no ABI binding yet (the coordinators', waits' and Masters' ports are bound
by the host: see "The organisations" and the table below):

| Port | Bound by |
|---|---|
| `workflows.ProjectWorkflows` | `CatalogProjectWorkflows` joins it to the projects catalog; composed by the host |
| `workflows.TaskPlaces` | `BoardTaskPlaces` joins it to the board, composed by the host; its `still()` holds one process only: the work lease's |
| `board.WorkflowSource` cache | `CatalogWorkflowSource` keeps the workflows it read until its own process's catalog changes them: only the holder of the work lease changes them |
| `workflows.SeedSource` | Workspace settings, with the API |
| `projects.WorkflowDefaults` | `CatalogWorkflowDefaults` joins it to the workflows catalog; composed by the host |
| `runs.Landing`, `runs.BaseUpdates`, `runs.RetargetGit` | Not bound: landing is forge only (`InMemoryLanding`, `InMemoryBaseUpdates`, `InMemoryRetargetGit` for the tests of `Lander` and `Retargeter`) |
| `runs.TaskIssues` | The issue sources, by repository id |
| `runs.OfferedModels` | `ProfileOfferedModels`: composed for the coordinators' and Masters' recipes; the stage recipes' model catalog comes later |
| `runs.SecretSource` | The secret service: the names of a project's secrets |
| `runs.TaskSource`, `runs.ProjectSource`, `runs.WorkflowSource` | Already joined (`BoardTasks`, `CatalogProjects`, `CatalogRunWorkflows`); composed by the host |
| `board.ColumnSessions`, `board.TargetRules` | Already joined to the runs (`RunsColumnSessions`, `RunsTargetRules`); composed by the host |
| `board.Landings` | Already joined to landing (`RunsLandings`); the agents' task tools compose it |
| `board.ProjectSecrets`, `board.TaskSecrets` | The secret service and the grants of secrets to sandboxes |
| `board.AgentTaskServer`, `board.AgentTaskClient` | Replaced by `WorkService.agent_task` (in process, for ABI's MCP route): see "The call for agents" |
| `board.ProjectLabels`, `board.ProjectDirectory`, `board.WorkflowSource` | Already joined (`CatalogProjectDirectory`, `CatalogWorkflowSource`, and the host's labels over every workspace it composed); composed by the host |

The bindings of the coordinators, waits and Masters (`host/organisation.py`, `WorkService.organisation_binding`):

| Port | Bound to |
|---|---|
| `coordinators.CoordinatorPlaces` | `CatalogCoordinatorPlaces` over the organisation's composed workspaces. A person's organisation place, and the list of places, hold only the workspaces where they have a role: a name tells of work that they may not see. A role that is not read gives no place |
| `coordinators.CoordinatorModels`, `master.MasterModels` | `OfferCoordinatorModels`, `OfferMasterModels`: the offers of the organisation's workspaces (`ProfileOfferedModels`, as agent_session's `OfferCheck` reads them) |
| `coordinators.CoordinatorLauncher`, `master.AgentLauncher` | `ActingCoordinatorLauncher` on `RunsCoordinatorLauncher`, `ActingAgentLauncher` on `RunsAgentLauncher`, both on `AgentSessionAgents`; each call as the agent's account for its person |
| `coordinators.TaskAgents`, `RequestTasks`, `ProposalTasks`, `QuietTasks`, `TaskProgress` | `OrganisationTaskAgents`, ... over each workspace's `BoardTaskAgents`, `BoardRequestTasks`, `BoardProposalTasks`, `BoardQuietTasks`, `BoardTaskProgress`; a run session read and answered as the caller (`AgentSessionRequests`), its owner from the service (`AgentSessionOwners`) |
| `coordinators.CoordinatorBoard`, `master.MasterBoard`, `master.ApiDispatcher` | `RouteCoordinatorBoard`, `RouteMasterBoard` on `WorkApiDispatcher`: the `Work` service in process, for the organisation's workspaces (a task of another one is 404, also when the body names it: a link's `other_id`, a move's `before`), the open waits of the caller's person on the board (never another person's), a write as its approver |
| `coordinators.CoordinatorMasters`, `master.MasterCoordinators`, `master.MasterEvents`, `master.MasterProjects` | `AgentCoordinatorMasters`, `ConversationsMasterCoordinators`, `CoordinatorMasterEvents`, `RunsMasterProjects` over the organisation's projects |
| `coordinators.OpenItems` | `LogOpenItems` on the conversation log, the proposals and what routing holds |
| `coordinators.CoordinatorSecrets` | `NamedCoordinatorSecrets`: names, levels, descriptions, never a value (none listed until the secret service has levels) |
| `coordinators.CoordinatorSecretRights` | `IamCoordinatorSecretRights`: the person may read the secret (`secret:Get`) |
| `approvers.RequestApprovers` | `IamRequestApprovers`: the person's right for each step (`approve:<column>` is `work:ApproveStage`; `land` is `work:LandTask` and `source_control:Merge` on the task's repository), and the holders of `work:ApproveRequest` on the project (None: in the organisation), among the members of the project, its workspace and the organisation |
| `master.StageGates` | `OrganisationStageGates`: whether a Master's move or run start approves a stage, on the task's own workflow |
| `waits.WaitFacts`, `waits.ProjectPlaces` | `HostWaitFacts`, `HostProjectPlaces`: every composed workspace, the runs' live sessions and the organisations' agents |
| `needs_you.Notifications` | `NotificationServiceNotifications`: the engine's notification service (`OrganisationBinding.notifications`), called as `engine`; without the service, nothing is sent and the item stays unsent |
| `needs_you.NeedsYouStore`, `needs_you.ItemPlaces` | `DocumentNeedsYouStore`; `CatalogItemPlaces` over `CatalogCoordinatorPlaces` and IAM's containers (`project_container`, `workspace_container`) |
| `needs_you.CoordinatorRequestSource`, `needs_you.MasterRequestSource` | The organisation's `Requests` and `Master` |
| `agent_session`'s `WaitTaker` | `WorkService._takes_session_wait` → `WorkHost.takes_session_wait` (`AgentSessionService.take_waits_with`) |
| `BoardTaskAgents(session_owners=)`, `BoardTaskProposals(session_owner=)`, `agent_fact(owner=)` | `AgentSessionOwners`; a run's session without one: its task's owner |
| `master.MasterGit` | `SandboxMasterGit` on `AgentSessionSandboxes` (`host/master_sandboxes.py`): git as a process of a sandbox (`coding_environment.open_process`), in the folder of its clone. A task's sandbox is the sandbox of its newest run session with a clone, and only when the session's owner is the task's owner; a project's checkout is the clone in the asking Master's own sandbox (`Place.session_id`), for the home project alone, while that Master's session is live (a Master's session starts with its project's repository cloned: `AgentSessionAgents(repository_of=)`). A read reads the session as the Master's account for its person; a write, as the work service's account, after the approvers rule checked its approver. The process runs for the sandbox's owner (the engine on behalf of the owner, in the session's container), as the agent session service runs every process of a sandbox: a sandbox is personal. Without agent sessions, `RefusingMasterGit` (each run unavailable); in memory for tests (`InMemoryMasterGit`) |
