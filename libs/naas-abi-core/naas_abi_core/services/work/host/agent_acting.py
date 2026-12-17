"""Who each call of a work agent runs as, and its record: the coordinators' and the Masters' launchers on the
`agent_session` service, each call made as the agent's account on behalf of its person.

- **A coordinator** acts as `coordinator/<org>/<person>/<kind>:<id>`, from the consent its person gave at its switch-on
  (stored on its config). **A thread's agent** as `thread/<org>/<person>/<org>:<thread>`, opened at its start from its
  coordinator's consent, its reach the projects of its thread (as the thread store gives them to the launch); its
  other calls (a stop, a prompt, a read) only mint a delegation and never change the account. **A Master** as `master/<org>/<person>`, its reach the
  organisation: a coordinator's Master from its coordinator's consent; a person's own Master from its start by its
  person (`MasterSession.by`, the person themselves). `AgentAccounts.acting` mints the delegation of each call in
  process (in a worker thread: IAM is sync); it is never stored.
- **No delegation** (no consent, the account switched off or deleted, the person suspended or deleted, its place or
  project gone: `CANT_MINT`): a start is refused with the reason (`StartRefused`, which the coordinator's state
  shows); a prompt is not delivered. A stop that
  the agent's account can no longer make (its consent was just revoked by a switch-off, its person lost the right) is
  the system's: it is made as the work service's account, which cancels the turns of the sessions placed under a
  `work:project` (a project coordinator's, an organisation coordinator's and a Master's, in the home project). A
  workspace coordinator's session is in its workspace, out of that account's reach: its agent stops when the
  `agent_session` service stops it for being idle.
- **History.** Each start, stop and prompt is recorded (`work.coordinator_started`, `_stopped`, `_prompted`,
  `work.master_started`, ...) with the account and the person it acted for.
- **Without accounts.** A host without IAM (tests, a single-user engine): a call acts as the engine for its person.
  A host whose IAM is not in this engine (a client engine): no call acts, as none could be checked against the
  account's policy (`NotActing`, `iam_not_here`): a start is refused, saying why.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.iam import agent_accounts
from naas_abi_core.services.iam.IAMPorts import IAMError, PermissionDeniedError
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.work.coordinators.domain.models import (
    ChatKey,
    CoordinatorKey,
    CoordinatorLaunch,
    Kind,
    Launched,
    NotDelivered,
    SeenAgent,
    StartRefused,
)
from naas_abi_core.services.work.host.agent_accounts import (
    WHY,
    AgentAccounts,
    ConsentLike,
    NotActing,
)
from naas_abi_core.services.work.master.domain.models import (
    Launched as MasterLaunched,
)
from naas_abi_core.services.work.master.domain.models import (
    MasterKey,
    MasterKind,
    MasterLaunch,
)
from naas_abi_core.services.work.master.domain.models import (
    SeenAgent as MasterSeen,
)
from naas_abi_core.services.work.master.domain.models import (
    StartRefused as MasterRefused,
)
from naas_abi_core.services.work.runs.domain.models import (
    SessionFailed,
    SessionUnavailable,
)
from naas_abi_core.services.work.WorkPorts import History, WorkError

log = logging.getLogger(__name__)

CANT_ACT = "It doesn't act: {why}."
# What making an agent's delegation can raise besides `NotActing`: a person suspended or deleted at IAM, a container
# gone, a project gone (`WorkNotFound`), a right refused.
CANT_MINT: tuple[type[Exception], ...] = (
    PermissionDeniedError,
    IAMError,
    ValueError,
    LookupError,
    WorkError,
)


@dataclass(frozen=True)
class GivenConsent:
    """A consent as `AgentAccounts.acting` reads it: who gave it."""

    by: str


def coordinator_account(organisation: str, key: CoordinatorKey) -> str:
    return agent_accounts.coordinator_account_name(
        organisation, key.person, f"{key.kind.value}:{key.id}"
    )


def thread_account(organisation: str, key: CoordinatorKey, thread: int) -> str:
    return agent_accounts.thread_account_name(
        organisation, key.person, f"{organisation}:{thread}"
    )


def master_account(organisation: str, person: str) -> str:
    return agent_accounts.master_account_name(organisation, person)


class AgentActing:
    """The context of each call of the work agents of one organisation. `accounts`: the agents' accounts (None: with
    `act_as_engine`, no IAM, and a call acts as the engine for its person; without it, an IAM not in this engine, and
    every call is refused, `NotActing`). `consent(key)`: a coordinator's stored consent.
    `project_container(project_id)`: a project's IAM container (a thread's reach), read in a worker thread.
    `organisation_container`: the organisation's (a Master's reach). `history` records each action."""

    def __init__(
        self,
        organisation: str,
        accounts: AgentAccounts | None,
        consent: Callable[[CoordinatorKey], Awaitable[ConsentLike | None]],
        project_container: Callable[[int], str] | None = None,
        organisation_container: str | None = None,
        history: History | None = None,
        *,
        act_as_engine: bool = True,
    ) -> None:
        self.organisation = organisation
        self._accounts = accounts
        self._act_as_engine = act_as_engine
        self._consent = consent
        self._project_container = project_container
        self._organisation_container = organisation_container
        self._history = history

    async def coordinator(self, key: CoordinatorKey) -> CallContext:
        """A coordinator's call, from its person's stored consent. NotActing when there is none to make."""
        return await self._mint(
            coordinator_account(self.organisation, key),
            key.person,
            await self._consent(key),
        )

    async def thread(
        self,
        key: CoordinatorKey,
        thread: int,
        projects: tuple[int, ...] = (),
        open_account: bool = False,
    ) -> CallContext:
        """A thread's agent's call, from its coordinator's consent. `open_account` (at its start): its account opened
        (or made active again) first, its reach the thread's `projects` (its coordinator's project when it follows none
        yet). Its other calls only mint: the account and its reach stay as its start made them."""
        consent = await self._consent(key)
        name = thread_account(self.organisation, key, thread)
        if open_account and self._accounts is not None:
            reach = await self._reach_of(projects)
            accounts = self._accounts
            await asyncio.to_thread(
                _as_engine, lambda: accounts.open_from(name, reach, consent)
            )
        return await self._mint(name, key.person, consent)

    async def master(
        self, key: MasterKey, by: str | None, open_account: bool
    ) -> CallContext:
        """A Master's call: a coordinator's Master from its coordinator's consent; a person's own from its start by its
        person (`by`). `open_account`: at its start, its account is opened (or made active again) first."""
        if key.personal:
            consent: ConsentLike | None = GivenConsent(by) if by == key.person else None
        else:
            consent = await self._consent(_coordinator_of(key))
        name = master_account(self.organisation, key.person)
        if open_account and self._accounts is not None:
            reach = [self._organisation_container or self.organisation]
            accounts = self._accounts
            await asyncio.to_thread(
                _as_engine, lambda: accounts.open_from(name, reach, consent)
            )
        return await self._mint(name, key.person, consent)

    async def _reach_of(self, projects: tuple[int, ...]) -> list[str]:
        if self._project_container is None:
            return []
        containers = self._project_container
        return await asyncio.to_thread(
            lambda: list(dict.fromkeys(containers(p) for p in projects[:64]))
        )

    async def _mint(
        self, name: str, person: str, consent: ConsentLike | None
    ) -> CallContext:
        if self._accounts is None:
            if not self._act_as_engine:
                # An IAM not in this engine: the account's policy and its Deny could not apply. Never the engine's.
                raise NotActing(name, "iam_not_here")
            return replace(
                current_call_context(),
                principal=service_account("engine"),
                on_behalf_of=user(person),
            )
        accounts = self._accounts

        def mint() -> CallContext:
            with accounts.acting(name, consent) as context:
                return context

        return await asyncio.to_thread(mint)

    def record(self, action: str, context: CallContext, **attributes: Any) -> None:
        """`work.<action>`, with the account and the person the call acted for."""
        if self._history is None:
            return
        try:
            with use_call_context(context):
                self._history.record(
                    action,
                    {
                        "account": context.principal.name or context.principal.id,
                        "account_id": context.principal.id,
                        "person": context.user.id if context.user else None,
                        "organisation": self.organisation,
                        **attributes,
                    },
                )
        except Exception:
            log.exception("work: the action %s was not recorded", action)


def _as_engine(call: Callable[[], Any]) -> Any:
    with as_service_account("engine"):
        return call()


def _coordinator_of(key: MasterKey) -> CoordinatorKey:
    kind = {
        MasterKind.PROJECT: Kind.PROJECT,
        MasterKind.WORKSPACE: Kind.WORKSPACE,
        MasterKind.ORGANISATION: Kind.ORGANISATION,
    }[key.kind]
    return CoordinatorKey(kind, key.id, key.person)


def _system() -> CallContext:
    """A stop the agent's account can no longer make: the work service's account's, for no person."""
    return replace(
        current_call_context(),
        principal=service_account(WORK_ACCOUNT),
        on_behalf_of=None,
        delegated_token=None,
    )


