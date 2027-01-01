"""The work service: `Work` in the process that holds the work lease.

Each operation checks the caller's `work:<Action>` (the `work` catalog, `iam_catalog.py`) with the call's
`CallContext`, before it reads or writes, on the stored resource:

- a project is the IAM container `.../nexus:workspace/W/work:project/P`, of the workspace its stored document names;
- a task is `<its project>/work:task/T`, of the project its stored card names: a task, a file or a link read by id
  can belong to any project, and the check is on its own;
- a workflow is `.../nexus:workspace/W/work:workflow/F`; its ids count per workspace.

A request gives ids only: never the project or the workspace of what it names. A create is checked on the new
resource in its container (`.../work:task/-`), then placed: a project is registered as an IAM container in its
workspace (`register_container`), and its container is deleted with it. An idempotency key is kept per project
(`project/<id>/<key>`), and the task that comes back must be in the call's project.

A list gives what the caller may list (`ListProjects`, `ListTasks`, `ListWorkflows` on each item). A link to a task
the caller may not read gives no title. A move that approves a stage (over a `you` edge at or after
the first column that builds) needs `ApproveStage` as well as `MoveTask`; so does a run
start that moves the task over one, and a create in a column past one (from the workflow's first column: Done, on
Standard) or in the column that lands, on the new task's name.

The right to merge is the right to land. A move, an approval or a run start into the column that lands (QA to Done, on
Standard), of a task that lands in a repository, needs `MoveTask`, `LandTask` (a write) and `source_control:Merge` on
that repository, and no `ApproveStage`: the caller's own move is the approval. A land, a retry, a discard and a pull request
opened again need `LandTask` and `Merge` too. For a task with no repository, all of these need `ApproveStage`.

A run's agent session belongs to the person who starts the run (or moves its task), and is placed under the task's
project: a run start also needs `agent_session:StartSession` there, as the caller, when runs start agent sessions
(`AgentSessionRuns`); the `agent_session` service checks it again with `UseProfile` and the offer. A stop cancels
the session's turn as the work service's account (`builtin.work`); in a process that runs no agent it is
`WorkUnavailable`, and nothing was done. A run's events (`run_events`) are those of its session while the run had it,
read as that account for whoever may read the task (`GetTask`).

A schedule is placed in its project (`<its project>/work:schedule/S`), of the project its stored document names; a
schedule file is checked on its schedule's. Schedule and file ids count on the platform: each id is checked on the
stored schedule's project, never on a request's. A move checks `UpdateSchedule` on the stored project and
`CreateSchedule` on the target one, in the same workspace; a hand over checks that the new owner works on the project
(`work:CreateTask`, `IAMOwnerAccess`). A schedule's runs make tasks that are its owner's, and pause it when its owner
no longer works on its project (the same check).

The agent of a run calls the operations of its own task (`agent_task`, in process only: ABI's MCP route on the
serving engine calls it with the session's key). The session's container, from the `agent_session` service and never
from the agent, gives the project; the task is the one linked to the session (`AgentLink`), in that project. The call
runs as the session's owner, narrowed by the key's scope: the owner's `nexus:UseFeature` on the workspace's `work`
feature, and the owner's action on the task (`GetTask` to read, `AddNote`, `UpdateTask`, `MoveTask`, `AddFile`,
`CreateTask` on `<project>/work:task/-`). Never `ApproveStage`: an agent takes only the edges of agents, and the board
refuses a gate of `you`.

Each person's coordinators, threads, requests, proposals, Master and an organisation's Settings › Coordinators are
the operations of `WorkPorts.WorkCoordinators` (`WorkCoordinatorsService.py`), checked the same way.

Without IAM (a service used on its own, in tests), nothing is checked. Each change is recorded in `History` (the
activity log) after it is done.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import dataclasses
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, TypeAlias, TypeVar

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    call_subject,
    current_call_context,
    service_account,
    use_call_context,
    user,
    vouched_by_first_party,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import NoGitIdentityError
from naas_abi_core.services.agent_session.git_identity import (
    git_identity,
    identity_in_iam,
)
from naas_abi_core.services.document.DocumentPort import VersionConflict
from naas_abi_core.services.iam import agent_accounts as iam_agent_accounts
from naas_abi_core.services.iam.guard import NEW_ID, ServiceGuard
from naas_abi_core.services.iam.IAMPorts import IAMError, PermissionDeniedError
from naas_abi_core.services.iam.names import (
    PLATFORM,
    ancestors,
    container_name,
    parent_of,
    parse_container,
    resource_name,
)
from naas_abi_core.services.iam.person_name import without_emails
from naas_abi_core.services.ServiceBase import ServiceBase
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.domain import models as board_models
from naas_abi_core.services.work.board.domain.agent_ops import (
    MOVED_ALONG,
    AgentTaskOps,
)
from naas_abi_core.services.work.board.domain.comments import line_comments
from naas_abi_core.services.work.board.domain.workflow import (
    approvals,
    creates_past_a_gate,
    crosses_a_gate,
)
from naas_abi_core.services.work.coordinators.domain.models import PersonsRightLost
from naas_abi_core.services.work.host import agent_tools as host_agent_tools
from naas_abi_core.services.work.host.clearance import IAMClearance
from naas_abi_core.services.work.host.composition import (
    ClosingBinding,
    LandingBinding,
    RecipeBinding,
    WorkspaceWork,
    profile_names,
)
from naas_abi_core.services.work.host.host import (
    SWEEP_SECONDS,
    TICK_AFTER_JOB_SECONDS,
    TICK_SECONDS,
    UNAVAILABLE,
    Ticked,
    WorkHost,
)
from naas_abi_core.services.work.host.landing_rules import (
    landing_target as _landing_target,
)
from naas_abi_core.services.work.host.landing_rules import (
    lands_on_entering as _lands_on_entering,
)
from naas_abi_core.services.work.host.landing_rules import (
    says_it_lands as _says_it_lands,
)
from naas_abi_core.services.work.host.lease import LEASE_SECONDS
from naas_abi_core.services.work.host.run_events import RunEventStream, replay_from
from naas_abi_core.services.work.iam_catalog import (
    CATALOG,
    COORDINATOR,
    PROJECT,
    SCHEDULE,
    SERVICE,
    TASK,
    WORKFLOW,
)
from naas_abi_core.services.work.ontologies.modules.WorkEventOntology import (
    work_events,
)
from naas_abi_core.services.work.projects.domain import models as project_models
from naas_abi_core.services.work.projects.domain.models import repository_ok
from naas_abi_core.services.work.protection.domain.models import ProjectProtection
from naas_abi_core.services.work.runs.domain import models as run_models
from naas_abi_core.services.work.runs.domain.agent_tools import NAME as TOOL_NAME
from naas_abi_core.services.work.runs.domain.closing import Closing
from naas_abi_core.services.work.runs.domain.closing import KeptSandbox as ClosingKept
from naas_abi_core.services.work.schedules.adapters.secondary.iam_owner_access import (
    IAMOwnerAccess,
)
from naas_abi_core.services.work.schedules.domain import models as schedule_models
from naas_abi_core.services.work.store.documents import one_view
from naas_abi_core.services.work.WorkCoordinatorsService import (
    CoordinatorOperations,
    person_record,
)
from naas_abi_core.services.work.WorkCoordinatorsService import (
    _coordinator_name as coordinator_name,  # the coordinator's IAM name, as its operations check it
)
from naas_abi_core.services.work.workflows.adapters.workflow_codec import (
    decode,
    encode,
)
from naas_abi_core.services.work.workflows.domain import models as workflow_models
from naas_abi_core.services.work.WorkPorts import (
    CLEARABLE_SCHEDULE_FIELDS,
    MAX_BOARD_TASK_IDS,
    AgentClone,
    Board,
    Event,
    File,
    FileContent,
    History,
    KeptSandbox,
    Landing,
    LineComment,
    Link,
    NewProject,
    NewSchedule,
    NewTask,
    Note,
    Project,
    ProjectChanges,
    PullRequest,
    PullRequestCheck,
    ReviewRound,
    Run,
    Schedule,
    ScheduleChanges,
    ScheduleChoice,
    ScheduleFile,
    ScheduleFileContent,
    ScheduleRun,
    SendBack,
    SentBack,
    TakeOver,
    Task,
    TaskChanges,
    TaskDetail,
    TaskDiff,
    TaskLanding,
    TaskState,
    WorkBusy,
    WorkConflict,
    WorkError,
    WorkInvalid,
    WorkNotFound,
    WorkRefused,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkPorts import (
    Workflow as WorkflowModel,
)

if TYPE_CHECKING:
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        SessionEventStream,
    )
    from naas_abi_core.services.iam.IAMPorts import IIAMService
    from naas_abi_core.services.work.host.organisation import OrganisationBinding

log = logging.getLogger(__name__)

T = TypeVar("T")

WORKSPACE_SERVICE, WORKSPACE_TYPE = "nexus", "workspace"
AGENT_SESSION = "agent_session"
ORGANISATION_STEP = ("nexus", "organization")
KEY_PREFIX = "project"

_CONFLICTS: tuple[type[BaseException], ...] = (
    board_models.TaskChanged,
    board_models.StaleEdit,
    board_models.SettingsChanged,
    project_models.ProjectChanged,
    project_models.SettingsChanged,
    workflow_models.WorkflowChanged,
    run_models.RunChanged,
    schedule_models.ScheduleChanged,
    VersionConflict,
)
# The agent session service does not serve here now: nothing was done.
_UNAVAILABLE: tuple[type[BaseException], ...] = (
    run_models.SessionUnavailable,
    workflow_models.ProfilesUnavailable,
)
_INVALID: tuple[type[BaseException], ...] = (
    board_models.TaskError,
    project_models.ProjectError,
    workflow_models.WorkflowError,
    run_models.RunError,
    schedule_models.ScheduleError,
    ValueError,
)
# The most due times a preview gives.
MAX_PREVIEW = 20
# A project whose sandboxes are not all gone yet is not deleted.
SANDBOXES_LEFT = "The sandboxes of the deleted tasks of project {project} are still being removed: try again in a minute."
# How long the delete of a project waits for the agents of its coordinators to end; the host's check ends one that is
# left. In `naas_abi_sdk.services.work.DELETE_PROJECT_SECONDS`.
AGENTS_END_SECONDS = 45.0
# Why a coordinator stops when its person may no longer have it act for them. It works again once they may.
LOST_RIGHT = PersonsRightLost(
    "its person no longer holds work:ConfigureCoordinator on it"
)
NO_ROLE = PersonsRightLost(
    "its person has no role in its workspace or organisation any more"
)
# What its account's delegation is refused for that is its person's state, not its account's or its consent's.
_PERSONS = frozenset({"person_suspended", "person_deleted", "refused"})


MERGE = "source_control:Merge"  # the right to merge, which is the right to land
_WHO_GIVES = "An administrator of its workspace can give you that right."
# What the right to land lets a person do, in the words of its refusal.
_LAND_ACTS = {
    "land": "land",
    "discard": "discard the work of",
    "pull_request": "open the pull request of",
}


class WorkService(CoordinatorOperations, ServiceBase):
    def __init__(
        self,
        host: WorkHost | None = None,
        history: History | None = None,
        *,
        lease_seconds: float = LEASE_SECONDS,
        sweep_seconds: float = SWEEP_SECONDS,
        profiles: Mapping[str, str] | None = None,
        coordinator_profile: str | None = None,
        master_profile: str | None = None,
    ) -> None:
        """`host`: the host it serves on; without one, `start` builds it on the engine's document service, object
        storage, `agent_session` service and bus. `history`: who did what; the engine's activity log once wired, when
        not given. `profiles`: the `agent_session` profile of each agent provider (the provider's id when absent).
        `coordinator_profile` and `master_profile`: the profile of every coordinator's and Master's session (its
        provider's when None)."""
        super().__init__()
        self._host = host
        self._history = history
        self._lease_seconds = lease_seconds
        self._sweep_seconds = sweep_seconds
        self._profiles = dict(profiles or {})
        self._coordinator_profile = coordinator_profile
        self._master_profile = master_profile
        self._guard = ServiceGuard.of(CATALOG, self)
        self._workspace_names: Callable[[str], str | None] | None = None

    def use_workspace_names(self, names: Callable[[str], str | None]) -> None:
        """How the host names its workspaces (Nexus: the names in its database), for what agents read: the
        coordinators' and the Masters' briefs, and the places they name. `names` takes a workspace's id and gives its
        name, or None; it is called on a worker thread. Without it, or when it fails, a workspace is named by its id."""
        self._workspace_names = names

    def _workspace_label(self, workspace_id: str) -> str:
        """The workspace's name for an agent (`use_workspace_names`), its id when there is none. Never raises: a name is
        never a reason to refuse a start."""
        names = self._workspace_names
        if names is not None:
            try:
                name = names(workspace_id)
            except Exception:
                log.warning(
                    "No name read for workspace %s: its id names it",
                    workspace_id,
                    exc_info=True,
                )
                name = None
            name = " ".join((name or "").split())
            if name:
                return name
        return workspace_id

    def _workspace_label_for(self, person: str, workspace_id: str) -> str | None:
        """The name an agent of `person` gives a workspace: its name (`use_workspace_names`) where the person has a role
        (in the workspace or its organisation); else None, and the agent keeps the id: it never learns the name of a
        workspace its person can't see. A role not read gives None."""
        names = self._workspace_names
        if names is None:
            return None
        try:
            seen = self._member(
                self.organisation_of(workspace_id), workspace_id, person=person
            )
        except Exception:
            log.warning(
                "No role read for %s in %s: its id names it",
                person,
                workspace_id,
                exc_info=True,
            )
            return None
        if not seen:
            return None
        name = self._workspace_label(workspace_id)
        return name if name != workspace_id else None

    def _person_label(self, person: str) -> str:
        """The name a person's messages to their coordinators and Masters come marked with ("From <name>:"): the
        display name IAM keeps, else IAM's name of them; "" when IAM has none or does not answer. Never raises: a name is
        never a reason to refuse a start."""
        iam = self._iam()
        if iam is None:
            return ""
        try:
            with as_service_account("engine"):
                record = person_record(iam, person)
        except Exception:
            log.warning("No name read for %s", person, exc_info=True)
            return ""
        return str(record.display_name or record.name or "")

    def set_services(self, services: IEngine.Services) -> None:
        super().set_services(services)
        if self._history is None and services.activity_log_available():
            from naas_abi_core.services.work.host.history import ActivityLogHistory

            self._history = ActivityLogHistory(services.activity_log)
        if self._host is not None:
            self._host.bind_access(self.owner_access(), self._revision())
            self._host.bind_audit(self._audit_run)

    # Life

    def start(self, owner: str | None = None, *, job_ticks: bool = False) -> None:
        """Serves from this process once it holds the work lease. `owner`: this engine's instance id, in the
        lease. The host's own loop ticks the schedules each minute; `job_ticks`: the engine's kernel job
        `work_schedules` ticks them too (NATS mode with jobs), so the loop ticks `TICK_AFTER_JOB_SECONDS` after the
        minute's start, for a minute whose trigger reached an engine without the work lease. Without a host, it
        builds one on the engine's services."""
        if self._host is None:
            self._host = self._build_host(owner)
        self._host.tick_in_loop(
            TICK_SECONDS, TICK_AFTER_JOB_SECONDS if job_ticks else 0.0
        )
        self._host.start()

    def stop(self, timeout: float = 30.0) -> None:
        """Stops serving and releases the lease: the calls in flight have `timeout` seconds to end."""
        if self._host is not None:
            self._host.stop(timeout)

    @property
    def serving(self) -> bool:
        return self._host is not None and self._host.serving

    @property
    def host(self) -> WorkHost:
        """The host; `WorkUnavailable` before `start` (a process that does not serve)."""
        if self._host is None:
            raise WorkUnavailable(UNAVAILABLE)
        return self._host

    def tasks_land_on(self, repository: str, branch: str) -> bool:
        """Whether tasks of any workspace land on `branch` of the repository. For `source_control` of the same engine,
        at a write there: it needs the right to merge. Read in the caller's thread, also before `start` and in an engine
        that stands by; an error of the document service is raised."""
        from naas_abi_core.services.work.protection.adapters.secondary.document_landing_branches import (
            lands_on,
        )
        from naas_abi_core.services.work.store.documents import WorkStore

        store = (
            self._host.store
            if self._host is not None
            else WorkStore.on(self.services.document)
        )
        return lands_on(store, repository, branch)

    def _build_host(self, owner: str | None) -> WorkHost:
        """Runs start agent sessions of the engine's `agent_session` service, and hear their states on the bus.
        Without the service, each start is refused (`RefusingRuns`)."""
        from naas_abi_core.services.iam.enforcement import own_storage
        from naas_abi_core.services.work.store.change_events import (
            OutboxChangeEvents,
        )
        from naas_abi_core.services.work.store.documents import WorkStore

        services = self.services
        sessions = (
            self.agent_sessions(services.agent_session)
            if services.agent_session_available()
            else None
        )
        heads = None
        if services.source_control_available():
            from naas_abi_core.services.work.runs.adapters.secondary.source_control_heads import (
                SourceControlBranchHeads,
            )

            heads = SourceControlBranchHeads(services.source_control)
        host = WorkHost(
            WorkStore.on(services.document, OutboxChangeEvents()),
            own_storage(services.object_storage),
            sessions=sessions,
            recipes=self.recipe_binding(
                services.agent_session if sessions is not None else None
            ),
            organisation_of=self.organisation_of,
            owner=owner,
            lease_seconds=self._lease_seconds,
            sweep_seconds=self._sweep_seconds,
            owners=self.owner_access(),
            revision=self._revision(),
            organisations=self.organisation_binding(
                services.agent_session if sessions is not None else None, sessions
            ),
            landing=self.landing_binding(),
            heads=heads,
            delegation=self._delegation,
            closing=self.closing_binding(heads),
            clearance=self.clearance(),
        )
        host.bind_audit(self._audit_run)
        if sessions is not None and services.bus_available():
            from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
                AgentSessionRunEvents,
            )

            AgentSessionRunEvents(services.bus).follow(
                host.session_reported, freed=host.place_free
            )
        return host

    def _delegation(self, account_id: str, person: str) -> str | None:
        """For a start that a service account asked for and that waited (`CallActing`). None with no IAM here."""
        from naas_abi_core.services.work.host.agent_accounts import AgentAccounts

        iam = self._iam()
        if iam is None or getattr(iam, "authorizer", None) is None:
            return None
        return AgentAccounts(iam, self._history).delegation(account_id, person)

    def organisation_binding(
        self, agent_sessions: Any | None = None, runs: Any | None = None
    ) -> OrganisationBinding:
        """What each organisation's coordinators, waits and Masters are bound to (`host/organisation.py`): their agent
        sessions on `agent_sessions` (`AgentSessions`; None: every start refused, saying why), each call as the
        agent's account for its person; `runs`, the runs' sessions they read and answer; the offers of the
        organisation's workspaces; IAM's approvers and rights; the secrets by name; the engine's notification
        service, for the "Needs you" items; this service, in process, as the work API of the Masters and
        coordinators; and the Masters' git, in the sandboxes of the agent sessions (`SandboxMasterGit`, its processes
        on the engine's `coding_environment` service). It also binds the waits of run sessions on `agent_sessions` (`take_waits_with`): one that a
        coordinator of their owner holds is the work service's to put in the owner's inbox."""
        from naas_abi_core.services.iam.IAMService import IAMService
        from naas_abi_core.services.iam.roles import SERVICE_ACCOUNTS
        from naas_abi_core.services.work.coordinators.adapters.secondary.allow_every_secret_right import (
            AllowEverySecretRight,
        )
        from naas_abi_core.services.work.coordinators.adapters.secondary.runs_coordinator_launcher import (
            RunsCoordinatorLauncher,
        )
        from naas_abi_core.services.work.host.agent_accounts import (
            WHY,
            AgentAccounts,
            NotActing,
        )
        from naas_abi_core.services.work.host.agent_acting import (
            ActingAgentLauncher,
            ActingCoordinatorLauncher,
        )
        from naas_abi_core.services.work.host.coordinator_bindings import (
            IamActionRights,
            IamCoordinatorSecretRights,
            IamRequestApprovers,
            NamedCoordinatorSecrets,
            OfferCoordinatorModels,
            OfferMasterModels,
        )
        from naas_abi_core.services.work.host.master_sandboxes import (
            AgentSessionSandboxes,
        )
        from naas_abi_core.services.work.host.organisation import (
            OrganisationBinding,
            OrganisationContext,
        )
        from naas_abi_core.services.work.host.organisation_adapters import (
            AgentSessionsBinding,
            OrganisationProjects,
        )
        from naas_abi_core.services.work.host.work_api import WorkApiDispatcher
        from naas_abi_core.services.work.master.adapters.secondary.runs_agent_launcher import (
            RunsAgentLauncher,
        )
        from naas_abi_core.services.work.master.adapters.secondary.sandbox_master_git import (
            RefusingMasterGit,
            SandboxMasterGit,
        )
        from naas_abi_core.services.work.master.domain.models import person_key
        from naas_abi_core.services.work.needs_you.adapters.secondary.notification_service_notifications import (
            NotificationServiceNotifications,
        )
        from naas_abi_core.services.work.runs.adapters.secondary.agent_session_agents import (
            AgentSessionAgents,
            AgentSessionOwners,
            AgentSessionRequests,
        )
        from naas_abi_core.services.work.runs.adapters.secondary.in_memory_offered_models import (
            InMemoryOfferedModels,
        )
        from naas_abi_core.services.work.runs.adapters.secondary.profile_offered_models import (
            ProfileOfferedModels,
        )
        from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
            RefusingRuns,
        )
        from naas_abi_core.services.work.workflows.adapters.secondary.agent_session_profiles import (
            AgentSessionProfiles,
        )

        iam = self._iam()
        authorizer: Any = getattr(iam, "authorizer", None)
        in_process = iam is not None and authorizer is not None

        service_accounts = frozenset(SERVICE_ACCOUNTS)

        def agents_of(ctx: OrganisationContext) -> Any:
            """The organisation's agents' sessions: their home project read from its own composition (never through
            the host, which may still compose it)."""
            if agent_sessions is None:
                return RefusingRuns()

            async def home(organisation: str) -> tuple[str, int] | None:
                return await ctx.home()

            return AgentSessionAgents(
                agent_sessions,
                self._project_container,
                self._workspace_name,
                home,
                self._profiles,
                coordinator_profile=self._coordinator_profile,
                master_profile=self._master_profile,
                repository_of=self._project_repository,
                forge_user=self._ensure_forge_user,
            )

        def master_git(ctx: OrganisationContext) -> Any:
            """git in the sandboxes of the organisation's task sessions and in its Masters' own (the home project's
            checkout)."""
            if agent_sessions is None:
                return RefusingMasterGit()

            def masters() -> Any:
                agent = ctx.master_agent
                return agent.sessions() if agent is not None else {}

            return SandboxMasterGit(
                AgentSessionSandboxes(
                    ctx.scope,
                    ctx.home,
                    masters,
                    agent_sessions,
                    self._coding_environment,
                    lambda person: identity_in_iam(self._iam(), person),
                )
            )

        take = getattr(agent_sessions, "take_waits_with", None)
        if callable(take):
            take(self._takes_session_wait)
        told = getattr(agent_sessions, "on_logins_changed", None)
        if callable(told):
            told(self._logins_changed)
        if agent_sessions is not None:
            offered: Any = ProfileOfferedModels(
                lambda workspace: AgentSessionProfiles(
                    agent_sessions, workspace, self._workspace_name
                ),
                profile_names(self._profiles),
            )
            owners = AgentSessionOwners(agent_sessions)
            task_sessions = AgentSessionsBinding(
                runs if runs is not None else RefusingRuns(),
                AgentSessionRequests(agent_sessions),
                owners.owners,
                owners.owner,
            )
        else:
            offered = InMemoryOfferedModels()
            task_sessions = AgentSessionsBinding(
                runs if runs is not None else RefusingRuns()
            )

        def coordinator_launcher(ctx: OrganisationContext) -> Any:
            async def resolve(session_id: str) -> Any:
                coordinators = ctx.coordinators
                session = (
                    coordinators.live_sessions().get(session_id)
                    if coordinators is not None
                    else None
                )
                return session.chat if session is not None else None

            return ActingCoordinatorLauncher(
                RunsCoordinatorLauncher(
                    agents_of(ctx),
                    person_name=self._person_label,
                    workspace_name=self._workspace_label_for,
                ),
                ctx.acting,
                resolve,
            )

        def agent_launcher(ctx: OrganisationContext) -> Any:
            async def resolve(session_id: str) -> Any:
                agent = ctx.master_agent
                session = (
                    agent.sessions().get(session_id) if agent is not None else None
                )
                if session is None:
                    return None
                return session.key, session.by.id if session.by is not None else None

            async def key_of(launch: Any) -> Any:
                if launch.coordinator is not None:
                    return launch.coordinator.key
                if launch.by is not None:
                    return person_key(ctx.organisation, launch.by.id)
                return None

            return ActingAgentLauncher(
                RunsAgentLauncher(
                    agents_of(ctx),
                    OrganisationProjects(ctx.scope),
                    person_name=self._person_label,
                    workspace_name=self._workspace_label_for,
                ),
                ctx.acting,
                resolve,
                key_of,
            )

        def organisation_container(organisation: str) -> str | None:
            return (
                iam.container(*ORGANISATION_STEP, organisation)
                if iam is not None
                else None
            )

        def project_container(project_id: int) -> str:
            found = (
                iam.container(SERVICE, PROJECT, str(project_id))
                if iam is not None
                else None
            )
            if found is None:
                raise WorkNotFound(f"No project {project_id}")
            return found

        async def project_gone(project_id: int) -> bool:
            return await self.host.project_workspace(project_id) is None

        def forget_project(project_id: int) -> None:
            if iam is not None:
                with as_service_account("engine"):
                    iam.delete_container(SERVICE, PROJECT, str(project_id))

        def approvers(ctx: OrganisationContext) -> Any:
            if not in_process:
                return None
            assert iam is not None

            def project_of(project_id: int) -> str | None:
                return iam.container(SERVICE, PROJECT, str(project_id))

            def workspaces_of(project_id: int | None) -> list[str]:
                if project_id is not None:
                    found = project_of(project_id)
                    # Its workspace: the container one step up (a step is `<service>:<type>/<id>`).
                    return [parent_of(found)] if found else []
                return [
                    self._workspace_name(workspace)
                    for workspace in ctx.scope.composed()
                ]

            def members(containers: Sequence[str]) -> set[str]:
                """The members, each by the id calls name them by (`IAMService.user_name`), as requests, waits and the
                people's inboxes do: IAM lists a user of the old Nexus login by their principal id. A read error
                raises."""
                found: set[str] = set()
                for container in containers:
                    found.update(iam.list_container_members(container))
                records = iam.get_principals(sorted(found))
                return {
                    IAMService.user_name(records[one]) if one in records else one
                    for one in found
                }

            async def lands_in(
                project_id: int | None, task_id: int | None
            ) -> tuple[str | None, int | None]:
                """Where a step that lands merges: the task's landing target, else the project's repository."""
                if task_id is not None and (work := await ctx.scope.of_task(task_id)):
                    return await _landing_target(work, await work.board.task(task_id))
                if project_id is not None and (
                    work := await ctx.scope.of_project(project_id)
                ):
                    return (await work.projects.project(project_id)).repository, None
                return None, None

            return IamRequestApprovers(
                authorizer,
                project_of,
                lambda: organisation_container(ctx.organisation),
                members,
                workspaces_of,
                service_accounts,
                lands_in=lands_in,
                merge_resource=self._merge_resource,
            )

        def action_rights(ctx: OrganisationContext) -> Any:
            """A coordinator's own writes, checked in its call's context as its person's own action is."""
            if not in_process:
                return None
            assert iam is not None
            return IamActionRights(
                lambda action, resource: bool(iam.authorize(action, resource).allowed),
                lambda project_id: iam.container(SERVICE, PROJECT, str(project_id)),
            )

        def rights(ctx: OrganisationContext, person_only: bool = False) -> Any:
            """`lost(key)`: why a coordinator may no longer act for its person: its account can't act, its person has
            no role where it is, or no longer holds the right to it. `person_only`: its person's part alone, at an
            approval (the steps run as the approver) and for a coordinator switched off. A read error raises."""
            if not in_process:
                return None
            assert iam is not None

            def place_of(key: Any) -> str | None:
                if key.kind.value == "project":
                    return iam.container(SERVICE, PROJECT, str(key.id))
                if key.kind.value == "workspace":
                    return iam.container(WORKSPACE_SERVICE, WORKSPACE_TYPE, str(key.id))
                return organisation_container(str(key.id))

            def holds(key: Any) -> bool:
                container = place_of(key)
                if container is None:
                    return False
                from naas_abi_core.engine.call_context import CallContext
                from naas_abi_core.services.work.schedules.adapters.secondary.iam_owner_access import (
                    owner_principal,
                )

                resource = resource_name(
                    SERVICE,
                    COORDINATOR,
                    [key.person, f"{key.kind.value}:{key.id}"],
                    kind="path",
                    container=container,
                )
                context = CallContext(
                    principal=owner_principal(key.person, service_accounts)
                )
                return bool(
                    authorizer.check(
                        context, "work:ConfigureCoordinator", resource
                    ).allowed
                )

            def member(key: Any) -> bool:
                """A coordinator is its person's while they have a role where it is (`_member`, for them): an
                organisation coordinator in the organisation (IAM's personal grant alone reaches it anywhere); a
                workspace's or a project's in its workspace, or org-wide. A project or a workspace that is gone is not
                decided here."""
                kind = key.kind.value
                if kind == "organisation":
                    return self._member(str(key.id), person=key.person)
                try:
                    workspace = (
                        str(key.id)
                        if kind == "workspace"
                        else self._project_workspace(int(key.id))
                    )
                    organisation = self.organisation_of(workspace)
                except WorkNotFound:
                    return True
                return self._member(organisation, workspace, person=key.person)

            async def lost(key: Any) -> str | None:
                if not person_only:
                    try:
                        await ctx.acting.coordinator(key)
                    except NotActing as refused:
                        why = WHY.get(refused.reason, refused.reason)
                        persons = refused.reason in _PERSONS
                        return PersonsRightLost(why) if persons else why
                if not await asyncio.to_thread(member, key):
                    return NO_ROLE
                if not await asyncio.to_thread(holds, key):
                    return LOST_RIGHT
                return None

            return lost

        return OrganisationBinding(
            coordinator_launcher=coordinator_launcher,
            agent_launcher=agent_launcher,
            coordinator_models=lambda ctx: OfferCoordinatorModels(
                offered, ctx.workspaces
            ),
            master_models=lambda ctx: OfferMasterModels(offered, ctx.workspaces),
            api=lambda ctx: WorkApiDispatcher(
                self,
                ctx.organisation,
                ctx.scope.composed,
                lambda: ctx.open_waits(),
            ),
            secrets=lambda ctx: NamedCoordinatorSecrets(),
            secret_rights=lambda ctx: (
                IamCoordinatorSecretRights(
                    authorizer,
                    lambda secret: resource_name("secret", "secret", secret.name),
                    service_accounts,
                )
                if in_process
                else AllowEverySecretRight()
            ),
            approvers=approvers,
            task_sessions=task_sessions,
            rights=rights,
            person_rights=lambda ctx: rights(ctx, person_only=True),
            accounts=AgentAccounts(iam, self._history) if in_process else None,
            # Only with no IAM at all does a call act as the engine; an IAM elsewhere refuses each call.
            act_as_engine=iam is None,
            history=self._history,
            project_container=project_container if iam is not None else None,
            organisation_container=organisation_container,
            project_gone=project_gone,
            forget_project=forget_project,
            notifications=NotificationServiceNotifications(self._notification),
            workspace_container=self._workspace_container,
            master_git=master_git,
            action_rights=action_rights,
            audit=self._audit,
            merge_rights=self._merge_refusal,
            members=lambda ctx: (
                (
                    lambda person, workspace: self._member(
                        ctx.organisation, workspace, person=person
                    )
                )
                if in_process
                else None
            ),
        )

    def _coding_environment(self) -> Any:
        """The engine's `coding_environment` service, read at each call: None before the services are set, or
        without it. Its sandbox processes run in process only."""
        try:
            services = self.services
        except Exception:  # noqa: BLE001 - not set yet
            return None
        available = getattr(services, "coding_environment_available", None)
        return (
            services.coding_environment if callable(available) and available() else None
        )

    def _notification(self) -> Any:
        """The engine's notification service, read at each call: None before the services are set, or without it."""
        try:
            services = self.services
        except Exception:  # noqa: BLE001 - not set yet
            return None
        available = getattr(services, "notification_available", None)
        return services.notification if callable(available) and available() else None

    def _workspace_container(self, workspace_id: str) -> str | None:
        try:
            return self._workspace_name(workspace_id)
        except WorkNotFound:
            return None

    def _logins_changed(self, person: str) -> None:
        """`agent_session`'s listener of login changes: the host starts again the person's work agents refused for want
        of a login. Nothing without a host here."""
        host = self._host
        if host is not None:
            host.logins_changed(person)

    async def _takes_session_wait(self, session: Any) -> bool:
        """`agent_session`'s `WaitTaker`: whether the host takes the wait of the request that opens on the session
        (`WorkHost.takes_session_wait`), awaited on the runner's loop. False when this process has no host."""
        host = self._host
        if host is None:
            return False
        return await host.takes_session_wait(session.id, session.owner)

    def closing_binding(self, heads: Any | None) -> ClosingBinding:
        """How the sessions of finished runs close: on the sandboxes of the engine's `agent_session` service, which
        `coding_environment` runs in process, each reached as the engine alone. `heads`: the branches of the forge
        (`SourceControlBranchHeads`), read to confirm what a take-over pushed. Who left a workspace is IAM's answer, in
        process only: an IAM elsewhere finds no one to have left."""
        services = self.services
        iam = self._iam()

        def member(organisation: str, workspace: str, person: str) -> bool:
            """Raises when IAM does not know the places: that says nothing of the person."""
            self._workspace_name(workspace)
            if self._organisation_container(organisation) is None:
                raise WorkNotFound(f"No organisation {organisation}")
            return self._member(organisation, workspace, person=person)

        known = iam is not None and getattr(iam, "authorizer", None) is not None
        if not services.agent_session_available():
            return ClosingBinding(member=member if known else None)
        from naas_abi_core.services.work.host.run_sandboxes import EngineRunSandboxes

        async def head(repository: str, branch: str) -> str | None:
            if heads is None:
                raise WorkUnavailable("This engine has no source control.")
            with as_service_account("engine"):
                return await heads.head(repository, branch)

        async def holds(repository: str, branch: str, commit: str) -> bool:
            if heads is None:
                raise WorkUnavailable("This engine has no source control.")
            with as_service_account("engine"):
                return await heads.holds(repository, branch, commit)

        return ClosingBinding(
            sandboxes=EngineRunSandboxes(
                services.agent_session,
                self._coding_environment,
                head,
                self._ensure_forge_user,
                holds,
            ),
            member=member if known else None,
        )

    def landing_binding(self) -> LandingBinding | None:
        """How tasks land: on the engine's `source_control` service, forge only, each call as the caller of the work
        operation; the secret scan on its secret service, as the work service's own check (its account, which holds
        `secret:Scan` only), with the keys the project's runs got (`Session.keys_given`, else the run's record), each
        scan recorded with the person who moved the task. None without `source_control`: no task lands."""
        services = self.services
        if not services.source_control_available():
            return None
        from naas_abi_core.services.work.runs.adapters.secondary.call_acting import (
            CallActing,
        )
        from naas_abi_core.services.work.runs.adapters.secondary.run_secret_keys import (
            RunSecretKeys,
        )
        from naas_abi_core.services.work.runs.adapters.secondary.secret_service_scan import (
            SecretServiceScan,
        )

        secrets = services.secret if services.secret_available() else None
        sessions = (
            services.agent_session if services.agent_session_available() else None
        )
        names = profile_names(self._profiles)

        def scan(workspace: str, runs: Any) -> Any:
            if secrets is None:
                return None
            from naas_abi_core.services.iam.roles import WORK_ACCOUNT

            keys = RunSecretKeys(
                runs,
                names.profile_of,
                self._profile_secrets(sessions, workspace),
                given=self._keys_given(sessions),
                usable=self._usable_keys(secrets, sessions, workspace),
            )
            return SecretServiceScan(
                secrets,
                keys,
                authority=lambda: as_service_account(WORK_ACCOUNT),
                record=lambda scanned: self._record(
                    "scan_branch", workspace, **scanned
                ),
            )

        return LandingBinding(services.source_control, scan=scan, acting=CallActing())

    def _usable_keys(
        self, secrets: Any, sessions: Any | None, workspace: str
    ) -> Callable[[str | None, Sequence[str]], tuple[tuple[str, ...], tuple[str, ...]]]:
        """For keys a run's session did not record (`RunSecretKeys.usable`): those its starter may `Use`, checked for
        them as their sandbox's delivery checks it (the engine for the session's owner, in its start's container); a
        key they may not use was refused, never sent, and is not scanned. With no starter known (no session, or one not
        read), the person who moves the task: a key they may not use stops the scan by its name. No value is read."""

        def check(owner: str, container: str | None, keys: Sequence[str]) -> set[str]:
            return _usable_by(secrets, owner, container, keys)

        def usable(
            session_id: str | None, keys: Sequence[str]
        ) -> tuple[tuple[str, ...], tuple[str, ...]]:
            session = self._read_session(sessions, session_id)
            if session is not None:
                may = check(session.owner, getattr(session, "container", None), keys)
                return tuple(key for key in keys if key in may), ()
            person = call_subject()
            may = (
                check(person, self._workspace_name(workspace), keys)
                if person is not None
                else set()
            )
            return (
                tuple(key for key in keys if key in may),
                tuple(key for key in keys if key not in may),
            )

        return usable

    @staticmethod
    def _read_session(sessions: Any | None, session_id: str | None) -> Any | None:
        """A run's session, read as the work service's account (it reads every session under a `work:project`); None
        when there is none, or it is not read."""
        if sessions is None or not session_id:
            return None
        from naas_abi_core.services.iam.roles import WORK_ACCOUNT

        try:
            with as_service_account(WORK_ACCOUNT):
                return sessions.get(session_id)
        except Exception:  # noqa: BLE001 - not read: the caller decides
            log.warning("work: agent session %s was not read", session_id)
            return None

    def _keys_given(
        self, sessions: Any | None
    ) -> Callable[[str], tuple[str, ...] | None] | None:
        """The key names a run's session got, as its launches recorded them (`Session.keys_given`), read as the work
        service's account (it reads every session under a `work:project`); None when not recorded or not read: the
        scan then takes the keys the run recorded at its start. None without `agent_session`."""
        if sessions is None:
            return None

        def read(session_id: str) -> tuple[str, ...] | None:
            # Not read: the keys the run recorded stand, for those its starter may use.
            session = self._read_session(sessions, session_id)
            given = getattr(session, "keys_given", None)
            return None if given is None else tuple(given)

        return read

    def _profile_secrets(
        self, sessions: Any | None, workspace: str
    ) -> Callable[[str], Mapping[str, str] | None]:
        """A profile's secret slots (slot to key: names, never a value), read as the caller inside the workspace's IAM
        container; None when it is not read: gone, not the caller's to read, or no `agent_session` service."""
        from naas_abi_core.engine.call_context import inside
        from naas_abi_core.services.agent_session.AgentSessionPorts import (
            InvalidProfileError,
            ProfileNotFoundError,
        )
        from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError

        def read(profile: str) -> Mapping[str, str] | None:
            if sessions is None:
                return None
            try:
                with inside(self._workspace_name(workspace)):
                    view = sessions.get_profile(profile, workspace_id=workspace)
            except (
                ProfileNotFoundError,
                InvalidProfileError,
                ResourceNotFoundError,
                PermissionDeniedError,
                WorkNotFound,
            ):
                return None
            except Exception:  # not read: the scan stops by the profile's name
                log.exception("work: the secrets of profile %s were not read", profile)
                return None
            return dict(view.profile.spec.secrets)

        return read

    def owner_access(self) -> IAMOwnerAccess | None:
        """Whether a schedule's owner works on a project: `work:CreateTask` there, and the `work` feature in its
        workspace, asked of IAM's authorizer for the owner. None without IAM, or with an IAM that has no authorizer here
        (a client's): owners always do."""
        iam = self._iam()
        authorizer = getattr(iam, "authorizer", None)
        if iam is None or authorizer is None:
            return None
        from naas_abi_core.services.iam.roles import SERVICE_ACCOUNTS

        return IAMOwnerAccess(
            authorizer,
            self._new_task_name,
            frozenset(SERVICE_ACCOUNTS),
            feature=self._owner_switch,
        )

    def clearance(self) -> IAMClearance:
        """What the host asks again right before a start from the queue, a tick's fires and a merge: IAM for the
        person it acts for, and the stop of all agents of the `agent_session` service."""
        services = self.services
        sessions = (
            services.agent_session if services.agent_session_available() else None
        )

        def place(task_id: int) -> tuple[str, str]:
            card, workspace = self._task_place(task_id)
            return (
                self._task_name(card.id, card.project_id, workspace),
                self._work_switch(workspace),
            )

        return IAMClearance(
            place,
            getattr(self._iam(), "authorizer", None),
            sessions.agents_stop if sessions is not None else None,
        )

    def _work_switch(self, workspace: str) -> str:
        """The switch of the `work` feature in the workspace, which `nexus:UseFeature` is checked on."""
        return resource_name(
            WORKSPACE_SERVICE,
            "feature",
            WORK_FEATURE,
            container=self._workspace_name(workspace),
        )

    def _owner_switch(self, project_id: int, workspace: str | None) -> str:
        """The same, of a project's workspace, for the check of a schedule's owner."""
        return self._work_switch(workspace or self._project_workspace(project_id))

    def _owners_in(self, workspace: str) -> IAMOwnerAccess | None:
        owners = self.owner_access()
        return None if owners is None else owners.in_workspace(workspace)

    def _revision(self) -> Callable[[], int] | None:
        """IAM's authorization revision, read in process: what tells the tick that sharing changed."""
        iam = self._iam()
        return getattr(iam, "authorization_revision", None) if iam is not None else None

    def _new_task_name(self, project_id: int, workspace_id: str | None) -> str | None:
        """`.../work:project/P/work:task/-`, the name a task's create is checked on, with the project's name as the
        caller's checks build it (`_project_name`). None for a project IAM does not know, when the workspace is not
        known either: no one works on it."""
        if workspace_id is not None:
            try:
                container: str | None = self._project_name(project_id, workspace_id)
            except WorkNotFound:
                container = None
        else:
            iam = self._iam()
            container = (
                iam.container(SERVICE, PROJECT, str(project_id))
                if iam is not None
                else None
            )
        if container is None:
            return None
        return resource_name(SERVICE, TASK, NEW_ID, container=container)

    def tick_schedules(self, at: datetime | None = None) -> Ticked | None:
        """Fires the due schedules (`WorkHost.tick`), on the host's loop. `at`: the time the tick was due. None when
        this process does not serve the work service now (another holds the work lease): nothing was fired."""
        if self._host is None or not self._host.serving:
            return None
        try:
            return self._host.run_tick(at)
        except WorkUnavailable:
            return None

    def agent_sessions(self, sessions: Any) -> Any:
        """`Runs` on `sessions` (`AgentSessions`): the runs' sessions placed under their projects, each run on a
        branch with its project's repository cloned (`_project_repository`), and the keys each start could give its
        person checked as the scan checks them (`_usable_by`)."""
        from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
            AgentSessionRuns,
        )

        return AgentSessionRuns(
            sessions,
            self._project_container,
            self._profiles,
            repository_of=self._project_repository,
            forge_user=self._ensure_forge_user,
            usable=self._usable_at_a_start,
            may_start=self._may_start_runs,
        )

    def _may_start_runs(self, task_id: int) -> bool:
        """Whether the caller's person may start runs on the task now (`work:StartRun`). Called from a worker
        thread."""
        card, workspace = self._task_place(task_id)
        return self._allowed(
            "StartRun", lambda: self._task_name(card.id, card.project_id, workspace)
        )

    def _usable_at_a_start(
        self, person: str, container: str, keys: Sequence[str]
    ) -> Collection[str]:
        """The keys of these the person may `Use` in the container now (`AgentSessionRuns.usable`); each without a
        secret service, as nothing can say more."""
        services = self.services
        if not services.secret_available():
            return keys
        return _usable_by(services.secret, person, container, keys)

    def recipe_binding(self, sessions: Any | None) -> RecipeBinding:
        """How workflows' recipes are checked: on the agent profiles of `sessions` (`AgentSessions`), as the caller
        reads them in the workspace, through this service's map from agent providers to profiles. Without `sessions`,
        a recipe names an agent provider or a profile of the map."""
        names = profile_names(self._profiles)
        if sessions is None:
            return RecipeBinding(names)
        from naas_abi_core.services.work.workflows.adapters.secondary.agent_session_profiles import (
            AgentSessionProfiles,
        )

        return RecipeBinding(
            names,
            lambda workspace: AgentSessionProfiles(
                sessions, workspace, self._workspace_name
            ),
        )

    def _project_repository(self, workspace_id: str, project_id: int) -> str | None:
        """The `source_control` repository of a project of the workspace (`Project.repository`), as stored: the run
        that asks was started by a person the task's checks let in. Called from a worker thread."""
        return self._in(
            workspace_id, lambda work: work.projects.project(project_id)
        ).repository

    def _ensure_forge_user(self, person: str, repository: str) -> None:
        """The person's forge user, which the clone of `repository` in their session's sandbox needs (its git token is
        the forge user's), and its access to `repository`, as the web app's direct session start gives them: the user
        made with the email and the name IAM has for them, vouched by the `api` account for them (when they have none:
        the one bound to them is read from the forge at each clone, `_forge_user_of`), then the access by `source_control`'s one rule (`grant_repository_access`, at each clone):
        write or read as IAM lets the person themself (never their agent's account), granted as `api`. Nothing to do
        without `source_control` or IAM. Raises WorkInvalid when IAM has no email for them, the forge refuses, or IAM
        lets them not even read the repository."""
        services = self.services
        iam = self._iam()
        if iam is None or not services.source_control_available():
            return
        username = self._forge_user_of(person, iam)
        if not username:
            return
        from naas_abi_core.services.source_control.repo_access import (
            RepositoryAccessRefused,
            grant_repository_access,
        )

        try:
            with use_call_context(CallContext(principal=user(person))):
                grant_repository_access(
                    services.source_control, iam, repository, username
                )
        except RepositoryAccessRefused:
            raise WorkInvalid(
                f"Cloning {repository} needs the right to read it, which you do not have: ask an administrator for "
                "access to the project's repository."
            ) from None
        except Exception as error:
            raise WorkInvalid(
                f"The forge did not give your forge user access to {repository}: {error}"
            ) from error

    def _forge_user_of(self, person: str, iam: Any) -> str | None:
        """The forge user bound to the person now (`_ensure_forge_user`), read from the forge at each clone, never
        kept: a rename by the web app (which names it after the person's profile) is followed, and no name another
        principal took since is ever granted anything. Made when they have none, with the name IAM has for them; an
        existing one is never renamed here. None for a principal that is not a user."""
        services = self.services
        with as_service_account("engine"):
            record = person_record(iam, person)
        if record.kind != "user":
            return None
        context = dataclasses.replace(
            current_call_context(),
            principal=service_account("api"),
            on_behalf_of=user(person),
            delegated_token=None,
        )
        try:
            with use_call_context(context):
                bound = services.source_control.own_forge_user()
        except Exception as error:
            raise WorkInvalid(
                f"The forge did not say which forge user is yours, which cloning the project's repository needs: "
                f"{error}"
            ) from error
        if bound:
            return str(bound)
        email = (record.email or "").strip()
        if not email:
            raise WorkInvalid(
                "Cloning the project's repository needs your forge user, which is made with your email: "
                "your account has none."
            )
        username = forge_username(record.display_name or "", email)
        try:
            with use_call_context(context):
                services.source_control.ensure_user(
                    external_id=person, email=email, username=username
                )
                bound = services.source_control.own_forge_user()
        except Exception as error:
            raise WorkInvalid(
                f"The forge did not make your forge user, which cloning the project's repository needs: {error}"
            ) from error
        if not bound:
            raise WorkInvalid(
                "The forge made no forge user for you, which cloning the project's repository needs."
            )
        return str(bound)

    def _project_container(self, workspace_id: str, project_id: int) -> str:
        """The IAM container of a project of the workspace, where its runs' sessions are placed."""
        return self._project_name(project_id, workspace_id)

    # Projects

    def list_projects(self, workspace_id: str) -> list[Project]:
        self._workspace_name(workspace_id)

        async def read() -> tuple[
            list[project_models.Project], dict[int, ProjectProtection]
        ]:
            return await asyncio.gather(
                self._projects_of(workspace_id), self._protection(workspace_id)
            )

        # Each read of a board asks for them too: those of the same moment share it, as in `board`.
        found, protection = self._in(
            workspace_id, lambda work: work.shared.get("projects", read)
        )
        return [
            _project(p, protection.get(p.id))
            for p in self._filter(
                "ListProjects", found, lambda p: self._project_name(p.id, workspace_id)
            )
        ]

    def get_project(self, project_id: int) -> Project:
        workspace = self._project_workspace(project_id)
        self._require(
            "GetProject",
            lambda: self._project_name(project_id, workspace),
            f"No project {project_id}",
        )
        return _project(
            self._in(workspace, lambda work: work.projects.project(project_id)),
            self._run(lambda: self._protection(workspace)).get(project_id),
        )

    def create_project(self, workspace_id: str, new: NewProject) -> Project:
        self._require(
            "CreateProject",
            lambda: container_name(
                SERVICE, PROJECT, NEW_ID, parent=self._workspace_name(workspace_id)
            ),
            f"No workspace {workspace_id}",
        )
        self._check_repository(new.repository, workspace_id)
        created = self._in(
            workspace_id,
            lambda work: work.projects.add_project(
                new.name,
                instructions=new.instructions,
                setup=new.setup,
                use_workspace=new.use_workspace,
                use_organisation=new.use_organisation,
                pull_requests=new.pull_requests,
                default_branch=new.default_branch,
                repository=new.repository,
            ),
        )
        iam = self._guard.iam
        if iam is not None:
            try:
                iam.register_container(
                    SERVICE,
                    PROJECT,
                    str(created.id),
                    parent=self._workspace_name(workspace_id),
                )
            except Exception:
                # The project goes again: one without its container is reached by no one. The IAM error is the
                # caller's, even when this delete fails too (then the project stays, logged).
                try:
                    self._in(
                        workspace_id,
                        lambda work: work.projects.delete_project(created.id),
                    )
                except Exception:
                    log.exception(
                        "work: project %s has no IAM container and was not deleted",
                        created.id,
                    )
                raise
        self._record("create_project", workspace_id, project=created.id)
        return _project(created)

    def update_project(self, project_id: int, changes: ProjectChanges) -> Project:
        workspace = self._project_workspace(project_id)
        self._require(
            "UpdateProject",
            lambda: self._project_name(project_id, workspace),
            f"No project {project_id}",
        )
        if changes.repository is not None:
            stored = self._in(
                workspace, lambda work: work.projects.project(project_id)
            ).repository
            if changes.repository.strip() != (stored or ""):
                # Only a new repository is checked: a form that sends each field saves its other changes when the
                # placement of the stored one moved, or its editor no longer reads it.
                self._check_repository(changes.repository, workspace)

        async def update(work: WorkspaceWork) -> project_models.Project:
            # One write of the project, its workflow with it: the workflow is kept (not deleted) from its check to
            # the write, so a refused change of the project stores nothing.
            async with contextlib.AsyncExitStack() as kept:
                if changes.workflow_id is not None:
                    try:
                        await kept.enter_async_context(
                            work.workflows.kept(changes.workflow_id)
                        )
                    except workflow_models.WorkflowNotFound:
                        raise WorkInvalid(
                            f"There is no workflow {changes.workflow_id}: choose a saved one."
                        ) from None
                return await work.projects.update_project(
                    project_id,
                    name=changes.name,
                    instructions=changes.instructions,
                    setup=changes.setup,
                    use_workspace=changes.use_workspace,
                    use_organisation=changes.use_organisation,
                    workflow_id=changes.workflow_id,
                    pull_requests=changes.pull_requests,
                    issues=changes.issues,
                    default_branch=changes.default_branch,
                    repository=changes.repository,
                )

        updated = self._stored(
            lambda: self._in(workspace, update),
            lambda: (
                self._in(
                    workspace, lambda work: work.projects.project(project_id)
                ).version
            ),
        )
        self._record("update_project", workspace, project=project_id)
        return _project(updated)

    def delete_project(self, project_id: int) -> None:
        workspace = self._project_workspace(project_id)
        self._require(
            "DeleteProject",
            lambda: self._project_name(project_id, workspace),
            f"No project {project_id}",
        )

        async def delete(work: WorkspaceWork) -> None:
            # The schedules' changes are held too: no schedule is made in the project, or moved to it, between the
            # check that it has none and the delete.
            async with work.project_lock(project_id), work.schedules.still():
                if await work.tasks.of_project(project_id):
                    raise WorkInvalid(
                        f"Project {project_id} has tasks: delete them first, archived ones included."
                    )
                if any(
                    s.template.project_id == project_id
                    for s in await work.schedules.schedules()
                ):
                    raise WorkInvalid(
                        f"Project {project_id} has schedules: delete them or move them to another project first, "
                        "paused ones included."
                    )
                if work.closing is not None and not await work.closing.settle(
                    project_id
                ):
                    # No check reads the runs of a project that is gone.
                    raise WorkUnavailable(SANDBOXES_LEFT.format(project=project_id))
                await work.projects.delete_project(project_id)

        self._in(workspace, delete)
        iam = self._guard.iam
        if not self._coordinators_ended(project_id, workspace):
            # Its container stays too: without it, no account may stop an agent that is left. The organisation's check
            # ends the agent and removes the container (`OrganisationWork.check_projects_gone`).
            log.warning(
                "work: an agent of a coordinator of deleted project %s is left; its IAM container stays for now",
                project_id,
            )
        elif iam is not None:
            try:
                iam.delete_container(SERVICE, PROJECT, str(project_id))
            except Exception:
                # The project is gone; its container gives access to nothing, as project ids are never used again.
                log.exception(
                    "work: the IAM container of deleted project %s stays", project_id
                )
        self._record("delete_project", workspace, project=project_id)

    def _coordinators_ended(self, project_id: int, workspace: str) -> bool:
        """The agents of the deleted project's coordinators end (`OrganisationWork.project_deleted`), in
        `AGENTS_END_SECONDS`: whether none is left. The project is gone: a failure here is never the delete's."""

        async def end(organisation: str) -> bool:
            try:
                org = await self.host.organisation(organisation)
            except KeyError:
                return True  # this engine has no coordinators
            return await org.project_deleted(project_id)

        try:
            organisation = self.organisation_of(workspace)
            return self._run(
                lambda: asyncio.wait_for(end(organisation), AGENTS_END_SECONDS)
            )
        except Exception:
            log.exception(
                "work: the coordinators of deleted project %s did not end", project_id
            )
            return False

    # Tasks

    def board(
        self,
        workspace_id: str,
        project_id: int | None = None,
        stage: str | None = None,
        archived: bool = False,
        task_ids: Sequence[int] = (),
    ) -> Board:
        self._workspace_name(workspace_id)
        named = tuple(dict.fromkeys(task_ids))
        if len(named) > MAX_BOARD_TASK_IDS:
            raise WorkInvalid(
                f"A board read names {MAX_BOARD_TASK_IDS} tasks at most, not {len(named)}"
            )
        if (
            project_id is not None
            and self._project_workspace(project_id) != workspace_id
        ):
            raise WorkNotFound(f"No project {project_id} in workspace {workspace_id}")

        async def read_states(
            work: WorkspaceWork, tasks: Sequence[board_models.Task]
        ) -> dict[int, TaskState]:
            sessions: dict[int, list[run_models.Run]] = {}
            holds = await work.board.holds(tasks)
            if named:
                # Each task's own links and runs: not its projects'.
                after = {t.id: await work.order.state(t) for t in tasks}
                for t in tasks:
                    sessions[t.id] = await work.runs.sessions(t.id)
            else:
                after, sessions = await asyncio.gather(
                    work.order.states(tasks),
                    work.runs.sessions_of(
                        sorted({t.project_id for t in tasks}),
                        {t.id: t.stage_ops for t in tasks},
                    ),
                )
            return {
                t.id: _state(
                    t, holds.get(t.id), after.get(t.id), sessions.get(t.id, ())
                )
                for t in tasks
            }

        async def read(
            work: WorkspaceWork,
        ) -> list[tuple[str, Task, TaskState]]:
            with one_view():
                if named:
                    # Only these tasks (their families), never the rest of their projects: a card read again after a
                    # change. Only the tasks of this workspace's projects: `views` leaves the others out.
                    views = await work.board.views(named)
                    tasks = [
                        t
                        for t in views
                        if t.archived == archived
                        and (project_id is None or t.project_id == project_id)
                    ]
                else:
                    tasks = await (
                        work.board.archived(project_id)
                        if archived
                        else work.board.tasks(project_id)
                    )
                projects = await work.projects.projects()
                # An archived task is held by nothing and runs nothing: its card shows the task alone.
                states = (
                    await read_states(work, tasks) if tasks and not archived else {}
                )
            by_id = {p.id: p for p in projects}
            return [
                (
                    self._task_name(t.id, t.project_id, workspace_id),
                    _task(t, workspace_id, _says_it_lands(t, by_id)),
                    states.get(t.id) or TaskState(t.id),
                )
                for t in tasks
            ]

        # Every open board reads the same after one change, at the same moment: they share the read. What each caller
        # sees of it is decided after.
        cards = self._in(
            workspace_id,
            lambda work: work.shared.get(
                (project_id, archived, tuple(sorted(named))), lambda: read(work)
            ),
        )
        seen = self._filter(
            "ListTasks",
            [c for c in cards if stage is None or c[1].stage == stage],
            lambda c: c[0],
        )
        return Board(tuple(task for _, task, _ in seen), tuple(s for *_, s in seen))

    def get_task(self, task_id: int, card_only: bool = False) -> TaskDetail:
        card, workspace = self._task_place(task_id)
        self._require_task("GetTask", card, workspace)
        if card_only:
            return TaskDetail(_task(card, workspace, None))

        async def nothing_kept() -> list[Any]:
            return []

        async def read(work: WorkspaceWork) -> tuple[Any, ...]:
            # Each part asks for the task it shows: one read of it serves all of them. The task first, alone: it waits
            # for the change in progress, and a part that read before that change ended would keep the task of before it.
            with one_view():
                view = await work.board.view(task_id)
                parts: list[Any] = await asyncio.gather(
                    work.order.links(task_id),
                    work.board.notes(task_id),
                    work.board.files(task_id),
                    work.board.history(task_id),
                    work.runs.sessions(task_id),
                    work.closing.kept(task_id)
                    if work.closing is not None
                    else nothing_kept(),
                )
                places = {
                    link.project_id: await self.host.project_workspace(link.project_id)
                    for link in parts[0]
                    if link.project_id is not None
                }
            return view, *parts, places

        view, links, notes, files, history, sessions, kept, places = self._in(
            workspace, read
        )
        return TaskDetail(
            self._shown(view, workspace),
            tuple(_note(n) for n in notes),
            tuple(_file(f) for f in files),
            tuple(self._link(link, places) for link in links),
            tuple(_event(e) for e in history),
            tuple(_run(r) for r in sessions),
            tuple(_kept(k) for k in kept),
        )

    def create_task(self, project_id: int, new: NewTask) -> Task:
        workspace = self._project_workspace(project_id)

        def new_task() -> str:
            return resource_name(
                SERVICE,
                TASK,
                NEW_ID,
                container=self._project_name(project_id, workspace),
            )

        self._require("CreateTask", new_task, f"No project {project_id}")
        key = (
            f"{KEY_PREFIX}/{project_id}/{new.idempotency_key}"
            if new.idempotency_key
            else None
        )
        owner = call_subject()
        # A task made past a gate of `you`, or in the column that lands, is an approval: it needs `ApproveStage` on the
        # new task. The workflow it follows is read in the same host operation as the create.
        approves = new.stage is None or self._allowed("ApproveStage", new_task)

        async def create(work: WorkspaceWork) -> tuple[board_models.Task, bool, bool]:
            async with work.project_lock(project_id):
                past = False
                if new.stage is not None:
                    workflow = await work.board.new_workflow(
                        project_id, new.workflow_id
                    )
                    past = creates_past_a_gate(workflow, new.stage)
                    if past and not approves:
                        raise _NeedsApproval()
                repeated = (
                    key is not None and await work.board.with_key(key) is not None
                )
                made = await work.board.create(
                    project_id,
                    new.title,
                    new.description,
                    new.links,
                    new.stage,
                    workflow_id=new.workflow_id,
                    owner_id=owner,
                    idempotency_key=key,
                )
                return made, past, repeated

        try:
            created, past, repeated = self._in(workspace, create)
        except _NeedsApproval:
            self._require("ApproveStage", new_task, f"No project {project_id}")
            raise WorkConflict(
                "The rights changed while the task was made: try again."
            ) from None
        if created.project_id != project_id:
            raise WorkConflict(
                "The idempotency key names a task of another project: use another key."
            )
        if not repeated:  # a repeat did nothing to audit
            self._record(
                "create_task",
                workspace,
                project=project_id,
                task=created.id,
                approves=past,
                **({"target": created.stage} if past else {}),
            )
        return self._shown(created, workspace)

    def update_task(self, task_id: int, changes: TaskChanges) -> Task:
        card, workspace = self._task_place(task_id)
        self._require_task("UpdateTask", card, workspace)
        # An edit conflict is a field's (`TaskChanges.versions`, `Task.edits`), not the task's: its `version` stays
        # None, and the caller reads the task's `edits` again.
        updated = self._in(
            workspace,
            lambda work: work.board.edit(
                task_id,
                title=changes.title,
                description=changes.description,
                links=changes.links,
                summary=changes.summary,
                by=_actor(),
                versions=changes.versions,
            ),
        )
        self._record("update_task", workspace, project=card.project_id, task=task_id)
        return self._shown(updated, workspace)

    def move_task(self, task_id: int, stage: str, before: int | None = None) -> Task:
        card, workspace = self._task_place(task_id)
        self._require_task("MoveTask", card, workspace)

        async def gate(
            work: WorkspaceWork,
        ) -> tuple[str, bool, tuple[str | None, int | None] | None]:
            task = await work.board.task(task_id)
            workflow = await work.board.workflow_of(task)
            lands = await _lands_on_entering(work, task, workflow, stage)
            return (
                task.stage,
                crosses_a_gate(workflow, task.stage, stage, lands=lands is not None),
                lands,
            )

        current, crosses, lands = self._in(workspace, gate)
        if crosses:
            self._require_task("ApproveStage", card, workspace)
        self._require_landing(lands, card, workspace)
        moved = self._stored(
            lambda: self._in(
                workspace,
                lambda work: work.board.move(
                    task_id, stage, before, by=_actor(), expect=current
                ),
            ),
            lambda: self._task_version(task_id),
        )
        ids = {"project": card.project_id, "task": task_id}
        if current == stage:
            # Another place in its column: the task is where it was.
            self._remember("move_task", workspace, **ids, source=current, target=stage)
        else:
            self._record(
                "move_task",
                workspace,
                **ids,
                source=current,
                target=stage,
                approves=crosses,
            )
        return self._shown(moved, workspace)

    def approve_stage(self, task_id: int, stage: str | None = None) -> Task:
        card, workspace = self._task_place(task_id)
        approves = self._allowed(
            "ApproveStage",
            lambda: self._task_name(card.id, card.project_id, workspace),
        )
        if not approves:
            # They may still approve a landing: read nothing of the task for who may do neither.
            self._require_task("MoveTask", card, workspace)

        async def gate(
            work: WorkspaceWork,
        ) -> tuple[str, str, bool, tuple[str | None, int | None] | None]:
            task = await work.board.task(task_id)
            workflow = await work.board.workflow_of(task)
            gates = approvals(workflow, task.stage, stage)
            if len(gates) != 1:
                raise WorkInvalid(
                    f"#{task_id} waits for no approval in {workflow.label(task.stage)}"
                    + (f" to {workflow.label(stage)}." if stage else ".")
                    if not gates
                    else f"#{task_id} waits for you on {len(gates)} moves: name the stage."
                )
            target = gates[0]
            lands = await _lands_on_entering(work, task, workflow, target)
            return (
                task.stage,
                target,
                lands is None
                or crosses_a_gate(workflow, task.stage, target, lands=True),
                lands,
            )

        current, target, crosses, lands = self._in(workspace, gate)
        if crosses:
            self._require_task("ApproveStage", card, workspace)
        if lands is not None:
            self._require_task("MoveTask", card, workspace)
        self._require_landing(lands, card, workspace)

        async def approve(work: WorkspaceWork) -> tuple[str, board_models.Task]:
            moved = await work.board.move(task_id, target, by=_actor(), expect=current)
            return current, moved

        source, moved = self._stored(
            lambda: self._in(workspace, approve), lambda: self._task_version(task_id)
        )
        self._record(
            "approve_stage",
            workspace,
            project=card.project_id,
            task=task_id,
            source=source,
            target=target,
            approves=crosses,
        )
        return self._shown(moved, workspace)

    def archive_task(self, task_id: int) -> Task:
        return self._archive(task_id, "archive_task", True)

    def unarchive_task(self, task_id: int) -> Task:
        return self._archive(task_id, "unarchive_task", False)

    def _archive(self, task_id: int, action: str, archive: bool) -> Task:
        card, workspace = self._task_place(task_id)
        self._require_task("ArchiveTask", card, workspace)
        done = self._stored(
            lambda: self._in(
                workspace,
                lambda work: (work.board.archive if archive else work.board.unarchive)(
                    task_id, by=_actor()
                ),
            ),
            lambda: self._task_version(task_id),
        )
        self._record(action, workspace, project=card.project_id, task=task_id)
        return self._shown(done, workspace)

    def delete_task(self, task_id: int) -> None:
        card, workspace = self._task_place(task_id)
        self._require_task("DeleteTask", card, workspace)
        self._in(workspace, lambda work: work.board.delete(task_id))
        self._record("delete_task", workspace, project=card.project_id, task=task_id)

    def add_note(self, task_id: int, body: str) -> Note:
        card, workspace = self._task_place(task_id)
        self._require_task("AddNote", card, workspace)
        note = self._in(
            workspace,
            lambda work: work.board.add_note(task_id, body, by=_actor()),
        )
        self._record(
            "add_note", workspace, project=card.project_id, task=task_id, note=note.id
        )
        return _note(note)

    # Changes and review rounds

    def get_changes(self, task_id: int, since: int | None = None) -> TaskDiff:
        """`GetTask` here; the forge's reads (`ListBranches`, `GetDiff`) are `source_control`'s to check, as the
        caller. Where the changes are comes from the stored runs and project, never from the request."""
        card, workspace = self._task_place(task_id)
        self._require_task("GetTask", card, workspace)

        async def place(
            work: WorkspaceWork,
        ) -> tuple[run_models.ChangesPlace | run_models.NoChanges, str | None, Any]:
            project = await work.projects.project(card.project_id)
            rounds = await work.board.rounds(task_id) if since is not None else []
            try:
                found: Any = await work.runs.changes_place(task_id)
            except run_models.NoChanges as none:
                found = none
            return found, project.repository, rounds

        found, repository, rounds = self._in(workspace, place)
        if isinstance(found, run_models.NoChanges):
            return TaskDiff(
                task_id, nothing=found.kind, reason=str(found), commit=found.commit
            )
        if not repository:
            return TaskDiff(
                task_id,
                branch=found.branch,
                nothing="no_repository",
                reason="The project names no repository: its changes are not on a forge the work service reads.",
            )
        start: tuple[int, str] | None = None
        if since is not None:
            chosen = next((r for r in rounds if r.number == since), None)
            if chosen is None:
                raise WorkInvalid(f"Task #{task_id} has no round {since}.")
            if chosen.head is None:
                raise WorkInvalid(
                    f"Round {since} of task #{task_id} has no head: the branch wasn't read when it was sent back. "
                    "Read the whole diff instead."
                )
            start = (since, chosen.head)
        if not self.services_wired or not self.services.source_control_available():
            raise WorkUnavailable(
                "This engine has no source_control service: a task's changes can't be read here."
            )
        from naas_abi_core.services.work.host.task_changes import forge_changes

        return forge_changes(
            self.services.source_control, task_id, repository, found, start
        )

    def list_rounds(self, task_id: int) -> list[ReviewRound]:
        card, workspace = self._task_place(task_id)
        self._require_task("GetTask", card, workspace)

        async def read(
            work: WorkspaceWork,
        ) -> tuple[list[board_models.Round], list[board_models.TaskNote]]:
            return await work.board.rounds(task_id), await work.board.notes(task_id)

        rounds, notes = self._in(workspace, read)
        by_id = {note.id: note for note in notes}
        return [_round(r, by_id.get(r.note_id) if r.note_id else None) for r in rounds]

    def send_back(self, task_id: int, review: SendBack) -> SentBack:
        """One note signed by the caller, with its line comments (the rules of `board/domain/comments.py`), then the
        task's move into its workflow's build column: `AddNote` and `MoveTask`. The key is kept per project."""
        card, workspace = self._task_place(task_id)
        self._require_task("AddNote", card, workspace)
        self._require_task("MoveTask", card, workspace)
        key = (
            f"{KEY_PREFIX}/{card.project_id}/{review.idempotency_key}"
            if review.idempotency_key
            else None
        )

        async def send(work: WorkspaceWork) -> board_models.Reviewed:
            comments = line_comments(
                {
                    "path": c.path,
                    # An empty side (proto3's default, an SDK comment with none) is the new side.
                    "side": c.side or "new",
                    "line": c.line,
                    "end_line": c.end_line if c.end_line is not None else c.line,
                    "commit": c.commit,
                    "text": c.text,
                    "body": c.body,
                }
                for c in review.comments
            )
            return await work.board.review(
                task_id, review.body, comments, send_back=True, by=_actor(), key=key
            )

        note, moved, repeated = self._stored(
            lambda: self._in(workspace, send), lambda: self._task_version(task_id)
        )
        if not repeated:  # a repeat did nothing to audit
            self._record(
                "send_back",
                workspace,
                project=card.project_id,
                task=task_id,
                note=note.id,
                target=moved.stage,
            )
        return SentBack(_note(note), self._shown(moved, workspace), repeated)

    def add_file(self, task_id: int, name: str, content_type: str, data: bytes) -> File:
        card, workspace = self._task_place(task_id)
        self._require_task("AddFile", card, workspace)
        [added] = self._in(
            workspace,
            lambda work: work.board.add_files(
                task_id, [board_models.FileUpload(name, content_type, data)]
            ),
        )
        self._record(
            "add_file", workspace, project=card.project_id, task=task_id, file=added.id
        )
        return _file(added)

    def check_add_file(self, task_id: int) -> None:
        """Refuses as `add_file` does, before its bytes arrive: no such task (or one the caller may not see), or no
        `AddFile` on it. A NATS upload calls it at its open."""
        card, workspace = self._task_place(task_id)
        self._require_task("AddFile", card, workspace)

    def read_file(self, task_id: int, file_id: int) -> FileContent:
        card, workspace = self._task_place(task_id)
        self._require_task("GetTask", card, workspace)
        found, data = self._in(
            workspace, lambda work: work.board.read_file(task_id, file_id)
        )
        return FileContent(_file(found), data)

    def remove_file(self, task_id: int, file_id: int) -> File:
        """Removes a file of the task: `AddFile` on it, as the caller. No such file: `WorkNotFound`."""
        card, workspace = self._task_place(task_id)
        self._require_task("AddFile", card, workspace)
        removed = self._in(
            workspace, lambda work: work.board.remove_file(task_id, file_id)
        )
        self._record(
            "remove_file",
            workspace,
            project=card.project_id,
            task=task_id,
            file=file_id,
        )
        return _file(removed)

    def link_tasks(self, task_id: int, other_id: int, kind: str = "starts") -> Link:
        card, workspace = self._task_place(task_id)
        self._require_task("LinkTasks", card, workspace)
        other, other_workspace = self._task_place(other_id)
        self._require_task("GetTask", other, other_workspace)
        try:
            after = board_models.AfterKind(kind)
        except ValueError as unknown:
            raise WorkInvalid(
                f"A link is 'starts' or 'lands', not {kind!r}."
            ) from unknown

        async def link(work: WorkspaceWork) -> board_models.LinkView:
            await work.order.link(task_id, other_id, after)
            return next(
                view
                for view in await work.order.links(task_id)
                if view.other_id == other_id
            )

        view = self._in(workspace, link)
        self._record(
            "link_tasks",
            workspace,
            project=card.project_id,
            task=task_id,
            other=other_id,
            kind=after.value,
        )
        return _link(view)

    def unlink_tasks(self, task_id: int, other_id: int) -> None:
        card, workspace = self._task_place(task_id)
        self._require_task("LinkTasks", card, workspace)
        self._in(workspace, lambda work: work.order.remove(task_id, other_id))
        self._record(
            "unlink_tasks",
            workspace,
            project=card.project_id,
            task=task_id,
            other=other_id,
        )

    # Landing

    def get_landing(self, task_id: int) -> TaskLanding:
        card, workspace = self._task_place(task_id)
        self._require_task("GetTask", card, workspace)

        async def read(work: WorkspaceWork) -> TaskLanding:
            if work.landing is None or work.pulls is None:
                return TaskLanding(task_id, lands=card.lands)
            with one_view():
                landing, record = await asyncio.gather(
                    work.landing.landing(task_id), work.pulls.pull_request(task_id)
                )
            return TaskLanding(
                task_id,
                _landing(landing) if landing is not None else None,
                _pull_request(record) if record is not None else None,
                opening=work.pulls.opening(task_id),
                starting=work.landing.landing_starting(task_id),
                lands=card.lands,
            )

        return self._in(workspace, read)

    def land_task(self, task_id: int, reopen: bool = False) -> Landing:
        card, workspace = self._task_place(task_id)
        self._require_land(card, workspace)

        async def land(work: WorkspaceWork) -> run_models.TaskLanding:
            return await _served(work.landing).land(task_id, reopen=reopen)

        started = self._in(workspace, land)
        self._record(
            "land_task",
            workspace,
            project=card.project_id,
            task=task_id,
            reopen=reopen,
        )
        return _landing(started)

    def discard_landing(self, task_id: int) -> Landing:
        card, workspace = self._task_place(task_id)
        self._require_land(card, workspace, "discard")
        discarding = self._in(
            workspace, lambda work: _served(work.landing).discard(task_id)
        )
        self._record(
            "discard_landing", workspace, project=card.project_id, task=task_id
        )
        return _landing(discarding)

    def open_pull_request(self, task_id: int) -> TaskLanding:
        card, workspace = self._task_place(task_id)
        self._require_land(card, workspace, "pull_request")
        self._in(workspace, lambda work: _served(work.pulls).retry(task_id))
        self._record(
            "open_pull_request", workspace, project=card.project_id, task=task_id
        )
        return self.get_landing(task_id)

    def check_sandboxes(self, task_id: int) -> list[KeptSandbox]:
        card, workspace = self._task_place(task_id)
        self._require_task("ArchiveTask", card, workspace)
        return [
            _kept(kept)
            for kept in self._in(
                workspace, lambda work: _closing(work).kept(task_id, look=True)
            )
        ]

    def take_over_work(self, task_id: int) -> TakeOver:
        card, workspace = self._task_place(task_id)
        try:
            self._require_task("TakeOverWork", card, workspace)
        except PermissionDeniedError as denied:
            raise WorkRefused(
                f"You may not take the work of #{card.id} over (work:TakeOverWork): a workspace administrator can.",
                action=denied.action,
                resource=denied.resource,
            ) from denied
        taker = self._taker()
        taken = self._in(
            workspace, lambda work: _closing(work).take_over(task_id, taker)
        )
        self._record("take_over_work", workspace, project=card.project_id, task=task_id)
        if taken is None:
            return TakeOver(task_id, running=True)
        return TakeOver(
            task_id,
            branch=taken.run.branch if taken.commit is not None else None,
            commit=taken.commit,
            file=taken.file,
            left=taken.left,
        )

    def _taker(self) -> run_models.Taker:
        """The caller, as the commit of what they take over names them: a person, by the rule of the commits of their
        own agents (`git_identity`), so with no email in the name, which the note on the task shows too."""
        person = call_subject()
        iam = self._iam()
        if person is None or iam is None:
            raise WorkInvalid("Only a person can take work over.")
        with as_service_account("engine"):
            record = person_record(iam, person)
        if record.kind != "user":
            raise WorkInvalid("Only a person can take work over.")
        try:
            who = git_identity(record.display_name, record.email)
        except NoGitIdentityError:
            # Only a push needs an email, and it says so: a work folder is taken over with none.
            name = " ".join(without_emails(record.display_name).split())
            return run_models.Taker(person, name or person, "")
        return run_models.Taker(person, who.name, who.email)

    def _require_landing(
        self,
        lands: tuple[str | None, int | None] | None,
        card: board_models.Task,
        workspace: str,
    ) -> None:
        """A move into the column that lands lands the task as its mover: they need the right to land it there."""
        if lands is not None:
            self._require_land(card, workspace, lands=lands)

    def _require_land(
        self,
        card: board_models.Task,
        workspace: str,
        act: str = "land",
        lands: tuple[str | None, int | None] | None = None,
    ) -> None:
        """The right to land the task: `LandTask` on it, and the right to merge into the repository it lands in
        (`lands`; None: read here). A task with no repository merges nowhere: it needs an administrator's
        `ApproveStage`. A refusal says in words which right is missing for `act`, one of `_LAND_ACTS`, and who can
        give it."""
        what = f"{_LAND_ACTS[act]} #{card.id}"
        try:
            self._require_task("LandTask", card, workspace)
        except PermissionDeniedError as denied:
            raise WorkRefused(
                f"You may not {what} (work:LandTask). {_WHO_GIVES}",
                action=denied.action,
                resource=denied.resource,
            ) from denied
        repository, number = (
            lands
            if lands is not None
            else self._in(workspace, lambda work: _landing_target(work, card))
        )
        if repository is not None:
            self._require_merge(repository, number, what)
            return
        try:
            self._require_task("ApproveStage", card, workspace)
        except PermissionDeniedError as denied:
            raise WorkRefused(
                f"You may not {what}: its project names no repository, so an administrator approves it "
                f"(work:ApproveStage). {_WHO_GIVES}",
                action=denied.action,
                resource=denied.resource,
            ) from denied

    def _merge_resource(self, repository: str, number: int | None) -> str:
        """What a merge into the repository is checked on: the pull request `number`, or the repository's next one
        (`proposal/<repo>/-`) when there is none."""
        from naas_abi_core.services.source_control.iam_catalog import (
            CATALOG as SOURCE_CONTROL,
        )
        from naas_abi_core.services.source_control.SourceControlService import (
            repo_key,
        )

        return ServiceGuard.of(SOURCE_CONTROL, self).name(
            "proposal",
            [repo_key(repository), str(number) if number is not None else NEW_ID],
        )

    def _require_merge(
        self, repository: str | None, number: int | None, what: str = "land the task"
    ) -> None:
        """The caller may merge pull requests into the repository the task lands in (`source_control:Merge`): the right
        to merge there is the right to land there."""
        iam = self._iam()
        if iam is None or repository is None:
            return
        name = self._merge_resource(repository, number)
        if not iam.authorize(MERGE, name).allowed:
            raise WorkRefused(
                f"You may not {what}: you don't have the right to merge into {repository} ({MERGE}). {_WHO_GIVES}",
                action=MERGE,
                resource=name,
            )

    def _merge_refusal(self, repository: str | None, number: int | None) -> str | None:
        """Why the caller may not merge into the repository a task lands in, None when they may: a request's step that
        lands a task asks it in its approver's call, as their own move or Land does (`_require_merge`)."""
        try:
            self._require_merge(repository, number)
        except WorkRefused as refused:
            return str(refused)
        return None

    def _check_repository(self, repository: str | None, workspace: str) -> None:
        """A project may name `repository` only when the caller reads it in `source_control`: its branches, as the
        caller. A repository of a named forge (`github:acme/app`) must also be placed in the project's workspace (a
        platform admin places it there with `iam:PutPlacement`). None or empty: nothing to check."""
        if repository is None or not repository.strip():
            return
        repo = repository.strip()
        if not repository_ok(repo):
            return  # the catalog refuses its shape, with the reason
        services = self.services if self.services_wired else None
        if services is None or not services.source_control_available():
            raise WorkInvalid(
                "This engine has no source_control service: a project's repository can't be set here."
            )
        from naas_abi_core.services.iam.IAMPorts import IAMError
        from naas_abi_core.services.source_control.iam_catalog import (
            CATALOG as SOURCE_CONTROL,
        )
        from naas_abi_core.services.source_control.names import split_repo_id
        from naas_abi_core.services.source_control.SourceControlPorts import (
            RepoNotFoundError,
            SourceControlError,
        )
        from naas_abi_core.services.source_control.SourceControlService import (
            repo_key,
        )

        unread = (
            f"{repo} isn't in source control, or you may not read it: ask an administrator to give you access, or "
            "choose another repository."
        )
        try:
            branches = services.source_control.list_branches(repo_id=repo)
        except (RepoNotFoundError, IAMError):
            raise WorkInvalid(unread) from None
        except SourceControlError as exc:
            if exc.status in (502, 503, 504):
                raise WorkUnavailable(
                    f"{repo} did not answer: try again shortly."
                ) from exc
            raise WorkInvalid(f"{repo}'s branches can't be listed: {exc}") from exc
        except (OSError, TimeoutError) as exc:
            raise WorkUnavailable(f"{repo} did not answer: try again shortly.") from exc
        if not branches:
            raise WorkInvalid(
                f"You may not list the branches of {repo}, or it has none: its tasks could not land."
            )
        parts = split_repo_id(repo)
        iam = self._iam()
        if parts is None or not parts[0] or iam is None:
            return
        canonical = ServiceGuard.of(SOURCE_CONTROL, self).canonical_id(
            "repo", repo_key(repo)
        )
        placement = iam.placement_of("source_control", canonical)
        container = self._workspace_name(workspace)
        if placement is None or not (
            placement.container == container
            or placement.container.startswith(f"{container}/")
        ):
            raise WorkInvalid(
                f"{repo} is not placed in this workspace: a platform administrator places a repository of the forge "
                f"{parts[0]} in a workspace before its projects use it."
            )

    # Runs

    def start_run(self, task_id: int, agent: str) -> Run:
        card, workspace = self._task_place(task_id)
        self._require_task("StartRun", card, workspace)
        self._require_session_start(card, workspace)
        approves = self._allowed(
            "ApproveStage",
            lambda: self._task_name(card.id, card.project_id, workspace),
        )
        actor = _actor()
        allowed: set[_LandsIn] = set()

        async def start(work: WorkspaceWork) -> run_models.Run | _Lands:
            # An agent of a later column moves the task there as it starts: it needs what the caller's own move there
            # needs, an approval or the right to land. The check and the start are one operation, and the start leaves
            # from the stage checked here.
            task = await work.board.task(task_id)
            workflow = await work.board.workflow_of(task)
            column = _column_of(workflow, agent)
            crosses = False
            if column is not None:
                place = await _lands_on_entering(work, task, workflow, column)
                crosses = crosses_a_gate(
                    workflow, task.stage, column, lands=place is not None
                )
                if crosses and not approves:
                    raise _NeedsApproval()
                if place is not None and place not in allowed:
                    return _Lands(place)
            return await work.runs.start(
                task_id,
                agent,
                by=actor,
                expect_stage=task.stage,
                approves=crosses,
            )

        for _ in range(LANDING_CHECKS):
            try:
                started = self._in(workspace, start)
            except _NeedsApproval:
                self._require_task("ApproveStage", card, workspace)
                raise WorkConflict(
                    "The rights changed while the run started: try again."
                ) from None
            if not isinstance(started, _Lands):
                break
            self._require_landing(started.place, card, workspace)
            allowed.add(started.place)
        else:
            raise WorkConflict(
                f"Where #{card.id} lands changed while the run started: try again."
            )
        # Its event is recorded once the agent runs (`_audit_run`): a start that fails, or that waits for a place and
        # never gets it, started nothing.
        self._remember(
            "start_run",
            workspace,
            project=card.project_id,
            task=task_id,
            run=started.id,
        )
        return _run(started)

    def _require_session_start(self, card: board_models.Task, workspace: str) -> None:
        """When runs start agent sessions: the caller may start one under the task's project (`StartSession`), as
        the agent session service checks it again at the start."""
        iam = self._iam()
        if iam is None or not self.host.runs_sessions:
            return
        subject = call_subject()
        project = self._project_name(card.project_id, workspace)
        iam.require(
            f"{AGENT_SESSION}:StartSession",
            resource_name(
                AGENT_SESSION,
                "session",
                [subject or "anonymous", NEW_ID],
                kind="path",
                container=project,
            ),
            not_found=lambda: WorkNotFound(f"No task #{card.id}"),
        )

    def stop_run(self, task_id: int, run_id: str) -> Run:
        card, workspace = self._task_place(task_id)
        self._require_task("StopRun", card, workspace)

        async def stop(work: WorkspaceWork) -> run_models.Run:
            if await work.runs.task_of(run_id) != task_id:
                raise WorkNotFound(f"No run {run_id} on task #{task_id}")
            return await work.runs.stop(run_id)

        stopped = self._in(workspace, stop)
        # The history alone: the run service records the event, when an agent was stopped (`RunService.stop`).
        self._remember(
            "stop_run", workspace, project=card.project_id, task=task_id, run=run_id
        )
        return _run(stopped)

    def run_events(
        self, task_id: int, run_id: str, after_seq: int = 0
    ) -> SessionEventStream:
        """The events of the run's agent session while the run had it (its current stay, `host/run_events.py`) after
        `after_seq`: stored, then live. `GetTask` as the caller; the session is read as the work service's account.
        The stream reads the run again as the caller (this call's `CallContext`) while it is live, and ends when the
        run is gone or the caller may no longer read the task (`WorkNotFound`, `PermissionDeniedError`). Any other
        failure of that read (`WorkUnknown`: a late or fenced host call; `WorkUnavailable`: this process stops
        serving) is raised by the stream's `read`, which does not end it: the reader opens it again after the last
        `seq` it got (over NATS, on the next engine). Open it, `WorkNotFound`: no such run, or it has no session yet;
        `WorkUnavailable`: the agent sessions of runs are not read in this process."""
        # Taken before the run is read: an event after it waits for the stream's next read of the run, also when
        # opening the session takes long (over NATS) and the run ends meanwhile.
        read_at = datetime.now(UTC)
        run = self._run_of(task_id, run_id)
        if run is None or run.session_id is None:
            raise WorkNotFound(f"No run {run_id} with a session on task #{task_id}")
        try:
            stream = self.host.session_events(run.session_id, replay_from(after_seq))
        except run_models.SessionUnavailable as exc:
            raise WorkUnavailable(str(exc)) from exc
        except run_models.SessionFailed as exc:
            raise WorkNotFound(
                f"No session for run {run_id} on task #{task_id}"
            ) from exc
        context = contextvars.copy_context()

        def read_run() -> Run | None:
            try:
                return context.copy().run(self._run_of, task_id, run_id)
            except (WorkNotFound, PermissionDeniedError):
                # Gone, or the caller may no longer read it: the stream ends. Any other error is raised: not known
                # now, so the stream must not end (the reader opens it again).
                return None

        return RunEventStream(
            stream, run, read_run, after_seq=after_seq, checked_at=read_at
        )

    def _run_of(self, task_id: int, run_id: str) -> Run | None:
        """The run of the task, as the caller reads it (`GetTask`, as `get_task` checks it). It reads the task's
        runs only: a run's event stream reads it again for each live event after its last read."""
        card, workspace = self._task_place(task_id)
        self._require_task("GetTask", card, workspace)
        runs = self._in(workspace, lambda work: work.runs.sessions(task_id))
        return next((_run(r) for r in runs if r.id == run_id), None)

    # Workflows

    def list_workflows(self, workspace_id: str) -> list[WorkflowModel]:
        self._workspace_name(workspace_id)
        found = self._in(workspace_id, lambda work: work.workflows.workflows())
        return [
            _workflow(w, workspace_id)
            for w in self._filter(
                "ListWorkflows",
                found,
                lambda w: self._workflow_name(w.id, workspace_id),
            )
        ]

    def get_workflow(self, workspace_id: str, workflow_id: int) -> WorkflowModel:
        self._require_workflow("GetWorkflow", workspace_id, workflow_id)
        return _workflow(
            self._in(workspace_id, lambda work: work.workflows.workflow(workflow_id)),
            workspace_id,
        )

    def create_workflow(
        self, workspace_id: str, name: str | None = None, copy_of: int | None = None
    ) -> WorkflowModel:
        self._require(
            "CreateWorkflow",
            lambda: resource_name(
                SERVICE,
                WORKFLOW,
                NEW_ID,
                container=self._workspace_name(workspace_id),
            ),
            f"No workspace {workspace_id}",
        )
        if copy_of is not None:
            self._require_workflow("GetWorkflow", workspace_id, copy_of)
        created = self._in(
            workspace_id,
            lambda work: work.workflows.create(
                name, copy_of=copy_of, owner_id=call_subject()
            ),
        )
        self._record("create_workflow", workspace_id, workflow=created.id)
        return _workflow(created, workspace_id)

    def update_workflow(
        self,
        workspace_id: str,
        workflow_id: int,
        definition: dict[str, Any],
        version: int,
    ) -> WorkflowModel:
        self._require_workflow("UpdateWorkflow", workspace_id, workflow_id)
        try:
            changed = dataclasses.replace(
                decode(definition, workflow_id), version=version
            )
        except workflow_models.InvalidWorkflow as invalid:
            raise WorkInvalid(str(invalid), element=invalid.element) from invalid

        async def update(work: WorkspaceWork) -> workflow_models.Workflow:
            # Only an admin of the workspace updates a workflow (`UpdateWorkflow`): it may choose the default.
            await work.workflows.update(changed, chooses_default=True)
            # As saved: the next change starts from its new version.
            return await work.workflows.workflow(workflow_id)

        updated = self._stored(
            lambda: self._in(workspace_id, update),
            lambda: self._workflow_version(workspace_id, workflow_id),
        )
        self._record("update_workflow", workspace_id, workflow=workflow_id)
        return _workflow(updated, workspace_id)

    def delete_workflow(self, workspace_id: str, workflow_id: int) -> None:
        self._require_workflow("DeleteWorkflow", workspace_id, workflow_id)
        self._in(workspace_id, lambda work: work.workflows.delete(workflow_id))
        self._record("delete_workflow", workspace_id, workflow=workflow_id)

    def set_default_workflow(
        self, workspace_id: str, workflow_id: int
    ) -> WorkflowModel:
        self._require_workflow("UpdateWorkflow", workspace_id, workflow_id)

        async def choose(work: WorkspaceWork) -> workflow_models.Workflow:
            workflow = await work.workflows.workflow(workflow_id)
            await work.workflows.update(
                dataclasses.replace(workflow, default=True), chooses_default=True
            )
            return await work.workflows.workflow(workflow_id)

        chosen = self._stored(
            lambda: self._in(workspace_id, choose),
            lambda: self._workflow_version(workspace_id, workflow_id),
        )
        self._record("set_default_workflow", workspace_id, workflow=workflow_id)
        return _workflow(chosen, workspace_id)

    # The work agents' tools over MCP (`host/agent_tools.py`)

    def agent_tools(self, session_id: str) -> list[str]:
        """The tools the session gets: those of a live coordinator, thread or Master of the caller's that the caller
        may read (`GetCoordinator` on it, `_agent`), else none."""
        _session_id(session_id)
        try:
            self._agent(session_id, "GetCoordinator")
        except (WorkNotFound, PermissionDeniedError):
            return []
        caller = call_subject()

        async def listed() -> list[str]:
            return host_agent_tools.tools_of(
                self.host.organisations.values(), session_id, caller
            )

        return self._run(listed)

    def agent_operation(
        self, session_id: str, tool: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """One call of a tool by the session, as the agent's account on behalf of its person (`call_tool`)."""
        _session_id(session_id)
        if not isinstance(tool, str) or not TOOL_NAME.fullmatch(tool):
            raise WorkInvalid("A tool's name is 1 to 64 letters, digits, _ and -.")
        if not isinstance(arguments, dict) or not all(
            isinstance(key, str) for key in arguments
        ):
            raise WorkInvalid("A tool's arguments are a JSON object.")
        self._agent(session_id, "TalkToCoordinator")
        caller = call_subject()

        async def called() -> dict[str, Any]:
            return await host_agent_tools.call_tool(
                self.host.organisations.values(), session_id, tool, arguments, caller
            )

        answer = _plain_json(self._run(called))
        known = host_agent_tools.TOOLS.get(tool)
        if known is not None and not known.reads:
            # A tool that writes, as its history entry: its name, never its arguments or its answer.
            self._audit("call_tool", {"session": session_id, "tool": tool})
        return answer

    def _agent(self, session_id: str, action: str) -> host_agent_tools.AgentFound:
        """The live agent of the session, once the caller holds `action` on it with their own call's context: on its
        coordinator (`work:coordinator/...`; a coordinator's Master's, that coordinator), or on its person's Master
        (`work:master/<person>`). Its person alone, never another's: `WorkNotFound` (`NOT_ONE`). Never a work agent's
        own account, which acts for that person too: a coordinator's account would drive its person's Master."""
        caller = call_subject()
        if self._may_be_agent_account():
            raise PermissionDeniedError(
                self._guard.action(action),
                "work:agent_tools",
                message="A work agent's account does not call the work tools: its agent session's key does.",
            )

        async def finding() -> host_agent_tools.AgentFound | None:
            return host_agent_tools.found(self.host.organisations.values(), session_id)

        found = self._run(finding)
        if found is None or caller is None or found.person != caller:
            raise WorkNotFound(host_agent_tools.NOT_ONE)
        if found.coordinator is not None:
            key = found.coordinator
            name = lambda: coordinator_name(key, self._place(key, found.organisation))
        else:
            name = lambda: self._master_name(found.person, found.organisation)
        if found.coordinator is None or found.coordinator.kind.value == "organisation":
            # Placed in the organisation: its person's while they have a role in it (`_member`).
            self._require_member(
                found.organisation, host_agent_tools.NOT_ONE, person=found.person
            )
        self._require_own(action, name, host_agent_tools.NOT_ONE)
        return found

    def _may_be_agent_account(self) -> bool:
        """Whether the call's actor is, or may be, a work agent's account: its name has an agent account's form, read
        from IAM when the principal carries only its id (`agent_accounts.principal_name`). A service account that is
        not first party and acts for a person, whose name cannot be found, may be one: refused too."""
        context = current_call_context()
        principal = context.principal
        if principal.kind != "service_account":
            return iam_agent_accounts.looks_like_agent_account(principal.name)
        if vouched_by_first_party(context):
            return False
        try:
            name = iam_agent_accounts.principal_name(principal, self._iam())
        except Exception:  # noqa: BLE001 - a name that can't be read is none: refused below
            name = None
        if name is None:
            return context.on_behalf_of is not None
        return iam_agent_accounts.looks_like_agent_account(name)

    # The operations of a run's agent on its own task

    def agent_task(
        self,
        session_id: str,
        container: str,
        op: str,
        args: dict[str, Any],
        clone: AgentClone | None = None,
    ) -> dict[str, Any]:
        """One operation of `AgentTaskOps` for the agent of the session `session_id`, on the task linked to it, as the
        session's owner (the call's caller). `container` is the session's container, as the `agent_session` service
        keeps it: the project it gives must be the task's, else `WorkNotFound` (`NO_LINKED_TASK`). Checked first: the
        owner's `work` feature in the workspace (before the link is read), then the owner's action on the task
        (`AGENT_TASK_ACTIONS`); `show` of another task (`id`) and `note_to` are checked on that task when it is in the
        session's project (the board refuses any other one with the words of a missing id, so an agent learns no task
        id of another project), `create_task`, `add_subtask` and `split` on a new task of the project (`split` also
        `UpdateTask` on its own task). `land` and the secret operations are refused. The board's refusals come back as
        `WorkInvalid` or `WorkNotFound`, with its words. Each change is recorded (`agent_<op>`), with the target of
        `note_to` and the tasks that a create, an add or a split made.

        The checks here use the call's context, narrowed by the session key's scope. A change then runs as the same
        person without that scope: what follows from it on the board (the next column's agents start, a landing) is
        the work service's, as after that person's own move, and a key of one session holds no right to start
        another one. The call stays an agent's: the starts that follow run on the login that this session runs on, or
        on the organisation's key when it runs on that (`Runs.follows`). The person's own rights still decide each of these: a move into the column that lands needs their
        `LandTask`, and their right to merge into the repository, as their own move there does. The board asks it while
        it makes the move (`_agent_change`): a vote, or an approval that a hold keeps in place, needs neither.

        `clone`: the clone in the session's sandbox. With it, a build that moves its task on is refused while the
        forge lacks its work (`_require_pushed`)."""
        _session_id(session_id)
        if not isinstance(op, str) or op not in AGENT_TASK_ACTIONS:
            refused = isinstance(op, str) and op in AGENT_TASK_REFUSED
            raise WorkInvalid(
                f"{op!r} is not an operation of an agent here."
                if refused
                else f"Unknown operation {op!r}: one of {', '.join(AGENT_TASK_ACTIONS)}."
            )
        if not isinstance(args, dict) or not all(isinstance(key, str) for key in args):
            raise WorkInvalid("An operation's arguments are a JSON object.")
        project_id, workspace = self._session_project(container)
        # Before the link is read: an owner without Work learns nothing of the session's task.
        self._require_work_feature(workspace)
        card = self._linked_task(session_id, project_id, workspace)
        reads = op in AGENT_TASK_READS or (
            op == "workflow" and args.get("name") is None
        )
        action = (
            "UpdateTask" if op == "workflow" and not reads else AGENT_TASK_ACTIONS[op]
        )
        if action == "CreateTask":
            new_task = self._new_task_name(project_id, workspace)
            if new_task is None:
                raise WorkNotFound(NO_LINKED_TASK)
            self._require("CreateTask", lambda: new_task, f"No project {project_id}")
            if op == "split":
                self._require_task("UpdateTask", card, workspace)
        else:
            other = args.get("id") if op == "show" else args.get("task")
            if (
                op in ("show", "note_to")
                and isinstance(other, int)
                and not isinstance(other, bool)
                and other != card.id
            ):
                # A task of the session's project is checked on its own. Any other one, and one that does not exist,
                # is not checked: the board refuses both with the same words, so an agent learns no task id of
                # another project.
                try:
                    found, place = self._task_place(other)
                except WorkNotFound:
                    pass
                else:
                    if place == workspace and found.project_id == project_id:
                        self._require_task(action, found, place)
            else:
                self._require_task(action, card, workspace)

        changes = not reads and op not in AGENT_TASK_STAGED
        if changes:
            if op in ("move", "approve") and clone is not None:
                stage = args.get("stage") if op == "move" else None
                self._require_pushed(session_id, card.id, stage, clone, workspace)
            done = self._agent_change(session_id, op, args, card, workspace)
        else:
            done = self._in(
                workspace,
                lambda work: _agent_ops_of(work).handle(session_id, op, dict(args)),
            )
        along = done.pop(MOVED_ALONG, None) if op in ("move", "approve") else None
        if changes:
            targets = _agent_task_targets(op, args, done)
            if along is not None:
                targets = {"source": along[0], "target": along[1]}
            # A vote, or an approval of a held task, moved nothing: the history has it, and no event says a move.
            moved = op not in ("move", "approve") or along is not None
            (self._record if moved else self._remember)(
                f"agent_{op}",
                workspace,
                project=project_id,
                task=card.id,
                session=session_id,
                **targets,
            )
        return _plain_json(done)

    def _require_pushed(
        self,
        session_id: str,
        task_id: int,
        stage: Any,
        clone: AgentClone,
        workspace: str,
    ) -> None:
        """A build's work is on the forge before its agent moves the task on: `WorkInvalid` says what to push. Read as
        the session's owner without the key's scope, which holds no right on the forge. A clone or a forge that can't
        be read stops nothing (`RunService.check_pushed`)."""
        if stage is not None and not isinstance(stage, str):
            return  # the board refuses it
        with _past_the_key():
            work = self._in(
                workspace, lambda w: w.runs.work_to_push(task_id, session_id, stage)
            )
            if work is None or work.repository != clone.repository:
                return  # nothing to push, or the project changed its repository since: this clone can't push there
            head: str | None = None
            try:
                head = clone.head()  # in the caller's thread: it reads the sandbox
            except Exception:  # not read: the check says so on the task
                log.warning(
                    "work: the clone of session %s was not read",
                    session_id,
                    exc_info=True,
                )
            listed = partial(self._may_list, work.repository, work.branch)
            self._in(workspace, lambda w: w.runs.check_pushed(work, head, listed))

    def _may_list(self, repository: str, branch: str) -> bool:
        """Whether the caller sees `branch` in the list of the repository's branches, once it is there
        (`source_control:ListBranches`): the list hides one they may not see and says nothing."""
        iam = self._iam()
        if iam is None:
            return True
        from naas_abi_core.services.source_control.iam_catalog import (
            CATALOG as SOURCE_CONTROL,
        )
        from naas_abi_core.services.source_control.SourceControlService import (
            repo_key,
        )

        name = ServiceGuard.of(SOURCE_CONTROL, self).name(
            "branch", [repo_key(repository), branch]
        )
        return iam.authorize("source_control:ListBranches", name).allowed

    def _agent_change(
        self,
        session_id: str,
        op: str,
        args: dict[str, Any],
        card: board_models.Task,
        workspace: str,
    ) -> dict[str, Any]:
        """An agent's change on its task, as the session's owner without the key's scope. A move into the column that
        lands lands the task as that person: they need what `_require_landing` asks for their own move. Only the board
        knows whether a move lands it, once it counted the votes under its lock. So it stops there, with nothing
        changed, and says where the task would land; the right is asked for that place, and the move is made again. It
        goes through only when it lands there: what changed in between (a hold, a vote, the workflow, the landing or its
        repository) is asked for in its turn."""
        allowed: set[_LandsIn] = set()

        async def operate(work: WorkspaceWork) -> dict[str, Any] | _Lands:
            async def entering(
                task: board_models.Task, workflow: board_models.Workflow, target: str
            ) -> None:
                place = await _lands_on_entering(work, task, workflow, target)
                if place is not None and place not in allowed:
                    raise _Lands(place)

            try:
                return await _agent_ops_of(work).handle(
                    session_id, op, dict(args), entering=entering
                )
            except _Lands as lands:
                return lands

        # Read in the call as it came: what follows from it is asked for by the person whose login its session uses.
        with self.host.follows(session_id), _past_the_key():
            for _ in range(LANDING_CHECKS):
                done = self._in(workspace, operate)
                if not isinstance(done, _Lands):
                    return done
                self._require_landing(done.place, card, workspace)
                allowed.add(done.place)
        raise WorkConflict(
            f"Where #{card.id} lands changed while it was moved: try again."
        )

    def _session_project(self, container: str) -> tuple[int, str]:
        """The project of a session's container (the `work:project` that is it or holds it) and its workspace, once
        the stored project is that IAM container. `WorkNotFound` (`NO_LINKED_TASK`) for a container in no project."""
        project = _project_container(container)
        if project is None:
            raise WorkNotFound(NO_LINKED_TASK)
        name, project_id = project
        workspace = self._run(lambda: self.host.project_workspace(project_id))
        if workspace is None:
            raise WorkNotFound(NO_LINKED_TASK)
        try:
            stored = self._project_name(project_id, workspace)
        except WorkNotFound:
            stored = None
        if stored != name:
            raise WorkNotFound(NO_LINKED_TASK)
        return project_id, workspace

    def _linked_task(
        self, session_id: str, project_id: int, workspace: str
    ) -> board_models.Task:
        """The task linked to the session, in the project of its container. A run's agent reads its brief, and can call,
        a moment before the run links its session: while a run of the project may be starting it, the link is read
        again, for `LINK_SECONDS` at most, less and less often: a session of no task waits too while another run
        starts. A session whose run works on without its link is refused at once. A session that ended by itself and
        came back (its person answered after an idle stop) gets its task again here, if no report did it; one that may
        not is told why (`RunService.why_no_task`), when its owner may read that task."""

        async def linked(
            work: WorkspaceWork,
        ) -> tuple[board_models.Task | None, bool]:
            agent = board_models.AgentLink(session_id)
            if (task := await work.board.linked_task(agent)) is not None:
                return task, False
            await work.runs.bring_back(session_id)
            if (task := await work.board.linked_task(agent)) is not None:
                return task, False
            if await work.runs.may_be_starting(project_id, session_id):
                return None, True
            # Its run may have linked it between the two reads.
            return await work.board.linked_task(agent), False

        until = time.monotonic() + LINK_SECONDS
        pause = LINK_POLL_SECONDS
        while True:
            task, starting = self._in(workspace, linked)
            if task is not None or not starting or time.monotonic() >= until:
                break
            time.sleep(pause)
            pause = min(2 * pause, LINK_POLL_MAX_SECONDS)
        if task is None:
            task = self._unlinked_task(session_id, project_id, workspace)
        if task is None or task.project_id != project_id:
            raise WorkNotFound(NO_LINKED_TASK)
        return task

    def _unlinked_task(
        self, session_id: str, project_id: int, workspace: str
    ) -> board_models.Task | None:
        """The task of a session with no link, when its run goes on after all. `WorkNotFound` with the reason for one
        that lost its task, if its owner may still read it; None for any other."""

        async def read(
            work: WorkspaceWork,
        ) -> tuple[board_models.Task | None, tuple[int, str] | None]:
            why = await work.runs.why_no_task(project_id, session_id)
            if why is not None:
                return None, why
            return await work.board.linked_task(
                board_models.AgentLink(session_id)
            ), None

        task, lost = self._in(workspace, read)
        if lost is None:
            return task
        task_id, why = lost
        try:
            card, place = self._task_place(task_id)
            self._require_task("GetTask", card, place)
        except (WorkNotFound, PermissionDeniedError):
            return None
        raise WorkNotFound(why)

    def _require_work_feature(self, workspace: str) -> None:
        """The caller may use the `work` feature in the workspace (`nexus:UseFeature` on its switch), as the Work
        routes check it."""
        iam = self._iam()
        if iam is None:
            return
        switch = self._work_switch(workspace)
        if not iam.authorize(USE_FEATURE, switch).allowed:
            raise PermissionDeniedError(
                USE_FEATURE, switch, message=WORK_FEATURE_NOT_USABLE
            )

    # Schedules

    def list_schedules(
        self, workspace_id: str, project_id: int | None = None
    ) -> list[Schedule]:
        self._workspace_name(workspace_id)
        if (
            project_id is not None
            and self._project_workspace(project_id) != workspace_id
        ):
            raise WorkNotFound(f"No project {project_id} in workspace {workspace_id}")

        async def read(
            work: WorkspaceWork,
        ) -> list[tuple[schedule_models.Schedule, datetime | None]]:
            return [
                (s, work.schedules.next_run(s))
                for s in await work.schedules.schedules()
                if project_id is None or s.template.project_id == project_id
            ]

        found = self._in(workspace_id, read)
        seen = self._filter(
            "ListSchedules",
            found,
            lambda item: self._schedule_name(
                item[0].id, item[0].template.project_id, workspace_id
            ),
        )
        return [_schedule(s, workspace_id, next_run) for s, next_run in seen]

    def get_schedule(self, schedule_id: int) -> Schedule:
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("GetSchedule", schedule_id, project, workspace)

        async def read(work: WorkspaceWork) -> schedule_models.Schedule:
            found = await work.schedules.schedule(schedule_id)
            if found.template.project_id != project:
                raise WorkConflict(
                    f"Schedule {schedule_id} moved to another project meanwhile: try again.",
                    version=found.version,
                )
            return found

        return self._schedule_in(workspace, project, schedule_id, read)

    def create_schedule(self, project_id: int, new: NewSchedule) -> Schedule:
        workspace = self._project_workspace(project_id)
        self._require(
            "CreateSchedule",
            lambda: self._new_schedule_name(project_id, workspace),
            f"No project {project_id}",
        )
        template = schedule_models.Template(
            project_id,
            new.workflow_id,
            new.stage,
            new.title,
            new.description,
            tuple(new.links),
            new.target,
            new.lands,
            new.new_branch,
            new.new_from,
            _start_choice(new.choice),
        )
        owner = call_subject()

        async def create(
            work: WorkspaceWork,
        ) -> tuple[schedule_models.Schedule, datetime | None]:
            made = await work.schedules.create(
                template, new.cron, new.timezone, paused=new.paused, owner_id=owner
            )
            return made, work.schedules.next_run(made)

        created, next_run = self._in(workspace, create)
        self._record(
            "create_schedule", workspace, project=project_id, schedule=created.id
        )
        return _schedule(created, workspace, next_run)

    def update_schedule(
        self, schedule_id: int, changes: ScheduleChanges, version: int | None = None
    ) -> Schedule:
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("UpdateSchedule", schedule_id, project, workspace)
        edits = _schedule_edits(changes)
        target = changes.project_id
        if target is not None and target != project:
            # A move: the target project is the only one a request names, and it is checked as a create there.
            # A project of another workspace is not found, as one that does not exist: a move tells nothing of it.
            if self._project_workspace(target) != workspace:
                raise WorkNotFound(f"No project {target}")
            self._require(
                "CreateSchedule",
                lambda: self._new_schedule_name(target, workspace),
                f"No project {target}",
            )
        moved_to = target if target is not None and target != project else None
        owners = self._owners_in(workspace) if moved_to is not None else None

        async def change(work: WorkspaceWork) -> schedule_models.Schedule:
            if owners is not None and moved_to is not None:
                owner = (await work.schedules.schedule(schedule_id)).owner_id
                if owner is not None and not await owners.works_on(owner, moved_to):
                    raise WorkInvalid(
                        f"{owner} does not work on project {moved_to}: a schedule's runs make tasks that are its "
                        "owner's, so hand it over first to someone who uses Work and creates tasks there "
                        "(nexus:UseFeature, work:CreateTask)."
                    )
            return await work.schedules.edit(
                schedule_id, edits, version=version, project_id=project
            )

        updated = self._stored(
            lambda: self._schedule_in(workspace, project, schedule_id, change),
            lambda: self._schedule_version(workspace, schedule_id),
        )
        left: dict[str, Any] = (
            {"source": project} if updated.project_id != project else {}
        )
        self._record(
            "update_schedule",
            workspace,
            project=updated.project_id,
            schedule=schedule_id,
            **left,
        )
        return updated

    def pause_schedule(self, schedule_id: int) -> Schedule:
        return self._change_schedule(
            schedule_id, "pause_schedule", lambda work: work.schedules.pause
        )

    def resume_schedule(self, schedule_id: int) -> Schedule:
        return self._change_schedule(
            schedule_id, "resume_schedule", lambda work: work.schedules.resume
        )

    def run_schedule(self, schedule_id: int) -> Schedule:
        """Run now. A run the board refuses is recorded on the schedule (its last run) and in the history, then
        `WorkInvalid` says why."""
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("UpdateSchedule", schedule_id, project, workspace)
        refused: list[schedule_models.RunFailed] = []

        async def run(work: WorkspaceWork) -> schedule_models.Schedule:
            try:
                return await work.schedules.run_now(schedule_id, project_id=project)
            except schedule_models.RunFailed as failed:
                refused.append(failed)
                return await work.schedules.schedule(schedule_id)

        ran = self._schedule_in(workspace, project, schedule_id, run)
        if refused:
            self._record(
                "run_schedule",
                workspace,
                project=project,
                schedule=schedule_id,
                failed=str(refused[0]),
            )
            raise WorkInvalid(str(refused[0])) from refused[0]
        self._record("run_schedule", workspace, project=project, schedule=schedule_id)
        return ran

    def hand_over_schedule(self, schedule_id: int, owner_id: str) -> Schedule:
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("UpdateSchedule", schedule_id, project, workspace)
        owner_id = owner_id.strip()
        if not owner_id:
            raise WorkInvalid("Name the person to hand the schedule over to.")
        owners = self._owners_in(workspace)
        if owners is not None and not owners.works_on_now(owner_id, project):
            raise WorkInvalid(
                f"{owner_id} does not work on project {project}: a schedule's runs make tasks that are its owner's, "
                "so its owner needs to use Work and to create tasks there (nexus:UseFeature, work:CreateTask)."
            )
        handed = self._schedule_in(
            workspace,
            project,
            schedule_id,
            lambda work: work.schedules.hand_over(
                schedule_id, owner_id, project_id=project
            ),
        )
        self._record(
            "hand_over_schedule",
            workspace,
            project=project,
            schedule=schedule_id,
            owner=owner_id,
        )
        return handed

    def delete_schedule(self, schedule_id: int) -> None:
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("DeleteSchedule", schedule_id, project, workspace)

        async def delete(work: WorkspaceWork) -> None:
            await self._same_project(work, schedule_id, project)
            await work.schedules.delete(schedule_id, project_id=project)

        self._in(workspace, delete)
        self._record(
            "delete_schedule", workspace, project=project, schedule=schedule_id
        )

    def add_schedule_file(
        self, schedule_id: int, name: str, content_type: str, data: bytes
    ) -> ScheduleFile:
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("UpdateSchedule", schedule_id, project, workspace)

        async def add(work: WorkspaceWork) -> list[schedule_models.ScheduleFile]:
            await self._same_project(work, schedule_id, project)
            return await work.schedules.add_files(
                schedule_id,
                [board_models.FileUpload(name, content_type, data)],
                project_id=project,
            )

        [added] = self._in(workspace, add)
        self._record(
            "add_schedule_file",
            workspace,
            project=project,
            schedule=schedule_id,
            file=added.id,
        )
        return _schedule_file(added)

    def check_add_schedule_file(self, schedule_id: int) -> None:
        """Refuses as `add_schedule_file` does, before its bytes arrive: no such schedule (or one the caller may not
        see), or no `UpdateSchedule` on it."""
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("UpdateSchedule", schedule_id, project, workspace)

    def remove_schedule_file(self, schedule_id: int, file_id: int) -> ScheduleFile:
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("UpdateSchedule", schedule_id, project, workspace)

        async def remove(work: WorkspaceWork) -> schedule_models.ScheduleFile:
            await self._same_project(work, schedule_id, project)
            return await work.schedules.remove_file(
                schedule_id, file_id, project_id=project
            )

        removed = self._in(workspace, remove)
        self._record(
            "remove_schedule_file",
            workspace,
            project=project,
            schedule=schedule_id,
            file=file_id,
        )
        return _schedule_file(removed)

    def read_schedule_file(self, schedule_id: int, file_id: int) -> ScheduleFileContent:
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("GetSchedule", schedule_id, project, workspace)

        async def read(
            work: WorkspaceWork,
        ) -> tuple[schedule_models.ScheduleFile, bytes]:
            await self._same_project(work, schedule_id, project)
            return await work.schedules.read_file(
                schedule_id, file_id, project_id=project
            )

        found, data = self._in(workspace, read)
        return ScheduleFileContent(_schedule_file(found), data)

    def preview_schedule(
        self,
        workspace_id: str,
        cron: str,
        timezone: str,
        count: int = 3,
        project_id: int | None = None,
    ) -> list[datetime]:
        """`ListSchedules` on `.../work:project/P/work:schedule/-` with `project_id` (a project of the workspace),
        else on `.../nexus:workspace/W/work:schedule/-`."""
        if project_id is not None:
            if self._project_workspace(project_id) != workspace_id:
                raise WorkNotFound(f"No project {project_id}")
            self._require(
                "ListSchedules",
                lambda: self._new_schedule_name(project_id, workspace_id),
                f"No project {project_id}",
            )
        else:
            self._require(
                "ListSchedules",
                lambda: resource_name(
                    SERVICE,
                    SCHEDULE,
                    NEW_ID,
                    container=self._workspace_name(workspace_id),
                ),
                f"No workspace {workspace_id}",
            )
        if not 1 <= count <= MAX_PREVIEW:
            raise WorkInvalid(f"A preview gives 1 to {MAX_PREVIEW} due times.")

        async def preview(work: WorkspaceWork) -> list[datetime]:
            return work.schedules.preview(cron, timezone, count)

        return self._in(workspace_id, preview)

    def _change_schedule(
        self,
        schedule_id: int,
        action: str,
        change: Callable[
            [WorkspaceWork], Callable[..., Awaitable[schedule_models.Schedule]]
        ],
    ) -> Schedule:
        """Pause or resume: `UpdateSchedule` on the stored schedule's project, which the domain checks again while it
        holds the schedules' changes."""
        project, workspace = self._schedule_place(schedule_id)
        self._require_schedule("UpdateSchedule", schedule_id, project, workspace)
        changed = self._schedule_in(
            workspace,
            project,
            schedule_id,
            lambda work: change(work)(schedule_id, project_id=project),
        )
        self._record(action, workspace, project=project, schedule=schedule_id)
        return changed

    def _schedule_in(
        self,
        workspace: str,
        project: int,
        schedule_id: int,
        operation: Callable[[WorkspaceWork], Awaitable[schedule_models.Schedule]],
    ) -> Schedule:
        """`operation` on the schedule, in the same host operation as the check that it is still in the project its
        IAM check named; the schedule it gives, with its next run."""

        async def run(
            work: WorkspaceWork,
        ) -> tuple[schedule_models.Schedule, datetime | None]:
            await self._same_project(work, schedule_id, project)
            done = await operation(work)
            return done, work.schedules.next_run(done)

        done, next_run = self._in(workspace, run)
        return _schedule(done, workspace, next_run)

    @staticmethod
    async def _same_project(
        work: WorkspaceWork, schedule_id: int, project: int
    ) -> None:
        """WorkConflict, with the stored version, for a schedule moved to another project since its IAM check: the
        caller tries again. Only a first look: a move can still save before the operation takes its lock, so each
        domain operation checks the project again under it (`project_id=`)."""
        stored = await work.schedules.schedule(schedule_id)
        if stored.template.project_id != project:
            raise WorkConflict(
                f"Schedule {schedule_id} moved to another project meanwhile: try again.",
                version=stored.version,
            )

    def _schedule_place(self, schedule_id: int) -> tuple[int, str]:
        """The stored schedule's project and that project's workspace, from any workspace: what its IAM check is on.
        WorkNotFound for no schedule."""

        async def place() -> tuple[int | None, str | None]:
            project = await self.host.schedule_project(schedule_id)
            if project is None:
                return None, None
            return project, await self.host.project_workspace(project)

        project, workspace = self._run(place)
        if project is None or workspace is None:
            raise WorkNotFound(f"No schedule {schedule_id}")
        return project, workspace

    def _schedule_version(self, workspace: str, schedule_id: int) -> int:
        return self._in(
            workspace, lambda work: work.schedules.schedule(schedule_id)
        ).version

    # The host

    def _run(self, operation: Callable[[], Awaitable[T]]) -> T:
        """Runs it on the host, with the domains' errors as the service's."""
        try:
            return self.host.run(operation)
        except (WorkError, IAMError):
            raise
        except schedule_models.ScheduleBusy as busy:
            raise WorkBusy(str(busy), task_id=busy.task_id) from busy
        except LookupError as missing:
            raise WorkNotFound(str(missing)) from missing
        except _CONFLICTS as changed:
            raise WorkConflict(str(changed)) from changed
        except _UNAVAILABLE as unavailable:
            raise WorkUnavailable(str(unavailable)) from unavailable
        except _INVALID as refused:
            raise WorkInvalid(
                str(refused), element=getattr(refused, "element", None)
            ) from refused

    def _in(
        self, workspace: str, operation: Callable[[WorkspaceWork], Awaitable[T]]
    ) -> T:
        async def run() -> T:
            return await operation(await self.host.workspace(workspace))

        return self._run(run)

    async def _projects_of(self, workspace: str) -> list[project_models.Project]:
        return await (await self.host.workspace(workspace)).projects.projects()

    async def _protection(self, workspace: str) -> dict[int, ProjectProtection]:
        """By project of the workspace that names a repository, whether the forge protects the branches it lands on."""
        branches = (await self.host.workspace(workspace)).branches
        return await branches.states() if branches is not None else {}

    def _project_workspace(self, project_id: int) -> str:
        workspace = self._run(lambda: self.host.project_workspace(project_id))
        if workspace is None:
            raise WorkNotFound(f"No project {project_id}")
        return workspace

    def _shown(self, task: board_models.Task, workspace: str) -> Task:
        """The task as the service gives it. When its project can't be read, it does not say whether it lands: a write
        that was done is never an error for that."""
        lands: bool | None = None
        with contextlib.suppress(Exception):
            project = self._in(
                workspace, lambda work: work.projects.project(task.project_id)
            )
            lands = _says_it_lands(task, {project.id: project})
        return _task(task, workspace, lands)

    def _task_place(self, task_id: int) -> tuple[board_models.Task, str]:
        """The task's stored card and its project's workspace."""

        async def place() -> tuple[board_models.Task | None, str | None]:
            card = await self.host.task(task_id)
            if card is None:
                return None, None
            return card, await self.host.project_workspace(card.project_id)

        card, workspace = self._run(place)
        if card is None or workspace is None:
            raise WorkNotFound(f"No task #{task_id}")
        return card, workspace

    def _stored(self, change: Callable[[], T], version: Callable[[], int]) -> T:
        """`change`; a `WorkConflict` it raises says the version stored now, read after it (`version`), when it
        can be read."""
        try:
            return change()
        except WorkConflict as changed:
            if changed.version is None:
                # The conflict stands whatever the read gives: the call did nothing.
                with contextlib.suppress(Exception):
                    changed.version = version()
            raise

    def _task_version(self, task_id: int) -> int:
        card = self._run(lambda: self.host.task(task_id))
        if card is None:
            raise WorkNotFound(f"No task #{task_id}")
        return card.version

    def _workflow_version(self, workspace_id: str, workflow_id: int) -> int:
        return self._in(
            workspace_id, lambda work: work.workflows.workflow(workflow_id)
        ).version

    # IAM

    def _iam(self) -> IIAMService | None:
        return self._guard.iam

    def _workspace_name(self, workspace_id: str) -> str:
        """The workspace's IAM container. WorkNotFound for one IAM does not know."""
        iam = self._iam()
        if iam is None:
            return container_name(WORKSPACE_SERVICE, WORKSPACE_TYPE, workspace_id)
        found = iam.container(WORKSPACE_SERVICE, WORKSPACE_TYPE, workspace_id)
        if found is None:
            raise WorkNotFound(f"No workspace {workspace_id}")
        return found

    def organisation_of(self, workspace_id: str) -> str:
        """The organisation of a workspace, from its IAM container's path; the workspace itself for one in none."""
        iam = self._iam()
        found = (
            iam.container(WORKSPACE_SERVICE, WORKSPACE_TYPE, workspace_id)
            if iam is not None
            else None
        )
        for step in parse_container(found) if found else ():
            if (step.service, step.type) == ORGANISATION_STEP:
                return step.value
        return workspace_id

    def _project_name(self, project_id: int, workspace_id: str) -> str:
        iam = self._iam()
        found = (
            iam.container(SERVICE, PROJECT, str(project_id))
            if iam is not None
            else None
        )
        return found or container_name(
            SERVICE, PROJECT, str(project_id), parent=self._workspace_name(workspace_id)
        )

    def _task_name(self, task_id: int, project_id: int, workspace_id: str) -> str:
        return resource_name(
            SERVICE,
            TASK,
            str(task_id),
            container=self._project_name(project_id, workspace_id),
        )

    def _workflow_name(self, workflow_id: int, workspace_id: str) -> str:
        return resource_name(
            SERVICE,
            WORKFLOW,
            str(workflow_id),
            container=self._workspace_name(workspace_id),
        )

    def _schedule_name(
        self, schedule_id: int, project_id: int, workspace_id: str
    ) -> str:
        return resource_name(
            SERVICE,
            SCHEDULE,
            str(schedule_id),
            container=self._project_name(project_id, workspace_id),
        )

    def _new_schedule_name(self, project_id: int, workspace_id: str) -> str:
        return resource_name(
            SERVICE,
            SCHEDULE,
            NEW_ID,
            container=self._project_name(project_id, workspace_id),
        )

    def _require_schedule(
        self, action: str, schedule_id: int, project_id: int, workspace: str
    ) -> None:
        self._require(
            action,
            lambda: self._schedule_name(schedule_id, project_id, workspace),
            f"No schedule {schedule_id}",
        )

    def _require(self, action: str, name: Callable[[], str], missing: str) -> None:
        iam = self._iam()
        if iam is None:
            return
        iam.require(
            self._guard.action(action), name(), not_found=lambda: WorkNotFound(missing)
        )

    def _require_task(
        self, action: str, card: board_models.Task, workspace: str
    ) -> None:
        self._require(
            action,
            lambda: self._task_name(card.id, card.project_id, workspace),
            f"No task #{card.id}",
        )

    def _require_workflow(
        self, action: str, workspace_id: str, workflow_id: int
    ) -> None:
        self._require(
            action,
            lambda: self._workflow_name(workflow_id, workspace_id),
            f"No workflow {workflow_id}",
        )

    def _allowed(self, action: str, name: Callable[[], str]) -> bool:
        iam = self._iam()
        if iam is None:
            return True
        return iam.authorize(self._guard.action(action), name()).allowed

    def _filter(
        self, action: str, items: Sequence[T], name: Callable[[T], str]
    ) -> list[T]:
        iam = self._iam()
        if iam is None or not items:
            return list(items)
        names = [name(item) for item in items]
        allowed = set(iam.filter(self._guard.action(action), names).allowed)
        return [item for item, n in zip(items, names) if n in allowed]

    def _link(
        self, view: board_models.LinkView, places: dict[int | None, str | None]
    ) -> Link:
        workspace = places.get(view.project_id)
        visible = (
            view.project_id is not None
            and workspace is not None
            and self._allowed(
                "GetTask",
                lambda: self._task_name(view.other_id, view.project_id or 0, workspace),
            )
        )
        return (
            _link(view)
            if visible
            else Link(view.other_id, view.kind.value, view.landed)
        )

    def _record(
        self, action: str, workspace: str, *, approves: bool = False, **attributes: Any
    ) -> None:
        """The history and the audit events of an operation done. `approves`: it took the task over a gate that needs
        `work:ApproveStage`, which is recorded with it."""
        self._remember(action, workspace, **attributes)
        self._audit(
            action, {"workspace": workspace, **attributes, "approves": approves}
        )

    def _remember(self, action: str, workspace: str, **attributes: Any) -> None:
        """The history alone, for an operation whose event is another one's, or none."""
        if self._history is not None:
            self._history.record(action, {"workspace": workspace, **attributes})

    def _audit_run(self, operation: str, ids: dict[str, Any]) -> None:
        """The audit event of what took place on a run (`RunService`), named after the work agent whose call caused it:
        `coordinator_<operation>` with the coordinator's key or its thread, `master_<operation>`."""
        try:
            name = iam_agent_accounts.principal_name(
                current_call_context().principal, self._iam()
            )
        except Exception:  # noqa: BLE001 - a name that can't be read names no agent
            name = None
        account = iam_agent_accounts.parse_account(name)
        if account is not None:
            form = "master" if account.form == "master" else "coordinator"
            named = {"coordinator": "coordinator", "thread": "thread"}.get(account.form)
            operation = f"{form}_{operation}"
            if named is not None:
                ids = {**ids, named: account.key}
        self._audit(operation, ids)

    def _audit(self, operation: str, attributes: dict[str, Any]) -> None:
        """The audit event of `operation` (`WorkEventOntology`): the ids of `attributes` only. Never raised: the
        operation is done."""
        try:
            if self.services_wired and self.services.events_available():
                for event in work_events(operation, attributes, call_subject()):
                    self.services.events.emit(event)
        except Exception as exc:  # noqa: BLE001 - an audit never undoes the operation
            log.warning(
                "work: the audit event of %s failed (%s)", operation, type(exc).__name__
            )


# An agent session's id, as the `agent_session` service makes them.
_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
# The operations of `AgentTaskOps` that a run's agent calls (`agent_task`), with the owner's action each one needs on
# the task: `workflow` with a name changes it (`UpdateTask`), `split` also needs `UpdateTask` on its own task.
AGENT_TASK_ACTIONS: dict[str, str] = {
    "show": "GetTask",
    "family": "GetTask",
    "files": "GetTask",
    "file": "GetTask",
    "workflow": "GetTask",
    "note": "AddNote",
    "note_to": "AddNote",
    "note_at": "AddNote",
    "describe": "UpdateTask",
    "summary": "UpdateTask",
    "move": "MoveTask",
    "approve": "MoveTask",
    "upload_start": "AddFile",
    "upload_chunk": "AddFile",
    "upload_finish": "AddFile",
    "create_task": "CreateTask",
    "add_subtask": "CreateTask",
    "split": "CreateTask",
}
# What only reads (no record): `workflow` without a name too.
AGENT_TASK_READS = frozenset({"show", "family", "files", "file"})
# What stages an upload, not recorded: its `upload_finish` attaches the files.
AGENT_TASK_STAGED = frozenset({"upload_start", "upload_chunk"})
# The operations of `AgentTaskOps` that agents do not get here: landing, and the project's secrets.
AGENT_TASK_REFUSED = frozenset({"land", "secrets", "secret_values"})
NO_LINKED_TASK = "No task is linked to this agent."
# How long an agent's first call waits for its run to link its session, and the pause before it reads the link again:
# the first one, doubled each time up to the longest.
LINK_SECONDS = 10.0
LINK_POLL_SECONDS = 0.1
LINK_POLL_MAX_SECONDS = 2.0
# How often an agent's move is made again when it would land the task in another place than the one just checked.
LANDING_CHECKS = 3
USE_FEATURE = "nexus:UseFeature"
WORK_FEATURE = "work"
WORK_FEATURE_NOT_USABLE = "You may not use Work in this workspace"


# Where a task lands: its repository, and its pull request there (`landing_rules.lands_on_entering`).
_LandsIn: TypeAlias = tuple[str | None, int | None]


class _Lands(Exception):
    """An agent's move, or a run start, would land its task in `place`, and nobody checked yet that its person may:
    nothing changed."""

    def __init__(self, place: _LandsIn) -> None:
        super().__init__(place)
        self.place = place


def _agent_ops_of(work: WorkspaceWork) -> AgentTaskOps:
    if work.agent_ops is None:
        raise WorkUnavailable("This work service runs no operations of agents.")
    return work.agent_ops


def _past_the_key() -> contextlib.AbstractContextManager[Any]:
    """The call's own principal and person, without the narrowing of the token that made the call. Its audience stays:
    an agent's call is never its person's own, in person, so it opens none of their logins by itself (`Runs.follows`
    says which one it may use)."""
    return use_call_context(
        dataclasses.replace(
            current_call_context(),
            token_id=None,
            token_issued_at=None,
            scope=None,
            delegated_token=None,
        )
    )


def _agent_task_targets(
    op: str, args: dict[str, Any], done: dict[str, Any]
) -> dict[str, Any]:
    """What an agent's change reached besides its own task, for its record: the target of `note_to`, the task or the
    proposal `create_task` made, the subtask `add_subtask` added, the subtasks `split` added."""
    if op == "note_to":
        return {"target": done.get("id")}
    if op == "create_task":
        made: dict[str, Any] = {}
        if isinstance(done.get("task"), dict):
            made["made"] = [done["task"].get("id")]
        if isinstance(done.get("proposal"), dict):
            made["proposal"] = done["proposal"].get("id")
        return made
    if op == "add_subtask" and isinstance(done.get("subtask"), dict):
        return {"made": [done["subtask"].get("id")]}
    if op == "split":
        kept = {t.get("id") for t in done.get("kept", ()) if isinstance(t, dict)}
        subtasks = [
            t.get("id") for t in done.get("subtasks", ()) if isinstance(t, dict)
        ]
        return {"made": [t for t in subtasks if t not in kept]}
    return {}


def _usable_by(
    secrets: Any, person: str, container: str | None, keys: Sequence[str]
) -> set[str]:
    """The keys of these that `person` may `Use` in `container`, checked for them as their sandbox's delivery checks it
    (the engine, on their behalf). No value is read."""
    context = dataclasses.replace(
        current_call_context(),
        principal=service_account("engine"),
        on_behalf_of=user(person),
        container=container,
        audience=None,
        token_id=None,
        token_issued_at=None,
        scope=None,
        delegated_token=None,
    )
    with use_call_context(context):
        return set(secrets.usable(list(keys)))


def _project_container(container: Any) -> tuple[str, int] | None:
    """The `work:project` container that is `container` or holds it, the nearest one, with its id; None for a
    container in no project and for a name that does not parse."""
    if not isinstance(container, str) or not container or container == PLATFORM:
        return None
    try:
        path = [container, *ancestors(container)]
        for name in path:
            if name == PLATFORM:
                return None
            last = parse_container(name)[-1]
            if (last.service, last.type) == (SERVICE, PROJECT):
                return (name, int(last.value)) if last.value.isdigit() else None
    except ValueError:
        return None
    return None


def _session_id(session_id: str) -> None:
    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
        raise WorkInvalid("An agent session's id is 1 to 128 letters, digits, _ and -.")


def _plain_json(value: dict[str, Any]) -> dict[str, Any]:
    """A tool's answer as JSON values only (what the NATS adapter and the MCP route send): a value of another type,
    such as a time, as its text."""
    plain: dict[str, Any] = json.loads(json.dumps(value, default=str))
    return plain


class _NeedsApproval(Exception):
    """A start, or a create, that approves a stage, by a caller without `ApproveStage`."""


def _actor() -> Actor | None:
    context = current_call_context()
    subject = call_subject(context)
    if subject is None:
        return None
    principal = context.user or context.principal
    return Actor(subject, principal.name or subject)


def _column_of(workflow: board_models.Workflow, agent: str) -> str | None:
    """The column whose agents include `agent`, by id."""
    return next(
        (
            column.id
            for column in workflow.columns
            if any(a.id == agent for a in column.agents)
        ),
        None,
    )


# Models


def _project(
    project: project_models.Project, protection: ProjectProtection | None = None
) -> Project:
    """`protection`: None after a write: the forge is asked in the background, so nothing is known of it yet."""
    protection = protection or ProjectProtection()
    return Project(
        project.id,
        project.workspace,
        project.name,
        project.instructions,
        project.setup,
        project.use_workspace,
        project.use_organisation,
        project.workflow_id,
        project.pull_requests,
        project.issues,
        project.default_branch,
        project.version,
        project.repository,
        protection.problem,
        protection.protected,
    )


def _closing(work: WorkspaceWork) -> Closing:
    assert work.closing is not None  # `compose` makes it
    return work.closing


def _served(found: T | None) -> T:
    """The landing's domain of a workspace; `WorkInvalid` when this engine lands nothing (no `source_control`)."""
    if found is None:
        raise WorkInvalid(
            "Tasks don't land here: the engine has no source_control service."
        )
    return found


def _landing(landing: run_models.TaskLanding) -> Landing:
    return Landing(
        landing.task_id,
        landing.status.value,
        landing.branch,
        landing.started_at,
        base=landing.base,
        commit=landing.commit,
        error=landing.error,
        ended_at=landing.ended_at,
        git_refused=landing.git_refused,
        pull_request=landing.pull_request,
        pull_number=landing.pull_number,
        waiting=landing.waiting,
        branch_note=landing.branch_note,
        version=landing.version,
        nothing=landing.nothing,
    )


def _pull_request(record: run_models.PullRequestRecord) -> PullRequest:
    return PullRequest(
        record.task_id,
        number=record.number,
        url=record.url,
        state=record.state.value if record.state is not None else None,
        repository=record.forge.repository if record.forge is not None else None,
        head=record.head,
        base=record.base,
        head_commit=record.head_commit,
        mergeable=record.mergeable,
        checks=tuple(
            PullRequestCheck(check.name, check.state.value, check.link)
            for check in record.checks
        ),
        reason=record.reason,
        failed=record.failed,
        read_at=record.read_at,
        updated_at=record.updated_at,
        held_reason=record.held_reason,
        version=record.version,
    )


def _task(task: board_models.Task, workspace: str, lands: bool | None) -> Task:
    return Task(
        id=task.id,
        project_id=task.project_id,
        workspace_id=workspace,
        title=task.title,
        description=task.description,
        stage=task.stage,
        rank=task.rank,
        created_at=task.created_at,
        updated_at=task.updated_at,
        workflow_id=task.workflow_id,
        parent_id=task.parent_id,
        subtask_ids=tuple(task.subtask_ids),
        agents=tuple(agent.session_id for agent in task.agents),
        archived_at=task.archived_at,
        owner_id=task.owner_id,
        summary=task.summary,
        links=tuple(task.links),
        idempotency_key=task.idempotency_key,
        version=task.version,
        edits=dict(task.edits),
        lands=lands,
    )


def _note(note: board_models.TaskNote) -> Note:
    return Note(
        note.id,
        note.task_id,
        note.author,
        str(note.kind),
        note.body,
        note.created_at,
        note.by.id if note.by else None,
        note.by.name if note.by else None,
        tuple(
            LineComment(
                c.path, c.line, c.commit, c.text, c.body, c.side.value, c.end_line
            )
            for c in note.comments
        ),
    )


def _round(
    found: board_models.Round, note: board_models.TaskNote | None
) -> ReviewRound:
    return ReviewRound(
        found.number,
        found.task_id,
        found.author,
        found.at,
        found.source,
        found.target,
        found.by.id if found.by else None,
        found.by.name if found.by else None,
        found.head,
        _note(note) if note is not None else None,
    )


def _file(found: board_models.TaskFile) -> File:
    return File(
        found.id,
        found.task_id,
        found.name,
        found.content_type,
        found.size,
        found.sha256,
        found.added_at,
        found.added_by,
    )


def _link(view: board_models.LinkView) -> Link:
    return Link(view.other_id, view.kind.value, view.landed, view.title, view.project)


def _event(event: board_models.TaskEvent) -> Event:
    return Event(
        event.id,
        event.task_id,
        str(event.kind),
        event.author,
        event.at,
        event.by.id if event.by else None,
        event.by.name if event.by else None,
        event.source,
        event.target,
        event.field,
    )


def _state(
    task: board_models.Task,
    held: str | None,
    after: board_models.AfterState | None,
    runs: Sequence[run_models.Run],
) -> TaskState:
    """A card's state: `runs` are the task's sessions, newest first; the card keeps the newest of each agent in the
    column it is in. A run that a move starts is written with the move, before the card records when the task entered
    the column: no time sorts it from a run of an earlier stay there."""
    newest: dict[str, run_models.Run] = {}
    for run in runs:
        if run.column == task.stage:
            newest.setdefault(run.agent, run)
    links = after.links if after is not None else ()
    hold = after.hold if after is not None else None
    return TaskState(
        task.id,
        held,
        tuple(sorted(link.other_id for link in links if not link.landed)),
        str(hold.kind.value) if hold is not None else None,
        tuple(_run(run) for run in newest.values()),
    )


def _kept(kept: ClosingKept) -> KeptSandbox:
    return KeptSandbox(
        kept.run.id,
        kept.run.agent,
        why=kept.why.value if kept.why is not None else None,
        left=kept.left,
        taking=kept.taking,
        refused=kept.refused,
        only_copy=kept.only_copy,
    )


def _run(run: run_models.Run) -> Run:
    return Run(
        run.id,
        run.task_id,
        run.agent,
        run.column,
        str(run.shown),
        run.started_at,
        run.session_id,
        run.ended_at,
        run.error,
        run.asked_at,
        run.ahead,
    )


def _workflow(workflow: workflow_models.Workflow, workspace: str) -> WorkflowModel:
    return WorkflowModel(
        workflow.id,
        workspace,
        workflow.name,
        workflow.default,
        encode(workflow),
        workflow.owner_id,
        workflow.version,
    )


def _start_choice(
    choice: ScheduleChoice | None,
) -> schedule_models.StartChoice | None:
    if choice is None:
        return None
    return schedule_models.StartChoice(choice.provider, choice.model, choice.effort)


def _schedule_edits(changes: ScheduleChanges) -> dict[str, Any]:
    """The domain's edit: each field the change names, and None for each it clears. The project of a move is a template
    field (`project_id`)."""
    if unknown := sorted(set(changes.clear) - CLEARABLE_SCHEDULE_FIELDS):
        raise WorkInvalid(
            f"{', '.join(unknown)} can't be cleared: only "
            f"{', '.join(sorted(CLEARABLE_SCHEDULE_FIELDS))} can."
        )
    edits: dict[str, Any] = {}
    for name in (
        "title",
        "description",
        "cron",
        "timezone",
        "project_id",
        "workflow_id",
        "stage",
        "target",
        "lands",
        "new_branch",
        "new_from",
    ):
        if (value := getattr(changes, name)) is not None:
            edits[name] = value
    if changes.links is not None:
        edits["links"] = tuple(changes.links)
    if changes.choice is not None:
        edits["choice"] = _start_choice(changes.choice)
    for name in changes.clear:
        if name in edits:
            raise WorkInvalid(f"{name} is both changed and cleared: choose one.")
        edits[name] = None
    return edits


def _schedule_file(found: schedule_models.ScheduleFile) -> ScheduleFile:
    return ScheduleFile(
        found.id,
        found.schedule_id,
        found.name,
        found.content_type,
        found.size,
        found.sha256,
        found.added_at,
    )


def _schedule(
    schedule: schedule_models.Schedule, workspace: str, next_run: datetime | None
) -> Schedule:
    template = schedule.template
    choice = template.choice
    last = schedule.last_run
    return Schedule(
        id=schedule.id,
        project_id=template.project_id,
        workspace_id=workspace,
        title=template.title,
        cron=schedule.cron,
        timezone=schedule.timezone,
        created_at=schedule.created_at,
        updated_at=schedule.updated_at,
        description=template.description,
        workflow_id=template.workflow_id,
        stage=template.stage,
        links=tuple(template.links),
        target=template.target,
        lands=template.lands,
        new_branch=template.new_branch,
        new_from=template.new_from,
        choice=None
        if choice is None
        else ScheduleChoice(choice.provider, choice.model, choice.effort),
        paused=schedule.paused,
        paused_reason=schedule.paused_reason,
        owner_id=schedule.owner_id,
        next_run=next_run,
        last_run=None
        if last is None
        else ScheduleRun(last.due, last.at, last.outcome, last.task_id),
        latest_task=schedule.latest_task,
        files=tuple(_schedule_file(f) for f in schedule.files),
        version=schedule.version,
    )


def forge_username(name: str, email: str) -> str:
    """A person's forge user name, as the web app makes it: their name, else their email's local part, in the letters
    a forge takes."""

    def slug(raw: str) -> str:
        return (
            re.sub(r"[^a-z0-9._-]+", "-", raw.strip().lower())
            .strip("-._")[:39]
            .strip("-._")
        )

    return slug(name) or slug(email.split("@", 1)[0]) or "abi-user"
