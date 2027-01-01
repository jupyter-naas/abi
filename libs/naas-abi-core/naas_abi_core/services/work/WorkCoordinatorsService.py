"""The coordinators' and Masters' operations of the work service (`WorkPorts.WorkCoordinators`), part of `WorkService`.

Each operation acts for the caller of the call's `CallContext` (`call_subject()`): a coordinator is named by its place
alone (`project:3`, `workspace:w1`, `organisation:o1`) and its person is the caller, so another person's coordinator
can't be named. Each one checks the caller's `work:<Action>` first, on the resource IAM knows it by:

- a coordinator: `<its place>/work:coordinator/<person>/<kind>:<id>`, its place the project's container, the
  workspace's, or the organisation's (`GetCoordinator`, `TalkToCoordinator`, `ConfigureCoordinator`);
- a person's Master: `<organisation>/work:master/<person>` (`GetCoordinator`, `TalkToCoordinator`);
- Settings › Coordinators: `<organisation>/work:coordinator_settings/-` (`UpdateCoordinatorSettings`, to read them
  too).

A refused read is `WorkNotFound`. An organisation is the one of the workspace a request names, of a project's
workspace, or named by an organisation coordinator's key: its composition (`host/organisation.py`) runs the domains,
on the host's loop. A request (`<org>:<n>`) is settled by its person, who needs `ApproveRequest` on their own
coordinator or Master (`builtin.self`), or, when a step needs a right its person doesn't hold, by a request approver of
its project (`ApproveRequest` on the project; on `<organisation>/work:project/-` for one on no project), as the
approvers rule (`approvers.py`) names them: a request that names neither is `WorkNotFound` for the caller. Each step
runs as the one who approves it.

A switch-on is the person's consent that its account acts for them, given in their own call only (`AgentAccounts`): its
account reaches the coordinator's place, and an organisation coordinator's the home project too. Each change is
recorded in `History` after it is done.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, TypeVar

from naas_abi_core.engine.call_context import (
    CallContext,
    call_subject,
    current_call_context,
    use_call_context,
)
from naas_abi_core.services.agent_session.SessionCredentials import in_person
from naas_abi_core.services.iam.guard import NEW_ID
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.names import container_name, resource_name
from naas_abi_core.services.iam.roles import SERVICE_ACCOUNTS
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.approvers import Approvers
from naas_abi_core.services.work.coordinators.domain import models as coordinator_models
from naas_abi_core.services.work.coordinators.domain import request_models
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Kind,
    LogCounts,
    LogEntry,
    Opener,
    Recipe,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import Proposal
from naas_abi_core.services.work.coordinators.domain.threads import ThreadView
from naas_abi_core.services.work.iam_catalog import (
    COORDINATOR,
    COORDINATOR_SETTINGS,
    MASTER,
    PROJECT,
    SERVICE,
)
from naas_abi_core.services.work.master.domain import models as master_models
from naas_abi_core.services.work.schedules.adapters.secondary.iam_owner_access import (
    owner_principal,
)
from naas_abi_core.services.work.WorkPorts import (
    COORDINATOR_KINDS,
    MAX_ANSWERED_REQUESTS,
    Coordinator,
    CoordinatorLog,
    CoordinatorLogEntry,
    CoordinatorProposal,
    CoordinatorRecipe,
    CoordinatorRequest,
    CoordinatorSettings,
    CoordinatorThread,
    MasterRequest,
    MasterState,
    WorkConflict,
    WorkError,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
)

if TYPE_CHECKING:
    from naas_abi_core.services.iam.guard import ServiceGuard
    from naas_abi_core.services.iam.IAMPorts import IIAMService, PrincipalRecord
    from naas_abi_core.services.work.host.host import WorkHost
    from naas_abi_core.services.work.host.organisation import OrganisationWork

log = logging.getLogger(__name__)

T = TypeVar("T")

ORGANISATION_STEP = ("nexus", "organization")
WORKSPACE_STEP = ("nexus", "workspace")
NO_PERSON = "A coordinator is a person's: this call acts for no person."
NO_COORDINATORS = "No coordinators are served in this organisation."
# What its person's Wake puts in its log, and in what wakes it.
WOKEN = "{name} woke it."
SETTINGS_CHANGED = (
    "The coordinators' settings changed since you read them: read them again."
)
# The longest comment of an answer to a Master's request: as a declined request's reason.
MAX_COMMENT = request_models.MAX_DECLINE_REASON
# The latest requests of a person's Masters that a list gives.
MASTER_REQUESTS = 50


class CoordinatorOperations:
    """`WorkCoordinators` on the work service: its host, its IAM and its history (`WorkService`)."""

    if TYPE_CHECKING:
        _guard: ServiceGuard

        @property
        def host(self) -> WorkHost: ...

        def _run(self, operation: Callable[[], Awaitable[T]]) -> T: ...
        def _iam(self) -> IIAMService | None: ...
        def _workspace_name(self, workspace_id: str) -> str: ...
        def organisation_of(self, workspace_id: str) -> str: ...
        def _project_name(self, project_id: int, workspace_id: str) -> str: ...
        def _project_workspace(self, project_id: int) -> str: ...
        def _record(self, action: str, workspace: str, **attributes: Any) -> None: ...
        def _require(
            self, action: str, name: Callable[[], str], missing: str
        ) -> None: ...
        def _allowed(self, action: str, name: Callable[[], str]) -> bool: ...
        def _filter(
            self, action: str, items: Sequence[T], name: Callable[[T], str]
        ) -> list[T]: ...

    # Coordinators

    def list_coordinators(self, workspace_id: str) -> list[Coordinator]:
        person = _person()
        self._workspace_name(workspace_id)
        organisation = self.organisation_of(workspace_id)

        async def listed() -> list[tuple[Any, LogCounts]]:
            work = await self.host.workspace(workspace_id)
            projects = {p.id for p in await work.projects.projects()}
            org = await self._organisation(organisation)
            return [
                (state, counts)
                for state, counts in await org.conversations.overview(person)
                if (
                    state.key.project_id in projects
                    if state.key.kind is Kind.PROJECT
                    else state.key.kind is Kind.ORGANISATION
                    or state.key.id == workspace_id
                )
            ]

        found = self._coordinators_run(listed)
        if any(state.key.kind is Kind.ORGANISATION for state, _ in found) and not (
            self._member(organisation, workspace_id)
        ):
            found = [
                item for item in found if item[0].key.kind is not Kind.ORGANISATION
            ]
        places = {
            state.key: self._place(state.key, organisation, workspace_id)
            for state, _ in found
        }
        return [
            _coordinator(state, counts, places[state.key][1])
            for state, counts in self._filter(
                "GetCoordinator",
                found,
                lambda item: _coordinator_name(item[0].key, places[item[0].key]),
            )
        ]

    def get_coordinator(self, coordinator: str) -> Coordinator:
        key, organisation, place = self._coordinator(coordinator, "GetCoordinator")

        async def read() -> tuple[Any, LogCounts]:
            org = await self._organisation(organisation, place[1])
            return await org.coordinators.state(key), await org.conversations.counts(
                key
            )

        state, counts = self._coordinators_run(read)
        return _coordinator(state, counts, place[1])

    def configure_coordinator(
        self,
        coordinator: str,
        enabled: bool,
        recipe: CoordinatorRecipe | None = None,
    ) -> Coordinator:
        if not isinstance(enabled, bool):
            raise WorkInvalid("`enabled` is true or false.")
        key, organisation, place = self._coordinator(
            coordinator, "ConfigureCoordinator"
        )
        chosen = _recipe(recipe)
        reach = [place[0]]
        if key.kind is Kind.ORGANISATION:
            # Read on the host's loop, named here: an IAM read never runs on that loop, nor a call that waits for it.
            async def home_of() -> tuple[int, str | None] | None:
                org = await self._organisation(organisation, place[1])
                home = await org.coordinators.home_project()
                if home is None:
                    return None
                return home, await self.host.project_workspace(home)

            found = self._coordinators_run(home_of)
            if found is not None and found[1] is not None:
                reach.append(self._project_name(found[0], found[1]))

        async def configure() -> tuple[Any, LogCounts]:
            org = await self._organisation(organisation, place[1])
            state = await org.switch(key, enabled, chosen, by=key.person, reach=reach)
            return state, await org.conversations.counts(key)

        state, counts = self._coordinators_run(configure)
        self._record(
            "configure_coordinator",
            place[1] or organisation,
            coordinator=coordinator,
            person=key.person,
            enabled=enabled,
        )
        return _coordinator(state, counts, place[1])

    def read_coordinator_log(
        self,
        coordinator: str,
        thread_id: int | None = None,
        before: int | None = None,
        limit: int = coordinator_models.LOG_PAGE,
    ) -> CoordinatorLog:
        key, organisation, place = self._coordinator(coordinator, "GetCoordinator")
        thread = _optional_id(thread_id, "thread_id")

        async def read() -> CoordinatorLog:
            org = await self._organisation(organisation, place[1])
            if thread is None:
                entries, more = await org.conversations.page(key, before, limit)
                unread = (await org.conversations.counts(key)).unread
            else:
                entries, more = await org.threads.page(key, thread, before, limit)
                view = await org.threads.view(await org.threads.of(key, thread))
                unread = view.tally.unread
            mark = await org.conversations.read_mark(key, thread)
            return CoordinatorLog(
                tuple(_entry(entry) for entry in entries), more, mark, unread
            )

        return self._coordinators_run(read)

    def mark_coordinator_read(
        self, coordinator: str, up_to: int, thread_id: int | None = None
    ) -> CoordinatorLog:
        key, organisation, place = self._coordinator(coordinator, "TalkToCoordinator")
        thread = _optional_id(thread_id, "thread_id")

        async def mark() -> CoordinatorLog:
            org = await self._organisation(organisation, place[1])
            if thread is None:
                unread = (
                    await org.conversations.mark_read(key, up_to, key.person)
                ).unread
            else:
                view = await org.threads.mark_read(key, thread, up_to, key.person)
                unread = view.tally.unread
            mark = await org.conversations.read_mark(key, thread)
            return CoordinatorLog((), False, mark, unread)

        return self._coordinators_run(mark)

    def talk_to_coordinator(
        self, coordinator: str, text: str, thread_id: int | None = None
    ) -> CoordinatorLogEntry:
        key, organisation, place = self._coordinator(coordinator, "TalkToCoordinator")
        thread = _optional_id(thread_id, "thread_id")
        author = self._name()
        own = _in_person(key.person)

        async def talk() -> LogEntry:
            org = await self._organisation(organisation, place[1])
            if thread is None:
                return await org.conversations.message(
                    key, author, text, key.person, in_person=own
                )
            return await org.threads.message(
                key, thread, author, text, key.person, in_person=own
            )

        entry = self._coordinators_run(talk)
        self._record(
            "talk_to_coordinator",
            place[1] or organisation,
            coordinator=coordinator,
            person=key.person,
            thread=thread,
            entry=entry.id,
        )
        return _entry(entry)

    def wake_coordinator(self, coordinator: str) -> Coordinator:
        key, organisation, place = self._coordinator(coordinator, "TalkToCoordinator")
        why = WOKEN.format(name=self._name())
        own = _in_person(key.person)

        async def wake() -> tuple[Any, LogCounts]:
            org = await self._organisation(organisation, place[1])
            state = await org.conversations.wake(key, why, again=own)
            return state, await org.conversations.counts(key)

        state, counts = self._coordinators_run(wake)
        self._record(
            "wake_coordinator",
            place[1] or organisation,
            coordinator=coordinator,
            person=key.person,
        )
        return _coordinator(state, counts, place[1])

    # Threads

    def list_coordinator_threads(self, coordinator: str) -> list[CoordinatorThread]:
        key, organisation, place = self._coordinator(coordinator, "GetCoordinator")

        async def listed() -> list[ThreadView]:
            org = await self._organisation(organisation, place[1])
            return await org.threads.listed(key)

        return [_thread(view) for view in self._coordinators_run(listed)]

    def open_coordinator_thread(
        self,
        coordinator: str,
        title: str,
        text: str,
        project_ids: Sequence[int] = (),
        task_ids: Sequence[int] = (),
    ) -> CoordinatorThread:
        key, organisation, place = self._coordinator(coordinator, "TalkToCoordinator")
        opener = Opener(self._name(), principal_id=key.person)

        async def opened() -> ThreadView:
            org = await self._organisation(organisation, place[1])
            thread = await org.threads.open(
                key, title, text, opener, list(project_ids), list(task_ids)
            )
            return await org.threads.view(thread)

        view = self._coordinators_run(opened)
        self._record(
            "open_coordinator_thread",
            place[1] or organisation,
            coordinator=coordinator,
            person=key.person,
            thread=view.thread.id,
        )
        return _thread(view)

    def close_coordinator_thread(
        self, coordinator: str, thread_id: int
    ) -> CoordinatorThread:
        key, organisation, place = self._coordinator(coordinator, "TalkToCoordinator")
        thread = _id(thread_id, "thread_id")
        author = self._name()

        async def closed() -> ThreadView:
            org = await self._organisation(organisation, place[1])
            done = await org.threads.close(key, thread, author, key.person)
            return await org.threads.view(done)

        view = self._coordinators_run(closed)
        self._record(
            "close_coordinator_thread",
            place[1] or organisation,
            coordinator=coordinator,
            person=key.person,
            thread=thread,
        )
        return _thread(view)

    # Proposals

    def list_coordinator_proposals(self, coordinator: str) -> list[CoordinatorProposal]:
        key, organisation, place = self._coordinator(coordinator, "GetCoordinator")
        if key.kind is not Kind.PROJECT:
            return []  # proposals go to project coordinators alone

        async def listed() -> list[Proposal]:
            org = await self._organisation(organisation, place[1])
            return await org.proposals.open(key)

        return [_proposal(p) for p in self._coordinators_run(listed)]

    # Requests

    def list_coordinator_requests(
        self, workspace_id: str, answered: int = 0
    ) -> list[CoordinatorRequest]:
        if (
            isinstance(answered, bool)
            or not isinstance(answered, int)
            or not 0 <= answered <= MAX_ANSWERED_REQUESTS
        ):
            raise WorkInvalid(
                f"`answered` is a whole number from 0 to {MAX_ANSWERED_REQUESTS}."
            )
        person = _person()
        organisation = self._organisation_of(workspace_id)

        async def listed() -> list[tuple[Any, Approvers, int | None, str | None]]:
            org = await self._organisation(organisation, workspace_id)
            found = []
            for request in await org.requests.open():
                found.append(
                    (
                        request,
                        await org.requests.approvers(request),
                        await org.requests.project_of(request),
                        await self._workspace_of(request.key),
                    )
                )
            return found

        member: list[bool] = []  # read once, for the first of the organisation's

        def own(key: CoordinatorKey, workspace: str | None) -> bool:
            """Whether the caller may read this coordinator of theirs."""
            if key.kind is Kind.ORGANISATION:
                # Their organisation coordinator: theirs while they have a role in it (`_member`).
                if not member:
                    member.append(self._member(organisation, workspace_id))
                if not member[0]:
                    return False
            return self._allowed_coordinator(key, organisation, workspace)

        found = self._coordinators_run(listed)
        shown: list[CoordinatorRequest] = []
        for request, approvers, project_id, workspace in found:
            if request.person == person:
                if not own(request.key, workspace):
                    continue
            elif not (
                approvers.may_approve(person)
                and self._allowed_approver(project_id, organisation)
            ):
                continue
            shown.append(_request(request, approvers, person, workspace))
        if answered:
            shown += self._answered(organisation, workspace_id, person, answered, own)
        return shown

    def _answered(
        self,
        organisation: str,
        workspace_id: str,
        person: str,
        limit: int,
        own: Callable[[CoordinatorKey, str | None], bool],
    ) -> list[CoordinatorRequest]:
        """The `limit` requests settled last of the person's own coordinators, of those they may read (`own`) alone:
        the access is asked first, so the limit counts only what is shown."""

        async def configured() -> dict[CoordinatorKey, str | None]:
            org = await self._organisation(organisation, workspace_id)
            return {
                key: await self._workspace_of(key)
                for key in await org.coordinators.configured(person)
            }

        mine = {
            key: workspace
            for key, workspace in self._coordinators_run(configured).items()
            if own(key, workspace)
        }

        async def settled() -> list[Any]:
            org = await self._organisation(organisation, workspace_id)
            return await org.requests.last_settled(list(mine), limit)

        if not mine:
            return []
        # Settled: no one approves it any more, so who could is not read.
        return [
            _request(request, Approvers(person), person, mine[request.key])
            for request in self._coordinators_run(settled)
        ]

    def approve_coordinator_request(
        self, workspace_id: str, request_id: int
    ) -> CoordinatorRequest:
        return self._settle_request(workspace_id, request_id, approve=True)

    def decline_coordinator_request(
        self, workspace_id: str, request_id: int, reason: str | None = None
    ) -> CoordinatorRequest:
        return self._settle_request(workspace_id, request_id, approve=False, why=reason)

    def _settle_request(
        self,
        workspace_id: str,
        request_id: int,
        *,
        approve: bool,
        why: str | None = None,
    ) -> CoordinatorRequest:
        number = _id(request_id, "request_id")
        person = _person("ApproveRequest")
        organisation = self._organisation_of(workspace_id)

        async def read() -> tuple[Any, Approvers, int | None, str | None]:
            org = await self._organisation(organisation, workspace_id)
            request = await org.requests.get(number)
            return (
                request,
                await org.requests.approvers(request),
                await org.requests.project_of(request),
                await self._workspace_of(request.key),
            )

        request, approvers, project_id, workspace = self._coordinators_run(read)
        if request.person == person and request.key.kind is Kind.ORGANISATION:
            # Their organisation coordinator's: theirs while they have a role in it (`_member`).
            self._require_member(organisation, f"No request {number}", workspace_id)
        self._may_settle(
            approvers,
            number,
            person,
            approve,
            own=lambda: _coordinator_name(
                request.key, self._place(request.key, organisation, workspace)
            ),
            others=lambda: self._approver_name(project_id, organisation),
        )
        actor = self._actor()

        async def settle() -> Any:
            org = await self._organisation(organisation, workspace_id)
            if approve:
                return await org.requests.approve(number, by=actor)
            return await org.requests.decline(number, why, by=actor)

        settled = self._coordinators_run(settle)
        # Recorded where its coordinator is (the organisation's: the workspace named), whichever workspace named it.
        self._record(
            "approve_coordinator_request" if approve else "decline_coordinator_request",
            workspace or workspace_id,
            request=number,
            person=settled.person,
            state=settled.state.value,
        )
        return _request(settled, approvers, person, workspace)

    # Masters

    def get_master(self, workspace_id: str) -> MasterState:
        person, organisation = self._master(workspace_id, "GetCoordinator")

        async def read() -> Any:
            org = await self._organisation(organisation, workspace_id)
            return await org.master_agent.state(person)

        return _master(self._coordinators_run(read))

    def start_master(self, workspace_id: str) -> MasterState:
        return self._master_life(workspace_id, "start_master")

    def new_master(self, workspace_id: str) -> MasterState:
        return self._master_life(workspace_id, "new_master")

    def stop_master(self, workspace_id: str) -> MasterState:
        return self._master_life(workspace_id, "stop_master")

    def _master_life(self, workspace_id: str, action: str) -> MasterState:
        person, organisation = self._master(workspace_id, "TalkToCoordinator")
        actor = self._actor()
        assert actor is not None  # _person() checked it

        async def change() -> Any:
            agent = (await self._organisation(organisation, workspace_id)).master_agent
            if action == "start_master":
                return await agent.start(actor)
            if action == "new_master":
                return await agent.new(actor)
            return await agent.stop(person)

        state = self._coordinators_run(change)
        self._record(action, workspace_id, person=person)
        return _master(state)

    def list_master_requests(self, workspace_id: str) -> list[MasterRequest]:
        """The requests of the caller's own Masters (their person Master's, and each of their coordinators' Master's,
        that they may read), and those they may approve as a request approver."""
        person = _person()
        organisation = self._organisation_of(workspace_id)
        owns: dict[Any, bool] = {}

        def own(key: Any) -> bool:
            if "member" not in owns:
                owns["member"] = self._member(organisation, workspace_id)
            if key not in owns:
                owns[key] = owns["member"] and self._allowed_own_master(
                    key, organisation
                )
            return owns[key]

        async def listed() -> list[tuple[Any, Approvers | None, int | None]]:
            org = await self._organisation(organisation, workspace_id)
            pending, latest = await org.master.overview(MASTER_REQUESTS, person)
            found: dict[int, tuple[Any, Approvers | None, int | None]] = {}
            for request in pending:
                found[request.id] = (
                    request,
                    await org.master.approvers(request),
                    await org.master.project_of(request),
                )
            for request in latest:
                if request.master.person == person and request.id not in found:
                    found[request.id] = (request, None, None)
            return [found[number] for number in sorted(found, reverse=True)]

        shown: list[MasterRequest] = []
        for request, approvers, project_id in self._coordinators_run(listed):
            if request.master.person == person:
                if not own(request.master):
                    continue
            elif not (
                approvers is not None
                and approvers.may_approve(person)
                and self._allowed_approver(project_id, organisation)
            ):
                continue
            shown.append(_master_request(request, approvers, person))
        return shown

    def approve_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequest:
        return self._answer_master(workspace_id, request_id, comment, approve=True)

    def deny_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequest:
        return self._answer_master(workspace_id, request_id, comment, approve=False)

    def _answer_master(
        self,
        workspace_id: str,
        request_id: int,
        comment: str | None,
        *,
        approve: bool,
    ) -> MasterRequest:
        if comment is not None and (
            not isinstance(comment, str) or len(comment) > MAX_COMMENT
        ):
            raise WorkInvalid(f"A comment is text of {MAX_COMMENT} characters at most.")
        number = _id(request_id, "request_id")
        person = _person("ApproveRequest")
        organisation = self._organisation_of(workspace_id)
        request, approvers = self._master_request(
            organisation, workspace_id, number, person, approve=approve
        )
        actor = self._actor()

        async def answer() -> Any:
            master = (await self._organisation(organisation, workspace_id)).master
            if approve:
                return await master.approve(number, comment, by=actor)
            return await master.deny(number, comment, by=actor)

        answered = self._coordinators_run(answer)
        self._record(
            "approve_master_request" if approve else "deny_master_request",
            workspace_id,
            request=number,
            person=request.master.person,
            state=answered.state.value,
        )
        return _master_request(answered, approvers, person)

    def read_master_output(self, workspace_id: str, request_id: int) -> str:
        number = _id(request_id, "request_id")
        person = _person()
        organisation = self._organisation_of(workspace_id)
        request, _ = self._master_request(
            organisation, workspace_id, number, person, approve=None
        )
        return (request.outcome.output if request.outcome is not None else None) or ""

    def _master_request(
        self,
        organisation: str,
        workspace_id: str,
        number: int,
        person: str,
        *,
        approve: bool | None,
    ) -> tuple[Any, Approvers]:
        """The request, when the caller may see it: its Master's person (`GetCoordinator` on their Master, or
        `ApproveRequest` to answer it), or a request approver it names (`approve` None: one who may approve it).
        WorkNotFound else."""
        missing = f"No request {number}"

        async def read() -> tuple[Any, Approvers, int | None]:
            master = (await self._organisation(organisation, workspace_id)).master
            request = await master.request(number)
            return (
                request,
                await master.approvers(request),
                await master.project_of(request),
            )

        request, approvers, project_id = self._coordinators_run(read)
        if request.master.person == person:
            # Their own Masters are theirs through a workspace of their own.
            self._require_member(organisation, missing, workspace_id)

        def own() -> str:
            return self._master_owner_name(request.master, organisation)

        if approve is None:
            # Its output: its Master's person reads it, or a request approver it names.
            if request.master.person == person:
                self._require_own("GetCoordinator", own, missing)
                return request, approvers
            approve = True
        self._may_settle(
            approvers,
            number,
            person,
            approve,
            own=own,
            others=lambda: self._approver_name(project_id, organisation),
        )
        return request, approvers

    def _may_settle(
        self,
        approvers: Approvers,
        number: int,
        person: str,
        approve: bool,
        *,
        own: Callable[[], str],
        others: Callable[[], str],
    ) -> None:
        """Whether the caller (`person`) may settle a request that way, as the approvers rule (`approvers.py`) names
        them. Its person holds `ApproveRequest` on their own coordinator or Master, and is refused (PermissionDenied,
        the rule's why) a request whose step needs a right they lack. Another caller is one of the request approvers
        it names, with `ApproveRequest` on its project: WorkNotFound for any other."""
        missing = f"No request {number}"
        may = (
            approvers.may_approve(person) if approve else approvers.may_decline(person)
        )
        if person == approvers.person:
            self._require_own("ApproveRequest", own, missing)
            if not may:
                raise PermissionDeniedError(
                    self._guard.action("ApproveRequest"),
                    own(),
                    message=approvers.refusal(number, person, approve),
                )
            return
        if not may:
            raise WorkNotFound(missing)
        self._require("ApproveRequest", others, missing)

    # Settings › Coordinators

    def get_coordinator_settings(self, workspace_id: str) -> CoordinatorSettings:
        organisation = self._settings_of(workspace_id)

        async def read() -> CoordinatorSettings:
            org = await self._organisation(organisation, workspace_id)
            return _settings(
                await org.coordinators.settings(), await org.master_agent.settings()
            )

        return self._coordinators_run(read)

    def update_coordinator_settings(
        self, workspace_id: str, settings: CoordinatorSettings
    ) -> CoordinatorSettings:
        organisation = self._settings_of(workspace_id)
        chosen = _domain_settings(settings)
        master = _recipe(settings.master_recipe)
        assert master is not None

        async def update() -> CoordinatorSettings:
            org = await self._organisation(organisation, workspace_id)
            # The Masters' recipe is checked before anything is saved: a refusal changes nothing. They run in the home
            # project.
            masters = await org.master_agent.check(
                master_models.MasterSettings(
                    chosen.home_project, master.provider, master.model, master.effort
                )
            )
            # The version read must be the stored one, the first one (0) too.
            if chosen.version != (await org.coordinators.settings()).version:
                raise WorkConflict(SETTINGS_CHANGED)
            await org.coordinators.configure_settings(chosen)
            saved = await org.coordinators.settings()
            masters = await org.master_agent.configure(
                dataclasses.replace(masters, project_id=saved.home_project)
            )
            return _settings(saved, masters)

        saved = self._coordinators_run(update)
        self._record(
            "update_coordinator_settings",
            workspace_id,
            organisation=organisation,
            home_project=saved.home_project,
        )
        return saved

    # The organisation and IAM

    def _settings_of(self, workspace_id: str) -> str:
        organisation = self._organisation_of(workspace_id)
        self._require(
            "UpdateCoordinatorSettings",
            lambda: resource_name(
                SERVICE,
                COORDINATOR_SETTINGS,
                NEW_ID,
                container=self._organisation_name(organisation),
            ),
            f"No workspace {workspace_id}",
        )
        return organisation

    def _organisation_of(self, workspace_id: str) -> str:
        """The organisation of a workspace IAM knows; WorkNotFound else."""
        if not isinstance(workspace_id, str) or not workspace_id:
            raise WorkInvalid("Name a workspace.")
        self._workspace_name(workspace_id)
        return self.organisation_of(workspace_id)

    def _master(self, workspace_id: str, action: str) -> tuple[str, str]:
        person = _person(action)
        organisation = self._organisation_of(workspace_id)
        self._require_member(
            organisation, f"No Master in workspace {workspace_id}", workspace_id
        )
        self._require_own(
            action,
            lambda: self._master_name(person, organisation),
            f"No Master in workspace {workspace_id}",
        )
        return person, organisation

    def _coordinator(
        self, coordinator: str, action: str
    ) -> tuple[CoordinatorKey, str, tuple[str, str | None]]:
        """The caller's coordinator that `coordinator` names, once the caller holds `action` on it: its key, its
        organisation, and its place (its IAM container, its workspace)."""
        key = _key(coordinator, _person(action))
        if key.kind is Kind.ORGANISATION:
            organisation = str(key.id)
            if (
                self._iam() is not None
                and self._organisation_container(organisation) is None
            ):
                raise WorkNotFound(f"No coordinator {coordinator}")
            self._require_member(organisation, f"No coordinator {coordinator}")
            place = self._place(key, organisation)
        elif key.kind is Kind.WORKSPACE:
            organisation = self._organisation_of(str(key.id))
            place = self._place(key, organisation, str(key.id))
        else:
            workspace = self._project_workspace(key.project_id)
            organisation = self.organisation_of(workspace)
            place = self._place(key, organisation, workspace)
        self._require_own(
            action,
            lambda: _coordinator_name(key, place),
            f"No coordinator {coordinator}",
        )
        return key, organisation, place

    def _require_member(
        self,
        organisation: str,
        missing: str,
        workspace: str | None = None,
        *,
        person: str | None = None,
    ) -> None:
        if not self._member(organisation, workspace, person=person):
            raise WorkNotFound(missing)

    def _member(
        self,
        organisation: str,
        workspace: str | None = None,
        *,
        person: str | None = None,
    ) -> bool:
        """Whether the caller (or `person`) has a role in the organisation: they list projects at it, or in
        `workspace`, the one that names it, else in one of its workspaces they list. Their organisation coordinator
        and Master are theirs wherever IAM's personal grant reaches (`roles.PERSONAL_PLACED`): this keeps them to the
        organisations they belong to, named through a workspace of their own.

        With `person`, decided in that person's own context, not in the call's: an agent session's key is narrowed
        to the agents' own actions, and an agent's account is not its person. Only ever a refusal: it grants nothing.
        In process only: with an IAM elsewhere, False (no work agent acts then: `iam_not_here`)."""
        iam = self._iam()
        if iam is None:
            return True
        if person is None:
            return self._lists_projects(iam, organisation, workspace)
        if getattr(iam, "authorizer", None) is None:
            return False
        context = CallContext(
            principal=owner_principal(person, frozenset(SERVICE_ACCOUNTS))
        )
        with use_call_context(context):
            return self._lists_projects(iam, organisation, workspace)

    def _lists_projects(
        self, iam: Any, organisation: str, workspace: str | None
    ) -> bool:
        """The organisation first, then the workspace named, else its workspaces a page at a time: the first place
        that answers yes ends it."""
        container = self._organisation_container(organisation)
        if container is None:
            return False
        action = self._guard.action("ListProjects")

        def lists(places: Sequence[str]) -> bool:
            projects = [
                resource_name(SERVICE, PROJECT, NEW_ID, container=place)
                for place in places
            ]
            return bool(projects) and bool(iam.filter(action, projects).allowed)

        if lists([container]):
            return True
        if workspace is not None:
            return lists([self._workspace_name(workspace)])
        cursor: str | None = None
        while True:
            page = iam.list_resources(*WORKSPACE_STEP, scope=container, cursor=cursor)
            if lists([item.name for item in page.items]):
                return True
            cursor = page.next_cursor
            if cursor is None:
                return False

    def _require_own(self, action: str, name: Callable[[], str], missing: str) -> None:
        """`action` on the caller's own coordinator or Master. A personal resource is visible to its person, even in
        a place they can't reach: a refusal there is WorkNotFound, as is a refused read. A refused write is
        PermissionDenied for a caller who may read it (`GetCoordinator`) alone."""
        iam = self._iam()
        if iam is None:
            return
        resource = name()
        if iam.authorize(self._guard.action(action), resource).allowed:
            return
        if (
            action != "GetCoordinator"
            and iam.authorize(self._guard.action("GetCoordinator"), resource).allowed
        ):
            raise PermissionDeniedError(self._guard.action(action), resource)
        raise WorkNotFound(missing)

    def _place(
        self, key: CoordinatorKey, organisation: str, workspace: str | None = None
    ) -> tuple[str, str | None]:
        """A coordinator's IAM container and its workspace (None for the organisation's)."""
        if key.kind is Kind.PROJECT:
            workspace = workspace or self._project_workspace(key.project_id)
            return self._project_name(key.project_id, workspace), workspace
        if key.kind is Kind.WORKSPACE:
            return self._workspace_name(str(key.id)), str(key.id)
        return self._organisation_name(organisation), None

    async def _workspace_of(self, key: CoordinatorKey) -> str | None:
        """On the host's loop: the workspace of a coordinator's place (None for the organisation's, or a project
        gone)."""
        if key.kind is Kind.PROJECT:
            return await self.host.project_workspace(key.project_id)
        if key.kind is Kind.WORKSPACE:
            return str(key.id)
        return None

    def _organisation_container(self, organisation: str) -> str | None:
        iam = self._iam()
        return (
            iam.container(*ORGANISATION_STEP, organisation) if iam is not None else None
        )

    def _organisation_name(self, organisation: str) -> str:
        return self._organisation_container(organisation) or container_name(
            *ORGANISATION_STEP, organisation
        )

    def _master_name(self, person: str, organisation: str) -> str:
        return resource_name(
            SERVICE, MASTER, person, container=self._organisation_name(organisation)
        )

    def _actor(self) -> Actor:
        """The caller, with the name people know them by: the call's, else the display name IAM keeps, else IAM's name
        of them, else their id. Never their email: the name goes in chats, the task history and refusals that other
        project members read. A read of IAM that fails never fails the operation: the id names them then."""
        actor = _actor()
        if actor.name != actor.id:
            return actor
        iam = self._iam()
        if iam is None:
            return actor
        try:
            record = person_record(iam, actor.id)  # the caller's own record
        except Exception:  # a name never fails an operation
            log.warning("No name read for %s: its id names it", actor.id, exc_info=True)
            return actor
        return Actor(actor.id, record.display_name or record.name or actor.name)

    def _name(self) -> str:
        return self._actor().name

    def _master_owner_name(self, key: Any, organisation: str) -> str:
        """Where its person's rights on a Master's requests are: their own Master's resource for a person Master, and
        for a coordinator's Master, that coordinator's.
        WorkNotFound when its project is gone."""
        if key.kind is master_models.MasterKind.PERSON:
            return self._master_name(key.person, organisation)
        coordinator = _coordinator_of_master(key)
        return _coordinator_name(coordinator, self._place(coordinator, organisation))

    def _allowed_own_master(self, key: Any, organisation: str) -> bool:
        try:
            name = self._master_owner_name(key, organisation)
        except WorkNotFound:
            return False
        return self._allowed("GetCoordinator", lambda: name)

    def _approver_name(self, project_id: int | None, organisation: str) -> str:
        """Where a request approver holds `ApproveRequest`: the request's project, else the organisation's projects."""
        if project_id is not None:
            return self._project_name(project_id, self._project_workspace(project_id))
        return resource_name(
            SERVICE, PROJECT, NEW_ID, container=self._organisation_name(organisation)
        )

    def _allowed_coordinator(
        self, key: CoordinatorKey, organisation: str, workspace: str | None = None
    ) -> bool:
        try:
            place = self._place(key, organisation, workspace)
        except WorkNotFound:
            return False  # its project or workspace is gone
        return self._allowed("GetCoordinator", lambda: _coordinator_name(key, place))

    def _allowed_approver(self, project_id: int | None, organisation: str) -> bool:
        try:
            name = self._approver_name(project_id, organisation)
        except WorkNotFound:
            return False
        return self._allowed("ApproveRequest", lambda: name)

    async def _organisation(
        self, organisation: str, workspace: str | None = None
    ) -> OrganisationWork:
        """On the host's loop: the organisation's composition, with `workspace` composed first (its coordinators'
        places hold it then)."""
        if workspace is not None:
            await self.host.workspace(workspace)
        try:
            return await self.host.organisation(organisation)
        except KeyError:
            raise WorkNotFound(NO_COORDINATORS) from None

    def _coordinators_run(self, operation: Callable[[], Awaitable[T]]) -> T:
        """Runs it on the host, with the coordinators' and the Masters' errors as the service's."""

        async def run() -> T:
            try:
                return await operation()
            except (WorkError, PermissionDeniedError):
                raise
            except (
                coordinator_models.SettingsChanged,
                master_models.RequestChanged,
            ) as changed:
                raise WorkConflict(str(changed)) from changed
            except (
                request_models.RightsUnread,
                master_models.RightsUnread,
            ) as unread:
                # Nothing was decided: retriable, as a read error is.
                raise WorkUnavailable(str(unread)) from unread
            except (
                coordinator_models.CoordinatorNotFound,
                request_models.RequestNotFound,
                master_models.RequestNotFound,
                coordinator_models.OutOfScope,
                master_models.NotMine,
            ) as missing:
                raise WorkNotFound(str(missing)) from missing
            except (
                coordinator_models.CoordinatorError,
                master_models.MasterError,
            ) as refused:
                raise WorkInvalid(str(refused)) from refused
            except LookupError as fault:
                # A fault (a key or an index a bug misses), not a missing resource: the service's `_run` would call
                # any LookupError not found.
                raise RuntimeError(f"{type(fault).__name__}: {fault}") from fault

        return self._run(run)