async def _stop_as(
    inner: Any,
    session_id: str,
    context: CallContext | None,
    close: bool = False,
    closer: str = "close",
) -> Any:
    """A stop (`close`: a close, and whether it closed one still open) as the agent's account; one it may no longer
    make (its person lost the right to the place) is the system's. `closer`: the inner launcher's close. A close by the account that closed nothing is
    asked again of the system: an account whose person left may no longer read the session, and the service answers
    that refused read as a session it doesn't know, never as an error."""
    end = getattr(inner, closer) if close else inner.stop
    if context is not None:
        try:
            with use_call_context(context):
                result = await end(session_id)
            if result or not close:
                return result
            log.info(
                "work: %s closes as the system: its account closed nothing", session_id
            )
        except (
            PermissionDeniedError,
            SessionFailed,
            SessionUnavailable,
            MasterRefused,
        ) as refused:
            log.info("work: %s ends as the system: %s", session_id, refused)
    with use_call_context(_system()):
        return await end(session_id)


class _Sessions:
    """Which agent each session is, as its launches named it; the rest from `resolve` (after a restart)."""

    def __init__(self, resolve: Callable[[str], Awaitable[Any | None]]) -> None:
        self._resolve = resolve
        self._known: dict[str, Any] = {}

    def remember(self, session_id: str, who: Any) -> None:
        self._known[session_id] = who

    async def of(self, session_id: str) -> Any | None:
        if (found := self._known.get(session_id)) is not None:
            return found
        found = await self._resolve(session_id)
        if found is not None:
            self._known[session_id] = found
        return found


