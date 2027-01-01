"""One organisation's coordinators, waits routing and Masters, composed on the work service's `WorkStore` beside the
per-workspace composition (`composition.py`).

`compose_organisation` builds `OrganisationWork`: every person's chain of coordinators (`Coordinators`), routing of
the waits to them (`WaitRouting`), their threads, requests, proposals, quiet projects, thread news, conversations and
ops, the organisation's `MasterAgent` (the Masters' agent sessions) and `Master` (their requests). Its ports read the
boards of the organisation's workspaces (`organisation_adapters.py`), and its agents act through `OrganisationBinding`:
the agents' sessions, accounts, offers, approvers, secrets and the work API in process. The host adopts it before it
serves, runs its loops on the host's loop, gives it the reports of its agent sessions, and drops it when it is fenced
or stops (`host.py`).

The waits are the platform's (`Waits`, one per host: the wait history is platform-wide): the host routes each open
wait to the organisation of its workspace (`route`), and gives each organisation its own open waits (`waits_changed`).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.work.approvers import RequestApprovers
from naas_abi_core.services.work.coordinators.adapters.primary.board_hand_overs import (
    BoardHandOvers,
)
from naas_abi_core.services.work.coordinators.adapters.primary.board_task_proposals import (
    BoardTaskProposals,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.agent_coordinator_masters import (
    AgentCoordinatorMasters,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.catalog_coordinator_places import (
    CatalogCoordinatorPlaces,
    CatalogWorkspace,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_conversation_log import (
    DocumentConversationLog,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_reasons import (
    DocumentCoordinatorReasons,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_requests import (
    DocumentCoordinatorRequests,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_sessions import (
    DocumentCoordinatorSessions,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_settings import (
    DocumentCoordinatorSettings,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_threads import (
    DocumentCoordinatorThreads,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_proposal_store import (
    DocumentProposalStore,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_routed_waits import (
    DocumentRoutedWaits,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_task_marks import (
    DocumentTaskMarks,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.log_open_items import (
    LogOpenItems,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.route_coordinator_board import (
    RouteCoordinatorBoard,
)
from naas_abi_core.services.work.coordinators.domain.conversations import (
    Conversations,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import (
    Coordinators,
)
from naas_abi_core.services.work.coordinators.domain.masters import Masters
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    CoordinatorKey,
    CoordinatorSession,
    Kind,
    PersonsRightLost,
    Recipe,
)
from naas_abi_core.services.work.coordinators.domain.news import ThreadNews
from naas_abi_core.services.work.coordinators.domain.ops import CoordinatorOps
from naas_abi_core.services.work.coordinators.domain.proposals import Proposals
from naas_abi_core.services.work.coordinators.domain.quiet import QuietProjects
from naas_abi_core.services.work.coordinators.domain.requests import Requests
from naas_abi_core.services.work.coordinators.domain.routing import WaitRouting
from naas_abi_core.services.work.coordinators.domain.secret_ops import (
    CoordinatorSecretOps,
)
from naas_abi_core.services.work.coordinators.domain.threads import Threads
from naas_abi_core.services.work.coordinators.ports import (
    ActionRights,
    CoordinatorLauncher,
    CoordinatorModels,
)
from naas_abi_core.services.work.coordinators.secret_ports import (
    CoordinatorSecretRights,
    CoordinatorSecrets,
)
from naas_abi_core.services.work.host.agent_accounts import AgentAccounts
from naas_abi_core.services.work.host.agent_acting import AgentActing
from naas_abi_core.services.work.host.composition import WorkspaceWork
from naas_abi_core.services.work.host.needs_you_places import CatalogItemPlaces
from naas_abi_core.services.work.host.organisation_adapters import (
    AgentSessionsBinding,
    CheckedTaskAgents,
    OrganisationProjects,
    OrganisationProposalTasks,
    OrganisationQuietTasks,
    OrganisationRequestTasks,
    OrganisationStageGates,
    OrganisationTaskAgents,
    OrganisationTaskProgress,
    Scope,
)
from naas_abi_core.services.work.master.adapters.secondary.conversations_master_coordinators import (
    ConversationsMasterCoordinators,
)
from naas_abi_core.services.work.master.adapters.secondary.coordinator_master_events import (
    CoordinatorMasterEvents,
)
from naas_abi_core.services.work.master.adapters.secondary.document_master_sessions import (
    DocumentMasterSessions,
)
from naas_abi_core.services.work.master.adapters.secondary.document_master_settings import (
    DocumentMasterSettings,
)
from naas_abi_core.services.work.master.adapters.secondary.document_request_log import (
    DocumentRequestLog,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_git import (
    InMemoryMasterGit,
)
from naas_abi_core.services.work.master.adapters.secondary.route_master_board import (
    RouteMasterBoard,
)
from naas_abi_core.services.work.master.adapters.secondary.runs_master_projects import (
    RunsMasterProjects,
)
from naas_abi_core.services.work.master.domain.agent import MasterAgent
from naas_abi_core.services.work.master.domain.master import Master
from naas_abi_core.services.work.master.domain.models import MasterKey, MasterRequest
from naas_abi_core.services.work.master.ports import (
    AgentLauncher,
    ApiDispatcher,
    MasterGit,
    MasterModels,
)
from naas_abi_core.services.work.needs_you.adapters.secondary.document_needs_you_store import (
    DocumentNeedsYouStore,
)
from naas_abi_core.services.work.needs_you.adapters.secondary.notification_service_notifications import (
    NotificationServiceNotifications,
)
from naas_abi_core.services.work.needs_you.domain.items import NeedsYou
from naas_abi_core.services.work.needs_you.ports import Notifications
from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
    RefusingRuns,
)
from naas_abi_core.services.work.runs.domain.models import SessionState
from naas_abi_core.services.work.store.documents import WorkStore
from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    agent_fact,
)
from naas_abi_core.services.work.waits.domain.models import AgentFact, Route, Wait
from naas_abi_core.services.work.WorkPorts import History

log = logging.getLogger(__name__)

NOT_ACTING = "It stopped: {why}."
NOT_A_MEMBER = "its person no longer has a role in the organisation"
COORDINATOR_HALTED = "its coordinator stopped: {why}"
COORDINATOR_NOT_ACTING = "its coordinator may no longer act for its person: {why}"
ROLE_UNREAD = "its person's role in the organisation could not be read at {checks} rights checks in a row"
# The rights checks in a row whose read of a person's role fails before their live Masters stop: a lasting failure (a
# principal deleted) never keeps a Master live on the person's login.
ROLE_UNREAD_CHECKS = 3


@dataclass(frozen=True)
class OrganisationTimings:
    """How often the organisation's domains look again, in seconds: the domains' own defaults unless a test sets
    them shorter."""

    coordinators_every: float = 30.0
    coordinators_settle: float = 60.0
    routing_settle: float = 45.0
    requests_every: float = 30.0
    proposals_every: float = 30.0
    masters_every: float = 30.0
    expire_every: float = 60.0
    rights_every: float = 60.0
    needs_you_every: float = 30.0


@dataclass
class OrganisationContext:
    """What a binding's factories read of one organisation's composition."""

    organisation: str
    scope: Scope
    acting: AgentActing
    workspaces: Callable[[], Awaitable[list[str]]]
    home: Callable[[], Awaitable[tuple[str, int] | None]]
    # Set once built: the factories that need them read them later, never while composing.
    coordinators: Coordinators | None = None
    master_agent: MasterAgent | None = None
    routing: WaitRouting | None = None
    # The organisation's open waits (`OrganisationWork.open_waits`): none until it is built.
    open_waits: Callable[[], list[Wait]] = list


# Why a coordinator may not act for its person, None while it may: a `PersonsRightLost` when only their right is lost.
Rights = Callable[[CoordinatorKey], Awaitable[str | None]]
# Whether a person has a role in the organisation (workspace None), or in a workspace of it or org-wide.
Member = Callable[[str, str | None], bool]


@dataclass(frozen=True)
class OrganisationBinding:
    """What the host binds to each organisation's coordinators and Masters: factories called with the organisation's
    context once per composition, and what they share.

    `coordinator_launcher` and `agent_launcher`: the agents' sessions (`ActingCoordinatorLauncher`,
    `ActingAgentLauncher` on `AgentSessionAgents`). `task_sessions`: the run sessions the coordinators read and
    answer. `accounts`: the agents' accounts (None: see `act_as_engine`). `act_as_engine`, without accounts: True
    when there is no IAM (a call acts as the engine for its person), False when the IAM is not in this engine (no
    account can act: each call is refused, `NotActing`, saying why).
    `project_container(project_id)` and `organisation_container(org)`: IAM's containers, for the agents' reach.
    `rights(ctx)`: why a coordinator may no longer act for its person, None while it may (None: never asked). A
    `PersonsRightLost` says that the person's right alone is lost: the coordinator works again when it is back.
    `person_rights(ctx)`: the same for its person alone (a role where it is, the right to have it), whatever its
    account's state: asked at an approval, where the steps run as the approver, and for a coordinator switched off
    with open requests (None: never asked). Each raises on a read error, which decides nothing.
    `notifications`: the people's "Needs you" inbox (the notification service; None: no item is sent).
    `workspace_container(workspace_id)`: IAM's container of a workspace, for an item that names no project.
    `master_git`: where the Masters run git (`SandboxMasterGit` on the agent sessions' sandboxes; in memory when
    none is given). `action_rights`: a coordinator's own writes checked as its person's own action
    (`IamActionRights`; None: no IAM here, nothing to check)."""

    coordinator_launcher: Callable[[OrganisationContext], CoordinatorLauncher]
    agent_launcher: Callable[[OrganisationContext], AgentLauncher]
    coordinator_models: Callable[[OrganisationContext], CoordinatorModels]
    master_models: Callable[[OrganisationContext], MasterModels]
    api: Callable[[OrganisationContext], ApiDispatcher]
    secrets: Callable[[OrganisationContext], CoordinatorSecrets]
    secret_rights: Callable[[OrganisationContext], CoordinatorSecretRights]
    approvers: Callable[[OrganisationContext], RequestApprovers | None] = lambda ctx: (
        None
    )
    task_sessions: AgentSessionsBinding = field(
        default_factory=lambda: AgentSessionsBinding(RefusingRuns())
    )
    rights: Callable[[OrganisationContext], Rights | None] = lambda ctx: None
    person_rights: Callable[[OrganisationContext], Rights | None] = lambda ctx: None
    accounts: AgentAccounts | None = None
    act_as_engine: bool = True
    history: History | None = None
    project_container: Callable[[int], str] | None = None
    organisation_container: Callable[[str], str | None] | None = None
    workspace_name: Callable[[str], str] = lambda workspace: workspace
    timings: OrganisationTimings = field(default_factory=OrganisationTimings)
    notifications: Notifications | None = None
    workspace_container: Callable[[str], str | None] | None = None
    master_git: Callable[[OrganisationContext], MasterGit] = lambda ctx: (
        InMemoryMasterGit()
    )
    action_rights: Callable[[OrganisationContext], ActionRights | None] = lambda ctx: (
        None
    )
    # The audit event of a coordinator's checked write for its person (operation, its ids), in the call's context:
    # `WorkService._audit`. Never raises.
    audit: Callable[[str, dict[str, Any]], None] = lambda operation, attributes: None
    # Why the caller may not merge into a repository a task lands in (repository, pull request number), None when they
    # may: asked in a request approver's call before a step that lands the task. None: never asked.
    merge_rights: Callable[[str | None, int | None], str | None] | None = None
    # Whether a person still has a role in the organisation (at it, or in one of its workspaces), or with a workspace
    # in that workspace (or org-wide), asked in a worker thread: at each rights check, the live Masters of a person who
    # has none are stopped; a wait on a person with none where it is goes to the approvers. Raises on a read error.
    # None: never asked.
    members: Callable[[OrganisationContext], Member | None] = lambda ctx: None
    # Whether a project is deleted (raises on a read error), and the removal of its IAM container, in a worker thread,
    # once no agent of its coordinators is left. None: never asked.
    project_gone: Callable[[int], Awaitable[bool]] | None = None
    forget_project: Callable[[int], None] | None = None


@dataclass
class OrganisationWork:
    """One organisation's coordinators, routing, threads, requests, proposals, quiet projects, news, conversations,
    ops and Masters, with their ports bound. `workspaces`: the ids of its workspaces the host composed."""

    organisation: str
    context: OrganisationContext
    coordinators: Coordinators
    conversations: Conversations
    routing: WaitRouting
    threads: Threads
    requests: Requests
    proposals: Proposals
    quiet: QuietProjects
    news: ThreadNews
    masters: Masters
    ops: CoordinatorOps
    secret_ops: CoordinatorSecretOps
    master_agent: MasterAgent
    master: Master
    needs_you: NeedsYou
    launcher: CoordinatorLauncher
    agent_launcher: AgentLauncher
    hand_overs: BoardHandOvers
    task_proposals: BoardTaskProposals
    acting: AgentActing
    accounts: AgentAccounts | None
    rights: Rights | None
    timings: OrganisationTimings
    workspaces: set[str] = field(default_factory=set)
    # `OrganisationBinding.members`: whether a person still has a role in the organisation.
    member: Member | None = None
    # `OrganisationBinding.person_rights`: for a coordinator switched off with open requests.
    person_rights: Rights | None = None
    # The rights checks in a row that could not read a person's role, by person.
    _role_unread: dict[str, int] = field(default_factory=dict)
    # `OrganisationBinding.project_gone` and `forget_project`: for the coordinators of a project deleted.
    project_gone: Callable[[int], Awaitable[bool]] | None = None
    forget_project: Callable[[int], None] | None = None
    # The deleted projects with nothing left of their coordinators: not looked at again.
    _projects_ended: set[int] = field(default_factory=set)
    # The Masters ended once their person had no role left, by key and session: not read or closed again.
    _masters_ended: set[tuple[Any, str | None]] = field(default_factory=set)
    _open: list[Wait] = field(default_factory=list)
    # The accounts of coordinators switched off whose suspension IAM did not make: suspended again at each check, until
    # their person switches them on again.
    _not_suspended: set[str] = field(default_factory=set)
    # One switch, or one suspension of a check, at a time for each account: a check never suspends an account that its
    # person's switch-on is making active.
    _switching: dict[str, asyncio.Lock] = field(default_factory=dict)
    _loops: list[asyncio.Task[None]] = field(default_factory=list)
    _started: bool = False

    def __post_init__(self) -> None:
        # A Master ended because its person left never runs again, also when its session is resumed from outside.
        self.master_agent.revivable = lambda key, session_id: (
            (key, session_id) not in self._masters_ended
        )

    # Life

    @property
    def started(self) -> bool:
        """Its loops started (`start`)."""
        return self._started

    def attach(self, work: WorkspaceWork) -> None:
        """A workspace of the organisation, composed: its board hands its owner changes and its agents' new tasks to
        the coordinators, and its changes reach the news and the quiet projects."""
        if work.workspace in self.workspaces:
            return
        self.workspaces.add(work.workspace)
        work.board.on_owner_change(self.hand_overs.heard)
        work.board.propose_through(self.task_proposals)
        work.board.on_change(self.news.changed)
        work.board.on_change(self.quiet.changed)

    async def adopt(self) -> None:
        """What a stopped process left: live coordinators and Masters stay live until the service says their sessions
        ended, starts a restart cut are asked again with their run ids, the Masters' requests that expired meanwhile
        expire, and the routed waits kept are read, those never handed handed now. Before the waits start. Each
        coordinator's right is checked first: one halted then is neither started again nor left running."""
        await self.check_rights()
        await self.coordinators.adopt()
        await self.master_agent.adopt()
        await self.master.adopt()
        await self.needs_you.adopt()
        await self.routing.start()

    async def start(self) -> None:
        """The loops: the coordinators' looks, the requests' tick (its sweep first), the proposals', the quiet
        projects', the Masters' idle stop and their requests' expiry, the check of each coordinator's right to act for
        its person, and the check of the people of the runs. On the host's loop, until `close`."""
        if self._started:
            return
        await self.coordinators.start()
        await self.requests.start()
        await self.proposals.start()
        await self.quiet.start()
        await self.master_agent.watch()
        await self.needs_you.start()
        loop = asyncio.get_running_loop()
        if not self._loops:
            self._loops.append(
                loop.create_task(self.master.keep_expiring(self.timings.expire_every))
            )
            if self.rights is not None:
                self._loops.append(loop.create_task(self._check_rights_every()))
            self._loops.append(loop.create_task(self._check_people_every()))
        self._started = True  # after each start: a start that failed is tried again

    async def close(self) -> None:
        """Stops the loops and the work under way; saves under way finish. The agent sessions keep running: the next
        holder of the lease adopts them."""
        for task in self._loops:
            task.cancel()
        await asyncio.gather(*self._loops, return_exceptions=True)
        self._loops.clear()
        self.master.close()
        for closing in (
            self.needs_you.close,
            self.master_agent.close,
            self.masters.close,
            self.quiet.close,
            self.proposals.close,
            self.requests.close,
            self.news.close,
            self.routing.close,
            self.coordinators.close,
        ):
            try:
                await closing()
            except Exception:
                log.exception(
                    "work host: organisation %s did not close cleanly",
                    self.organisation,
                )
        self._started = False

    async def settled(self) -> None:
        """Waits for the starts, deliveries, wakes and saves under way: for tests and the host's stop."""
        await self.coordinators.settled()
        await self.routing.settled()
        await self.requests.settled()
        await self.quiet.settled()
        await self.news.settled()
        await self.masters.settled()
        await self.master_agent.settled()
        await self.hand_overs.settled()
        await self.needs_you.settled()
        await self.coordinators.settled()

    # The agent sessions

    def knows(self, session_id: str) -> bool:
        """Whether the session is one of its coordinators', threads' or Masters', live or saved not live: a stopped one
        may be started again from outside (a prompt on the agent sessions page), and its report is looked at."""
        return (
            session_id in self.coordinators.live_sessions()
            or session_id in self.master_agent.sessions()
            or any(s.session_id == session_id for s in self.coordinators.saved())
            or any(s.session_id == session_id for s in self.master_agent.saved())
        )

    def reported(self, session_id: str) -> None:
        """The `agent_session` service reported a change of a session: a coordinator's or a Master's of it is looked
        at now."""
        self.coordinators.sessions_changed({session_id})
        self.master_agent.sessions_changed([session_id])

    def logins_changed(self, person: str) -> None:
        """The person's logins may run more than before: their refusals for want of a login no longer stand."""
        self.coordinators.logins_changed(person)
        self.master_agent.logins_changed(person)

    def agent_facts(self, since: datetime) -> list[AgentFact]:
        """Its live coordinators' and Masters' sessions, as the waits read them: each one's last known state."""
        facts: list[AgentFact] = []
        seen = getattr(self.launcher, "last_seen", None)
        for session_id, session in self.coordinators.live_sessions().items():
            last = seen(session_id) if callable(seen) else None
            state = last.state if last is not None else SessionState.IDLE
            at = datetime.fromtimestamp(last.since, UTC) if last is not None else since
            key = session.key
            project_id = key.project_id if key.kind is Kind.PROJECT else None
            fact = agent_fact(
                session_id,
                state,
                at,
                project_id=project_id,
                coordinator_of=(key.kind.value, key.id),
                owner=key.person,
            )
            if fact is not None:
                facts.append(fact)
        master_seen = getattr(self.agent_launcher, "last_seen", None)
        for session_id, master in self.master_agent.sessions().items():
            last = master_seen(session_id) if callable(master_seen) else None
            state = last.state if last is not None else SessionState.IDLE
            at = datetime.fromtimestamp(last.since, UTC) if last is not None else since
            fact = agent_fact(
                session_id,
                state,
                at,
                project_id=master.project_id,
                master=True,
                owner=master.key.person,
            )
            if fact is not None:
                facts.append(fact)
        return facts

    # The waits

    def route(self, wait: Wait) -> Route:
        return self.routing.route(wait)

    def waits_changed(self, waits: Iterable[Wait]) -> None:
        """The platform's open waits changed: routing keeps only its own, the quiet projects look again, and the
        "Needs you" items follow the waits on a person."""
        self._open = [w for w in waits if self.holds_wait(w)]
        self.routing.observe(self._open)
        self.quiet.changed()
        self.needs_you.waits_changed(self._open)

    def takes_wait(
        self,
        session_id: str,
        task_id: int,
        project_id: int,
        person: str | None,
        task_owner: str | None,
    ) -> bool:
        """Whether the wait of a run session's open request is the work service's to put in its person's inbox: a
        coordinator or a thread of that person holds it, or takes it now (`WaitRouting.would_take`). Then the
        `agent_session` service opens no item of its own, and the work service opens one when the wait reaches the
        person."""
        return self.routing.would_take(
            f"agent:{session_id}", task_id, project_id, person, task_owner
        )

    def holds_wait(self, wait: Wait) -> bool:
        return wait.workspace_id is not None and wait.workspace_id in self.workspaces

    def open_waits(self) -> list[Wait]:
        return list(self._open)

    # A person's switch

    async def switch(
        self,
        key: CoordinatorKey,
        enabled: bool,
        recipe: Recipe | None = None,
        *,
        by: str,
        reach: list[str] | None = None,
    ) -> Any:
        """A person's switch of their own coordinator, in their own call: switched on, its account is made (or made
        active again) with `reach` and their consent is stored on its config; switched off, the consent is revoked and
        the account is suspended (one IAM did not suspend is logged, and suspended again at each `check_rights` until
        it is: the revoked consent already stops its delegations). The caller checks `work:ConfigureCoordinator` first. Raises what `Coordinators.configure` raises, and
        `PermissionDeniedError` from the accounts for a call that is not the person's own."""
        from naas_abi_core.services.work.host.agent_acting import (
            coordinator_account,
        )

        name = coordinator_account(self.organisation, key)
        config = CoordinatorConfig(key, enabled, recipe)
        accounts = self.accounts
        if accounts is None:
            return await self.coordinators.configure(config, by)
        async with self._switching_of(name):
            if enabled:
                await asyncio.to_thread(
                    _copied, lambda: accounts.switch_on(name, reach or [])
                )
                state = await self.coordinators.configure(config, by)
                # It is on: an earlier switch-off has nothing left to suspend.
                self._not_suspended.discard(name)
                return state
            state = await self.coordinators.configure(config, by)
            try:
                await asyncio.to_thread(_copied, lambda: accounts.switch_off(name))
            except Exception:
                log.warning(
                    "work host: the account of %s was not suspended at its switch-off: tried again at the next check",
                    key,
                    exc_info=True,
                )
                self._not_suspended.add(name)
            else:
                self._not_suspended.discard(name)
            return state

    def _switching_of(self, name: str) -> asyncio.Lock:
        return self._switching.setdefault(name, asyncio.Lock())

    # Rights

    async def check_rights(self) -> None:
        """Each coordinator switched on whose person may no longer have it act for them (`rights`) is halted, with
        the reason, and its open requests go stale with it (nothing of them runs, whoever approves). One halted for its
        person's right alone is read again too, and works again once that is back. A right that can't be read halts
        nothing and lifts nothing. The accounts a switch-off did not suspend are suspended again first."""
        await self._suspend_again()
        if self.rights is None:
            return
        configs = await self.coordinators.switched_on_configs()
        for config in sorted(configs, key=lambda c: str(c.key)):
            key = config.key
            if self.coordinators.halted(
                key
            ) is not None and not self.coordinators.lifts(key):
                continue
            try:
                why = await self.rights(key)
            except Exception:
                log.exception("work host: the right of %s was not read", key)
                continue
            if why is None:
                if self.coordinators.lift(key):
                    log.info(
                        "work host: %s works again: its person's right is back", key
                    )
                continue
            # Halted only if it is still the switch-on read here: one its person switched again meanwhile runs.
            if await self.coordinators.halt(
                key,
                NOT_ACTING.format(why=why),
                config,
                lifts=isinstance(why, PersonsRightLost),
            ):
                log.info("work host: %s stops: %s", key, why)
                closed = await self.requests.stale_of(key, why)
                if closed:
                    log.info("work host: %s requests of %s went stale", closed, key)
        await self._close_requests_of_people_gone({config.key for config in configs})
        roles: dict[str, str | None] = {}
        await self._stop_masters_of_people_gone(roles)
        await self._end_coordinators_of_people_gone(roles)
        denied = await self.master.close_gone()
        if denied:
            log.info("work host: %s Master requests of people gone were denied", denied)

    async def check_people_of_runs(self) -> None:
        """The runs of the people with no role left in a workspace, each workspace on its own: their agents stop, and
        their keys leave the sandboxes (`Closing.check_people`)."""
        for work in await self.context.scope.workspaces():
            try:
                await work.check_people()
            except Exception:
                log.exception(
                    "work host: the people of the runs of %s were not checked",
                    work.workspace,
                )

    async def _stop_masters_of_people_gone(self, roles: dict[str, str | None]) -> None:
        """A Master is no longer its person's to run:
        - every Master (a person's own, and each of their coordinators') of a person with no role left in the
          organisation (IAM answered so: `member`) ends: its agent session closes, so that its agent and its sandbox
          stop and it never resumes (`MasterAgent.end`), a Master stopped before whose session is still open too. One
          ended is remembered by its session, so later checks neither read nor close it again; a new start of it is
          checked again;
        - a live Master of a person whose role could not be read at `ROLE_UNREAD_CHECKS` checks in a row only stops,
          as a stop it can be started again: a read error ends nothing for good;
        - a live coordinator's Master whose coordinator is halted stops.
        IAM's personal grant alone reaches a person's Masters anywhere; their tool calls are refused already, and this
        ends their sessions too. The log says why. One that does not stop or end is asked again at the next check.
        `roles`: each person's role as read at this check (`_role_gone`), shared with the coordinators'."""
        live = {m.key for m in self.master_agent.sessions().values()}
        for master in self.master_agent.saved():
            key = master.key
            if (key, master.session_id) in self._masters_ended and key not in live:
                continue
            if key.person not in roles:
                roles[key.person] = await self._role_gone(key.person)
            why = roles[key.person]
            if why == NOT_A_MEMBER:
                try:
                    closed = await self.master_agent.end(key)
                except Exception:
                    log.warning(
                        "work host: the Master %s did not end", key, exc_info=True
                    )
                    continue
                self._masters_ended.add((key, master.session_id))
                if closed:
                    log.info(
                        "work host: the Master %s ends, its session closed: %s",
                        key,
                        why,
                    )
                continue
            if key not in live:
                continue
            if why is None:
                why = self._coordinator_halted(key)
                if why is None:
                    continue
            try:
                if key.personal:
                    await self.master_agent.stop(key.person)
                else:
                    await self.master_agent.stop_for(key, by=key.person)
            except Exception:
                log.warning("work host: the Master %s did not stop", key, exc_info=True)
                continue
            log.info("work host: the Master %s stops: %s", key, why)

    async def _end_coordinators_of_people_gone(
        self, roles: dict[str, str | None]
    ) -> None:
        """Every coordinator (switched on, halted or off) of a person with no role left in the organisation (IAM
        answered so: `member`) has its agent sessions closed, its main session's and its threads' (`Coordinators.end`):
        their agents and sandboxes stop, and they never resume. A halt or a switch-off of a person who keeps a role
        only stops them, as before. A role not read closes nothing. Its threads are then marked closed, also those of a
        person who left before this was done. A coordinator ended keeps no session and no open thread, so later
        checks have nothing to close; one that does not close is asked again at the next check. `roles`: shared with
        the Masters' check."""
        keys = {s.key for s in self.coordinators.saved() if s.session_id}
        try:
            keys |= await self.threads.unclosed_keys()
        except Exception:
            log.exception("work host: the coordinators' threads were not read")
        for key in sorted(keys, key=str):
            if key.person not in roles:
                roles[key.person] = await self._role_gone(key.person)
            if roles[key.person] != NOT_A_MEMBER:
                continue
            try:
                closed = await self.coordinators.end(key)
                threads = await self.threads.person_gone(key)
            except Exception:
                log.warning("work host: %s did not end", key, exc_info=True)
                continue
            if threads:
                log.info("work host: %s threads of %s closed", threads, key)
            if closed:
                log.info(
                    "work host: %s ends, its sessions closed: %s", key, NOT_A_MEMBER
                )

    async def project_deleted(self, project_id: int) -> bool:
        """A project was just deleted: each person's coordinator of it has its agent sessions closed, its main
        session's and its threads' (`Coordinators.end`), so that their agents and sandboxes stop. Called with the
        project gone, so that none starts again, and before its IAM container goes: after that no account may read or
        stop a session placed in it. They end at the same time. Whether none is left: `check_projects_gone` ends what
        is, a session stopped before that keeps its sandbox too."""

        def theirs() -> list[CoordinatorSession]:
            return [
                s
                for s in self.coordinators.saved()
                if s.key.kind is Kind.PROJECT and s.key.project_id == project_id
            ]

        async def end(key: CoordinatorKey) -> None:
            try:
                if await self.coordinators.end(key):
                    log.info(
                        "work host: %s ends, its sessions closed: project %s is deleted",
                        key,
                        project_id,
                    )
            except Exception:
                log.warning("work host: %s did not end", key, exc_info=True)

        await asyncio.gather(*(end(key) for key in {s.key for s in theirs()}))
        return not any(s.session_id or s.live or s.launching for s in theirs())

    async def check_projects_gone(self) -> None:
        """The coordinators whose project is deleted and that the delete did not end (`project_deleted`: the service did
        not answer, one was starting, the process stopped): their agent sessions close, live or stopped, then the
        project's IAM container goes (`forget_project`). A project done is remembered, so later checks leave it. One
        that is not done, or a project that can't be read, is asked again at the next check."""
        gone = self.project_gone
        if gone is None:
            return
        named = {
            s.key.project_id
            for s in self.coordinators.saved()
            if s.key.kind is Kind.PROJECT
        }
        for project_id in sorted(named - self._projects_ended):
            try:
                if not await gone(project_id) or not await self.project_deleted(
                    project_id
                ):
                    continue
                if self.forget_project is not None:
                    await asyncio.to_thread(self.forget_project, project_id)
            except Exception:
                log.exception(
                    "work host: what is left of deleted project %s did not go",
                    project_id,
                )
                continue
            self._projects_ended.add(project_id)

    async def _close_requests_of_people_gone(
        self, checked: set[CoordinatorKey]
    ) -> None:
        """The open requests of a coordinator not checked above (switched off, or halted before) whose person may no
        longer have it act for them (`person_rights`) go stale with why: their "Needs you" items close, so nothing
        reaches a person who left. A right not read decides nothing: asked again at the next check."""
        if self.person_rights is None:
            return
        keys = {request.key for request in await self.requests.open()} - checked
        for key in sorted(keys, key=str):
            halted = self.coordinators.halted(key)
            try:
                why = halted if halted is not None else await self.person_rights(key)
            except Exception:
                log.exception("work host: the right of %s was not read", key)
                continue
            if why is None:
                continue
            closed = await self.requests.stale_of(key, why)
            if closed:
                log.info(
                    "work host: %s requests of %s went stale: %s", closed, key, why
                )

    def _coordinator_halted(self, key: MasterKey) -> str | None:
        """Why a coordinator's Master stops with its coordinator: the halt's reason; None for a person's own."""
        if key.personal:
            return None
        why = self.coordinators.halted(
            CoordinatorKey(Kind(key.kind.value), key.id, key.person)
        )
        return None if why is None else COORDINATOR_HALTED.format(why=why)

    async def _role_gone(self, person: str) -> str | None:
        """Why a person's Masters stop for their role: none left, or not read at `ROLE_UNREAD_CHECKS` checks in a
        row. None while they have one, or with no `member` to ask."""
        member = self.member
        if member is None:
            return None
        try:
            has_role = await asyncio.to_thread(member, person, None)
        except Exception:
            failed = self._role_unread[person] = self._role_unread.get(person, 0) + 1
            log.exception("work host: the role of %s was not read (%d)", person, failed)
            if failed >= ROLE_UNREAD_CHECKS:
                return ROLE_UNREAD.format(checks=failed)
            return None
        self._role_unread.pop(person, None)
        return None if has_role else NOT_A_MEMBER

    async def _suspend_again(self) -> None:
        if self.accounts is None:
            return
        accounts = self.accounts
        for name in sorted(self._not_suspended):
            async with self._switching_of(name):
                if name not in self._not_suspended:
                    continue  # its person switched it meanwhile
                try:
                    await asyncio.to_thread(accounts.switch_off, name)
                except Exception:
                    log.warning(
                        "work host: the account %s of a coordinator switched off is still not suspended",
                        name,
                        exc_info=True,
                    )
                    continue
                self._not_suspended.discard(name)

    async def _check_people_every(self) -> None:
        """The people of the runs, and the deleted projects. Checked at the start, then each `rights_every`: next to
        the check of the rights, which a sandbox that does not answer must not hold up."""
        while True:
            try:
                await self.check_people_of_runs()
            except Exception:
                log.exception("work host: the people of the runs were not checked")
            try:
                await self.check_projects_gone()
            except Exception:
                log.exception("work host: the deleted projects were not checked")
            await asyncio.sleep(self.timings.rights_every)

    async def _check_rights_every(self) -> None:
        """Checked at the adoption (`adopt`), then each `rights_every`."""
        while True:
            await asyncio.sleep(self.timings.rights_every)
            try:
                await self.check_rights()
            except Exception:
                log.exception("work host: the coordinators' rights were not checked")


