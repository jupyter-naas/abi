# Work Service - AGENTS.md

## Purpose

ABI's one task system: projects, workflows and their stages, the board (tasks, events, notes, files, links), runs as a
stage engine, landing, schedules, coordinators, waits and the Masters. A run starts an agent session of the
`agent_session` service; the work service keeps what the board shows and moves tasks from stage to stage.

Concepts:

| Concept | In the work service |
|---|---|
| Organisation | The top scope: its instructions reach every project, its coordinator spans its workspaces |
| Workspace | A group of projects: its workflows, its settings, its coordinator |
| Project | A `work:project` in a workspace, and the partition of its documents |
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
| `iam_catalog.py` | The `work` action catalog: its types, actions, levels and NATS subjects |
| `adapters/` | `Work` over NATS: the contract and its error codes (`work_nats_contract.py`), the models on the wire (`work_codec.py`), the primary adapter (`primary/`) and the client (`secondary/WorkSecondaryAdapterNATSClient.py`) |
| `host/` | The host: the composition of a workspace (`composition.py`), the work lease (`lease.py`), the loop, the adoption, the sweeps and the schedules' tick (`host.py`), `History` adapters (`history.py`) |
| `store/change_events.py` | The change event of each write of a project's or a workspace's documents |
| `actor.py`, `branches.py`, `sizes.py` | Shared kernel: the actor, task branch names (`work/<number>-<slug>`), file sizes |
| `store/documents.py` | `WorkStore`: the work service's documents on the document service |
| `store/ops.py` | Op ids of the stage-change protocol |
| `workflows/` | Workflows of a workspace, the seeded Standard workflows, validation |
| `projects/` | Projects of a workspace, their instructions, branches and repository |
| `runs/` | The stage engine (`domain/service.py`): what starts an agent session at a stage, what it is told (`briefs.py`, `moves.py`, the operation table `operations.py`), and what moves a task on; recipes, the join briefing, and the run, brief, recipe, landing and pull request repositories. Landing: `landing.py` (the landing of each task in the column that lands), `pull_requests.py` (the pull request opened at QA), `pull_landing.py` (Done merges it on the forge), `retarget.py` (a started task's work moves onto another branch), `scan.py` (what a branch adds, for the secret scan), and the `source_control` adapters (`adapters/secondary/source_control_landing.py`; see "Landing on `source_control`"). `lander.py` and `retargeter.py` are git steps that no host binds |
| `board/` | The board of a workspace: tasks, their history, notes, files and uploads, links across projects, subtasks, the agents' operations, the board's settings |
| `schedules/` | Schedules of a workspace: a task template, a cron expression in a time zone (read by the standard library), files for each run's task, and the run of each due time |
| `coordinators/` | The coordinators of an organisation: their agent sessions, chats and threads, what wakes them, waits routed and escalated to them, requests to you, proposals, quiet tasks, secrets by name, and the ops their briefs name |
| `waits/` | What waits on someone now (the inbox rules), its history and the KPI stats |
| `master/` | The Masters: the owner's one per organisation and one per coordinator, their agent sessions (`MasterAgent`), `master.*` (`Master`), write requests that an admin approves, git through `MasterGit` |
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
  one. So does a create in a `stage` past one, from the first column of the workflow the task follows (its
  `workflow_id`, or the project's): a task made in Done, on Standard, needs `ApproveStage` on `.../work:task/-`, over
  HTTP and NATS, and a refused create makes nothing (a repeat of a keyed create is checked the same way). Ready to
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
last write there; a refused write puts none. Counters, organisations and the platform make none. The relay publishes
it on `outbox_topic("naas_abi_core.services.work")` with the partition as the routing key.
- **Who reads them.** Each Nexus API process: one bus subscription (the hub of
  `apps/nexus/apps/api/app/services/work/adapters/primary/work__primary_adapter__changes.py`) gives each event to the
  SSE streams of its workspace (`GET /api/work/workspaces/{id}/changes`). A stream sends only the documents the board
  reads, each when the caller may list it: a task's documents with `ListTasks` on the task's own name (the task is
  the document's id, or its first part `<task>:...`), a project with `ListProjects`, a workflow with
  `ListWorkflows`. Other collections (coordinators, Master sessions, settings, ...) are never sent: a new collection
  that a board must hear is added to that list, with its check. So a board in a browser changes when a write is made
  through any process. Delivery is best effort (at most once to a stream; the relay may publish an event again) and
  has no replay: a browser reads the board again after each connect, and on `event: reset` (a slow client, a bus
  subscription lost and back, a failed IAM check). Never use a gap in the outbox `seq` to find a lost event: the `publish` and `enqueue` events
  of a partition share it. The Nexus `AGENTS.md` ("Work") describes the stream.
- **Limits of the one-at-a-time path.** When a write of a partition is refused before that partition's last write,
  its earlier writes are committed without an event. When the last write of a partition is a delete of a document
  that is gone already, the event has no write to go with (the port takes no batch without one): it is not sent,
  and the earlier writes of that partition have no event either. A reader that must not miss a change also reads
  the documents again from time to time.

**The IAM catalog** (`iam_catalog.py`, service `work`, version 1, subjects `abi.svc.work.v1.<operation>`): `project`
is a container in `nexus:workspace` that takes its workspace's roles (`parent_roles`): a Viewer of the workspace
reads the board, a Member creates and moves tasks and starts runs, a Workspace Admin manages projects, edits
workflows and approves stages. Tasks and schedules are placed in their project, workflows in their workspace,
coordinators in a project, a workspace or an organisation. Kernel catalog (`kernel_catalogs.py`, the broker's
`KERNEL_SERVICES`, `roles.py`), and a group of Nexus's Access › Services ("Work"): a workspace can cap it.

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
- **A stop** cancels the turn in progress (the session stays open, and can be resumed). In a process that does not run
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
  key) and gives the session id of each `status` event to `WorkHost.session_reported`, from the bus's thread. The host
  follows the sessions its workspaces started or resumed (`_Followed`; `Runs.resume` takes the run's `task_id` for
  that) and calls `RunService.report` (as the engine) for each: it reads the session's state then and acts on it
  (`session_changed`). Delivery is at least once, in no set order, and a message can be lost, so each handler acts
  on the state it reads then and is idempotent: a report of a state the run has already changes nothing, and a run
  still `starting` is left to its start. `report` reads and changes one session at a time, so that a change is never
  made from a state older than the last one read. `RunService._catch_up` reads the state once after a start or a
  resume goes live (a report before the run names its session is lost), and `RunService.follow_up`, at each
  adoption and each sweep, reads every live run's session again: a run that fails to read is logged and the others
  go on, and a project that fails is logged too. The host then forgets the sessions it followed before that read
  whose runs ended, and only after a read of every project: a session started or resumed during the read stays
  followed.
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
  It reports the base it asked for (`SessionStarted.base`, or `family_base` for a subtask, and `made_from`), as
  `InMemoryRuns` does, and a repeat of the start gives the same report. The agent commits and pushes the branch from
  its sandbox, with the git credential of the repository's forge (`coding_environment/AGENTS.md`, "Git on each
  forge"). A project with no repository, or a run with no branch, starts with no clone. `SessionStart.setup` is not
  run yet.

**Not composed yet**, each with what binds it later:

| Port | Now | Later |
|---|---|---|
| `board.ArchiveRules` | `InMemoryArchiveRules` on an engine with no `source_control` (nothing lands, so a final task archives); `LandingArchiveRules` with it (see "Landing in the host") | - |
| `board.Landings` (the agents' landing tools), `runs.TaskIssues` | None | The agents' task tools; the issue sources |
| `runs.OfferedModels` | None: no consumer is composed yet | `ProfileOfferedModels`, the workspace's offered models |
| `runs.RecipeSource` (`StageRecipes`, `runs.RecipeRepository`) | None: each agent runs its workflow recipe, with the task's choice | The routes of a project's own recipes and a task's choices; `ModelCatalog` on `ProfileOfferedModels` |
| `workflows.SeedSource` | `InMemorySeedSource`: the Standard defaults | Workspace settings |
| `runs.SecretSource`, `board.ProjectSecrets`, `board.TaskSecrets` | None | The secret service |
| Coordinators, waits, the Masters, the conductor of split tasks | Not composed: no operation of `Work` reaches them | Their own operations of `Work` |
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

**Who acts.** A move or an approval into the column that lands, of a task that lands in a repository, needs
`work:LandTask` on the task, and `source_control:Merge` on the repository's pull request (its own when it has one,
else `proposal/<repo>/-`): refused before the move with `WorkRefused` (`WORK_REFUSED` on NATS, a 403 with its reason in
Nexus), never after. `land_task` checks the same. Each landing records whom it acts for (`TaskLanding.acting_for`,
from `runs.Acting`, bound by `CallActing` to the call's user). After a restart, a landing that waited for the checks of
its pull request goes on as the engine acting for that person (`on_behalf_of`): their rights decide, and a person who
is no longer active is refused. One with no person fails, for a Retry. A move into Done of a task that landed already
lands nothing, and needs no `LandTask`.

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
branch's runs got (`RunSecretKeys`): each run records them at its start (`Run.secret_keys`, from the session's copy of
its profile, or the profile as its starter reads it). The runs of a branch: each task with a run on it, and the tasks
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
the forge moves its task into Done (as the account); its branch delete is then refused, and becomes a note. `stop`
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
`discard_landing` (`LandTask`) and `open_pull_request` (`LandTask`: open or update it again, in the background). Each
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
| `runs` | `<run>`, or `<task>:<version>:<op>:run` | One agent session of one agent on a task, for one column. A run that starts with a move of its task holds the move's `op` and the card's `task_version`, and is `real` once the card is saved |
| `run_briefs` | `<task>:<session>` | The join brief of an agent session you linked by hand, saved by CAS |
| `project_recipes` | `<project>` | What a project's tasks run for each agent of its workflow, instead of its recipe: one document per project, saved by CAS |
| `task_landings` | `<task>` | The task's latest landing, or what became of its work with landing off: one document per task, saved by CAS |
| `pull_requests` | `<task>` | The task's pull request as the forge last answered, or why it has none: one document per task, saved by CAS; `open` is indexed for the refresh |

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
  resume); a run of a move its card names is marked real; every other run of a move is deleted, whatever the card's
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
  operations.py` (`task.move`, `coordinator.escalate`…), a placeholder until the agent tools over MCP exist. A brief
  names a secret by its name only: the grant of a secret to one sandbox is the `agent_session` service's.

## Landing on `source_control`

Landing is forge only: no git runs in the work service. The agent commits and pushes its task's branch from its own
sandbox; QA opens a pull request on the forge, and Done merges it. No sandbox has to be alive at QA or at Done.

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
  Done opens the pull request and merges it at once, pinned to the head it reads. Done saves that head as `reviewed`
  when it opens the pull request, so a Retry (failing checks, a slow forge) or a resume after a restart merges only it. A record from before repositories (a
  number, no repository) counts as none. A record of shape 2 reads with `reviewed` = `pushed` (`_reviewed_as_pushed`).
- A task that lands on a new branch: QA puts its branch onto the new branch (`SourceControlLands._put`), so `reviewed`
  is the new branch's head, a merge commit after the first round. The record also keeps `reviewed_from`, the head of
  the task's own branch read with it (`PushResult.branch_commit`; the same commit as `reviewed` for any other task).
  - A re-open in QA pins the push to it (`PushSpec.pin`): a branch with work at another head is put nowhere
    (`HeadNotReviewed` before `_put`), and the record fails with the reason, as above.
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
| `runs.Lands` | `SourceControlLands` | `push`: the head of the task's branch (`list_branches`); none is `unpushed` ("the agent did not push its branch"); nothing ahead of the target (`get_diff`) is `nothing`; a value of a secret is `secrets_found`. A new-branch task's work goes to its new branch: made at the task's head when the forge lacks it, else, while it is where the work service put it (`lease`), the task's branch merges into it through a proposal pinned to the head (with `pin`, only while the task's branch is at that head: else `HeadNotReviewed`, and nothing is put there); `branch_commit` is the head of the task's branch it read; the new branch is never deleted, as it is the head of the task's pull request, which GitHub and Forgejo close when its head branch goes. A conflict there is git's refusal (merge the new branch into the task's branch, push again), and the proposal that tried it is closed. `land` (Done with pull requests off, a subtask onto its family branch, a new-branch task onto its new branch): a base the forge lacks is made from `create_from` (`create_branch`), then a proposal is opened and merged at once with `head_sha`; with `pin`, a task's branch at another head, or gone, lands nothing (`HeadNotReviewed`, before "nothing to land" and before a branch the agent did not push is git's refusal), and a push between the read and the merge is `HeadNotReviewed` too; a conflict is `conflict`; the task's branch is deleted after. `merged`: deletes the task's branch (gone already is fine), unless it holds more than what merged or someone pushed to it since. After a merge (and when there is nothing to land), a branch the forge does not delete (protected, a delete the caller may not make, no answer) is a note on the landing, never a failure: the work landed, and a Retry would fail the same way. `discard`: deletes the task's branch, and a new branch that holds nothing its origin lacks; the landing service closes the pull request |
| `runs.Retargeting` | `SourceControlRetargeting` | The new target must be a branch of the repository (`list_branches`), or, for a new branch, is made from the old one. An `origin/` before either name is dropped: the forge has branches, not remotes. The runs and the landings record it; `PullRequestService.rebase` moves an open pull request onto it (`set_base`), and one the forge does not move keeps why on its record until the next push moves it |
| `runs.SecretScan` | `SecretServiceScan` | The secret service's scan (`Secret.scan`) of the texts, with the keys of the secrets given to the project's agents |
| `projects.BranchLister` | `SourceControlBranchLister` | The repository's branches (`list_branches`); `fetch` reads nothing more |

**The caller.** Each `source_control` call and each scan runs with the `CallContext` of the work operation: the adapter
calls the sync service in a worker thread (`asyncio.to_thread` copies the context). The domain holds no context. No
token passes: `source_control` holds each forge's login, and IAM decides each step (the person who moves a task to
Done needs `source_control:Merge` on the repository, and `secret:Scan` on the project's secrets).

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
branch, or the family branch, and its base); the project's repository says which forge. `host/task_changes.py` reads
the branches and the diff through `source_control` in the caller's thread, as the caller (`source_control` checks
`ListBranches` and `GetDiff`): from the head of the base branch now (an `origin/` before it is dropped; not the commit
the task was cut at: the forge compares from the merge base, so the diff is the same until the branch merges its base
again), or, with `since`, from that round's head, to the head of the task's branch. Since a round, the branch must
still hold that head (`holds_commit`: the reverse compare, from the branch's head to the old head, lists no file).
Forges keep the commits a rebase leaves, so without that check a diff from the old head would succeed and show the
base's changes as the round's. Each file gives its path, old path, status, additions,
deletions and patch. The limits (`runs/domain/changes.py`): `MAX_FILES` (300) files, then `truncated` (also when the
forge cut its own list); `MAX_FILE_PATCH` (256 KiB) of one file's patch and `MAX_PATCHES` (2 MiB) of all of them, in
UTF-8 bytes: a file past a limit has no patch and `too_large`. A binary file (git's "Binary files … differ" or "GIT
binary patch" line, no hunk) has no patch and `binary`. GitHub's compare gives no patch at all for a binary file: there
it has neither a patch nor `binary`, as a file whose patch GitHub left out. Nothing to show gives `nothing` with its reason: `NoChanges`'
kinds (`nothing`, `landed` with its commit, `gone`), `no_repository` (the project names none) and `unpushed` (the
forge has no such branch). A repository the caller may not read, a missing base, a round with no head or one the
branch no longer holds (a rebase, or a branch made again) are `WorkInvalid`; a forge that does not answer is `WorkUnavailable`; a refused
`GetDiff` is IAM's `PermissionDeniedError`.

**Tests.** `board/domain/rounds_test.py` (the rounds on the board, the keyed send-back), `runs/domain/rounds_test.py`
(the head read and told), `runs/domain/changes_test.py` (the limits), and `WorkService_changes_test.py` (the service on
`InMemoryRuns` and the in-memory forges, both forges, SQLite and PostgreSQL: a diff, a diff since a round, a diff since
a round the branch was rebased after, each limit, a send-back whose builder is told the note and the head, a repeat that
records nothing, and the IAM checks).

## The coordinators' documents

A coordinator is an agent session that keeps watch on a scope: a project, a workspace, or an organisation (every
workspace of it). No coordinator spans organisations: one `Coordinators` service serves one organisation, and each
document holds an indexed `organisation`. Numbered ids count per organisation and hold it (`<org>:<n>`).

| Collection | Id | Partition | What |
|---|---|---|---|
| `coordinator_settings` | `<org>` | The organisation | Settings → Coordinators: recipes, wait timeout, idle stop, quiet time, open threads |
| `coordinator_configs` | `<key>` (`project:3`, `workspace:w1`, `organisation:o1`) | The coordinator's | Its switch and recipe |
| `coordinator_sessions` | `<key>`, or `<key>:thread:<n>` | The coordinator's | Its agent session (or a thread's): saved with its `run_id` before the start, so a restart asks again with the same id |
| `coordinator_reasons` | `<org>:<n>` | The coordinator's | What woke it, waiting to go in |
| `coordinator_log` | `<org>:<n>` | The coordinator's | Its chat and its threads' logs, with copied `by_you` and `addressed` fields |
| `coordinator_log_reads` | `<key>`, or `<key>:thread:<n>` | The coordinator's | The read mark: unread is a count of the entries above it |
| `coordinator_threads` | `<org>:<n>` | The coordinator's | A thread: its projects, tasks and state |
| `coordinator_task_marks` | `<org>:<thread>:<task>` | The task's project | What a thread last read of a task: a fixed id, so a repeat writes the same document |
| `coordinator_routed_waits` | `<org>:<wait>` | The wait's project (`project`), else the platform | Which coordinator or thread a wait went to |
| `coordinator_requests` | `<org>:<n>` | The coordinator's | A request to you (steps, a Master, a secret), its answer and the follow-ups it still owes |
| `coordinator_proposals` | `<org>:<n>` | The project | A task an agent filed for its coordinator to settle |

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
- **Escalation** (project → workspace → organisation) is ordered writes, safe to repeat: the log entry, then each
  moved wait, then the wake.
- **Threads** are read in two reads (the open ones, then the ended ones it lists).
- **Agent sessions.** A coordinator, a thread's agent and a Master start through the `Runs` port (`Phase.COORDINATOR`,
  `Phase.MASTER`, no task). Their briefs name operations of `runs/domain/operations.py`.

## The waits' documents

What waits on someone now (the inbox rules, `waits/domain/rules.py`, cases in `waits/domain/wait_cases.json`), its
history and the KPI stats. An agent's wait is `agent:<session_id>`; a task's is `task:<id>:<kind>`. A coordinator's
own wait is placed by `coordinator_of`: its project, its workspace, or none for the organisation.

| Collection | Partition | What |
|---|---|---|
| `wait_spans` | The project, else the workspace, else the platform | One wait, open then closed. `open_id` is a sparse unique field, so a wait opens once; a close or a hand-over is a CAS on the span |
| `wait_work_spans` | The project | Work time of a task, with `open_task` as a sparse unique field |
| `wait_uptimes` | The platform | The time the service ran; `n` counts each run |

- Ids come from platform counters named after the collections. Range reads use the `opened`, `closed`, `start`, `end`
  and `alive` fields, never a full scan.
- `BoardWaitFacts` reads the board, the runs, landings, workflows, projects and the live agent sessions
  (`agent_fact`): an agent session that ended is no live agent.

## The Master's documents

| Collection | Id | What |
|---|---|---|
| `master_sessions` | `owner:<org>`, `project:<id>`, `workspace:<id>`, `organisation:<id>` | One Master per key, in the key's partition (the owner's: its organisation's), with an indexed `organisation`; saved before its start with its `run_id`, so a restart asks again with the same id. From shape 2, `by`: the admin it runs for; a conversation is picked up again only for that admin, and a restart asks again for them |
| `master_settings` | `<org>` | The Masters' project and recipe, per organisation (organisation partition) |
| `master_requests` | `<org>:<n>` | A Master's write request and its decision, with a copied `has_output`; `n` counts per organisation (counter `master_requests`). From shape 2, `running_until`: the hold of the process that runs an approved request |
| `master_request_outputs` | `<org>:<n>` | What an approved request printed: read only when asked for |

- A Master's write is a `work` API call through the `ApiDispatcher` port; it never writes a document itself.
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
- A Master's git read runs with `--no-ext-diff --no-textconv`, `--no-show-signature` (log, show, reflog) and
  `--ignore-submodules=all` (status, diff, log, show), and with `-c log.diffMerges=separate -c core.fsmonitor=false`
  (`READ_CONFIG`): the repository's config chooses no program, no signature check and no submodule walk.
- A read names no path outside the work tree: an absolute path (`/dev/null` too), a `~` path or a `..` part makes
  `status`, `diff`, `log`, `show` or `reflog` a request (`git_policy._outside`). Without this rule, `git diff /dev/null
  <path>` would compare any file that git can read, in no-index mode, which git turns on by itself. The `MasterGit`
  adapter runs a read only in a git work tree, with no filter and no file system monitor (`MasterGit.run`).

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
```

- Async tests run on asyncio through anyio's pytest plugin: each test module sets `pytestmark = pytest.mark.anyio`.
- Each contract runs against the in-memory adapter and against the document adapter. A test that asks for
  `work_store` (or `document_root`) runs once on SQLite (a temporary file) and once on PostgreSQL
  (`DOCUMENT_TEST_POSTGRES_DSN`: a throwaway schema, removed after; skipped when the variable is not set; failed when
  it is set but the database does not answer).
- To bind a contract: subclass it, and give its fixture from an in-memory adapter in one test class and from
  `work_store` in another.
- Domain tests use the in-memory adapters.
- PR CI runs `make test-work-core` on Python 3.11 and 3.12 with a PostgreSQL 17 service.
- A test with one work host gives it a lease of 10 s. Each renewal goes through the store's threads: on a loaded
  runner, a 1 s lease runs out before its renewal, and the host stops serving (`WorkUnknown`). Only the tests of a
  handover between hosts, and those of the host's own tick loop (`host/schedules_tick_test.py`), keep short leases.
- `host/landing_host_test.py` runs the landing in the host through `WorkService`, with IAM and `source_control` over
  in-memory forges (the default one and `github`): QA opens the pull request and Done merges it, pull requests off,
  whom a landing acts for and its restart while it waits for checks, `LandTask` and `source_control:Merge` refused, a
  read-only cap, a repository its admin reads and one of a named forge placed in the workspace, and the refresh as the
  `work` account (it reads, and may not write). The Nexus routes do the same on a serving engine and a client engine
  (`work__primary_adapter__FastAPI_landing_test.py`).
- **The landing from end to end.** `tests/landing_world.py` wires the work host as the engine does (`AgentSessionRuns`
  with `repository_of`, `SourceControlBranchHeads`, `LandingBinding`), with IAM and the `agent_session` service on the
  fake ACP agent. Its sandboxes run no git: each records what it clones, and the build's push is a
  `source_control.upsert_files` on the task's branch, as the person its session is for, while its turn holds
  (`hold`). QA has its helper, which starts on entry: the fake agent holds its turn on the word "wait" of the
  helper's notes, until leaving QA stops it. Five scenarios:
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

  `host/landing_end_to_end_test.py` runs them on the in-memory forges (the default one and `github`), on SQLite and
  PostgreSQL, in CI. `host/landing_live_test.py` runs them on live scratch repositories: Forgejo as the default forge,
  GitHub as the named forge `github` and gitlab.com as the named forge `gitlab`, each beside an in-memory default
  forge. Each runs only when the variables of its adapter's own live test are set (see the file), and skips
  otherwise. Each run writes its own file on a branch of its own, and closes its pull request and deletes its branch
  when it fails.
- `tests/work_contract.py` is the generic contract of `Work`: `tests/work__service__generic_test.py` binds it to the
  service in process and to the NATS client over a local `nats-server` (skipped without one; CI's job "Kernel services
  and their NATS clients over a real broker" runs it, and fails a skip). `tests/work_nats_test.py` checks the error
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
- A run's events: `host/run_events_test.py` (the rules of a run's stay, the replay before a start point) and
  `tests/work_run_events_test.py` (with `work_runs_test.py`'s world: in process, and over a local `nats-server` from a
  client: a reader of the task, a start point, `GetTask` refused, the owner's later use not given, a drain that moves
  the stream to the next engine, a failed read of a live run that does not end the stream (late, fenced, a fault;
  over NATS it is opened again) while a run gone or refused ends it).

## In-memory only

These ports have an in-memory adapter and no ABI binding yet:

| Port | Bound by |
|---|---|
| `workflows.ProjectWorkflows` | `CatalogProjectWorkflows` joins it to the projects catalog; composed by the host |
| `workflows.TaskPlaces` | `BoardTaskPlaces` joins it to the board, composed by the host; its `still()` holds one process only: the work lease's |
| `board.WorkflowSource` cache | `CatalogWorkflowSource` keeps the workflows it read until its own process's catalog changes them: only the holder of the work lease changes them |
| `workflows.SeedSource` | Workspace settings, with the API |
| `projects.WorkflowDefaults` | `CatalogWorkflowDefaults` joins it to the workflows catalog; composed by the host |
| `runs.Landing`, `runs.BaseUpdates`, `runs.RetargetGit` | Not bound: landing is forge only (`InMemoryLanding`, `InMemoryBaseUpdates`, `InMemoryRetargetGit` for the tests of `Lander` and `Retargeter`) |
| `runs.TaskIssues` | The issue sources, by repository id |
| `runs.OfferedModels` | `ProfileOfferedModels` exists (`RecipeBinding.offered_models()`); no consumer is composed with it yet |
| `runs.SecretSource` | The secret service: the names of a project's secrets |
| `runs.TaskSource`, `runs.ProjectSource`, `runs.WorkflowSource` | Already joined (`BoardTasks`, `CatalogProjects`, `CatalogRunWorkflows`); composed by the host |
| `board.ColumnSessions`, `board.TargetRules` | Already joined to the runs (`RunsColumnSessions`, `RunsTargetRules`); composed by the host |
| `board.Landings` | Already joined to landing (`RunsLandings`); the agents' task tools compose it |
| `board.ProjectSecrets`, `board.TaskSecrets` | The secret service and the grants of secrets to sandboxes |
| `board.TaskProposals` | The coordinators |
| `board.AgentTaskServer`, `board.AgentTaskClient` | The agent sessions' tools, with the API |
| `coordinators.CoordinatorPlaces` | `CatalogCoordinatorPlaces` joins it to the projects catalog; the composition comes with the API |
| `coordinators.CoordinatorModels`, `master.MasterModels` | The offered models of the workspace (the offer readers) |
| `coordinators.CoordinatorLauncher` | Already joined to the runs (`RunsCoordinatorLauncher`); composed with the API |
| `coordinators.TaskAgents`, `RequestTasks`, `ProposalTasks`, `QuietTasks`, `TaskProgress`, `CoordinatorBoard` | Already joined to the board (`BoardTaskAgents`, `BoardRequestTasks`, `BoardProposalTasks`, `BoardQuietTasks`, `BoardTaskProgress`, `RouteCoordinatorBoard`); composed with the API |
| `coordinators.CoordinatorMasters` | Already joined to the Masters (`AgentCoordinatorMasters`); composed with the API |
| `coordinators.OpenItems` | `LogOpenItems` on the conversation log and the proposals; composed with the API |
| `coordinators.CoordinatorSecrets` | The secret service: names, levels and descriptions, never a value |
| `coordinators.CoordinatorSecretRights` | The work service's access port, bound to IAM (`AllowEverySecretRight` until then) |
| `waits.WaitFacts` | Already joined (`BoardWaitFacts`) to the board, the runs and the live agent sessions; composed with the API |
| `waits.ProjectPlaces` | The projects catalog with the workspace names, with the API |
| `master.ApiDispatcher` | The work API's in-process dispatcher, when its routes land: a Master's write is a `work` API call |
| `master.MasterGit` | The `agent_session` service's sandboxes |
| `master.MasterCoordinators`, `master.MasterEvents` | Already joined to the coordinators (`ConversationsMasterCoordinators`, `CoordinatorMasterEvents`); composed with the API |
| `master.AgentLauncher`, `master.MasterProjects`, `master.MasterBoard` | Already joined (`RunsAgentLauncher`, `RunsMasterProjects`, `RouteMasterBoard`); composed with the API |
| `board.ProjectLabels`, `board.ProjectDirectory`, `board.WorkflowSource` | Already joined (`CatalogProjectDirectory`, `CatalogWorkflowSource`, and the host's labels over every workspace it composed); composed by the host |