class ActingCoordinatorLauncher:
    """`CoordinatorLauncher` with each call as the coordinator's (or its thread's) account, for its person.
    `inner`: `RunsCoordinatorLauncher` on `AgentSessionAgents`. `resolve(session_id)`: the chat of a session that no
    launch of this process named (the coordinators' saved sessions)."""

    def __init__(
        self,
        inner: Any,
        acting: AgentActing,
        resolve: Callable[[str], Awaitable[ChatKey | None]],
    ) -> None:
        self._inner = inner
        self._acting = acting
        self._sessions = _Sessions(resolve)

    def reported(self, session_id: str, state: Any) -> SeenAgent:
        result: SeenAgent = self._inner.reported(session_id, state)
        return result

    def last_seen(self, session_id: str) -> SeenAgent | None:
        """Its state as last read or reported, without a read: what the waits read of a coordinator's own session."""
        seen: SeenAgent | None = getattr(self._inner, "_seen", {}).get(session_id)
        return seen

    async def launch(self, launch: CoordinatorLaunch) -> Launched:
        key = launch.place.key
        chat = ChatKey(key, launch.thread.thread.id if launch.thread else None)
        try:
            if launch.thread is not None:
                projects = tuple(p.id for p in launch.thread.projects) or (
                    (key.project_id,) if key.kind is Kind.PROJECT else ()
                )
                context = await self._acting.thread(
                    key, launch.thread.thread.id, projects, open_account=True
                )
            else:
                context = await self._acting.coordinator(key)
        except CANT_MINT as refused:
            raise StartRefused(CANT_ACT.format(why=_why(refused))) from None
        with use_call_context(context):
            launched: Launched = await self._inner.launch(launch)
        self._sessions.remember(launched.session_id, chat)
        self._acting.record(
            "coordinator_started" if chat.thread is None else "thread_started",
            context,
            coordinator=str(key),
            thread=chat.thread,
            session_id=launched.session_id,
            resumed=launch.resume is not None,
        )
        return launched

    async def stop(self, session_id: str) -> None:
        chat = await self._sessions.of(session_id)
        context: CallContext | None = None
        if chat is not None:
            try:
                context = await self._context(chat)
            except CANT_MINT as refused:
                log.info("work: %s stops as the system: %s", chat, _why(refused))
        try:
            await _stop_as(self._inner, session_id, context)
        except (PermissionDeniedError, SessionFailed, SessionUnavailable) as failed:
            # Neither its account nor the system may stop it (a workspace coordinator's session): its state says so,
            # and a halt or a switch-off goes on with the other sessions.
            raise StartRefused(f"It couldn't be stopped: {failed}") from None
        if context is not None and chat is not None:
            self._acting.record(
                "coordinator_stopped" if chat.thread is None else "thread_stopped",
                context,
                coordinator=str(chat.coordinator),
                thread=chat.thread,
                session_id=session_id,
            )

    async def close_session(self, session_id: str) -> bool:
        """As `stop`, but its agent session closes: its sandbox is removed, and it never resumes. Its account's close,
        else the system's (`_stop_as`): the account of a person who left may no longer read the session. Whether it
        closed one still open."""
        chat = await self._sessions.of(session_id)
        context: CallContext | None = None
        if chat is not None:
            try:
                context = await self._context(chat)
            except CANT_MINT as refused:
                log.info("work: %s closes as the system: %s", chat, _why(refused))
        try:
            closed = bool(
                await _stop_as(
                    self._inner, session_id, context, close=True, closer="close_session"
                )
            )
        except (PermissionDeniedError, SessionFailed, SessionUnavailable) as failed:
            raise StartRefused(f"It couldn't be closed: {failed}") from None
        if closed:
            self._acting.record(
                "coordinator_closed"
                if chat is None or chat.thread is None
                else "thread_closed",
                context or _system(),
                coordinator=str(chat.coordinator) if chat is not None else None,
                thread=chat.thread if chat is not None else None,
                session_id=session_id,
            )
        return closed

    async def brief(self, session_id: str, text: str) -> bool:
        chat = await self._sessions.of(session_id)
        if chat is None:
            raise NotDelivered(
                "It didn't take the prompt: no coordinator has this agent session."
            )
        try:
            context = await self._context(chat)
        except CANT_MINT as refused:
            raise NotDelivered(CANT_ACT.format(why=_why(refused))) from None
        with use_call_context(context):
            taken: bool = await self._inner.brief(session_id, text)
        if taken:
            self._acting.record(
                "coordinator_prompted" if chat.thread is None else "thread_prompted",
                context,
                coordinator=str(chat.coordinator),
                thread=chat.thread,
                session_id=session_id,
            )
        return taken

    async def seen(self, session_id: str) -> SeenAgent | None:
        chat = await self._sessions.of(session_id)
        context: CallContext | None = None
        if chat is not None:
            try:
                context = await self._context(chat)
            except CANT_MINT as refused:
                _log_unexpected(refused)
                context = None
        with use_call_context(context or _system()):
            result: SeenAgent | None = await self._inner.seen(session_id)
        return result

    async def _context(self, chat: ChatKey) -> CallContext:
        """The delegation of a call after the start: minted only, the account unchanged."""
        if chat.thread is None:
            return await self._acting.coordinator(chat.coordinator)
        return await self._acting.thread(chat.coordinator, chat.thread)