def _copied(call: Callable[[], Any]) -> Any:
    return call()


def compose_organisation(
    store: WorkStore,
    organisation: str,
    scope: Scope,
    binding: OrganisationBinding,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    working: Callable[[], Iterable[tuple[int, str]]] = lambda: (),
    worked: Callable[[], Mapping[tuple[int, str], datetime]] = dict,
) -> OrganisationWork:
    """The organisation's domains on `store`, their ports bound by `binding` and over its boards (`scope`).
    `working` and `worked`: the platform's people working on each project now, and when each last worked
    (`Waits.working_people`, `Waits.last_worked_people`), for the quiet projects."""
    timings = binding.timings

    def epoch() -> float:
        return clock().timestamp()

    settings = DocumentCoordinatorSettings(store, organisation)
    sessions = DocumentCoordinatorSessions(store, organisation)

    async def catalog_workspaces() -> list[CatalogWorkspace]:
        return [
            CatalogWorkspace(
                work.workspace, binding.workspace_name(work.workspace), work.projects
            )
            for work in await scope.workspaces()
        ]

    async def workspace_ids() -> list[str]:
        return [work.workspace for work in await scope.workspaces()]

    async def has_role(person: str, workspace: str) -> bool:
        return member is None or await asyncio.to_thread(member, person, workspace)

    async def sees(person: str, project_id: int) -> bool:
        work = await scope.of_project(project_id)
        return work is not None and await has_role(person, work.workspace)

    places = CatalogCoordinatorPlaces(organisation, catalog_workspaces, has_role)

    async def home() -> tuple[str, int] | None:
        project_id = (await settings.settings()).home_project
        if project_id is None:
            return None
        work = await scope.of_project(project_id)
        return None if work is None else (work.workspace, project_id)

    async def consent(key: CoordinatorKey) -> Any:
        return (await settings.config(key)).consent

    acting = AgentActing(
        organisation,
        binding.accounts,
        consent,
        act_as_engine=binding.act_as_engine,
        project_container=binding.project_container,
        organisation_container=(
            binding.organisation_container(organisation)
            if binding.organisation_container is not None
            else None
        ),
        history=binding.history,
    )
    context = OrganisationContext(organisation, scope, acting, workspace_ids, home)
    member = binding.members(context)

    entries = DocumentConversationLog(store, organisation)
    proposal_store = DocumentProposalStore(store, organisation)
    request_store = DocumentCoordinatorRequests(store, organisation)
    threads_store = DocumentCoordinatorThreads(store, organisation)
    progress = OrganisationTaskProgress(scope)
    task_agents = OrganisationTaskAgents(scope, binding.task_sessions)
    # The coordinator's own writes, through its ops and its settled proposals, as its person's own action is checked.
    action_rights = binding.action_rights(context)
    ops_tasks = (
        task_agents
        if action_rights is None
        else CheckedTaskAgents(
            scope, binding.task_sessions, action_rights, audit=binding.audit
        )
    )

    # Routing is built after the coordinators, whose open items read what it holds: read through this cell.
    routing_cell: list[WaitRouting] = []
    items = LogOpenItems(
        entries,
        proposal_store,
        held=lambda: routing_cell[0].held() if routing_cell else {},
        held_threads=lambda: routing_cell[0].held_threads() if routing_cell else {},
    )
    launcher = binding.coordinator_launcher(context)
    rights = binding.rights(context)

    async def not_acting(key: CoordinatorKey) -> str | None:
        """Why the coordinator may not act for its person now, as `check_rights` halts it."""
        why = await rights(key) if rights is not None else None
        if why is None:
            return None
        said = NOT_ACTING.format(why=why)
        return PersonsRightLost(said) if isinstance(why, PersonsRightLost) else said

    coordinators = Coordinators(
        settings,
        sessions,
        DocumentCoordinatorReasons(store, organisation),
        places,
        binding.coordinator_models(context),
        launcher,
        items,
        clock=epoch,
        settle=timings.coordinators_settle,
        every=timings.coordinators_every,
        threads=threads_store,
        progress=progress,
        rights=not_acting if rights is not None else None,
    )
    context.coordinators = coordinators
    conversations = Conversations(
        entries,
        coordinators,
        places,
        items,
        clock=clock,
        proposals=proposal_store,
        requests=request_store,
    )
    routing = WaitRouting(
        coordinators,
        conversations,
        places,
        DocumentRoutedWaits(store, organisation),
        task_agents,
        clock=clock,
        settle=timings.routing_settle,
        threads=threads_store,
    )
    routing_cell.append(routing)
    context.routing = routing
    threads = Threads(
        threads_store,
        coordinators,
        conversations,
        entries,
        places,
        task_agents,
        ending=routing,
        clock=clock,
    )

    master_cell: list[MasterAgent] = []
    coordinator_masters = AgentCoordinatorMasters(lambda: master_cell[0])
    approvers = binding.approvers(context)
    person_rights = binding.person_rights(context)
    requests = Requests(
        request_store,
        coordinators,
        conversations,
        places,
        OrganisationRequestTasks(scope, binding.merge_rights, audit=binding.audit),
        clock=clock,
        every=timings.requests_every,
        masters=coordinator_masters,
        approvers=approvers,
        rights=person_rights,
    )
    proposals = Proposals(
        proposal_store,
        coordinators,
        conversations,
        OrganisationProposalTasks(scope, audit=binding.audit),
        clock=clock,
        every=timings.proposals_every,
        rights=action_rights,
    )
    masters = Masters(requests, coordinator_masters, conversations, coordinators, clock)

    waits_cell: list[Callable[[], list[Wait]]] = []
    quiet = QuietProjects(
        coordinators,
        conversations,
        places,
        OrganisationQuietTasks(scope),
        request_store,
        working,
        worked,
        lambda: waits_cell[0]() if waits_cell else (),
        clock=clock,
    )
    news = ThreadNews(
        threads_store,
        DocumentTaskMarks(store, organisation),
        task_agents,
        coordinators,
        conversations,
        clock=clock,
        taken=_taken(routing),
        sees=sees,
    )
    api = binding.api(context)
    secrets = binding.secrets(context)
    ops = CoordinatorOps(
        coordinators,
        conversations,
        places,
        RouteCoordinatorBoard(api),
        proposals=proposals,
        tasks=ops_tasks,
        routing=routing,
        waits=lambda: waits_cell[0]() if waits_cell else (),
        requests=requests,
        clock=clock,
        masters=masters,
        threads=threads,
        secrets=secrets,
        progress=progress,
    )
    secret_ops = CoordinatorSecretOps(
        coordinators,
        places,
        conversations,
        secrets,
        binding.secret_rights(context),
        threads=threads,
    )

    master_sessions = DocumentMasterSessions(store, organisation)
    request_log = DocumentRequestLog(store, organisation)
    agent_launcher = binding.agent_launcher(context)
    master_agent = MasterAgent(
        organisation,
        DocumentMasterSettings(store, organisation),
        master_sessions,
        RunsMasterProjects(OrganisationProjects(scope)),
        binding.master_models(context),
        agent_launcher,
        requests=request_log,
        events=CoordinatorMasterEvents(masters),
        clock=epoch,
        every=timings.masters_every,
    )
    master_cell.append(master_agent)
    context.master_agent = master_agent

    async def master_gone(request: MasterRequest) -> str | None:
        """Why a Master's request may not run: its coordinator is halted, or its person may no longer have it act for
        them (`person_rights`: a role where it is, the right); for a person's own, they have no role left in the
        organisation. Raises on a read error, which decides nothing."""
        key = request.master
        if not key.personal:
            coordinator = CoordinatorKey(Kind(key.kind.value), key.id, key.person)
            halted = coordinators.halted(coordinator)
            if halted is not None:
                return COORDINATOR_HALTED.format(why=halted)
            if person_rights is not None and (why := await person_rights(coordinator)):
                return COORDINATOR_NOT_ACTING.format(why=why)
            return None
        if member is None:
            return None
        has_role = await asyncio.to_thread(member, key.person, None)
        return None if has_role else NOT_A_MEMBER

    gates = OrganisationStageGates(scope)
    master = Master(
        master_sessions,
        request_log,
        api,
        RouteMasterBoard(api),
        binding.master_git(context),
        clock=clock,
        coordinators=ConversationsMasterCoordinators(conversations, master_agent),
        agents=master_agent,
        approvers=approvers,
        gates=gates,
        gone=master_gone,
    )

    needs_you = NeedsYou(
        organisation,
        binding.notifications or NotificationServiceNotifications(lambda: None),
        DocumentNeedsYouStore(store, organisation),
        CatalogItemPlaces(
            places, binding.project_container, binding.workspace_container
        ),
        approvers=approvers,
        requests=requests,
        master=master,
        clock=clock,
        every=timings.needs_you_every,
        member=member,
        landing=gates,
    )

    # Who hears whom.
    requests.on_change(needs_you.requests_changed)
    master.on_change(needs_you.masters_changed)
    coordinators.on_change(routing.coordinators_changed)
    coordinators.on_change(quiet.coordinators_changed)
    coordinators.on_switch(quiet.switched)
    coordinators.on_lost(conversations.lost)
    threads.on_change(routing.threads_changed)

    owner = binding.task_sessions.owner
    work = OrganisationWork(
        organisation,
        context,
        coordinators,
        conversations,
        routing,
        threads,
        requests,
        proposals,
        quiet,
        news,
        masters,
        ops,
        secret_ops,
        master_agent,
        master,
        needs_you,
        launcher,
        agent_launcher,
        BoardHandOvers(routing, threads),
        BoardTaskProposals(proposals, session_owner=owner),
        acting,
        binding.accounts,
        rights,
        timings,
        member=member,
        project_gone=binding.project_gone,
        forget_project=binding.forget_project,
        person_rights=person_rights,
    )
    waits_cell.append(work.open_waits)
    context.open_waits = work.open_waits
    return work


def _taken(
    routing: WaitRouting,
) -> Callable[[int, int, frozenset[str]], Awaitable[bool]]:
    """Whether a thread's coordinator holds a task's waits of those kinds (`WaitRouting.holds`), as the news ask."""

    async def taken(thread_id: int, task_id: int, kinds: frozenset[str]) -> bool:
        return routing.holds(thread_id, task_id, kinds)

    return taken