# The caller


def _person(action: str = "GetCoordinator") -> str:
    """The call's person; a call with none (anonymous, or not a person's id) is refused `work:<action>`, the one its
    operation needs."""
    person = call_subject()
    if person is None or not coordinator_models.valid_person(person):
        raise PermissionDeniedError(f"work:{action}", "coordinator", message=NO_PERSON)
    return person


def _in_person(person: str) -> bool:
    """Whether the call is its person's own act, in person (Nexus for its signed-in person, their own credential): it
    starts their coordinator after a failed start too. Not an agent's session key, a personal API key or a service
    account acting for them: their call queues its text and waits as a wake of the work service does."""
    return in_person(current_call_context(), person)


def person_record(iam: IIAMService, person: str) -> PrincipalRecord:
    """IAM's record of the person that calls name `person` (`call_subject()`): by their principal id, or, for a user of
    the old Nexus login, by their Nexus id, which only `resolve_user` knows. A principal that is not a user has its own
    record. IAMNotFoundError for an id IAM does not know."""
    return iam.resolve_user(person) or iam.get_principal(person)


def _actor() -> Actor:
    context = current_call_context()
    person = _person()
    principal = context.user or context.principal
    return Actor(person, principal.name or person)


# Names and keys


def _key(coordinator: str, person: str) -> CoordinatorKey:
    """`project:3`, `workspace:w1` or `organisation:o1`, for `person`; with its person too (`project:3:<person>`,
    as its domain writes a key), the caller's alone: WorkNotFound for another person's. WorkInvalid for any other
    text."""
    if not isinstance(coordinator, str):
        raise WorkInvalid(
            "Name a coordinator: project:<id>, workspace:<id> or organisation:<id>."
        )
    kind, colon, rest = coordinator.partition(":")
    ident, _, whose = rest.partition(":")
    if not colon or kind not in COORDINATOR_KINDS or not ident or ":" in whose:
        raise WorkInvalid(
            f"{coordinator!r} names no coordinator: project:<id>, workspace:<id> or organisation:<id>."
        )
    if whose and whose != person:
        raise WorkNotFound(f"No coordinator {coordinator}")
    try:
        if kind == Kind.PROJECT.value:
            if not ident.isascii() or not ident.isdigit():
                raise ValueError(ident)
            return CoordinatorKey(Kind.PROJECT, int(ident), person)
        return CoordinatorKey(Kind(kind), ident, person)
    except ValueError:
        raise WorkInvalid(f"{coordinator!r} names no coordinator.") from None