class ActingAgentLauncher:
    """The Masters' `AgentLauncher` with each call as the Master's account, for its person. `inner`: `RunsAgentLauncher`
    on `AgentSessionAgents`. `resolve(session_id)`: the Master's key and whom it runs for, for a session that no launch
    of this process named (the Masters' saved sessions)."""

    def __init__(
        self,
        inner: Any,
        acting: AgentActing,
        resolve: Callable[[str], Awaitable[tuple[MasterKey, str | None] | None]],
        key_of: Callable[[MasterLaunch], Awaitable[MasterKey | None]],
    ) -> None:
        self._inner = inner
        self._acting = acting
        self._sessions = _Sessions(resolve)
        self._key_of = key_of

    def reported(self, session_id: str, state: Any) -> MasterSeen:
        result: MasterSeen = self._inner.reported(session_id, state)
        return result

    def last_seen(self, session_id: str) -> MasterSeen | None:
        seen: MasterSeen | None = getattr(self._inner, "_seen", {}).get(session_id)
        return seen

    async def launch(self, launch: MasterLaunch) -> MasterLaunched:
        key = await self._key_of(launch)
        if key is None:
            raise MasterRefused("It couldn't start: no Master is starting for it.")
        by = launch.by.id if launch.by is not None else None
        try:
            context = await self._acting.master(key, by, open_account=True)
        except CANT_MINT as refused:
            raise MasterRefused(CANT_ACT.format(why=_why(refused))) from None
        with use_call_context(context):
            launched: MasterLaunched = await self._inner.launch(launch)
        self._sessions.remember(launched.session_id, (key, by))
        self._acting.record(
            "master_started",
            context,
            master=str(key),
            session_id=launched.session_id,
            resumed=launch.resume is not None,
            request_id=launch.request_id,
        )
        return launched

    async def stop(self, session_id: str) -> None:
        found = await self._sessions.of(session_id)
        context: CallContext | None = None
        if found is not None:
            try:
                context = await self._acting.master(found[0], found[1], False)
            except CANT_MINT as refused:
                log.info("work: a Master stops as the system: %s", _why(refused))
        await _stop_as(self._inner, session_id, context)
        if context is not None and found is not None:
            self._acting.record(
                "master_stopped", context, master=str(found[0]), session_id=session_id
            )

    async def close(self, session_id: str) -> bool:
        """As `stop`, but its agent session closes: its sandbox is removed, and it never resumes. Its account's close,
        else the system's: the account of a person who left may no longer act. Whether it closed one still open."""
        found = await self._sessions.of(session_id)
        context: CallContext | None = None
        if found is not None:
            try:
                context = await self._acting.master(found[0], found[1], False)
            except CANT_MINT as refused:
                log.info("work: a Master closes as the system: %s", _why(refused))
        closed = bool(await _stop_as(self._inner, session_id, context, close=True))
        if closed:
            self._acting.record(
                "master_closed",
                context or _system(),
                master=str(found[0]) if found is not None else None,
                session_id=session_id,
            )
        return closed

    async def brief(self, session_id: str, text: str) -> bool:
        found = await self._sessions.of(session_id)
        if found is None:
            raise MasterRefused(
                "It didn't take the prompt: no Master has this agent session."
            )
        try:
            context = await self._acting.master(found[0], found[1], False)
        except CANT_MINT as refused:
            raise MasterRefused(CANT_ACT.format(why=_why(refused))) from None
        with use_call_context(context):
            taken: bool = await self._inner.brief(session_id, text)
        if taken:
            self._acting.record(
                "master_prompted", context, master=str(found[0]), session_id=session_id
            )
        return taken

    async def seen(self, session_id: str) -> MasterSeen | None:
        found = await self._sessions.of(session_id)
        context: CallContext | None = None
        if found is not None:
            try:
                context = await self._acting.master(found[0], found[1], False)
            except CANT_MINT as refused:
                _log_unexpected(refused)
                context = None
        with use_call_context(context or _system()):
            result: MasterSeen | None = await self._inner.seen(session_id)
        return result


# The refusals that say why an agent may not act. Another one of `CANT_MINT` (a `ValueError`, a `LookupError`) can
# also be a fault: it is logged with its trace.
EXPECTED: tuple[type[Exception], ...] = (PermissionDeniedError, IAMError, WorkError)


def _why(refused: Exception) -> str:
    """The reason an agent may not act, as its state shows it."""
    if isinstance(refused, NotActing):
        return WHY.get(refused.reason, refused.reason)
    _log_unexpected(refused)
    return str(refused) or type(refused).__name__


def _log_unexpected(refused: Exception) -> None:
    if not isinstance(refused, EXPECTED):
        log.warning(
            "work: an agent's delegation was not made: %r", refused, exc_info=refused
        )