def _key_text(key: CoordinatorKey) -> str:
    return f"{key.kind.value}:{key.id}"


def _coordinator_of_master(key: Any) -> CoordinatorKey:
    """The coordinator whose Master `key` is."""
    kinds = {
        master_models.MasterKind.PROJECT: Kind.PROJECT,
        master_models.MasterKind.WORKSPACE: Kind.WORKSPACE,
        master_models.MasterKind.ORGANISATION: Kind.ORGANISATION,
    }
    return CoordinatorKey(kinds[key.kind], key.id, key.person)


def _coordinator_name(key: CoordinatorKey, place: tuple[str, str | None]) -> str:
    return resource_name(
        SERVICE,
        COORDINATOR,
        [key.person, _key_text(key)],
        kind="path",
        container=place[0],
    )


def _id(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise WorkInvalid(f"`{name}` is a positive whole number.")
    return value


def _optional_id(value: object, name: str) -> int | None:
    return None if value is None else _id(value, name)


# Models


def _plain(value: Any) -> Any:
    """A domain value as JSON values: dataclasses as objects, enums as their values, times as ISO text."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)
        }
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _recipe(recipe: CoordinatorRecipe | None) -> Recipe | None:
    if recipe is None:
        return None
    if not isinstance(recipe.provider, str) or not recipe.provider.strip():
        raise WorkInvalid("A recipe names an agent provider.")
    return Recipe(recipe.provider, recipe.model or None, recipe.effort or None)


def _port_recipe(recipe: Any) -> CoordinatorRecipe:
    return CoordinatorRecipe(recipe.provider, recipe.model, recipe.effort)


def _coordinator(state: Any, counts: LogCounts, workspace: str | None) -> Coordinator:
    key: CoordinatorKey = state.key
    return Coordinator(
        key=_key_text(key),
        kind=key.kind.value,
        label=state.label,
        enabled=state.enabled,
        recipe=_port_recipe(state.recipe),
        inherits=state.inherits,
        live=state.live,
        starting=state.starting,
        session_id=state.session_id,
        resumes=state.resumes,
        queued=state.queued,
        error=state.error,
        unread=counts.unread,
        escalations=counts.escalations,
        open_items=counts.open_items,
        proposals=counts.proposals,
        requests=counts.requests,
        workspace_id=workspace,
        project_id=key.project_id if key.kind is Kind.PROJECT else None,
    )


def _entry(entry: LogEntry) -> CoordinatorLogEntry:
    details = {
        name: _plain(value)
        for name in ("settled", "request", "master", "thread", "lost")
        if (value := getattr(entry, name)) is not None
    }
    return CoordinatorLogEntry(
        id=entry.id,
        kind=entry.kind.value,
        text=entry.text,
        at=entry.at,
        author=entry.author,
        recipient=entry.recipient,
        task_id=entry.task_id,
        thread_id=entry.thread_id,
        details=details,
    )


def _thread(view: ThreadView) -> CoordinatorThread:
    thread = view.thread
    return CoordinatorThread(
        id=thread.id,
        coordinator=_key_text(thread.key),
        title=thread.title,
        status=thread.status.value,
        opened_at=thread.opened_at,
        updated_at=thread.updated_at,
        opener=thread.opener.name,
        summary=thread.summary,
        ended_at=thread.ended_at,
        project_ids=tuple(thread.projects),
        task_ids=tuple(thread.tasks),
        unread=view.tally.unread,
        live=view.run.live,
        starting=view.run.starting,
        session_id=view.run.session_id,
        error=view.run.error,
    )


def _proposal(proposal: Proposal) -> CoordinatorProposal:
    return CoordinatorProposal(
        id=proposal.id,
        project_id=proposal.project_id,
        origin_id=proposal.origin_id,
        by=proposal.by,
        title=proposal.title,
        description=proposal.description,
        at=proposal.at,
        state=proposal.state.value,
        task_id=proposal.task_id,
        reason=proposal.reason,
    )


def _request(
    request: Any, approvers: Approvers, caller: str, workspace: str | None
) -> CoordinatorRequest:
    yours = request.person == caller
    open_ = request.state is request_models.RequestState.OPEN
    return CoordinatorRequest(
        id=request.id,
        person=request.person,
        kind=request.kind.value,
        reason=request.reason,
        state=request.state.value,
        at=request.at,
        task_id=request.task_id,
        steps=request.step_names,
        needs=tuple(approvers.needs),
        coordinator=_key_text(request.key),
        settled_at=request.settled_at,
        outcome=request.outcome,
        ran=request.ran,
        settled_by=request.settled_by.id if request.settled_by is not None else None,
        yours=yours,
        may_approve=open_ and approvers.may_approve(caller),
        may_decline=open_ and approvers.may_decline(caller),
        says=request.says,
        workspace_id=workspace,
    )


def _action(action: Any) -> dict[str, Any]:
    if isinstance(action, master_models.ApiAction):
        return {
            "kind": "api",
            "method": action.method,
            "path": action.path,
            "body": _plain(action.body),
        }
    if isinstance(action, master_models.GitAction):
        return {
            "kind": "git",
            "project_id": action.place.project_id,
            "task_id": action.place.task_id,
            "argv": list(action.argv),
        }
    return {"kind": "unknown"}


def _master_request(
    request: Any, approvers: Approvers | None, caller: str
) -> MasterRequest:
    outcome = request.outcome
    pending = request.state is master_models.RequestState.PENDING
    return MasterRequest(
        id=request.id,
        person=request.master.person,
        master="Master"
        if request.master.personal
        else (request.master_label or "Master"),
        action=_action(request.action),
        why=request.why,
        created_at=request.created_at,
        expires_at=request.expires_at,
        state=request.state.value,
        comment=request.comment,
        decided_at=request.decided_at,
        decided_by=request.decided_by.id if request.decided_by is not None else None,
        finished_at=request.finished_at,
        status=outcome.status if outcome is not None else None,
        code=outcome.code if outcome is not None else None,
        error=outcome.error if outcome is not None else None,
        has_output=outcome is not None
        and (bool(outcome.output) or outcome.output_omitted),
        needs=tuple(approvers.needs) if approvers is not None else (),
        yours=request.master.person == caller,
        may_approve=pending and approvers is not None and approvers.may_approve(caller),
        may_decline=pending and approvers is not None and approvers.may_decline(caller),
    )


def _master(state: Any) -> MasterState:
    return MasterState(
        live=state.live,
        starting=state.starting,
        session_id=state.session_id,
        project_id=state.project_id,
        provider=state.provider,
        model=state.model,
        effort=state.effort,
        resumes=state.resumes,
        error=state.error,
        notice=state.notice,
        kept_session_ids=state.kept_session_ids,
    )


def _settings(
    settings: coordinator_models.CoordinatorSettings,
    masters: master_models.MasterSettings,
) -> CoordinatorSettings:
    return CoordinatorSettings(
        project_recipe=_port_recipe(settings.project_recipe),
        workspace_recipe=_port_recipe(settings.workspace_recipe),
        organisation_recipe=_port_recipe(settings.organisation_recipe),
        master_recipe=CoordinatorRecipe(
            masters.provider, masters.model, masters.effort
        ),
        wait_timeout_minutes=settings.wait_timeout_minutes,
        idle_stop_minutes=settings.idle_stop_minutes,
        quiet_minutes=settings.quiet_minutes,
        max_open_threads=settings.max_open_threads,
        home_project=settings.home_project,
        version=settings.version,
    )


def _domain_settings(
    settings: CoordinatorSettings,
) -> coordinator_models.CoordinatorSettings:
    recipes = {
        name: _recipe(getattr(settings, name))
        for name in ("project_recipe", "workspace_recipe", "organisation_recipe")
    }
    if (
        any(recipe is None for recipe in recipes.values())
        or settings.master_recipe is None
    ):
        raise WorkInvalid("Settings › Coordinators name a recipe of each kind.")
    return coordinator_models.CoordinatorSettings(
        project_recipe=recipes["project_recipe"],  # type: ignore[arg-type]
        workspace_recipe=recipes["workspace_recipe"],  # type: ignore[arg-type]
        organisation_recipe=recipes["organisation_recipe"],  # type: ignore[arg-type]
        wait_timeout_minutes=settings.wait_timeout_minutes,
        idle_stop_minutes=settings.idle_stop_minutes,
        quiet_minutes=settings.quiet_minutes,
        max_open_threads=settings.max_open_threads,
        home_project=settings.home_project,
        version=settings.version,
    )
