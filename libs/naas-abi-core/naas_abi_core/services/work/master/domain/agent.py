"""Starting, resuming and stopping the Masters of one organisation, and their settings.

Each person has one Master of their own per organisation (`person_key`), which acts for them alone: on their tasks, and
through their coordinators. It runs in the sandbox of the project Settings chose (the home project, holding the work
service's code), with the agent recipe Settings chose, both an Org Admin's. Its person's Start picks its last
conversation up again when there is one with the same provider and project; New stops it and starts a fresh one; Stop
ends it. It never stops on its own.

When its agent session stops on an error, its conversation is kept, the panel says why, and Start picks it up again.
Only when the service says that the conversation itself is lost (`SeenAgent.lost`) does a fresh one start by itself, by
the coordinators' rule: after a wait (`RETRY_FIRST`, doubled after each start that fails; at `RETRY_LIMIT` it stops
trying and waits for its person's Start). That the fresh one is owed is saved (`AfterLoss`): an engine restart starts it
all the same, and never one that its person stopped. A `notice` in the panel says what was lost, and stays until a Start
after the fresh conversation ran. The lost session is closed only when its sandbox is known to be gone; else it stays, for its person to
close. Its open write requests are treated as New treats them: they go by the Master, not by its session, and stay.

Each coordinator may have one Master of its own too, keyed as the coordinator is, with no total cap. `start_for` starts
it, always fresh, on the same project and recipe, for a request of its coordinator and with its reason, which its brief
quotes. It acts for its coordinator's person. It ends with `finish` (its outcome), after the idle stop with none of its
write requests waiting, by its person's Stop (`stop_for`), or when its agent session ends; listeners hear each (`MasterEvents`).

Each Master's agent session, once started, is what `master.*` answers: the gate reads the sessions this saves. The
agent session service's reports (`sessions_changed`) keep it live, or end it when its session ends. A start is saved
before the service is asked, with its run id: after a restart cut the start, `adopt` asks again with the same run id,
which gives the session the first start made, if any. As `Coordinators` does, this holds one runtime per Master."""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, cast

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.models import (
    IDLE_STOP_MINUTES,
    MAX_OUTCOME,
    MAX_REASON,
    AfterLoss,
    AgentState,
    CoordinatorMasterState,
    InvalidRequest,
    MasterEnd,
    MasterEvent,
    MasterFor,
    MasterKey,
    MasterLaunch,
    MasterLife,
    MasterProject,
    MasterSession,
    MasterSettings,
    MasterState,
    NotMaster,
    SeenAgent,
    StartRefused,
    person_key,
)
from naas_abi_core.services.work.master.ports import (
    AgentLauncher,
    MasterEvents,
    MasterModels,
    MasterProjects,
    MasterSessions,
    MasterSettingsStore,
    RequestLog,
)

log = logging.getLogger(__name__)

NO_PROJECT = "Choose the Master's project in Settings first: the one holding the work service's code."
STARTING = "The Master is starting: try again once it runs."
OWNERS_FINISH = "Only a coordinator's Master finishes: a person stops their own Master from its panel."
NOT_A_COORDINATOR = "That is a person's own Master: Stop it from its panel."
NOT_YOURS = "Only its person stops a coordinator's Master."
NONE_LIVE = "No Master of yours is live."
FAILED = (
    "It couldn't start: {why} Start starts a fresh conversation, once that is fixed."
)
# A coordinator's Master that couldn't start: a refusal a retry cannot clear waits for a change; any other, for a wait
# that doubles each time. Its coordinator's next request for a Master is refused until then, saying why.
LASTING_FOR = (
    "It couldn't start: {why} Its coordinator may ask again in 30 minutes, or once that changes (its person's logins, "
    "the Master's settings), or its person approves a request for one."
)
# A lasting refusal is checked again this often: its coordinator's next request after it starts one.
LASTING_RECHECK = 30 * 60.0
RETRY_FOR = "It couldn't start: {why} Ask again in {wait} or later."
RETRY_FIRST = 30.0
RETRY_LIMIT = 30 * 60.0
FAILED_UNSAID = "its agent session failed."
# A person's own Master that stopped on an error that is no loss.
STOPPED = "It stopped: {why} Its conversation is kept: Start picks it up again."
# The fresh start owed after a loss that failed: it is tried again by itself.
RETRY_OWED = "{why} It tries again in {wait}, or when you press Start."
# A second loss before its person closed the session of the first one: what the notice adds.
EARLIER_KEPT = (
    " The old session of an earlier loss was not deleted: close it too, if you did not yet, once you no longer need its "
    "files."
)
# What the panel says of a lost conversation. Only a sandbox known to be another one is said to be gone. What comes next
# is said after it (`_notice`), as it is now.
LOST_REPLACED = (
    "Your Master lost its conversation: the sandbox of its agent session is gone, and a new, empty one took its place. "
    "Files that were not pushed went with the old sandbox."
)
LOST_KEPT = (
    "Your Master lost its conversation: its agent no longer finds it in the sandbox of its agent session. The "
    "old sandbox was not deleted, and files that were not pushed may still be in it: close the old session once you no "
    "longer need them."
)
FRESH_OWED = " A fresh conversation starts by itself: send your last message again."
FRESH_HELD = " Press Start, then send your last message again."
FRESH_STARTING = (
    " A fresh conversation starts now: send your last message again once it runs."
)
FRESH_STARTED = " A fresh conversation took its place: send your last message again."


@dataclass
class _Runtime:
    """What this process knows of one Master beyond its saved session."""

    lock: asyncio.Lock = field(
        default_factory=asyncio.Lock
    )  # every change to its session: a stop never races a start
    starting: bool = False
    launching: bool = False  # this process waits for the service's answer to a start: that answer decides
    error: str | None = (
        None  # why its last start failed, or its last stop got no answer
    )
    unseen_until: float = 0.0  # in the loop's time: until then, a session the service doesn't know means nothing
    recheck: asyncio.Task | None = None
    clear_since: float = 0.0  # in epoch seconds: when it was last seen with a write request waiting for an answer
    # A coordinator's Master saved ended whose agent session may still run: its stop was refused or failed, or a restart
    # cut it. The next look stops that session again.
    leftover: bool = False
    # A coordinator's Master's last start was refused in a way a retry cannot clear: only a change starts it again.
    lasting: bool = False
    failures: int = 0  # a coordinator's Master's starts that failed in a row
    retry_at: float = 0.0  # in epoch seconds: no coordinator's request starts it before
    # Its live session is not settled: its agent was not seen up yet (a start may be refused with no report of it), or
    # it could not be read, which decides nothing. `tick` looks again.
    unsettled: bool = False
    # The session a start resumes, until the service answers: its agent may start and list its tools before that answer
    # comes back, and it is this Master's from the start (`sessions`).
    resuming: str | None = None
    # Its session ended by the service (an idle stop, a restart), not by a stop of the work service: a report that it
    # runs again is a resume from outside (`sessions_changed`).
    service_stopped: bool = False


class MasterAgent:
    def __init__(
        self,
        organisation_id: str,
        settings: MasterSettingsStore,
        sessions: MasterSessions,
        projects: MasterProjects,
        models: MasterModels,
        launcher: AgentLauncher,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
        sight_grace: float = 60.0,
        requests: RequestLog | None = None,
        events: MasterEvents | None = None,
        clock: Callable[[], float] = time.time,
        every: float = 30.0,
        idle_stop: float = IDLE_STOP_MINUTES * 60,
        finish_grace: float = 2.0,
    ) -> None:
        """`organisation_id`: the organisation whose Masters these are; a person's own is `person_key(organisation_id,
        person)`.
        `sight_grace` is how long a Master just started may be unknown to the service before that means it ended.
        `requests`: whose write requests wait, which keeps a coordinator's Master from its idle stop; `events` hears a
        coordinator's Master start and end; `clock` gives epoch seconds, as the service reports since when an agent is
        idle; `every`, how often coordinators' Masters are looked at for the idle stop (`watch`), as coordinators are;
        `finish_grace`, how long a Master that finished has to hear the answer before its session stops."""
        self._organisation = organisation_id
        self._settings = settings
        self._sessions = sessions
        self._projects = projects
        self._models = models
        self._launcher = launcher
        self._new_id = new_id
        self._sight_grace = sight_grace
        self._requests = requests
        self._events = events
        self._clock = clock
        self._every = every
        self._idle_stop = idle_stop
        self._finish_grace = finish_grace
        self._runtimes: dict[MasterKey, _Runtime] = {}
        self._saved: dict[
            MasterKey, MasterSession
        ] = {}  # as saved, for the service's reports
        self._pending: set[asyncio.Task] = set()
        self._loop: asyncio.Task | None = None
        self._last_told: asyncio.Task | None = (
            None  # events are told one after the other, in order
        )
        self._listeners: list[Callable[[], None]] = []
        self._session_listeners: list[Callable[[], None]] = []
        # Whether a person's own Master whose session was started again from outside (a prompt on the agent sessions
        # page) may be live again: the host says no for one ended because its person left (`sessions_changed`).
        self.revivable: Callable[[MasterKey, str], bool] = lambda key, session_id: True

    def person(self, person: str) -> MasterKey:
        """The person's own Master of this organisation."""
        return person_key(self._organisation, person)

    def on_change(self, listener: Callable[[], None]) -> None:
        """Hears a Master start, stop, fail to start or change settings."""
        self._listeners.append(listener)

    def on_session(self, listener: Callable[[], None]) -> None:
        """Hears the live Masters' agent sessions change (`sessions()`): one started, stopped, or its session ended."""
        self._session_listeners.append(listener)

    async def adopt(self) -> None:
        """After a restart: a Master saved live stays live until the service says its session ended. One whose start the
        restart cut is asked for again with the same run id. A coordinator's Master saved ended may still run: its session
        is stopped again."""
        for session in await self._sessions.all():
            self._saved[session.key] = session
            if not session.key.personal and session.ended in (
                MasterEnd.FINISHED,
                MasterEnd.IDLE,
                MasterEnd.STOPPED,
            ):
                # Its stop may have been cut by the restart (a finish stops its session 2 s later).
                self._runtime(session.key).leftover = True
                self._spawn(self._close_leftover(session.key))
            if session.launching:
                runtime = self._runtime(session.key)
                runtime.starting = True
                self._spawn(self._relaunch(session.key))
            elif session.live:
                self._spawn(self._reconcile(session.key))

    def person_session(self, person: str) -> str | None:
        """The person's own live Master's agent session."""
        session = self._saved.get(self.person(person))
        return session.session_id if session is not None and session.live else None

    def sessions(self) -> dict[str, MasterSession]:
        """Every live Master by its agent session, for the waits and the board: that session is a Master's, no task's."""
        live = {
            s.session_id: s for s in self._saved.values() if s.live and s.session_id
        }
        for key, runtime in self._runtimes.items():
            saved = self._saved.get(key)
            if runtime.resuming and saved is not None:
                live.setdefault(
                    runtime.resuming,
                    replace(saved, session_id=runtime.resuming, live=True),
                )
        return live

    # Settings

    async def settings(self) -> MasterSettings:
        return await self._settings.get()

    async def configure(self, settings: MasterSettings) -> MasterSettings:
        """Checks the recipe against what the project's workspace offers, as stage recipes are (`check`). Live Masters
        keep running as they were: the next start follows the new settings, and a refusal of the last start no longer
        stands. Raises InvalidRequest."""
        settings = await self.check(settings)
        await self._settings.save(settings)
        for runtime in self._runtimes.values():
            _clear_failures(runtime)
        self._changed()
        return settings

    async def check(self, settings: MasterSettings) -> MasterSettings:
        """The settings as `configure` would save them, its project and recipe checked; nothing saved. Raises
        InvalidRequest."""
        workspace_id = None
        if settings.project_id is not None:
            try:
                workspace_id = (
                    await self._projects.project(settings.project_id)
                ).workspace_id
            except LookupError:
                raise InvalidRequest(
                    f"There is no project {settings.project_id}."
                ) from None
        provider, model, effort = await self._models.check_recipe(
            settings.provider, settings.model, settings.effort, workspace_id
        )
        return MasterSettings(settings.project_id, provider, model, effort)

    # A person's own Master

    async def state(self, person: str) -> MasterState:
        return (await self.overview(person))[0]

    async def overview(self, person: str) -> tuple[MasterState, MasterSettings]:
        """The person's own Master's state and the settings, read once: what their board's snapshot carries."""
        key = self.person(person)
        session = await self._sessions.get(key)
        settings = await self._settings.get()
        runtime = self._runtime(key)
        live = session is not None and session.live
        shown = session if live else None
        resumes = not live and _resumable(session, settings) is not None
        return MasterState(
            live=live,
            starting=runtime.starting,
            session_id=shown.session_id if shown else None,
            project_id=shown.project_id if shown else settings.project_id,
            provider=shown.provider if shown else settings.provider,
            model=shown.model if shown else settings.model,
            effort=shown.effort if shown else settings.effort,
            resumes=resumes,
            error=runtime.error,
            notice=_notice(session, runtime.starting) if session is not None else None,
            kept_session_ids=session.kept_sessions if session is not None else (),
        ), settings

    async def start(self, by: Actor) -> MasterState:
        """Resumes `by`'s own Master's last conversation, or starts a fresh one: each person starts their own. The live
        Master, or one starting, is returned as it is. Raises StartRefused before anything starts; a failure of the
        service shows in the state's `error`. It runs for `by`."""
        key = self.person(by.id)
        runtime = self._runtime(key)
        async with runtime.lock:
            _clear_failures(runtime)  # its person's own act: it tries at once
            await self._start(key, fresh=False, by=by)
        return await self.state(by.id)

    async def new(self, by: Actor) -> MasterState:
        """Ends `by`'s own Master's conversation, then starts a fresh one. The earlier agent session closes, live or not
        (a session stopped waits for a resume, and keeps its sandbox): no conversation is left behind. A close that
        fails is logged, and the fresh one starts all the same. Raises StartRefused."""
        key = self.person(by.id)
        runtime = self._runtime(key)
        async with runtime.lock:
            if runtime.starting:
                raise StartRefused(STARTING)
            await self._where(
                await self._settings.get()
            )  # refused before the live one stops
            current = await self._sessions.get(key)
            try:
                if current is not None and current.live:
                    await self._stop(key, close=True)
                elif current is not None and current.session_id:
                    await self._launcher.close(current.session_id)
            except Exception:
                log.warning(
                    "the earlier session of %s's Master was not closed",
                    by.id,
                    exc_info=True,
                )
            await self._start(key, fresh=True, by=by)
        return await self.state(by.id)

    async def stop(self, person: str) -> MasterState:
        """Ends the person's own live Master; nothing to do without one. Raises StartRefused while it starts, or when the
        service doesn't answer: it no longer answers as the Master all the same."""
        key = self.person(person)
        runtime = self._runtime(key)
        async with runtime.lock:
            if runtime.starting:
                raise StartRefused(STARTING)
            await self._stop(key)
        return await self.state(person)

    async def end(self, key: MasterKey) -> bool:
        """Ends a Master that is no longer its person's to run (they left): as a stop, and its agent session closes too,
        so that its agent and its sandbox stop and it never resumes. A Master stopped before whose session is still
        open (it waits idle for a resume, or the service stopped it when idle and keeps its sandbox) is closed too.
        Whether it closed a session: False when there was none, or the service had closed it or no longer knows it.
        Raises StartRefused while it starts, or when the service doesn't answer or refuses: asked again at the next
        check."""
        runtime = self._runtime(key)
        async with runtime.lock:
            if runtime.starting:
                raise StartRefused(STARTING)
            current = await self._sessions.get(key)
            if current is None:
                return False
            if (held := _held(current)) is not current:
                current = held  # no fresh conversation is owed any more, after a restart either
                await self._save(current)
            if current.live:
                return await self._stop(
                    key, None if key.personal else MasterEnd.STOPPED, close=True
                )
            if not current.session_id:
                return False
            # Not by `seen`: a session the service stopped when idle is reported CLOSED, and keeps its sandbox.
            return await self._launcher.close(current.session_id)

    def saved(self) -> list[MasterSession]:
        """Every Master ever started, live or not, as last saved: those of a person who left are ended (`end`)."""
        return sorted(self._saved.values(), key=lambda s: s.key)

    # Coordinators' Masters

    async def coordinators(self) -> list[CoordinatorMasterState]:
        """Every coordinator's Master ever started, live or how it last ended, by key: what the board's snapshot lists."""
        return [
            self._coordinator_state(s)
            for s in await self._sessions.all()
            if not s.key.personal
        ]

    async def coordinator(self, key: MasterKey) -> CoordinatorMasterState | None:
        session = await self._sessions.get(key)
        return (
            self._coordinator_state(session)
            if session is not None and not key.personal
            else None
        )

    def _coordinator_state(self, session: MasterSession) -> CoordinatorMasterState:
        runtime = self._runtime(session.key)
        return CoordinatorMasterState(
            key=session.key,
            label=session.label or str(session.key),
            request_id=session.request_id,
            live=session.live,
            starting=runtime.starting,
            error=runtime.error,
            session_id=session.session_id if session.live else None,
            provider=session.provider,
            model=session.model,
            effort=session.effort,
            started_at=session.started_at,
            ended=session.ended,
            outcome=session.outcome,
        )

    async def start_for(
        self,
        coordinator: MasterFor,
        request_id: int | None,
        reason: str,
        by: Actor | None = None,
    ) -> CoordinatorMasterState:
        """Starts a fresh Master for the coordinator, never resumed, on Settings -> Master's project and recipe, briefed
        with the request it was started for and the coordinator's reason. It acts for the coordinator's person. It starts
        in the background: listeners hear when it runs, or why it couldn't. Raises StartRefused before anything starts,
        as a person's Start does, and when that coordinator has a Master live or starting; InvalidRequest for a reason
        that is empty or too long. `by`: who approved its request; an approval, a person's own act, starts it even after
        a failed start (a lasting refusal, the wait after a failure), which a start with no approver waits for."""
        key = coordinator.key
        if key.personal:
            raise InvalidRequest(
                "A coordinator's Master is a project's, a workspace's or the organisation's."
            )
        if not isinstance(reason, str) or not reason.strip():
            raise InvalidRequest(
                "Say why the coordinator needs a Master: the reason is empty."
            )
        if len(reason := reason.strip()) > MAX_REASON:
            raise InvalidRequest(
                f"That is {len(reason):,} characters: keep the reason under {MAX_REASON:,}."
            )
        runtime = self._runtime(key)
        async with runtime.lock:
            if by is not None:
                # A person approved its request: their own act, as their Start of their own Master.
                _clear_failures(runtime)
            if self._clock() < runtime.retry_at:
                # Its last start failed: never again at once, or it would fail again, over and over.
                raise StartRefused(
                    runtime.error or f"{coordinator.label}'s Master couldn't start."
                )
            await self._start(
                key,
                fresh=True,
                coordinator=coordinator,
                request_id=request_id,
                reason=reason,
                by=by,
            )
        state = await self.coordinator(key)
        if state is None:  # it can't be: started, it is saved
            raise StartRefused(f"{coordinator.label}'s Master didn't start.")
        return state

    async def stop_for(self, key: MasterKey, by: str) -> CoordinatorMasterState | None:
        """Its person (`by`, always given: the caller's principal id) stops a coordinator's Master; nothing to do when
        it doesn't run. Raises InvalidRequest for a person's own Master or another person's coordinator's, StartRefused
        while it starts, or when the service doesn't answer: it no longer answers as a Master all the same."""
        if key.personal:
            raise InvalidRequest(NOT_A_COORDINATOR)
        if by != key.person:
            raise InvalidRequest(NOT_YOURS)
        runtime = self._runtime(key)
        async with runtime.lock:
            if runtime.starting:
                raise StartRefused(STARTING)
            await self._stop(key, MasterEnd.STOPPED)
        return await self.coordinator(key)

    async def tell(self, key: MasterKey, text: str) -> bool:
        """Sends `text` to a coordinator's live Master as a prompt: False when it took nothing (it waits at a request).
        Raises NotMaster when that coordinator has none live, StartRefused when the service doesn't take it."""
        session = await self._sessions.get(key)
        if (
            key.personal
            or session is None
            or not session.live
            or not session.session_id
        ):
            raise NotMaster(NONE_LIVE)
        return await self._launcher.brief(session.session_id, text)

    async def finish(self, key: MasterKey, outcome: object) -> MasterSession:
        """A coordinator's Master is done: its outcome is saved and told, it is saved not live (so its session no longer
        answers as a Master), then its agent session stops, as Stop does. Raises InvalidRequest for a person's own
        Master, which its person stops, or an outcome empty or too long; NotMaster once it no longer runs."""
        if key.personal:
            raise InvalidRequest(OWNERS_FINISH)
        if not isinstance(outcome, str) or not outcome.strip():
            raise InvalidRequest(
                "`master_finish` takes your `outcome`: what you found and did, for your coordinator."
            )
        if len(outcome := outcome.strip()) > MAX_OUTCOME:
            raise InvalidRequest(
                f"That is {len(outcome):,} characters: keep the outcome under {MAX_OUTCOME:,}."
            )
        runtime = self._runtime(key)
        async with runtime.lock:
            current = await self._sessions.get(key)
            if current is None or not current.live:
                raise NotMaster("This Master no longer runs.")
            finished = replace(
                current, live=False, ended=MasterEnd.FINISHED, outcome=outcome
            )
            await self._save(finished)
        self._changed()
        self._tell_event(finished, MasterLife.FINISHED, outcome)
        self._spawn(self._close_later(current))
        return finished

    async def _close_later(self, session: MasterSession) -> None:
        """Its session stops once `master_finish` had time to hear its answer."""
        await asyncio.sleep(self._finish_grace)
        if not session.session_id:
            return
        try:
            await self._launcher.stop(session.session_id)
        except Exception as error:
            if isinstance(error, StartRefused):
                log.warning(
                    "could not stop the agent session of %s's Master: %s",
                    session.label,
                    error,
                )
            else:
                log.exception(
                    "could not stop the agent session of %s's Master", session.label
                )
            runtime = self._runtime(session.key)
            runtime.error = _stop_error(error)
            runtime.leftover = True  # the next look stops it again
            self._changed()

    # Starting and stopping, under the Master's lock

    async def _start(
        self,
        key: MasterKey,
        fresh: bool,
        coordinator: MasterFor | None = None,
        request_id: int | None = None,
        reason: str | None = None,
        by: Actor | None = None,
    ) -> None:
        runtime = self._runtime(key)
        current = await self._sessions.get(key)
        if runtime.starting or (current is not None and current.live):
            if coordinator is not None:
                raise StartRefused(
                    f"{coordinator.label} has a Master already: talk to it, or wait until it ends."
                )
            return
        settings = await self._settings.get()
        project = await self._where(settings)
        # A conversation is picked up again only by the admin it runs for: another admin's writes never run as theirs.
        resume = (
            None
            if fresh or not _runs_for(current, by)
            else _resumable(current, settings)
        )
        launch = MasterLaunch(
            self._new_id(),
            project.id,
            settings.provider,
            settings.model,
            settings.effort,
            resume,
            coordinator=coordinator,
            request_id=request_id,
            reason=reason,
            by=by,
        )
        # What the panel says of a loss stays until a fresh conversation ran (seen up, and not stopped on an error).
        loss = (
            current
            if not fresh
            and current is not None
            and current.after_loss in (AfterLoss.OWED, AfterLoss.HELD)
            else None
        )
        # Saved before the service is asked: if a restart cuts the start, `adopt` asks again with the same run id. It
        # has no live session yet, so nothing answers as the Master.
        session = MasterSession(
            key,
            launch.project_id,
            launch.provider,
            launch.model,
            launch.effort,
            session_id=launch.resume,
            run_id=launch.run_id,
            launching=True,
            label=coordinator.label if coordinator is not None else None,
            sender=coordinator.sender if coordinator is not None else None,
            request_id=request_id,
            reason=reason,
            started_at=datetime.fromtimestamp(self._clock(), UTC),
            resume=launch.resume is not None,
            by=by,
            notice=loss.notice if loss is not None else None,
            kept_sessions=loss.kept_sessions if loss is not None else (),
            after_loss=loss.after_loss if loss is not None else None,
        )
        await self._save(session)
        runtime.starting, runtime.launching, runtime.error = True, True, None
        runtime.service_stopped = False
        runtime.leftover = False  # the earlier Master's session is stopped, or no longer this key's to stop
        # Under its lock: the session it resumes is its Master's from now on, until the service answers or it stops.
        runtime.resuming = launch.resume
        self._spawn(self._launch(key, launch, current))
        self._changed()
        self._tell_event(session, MasterLife.STARTING)

    async def _where(self, settings: MasterSettings) -> MasterProject:
        """The project every Master runs in, or why none can start there now."""
        if settings.project_id is None:
            raise StartRefused(NO_PROJECT)
        try:
            return await self._projects.project(settings.project_id)
        except LookupError:
            raise StartRefused(
                "The Master's project is gone: choose another in Settings."
            ) from None

    async def _relaunch(self, key: MasterKey) -> None:
        """A start a restart cut: asked again with its run id, which gives the session the first start made, if any."""
        session = self._saved.get(key)
        if session is None or not session.launching or session.run_id is None:
            self._runtime(key).starting = False
            return
        coordinator = None
        if not key.personal:
            coordinator = MasterFor(
                key.kind,
                key.id,
                session.label or str(key),
                session.sender or "",
                key.person,
            )
        launch = MasterLaunch(
            session.run_id,
            session.project_id,
            session.provider,
            session.model,
            session.effort,
            session.session_id if session.resume else None,
            coordinator=coordinator,
            request_id=session.request_id,
            reason=session.reason,
            by=session.by,
        )
        runtime = self._runtime(key)
        runtime.launching, runtime.resuming = True, launch.resume
        await self._launch(key, launch, None)

    async def _launch(
        self, key: MasterKey, launch: MasterLaunch, before: MasterSession | None
    ) -> None:
        runtime = self._runtime(key)
        try:
            launched = await self._launcher.launch(launch)
        except Exception as error:
            runtime.resuming = None
            if not isinstance(error, StartRefused):
                log.exception("could not start the Master (%s)", key)
            said = (
                str(error)
                if isinstance(error, StartRefused)
                else f"It couldn't start: {error}"
            )
            async with runtime.lock:
                current = await self._sessions.get(key)
                if key.personal and (before is not None or current is not None):
                    # Back to the Master before this start, whose conversation Start resumes.
                    last = before or replace(
                        cast(MasterSession, current), launching=False
                    )
                    if last.after_loss is AfterLoss.OWED:
                        again = self._owed_again(runtime, _sentence(said))
                        if again is None:
                            last = _held(last)
                        said = again or said
                    await self._save(last)
                elif current is not None:
                    current = replace(current, launching=False, ended=MasterEnd.FAILED)
                    await self._save(current)
                runtime.starting = runtime.launching = False
                runtime.error = said
                if not key.personal:
                    self._failed_once(runtime)  # its coordinator's next request waits
            self._changed()
            if current is not None:
                self._tell_event(current, MasterLife.FAILED, said)
            return
        async with runtime.lock:
            runtime.unseen_until = asyncio.get_running_loop().time() + self._sight_grace
            runtime.clear_since = self._clock()
            current = await self._sessions.get(key)
            if current is None:  # it can't be: saved before the start
                runtime.starting = runtime.launching = False
                runtime.resuming = None
                return
            session = replace(
                current,
                session_id=launched.session_id,
                live=True,
                launching=False,
                resume=False,
            )
            try:
                await self._save(session)
            finally:
                runtime.resuming = None
            runtime.starting = runtime.launching = False
            runtime.unsettled = True
        self._changed()
        self._tell_event(session, MasterLife.STARTED)
        # The service's reports during the start went unheard: what it says now.
        self._spawn(self._reconcile(key))

    async def _stop(
        self, key: MasterKey, ended: MasterEnd | None = None, close: bool = False
    ) -> bool:
        """Under its lock. `ended`: how a coordinator's Master ends, told to listeners. `close`: its agent session
        closes, never to resume (`end`), and whether it closed one still open."""
        runtime = self._runtime(key)
        runtime.resuming = (
            None  # a resume still asked for is no longer its: no work tools for it
        )
        runtime.service_stopped = False
        current = await self._sessions.get(key)
        if current is None:
            return False
        if not current.live:
            if (held := _held(current)) is not current:
                # Its fresh one was owed, and its error may say when it tries again: only a Start now.
                runtime.error = None
                await self._save(held)
                self._changed()
            return False
        # Saved first: from now on its session gets no answer from `master.*`.
        stopped = (
            replace(_held(current), live=False)
            if key.personal
            else replace(current, live=False, ended=ended, outcome=None)
        )
        await self._save(stopped)
        self._changed()
        if ended is not None:
            self._tell_event(stopped, MasterLife(ended.value))
        if not current.session_id:
            return False
        try:
            if close:
                return await self._launcher.close(current.session_id)
            await self._launcher.stop(current.session_id)
            return False
        except Exception:
            if not key.personal:
                self._runtime(key).leftover = True  # the next look stops it again
            raise

    # The idle stop

    async def watch(self) -> None:
        """Looks at every coordinator's Master every `every` seconds until `close`, as coordinators are looked at."""
        if self._loop is None:
            self._loop = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(self._every)
            await self.tick()

    async def tick(self) -> None:
        """One look at every coordinator's Master: one with nothing to do for the idle stop, and none of its write
        requests waiting for an answer, stops; one that ended but may still run is stopped again. A person's own never
        stops on its own: one that lost its conversation starts its fresh one once its wait is over. Any live one not
        seen up yet, or whose session could not be read, is read again."""
        for session in list(self._saved.values()):
            try:
                if session.live and self._runtime(session.key).unsettled:
                    await self._reconcile(session.key)
                if session.key.personal:
                    if session.after_loss is AfterLoss.OWED:
                        await self._start_owed(session.key)
                elif session.live:
                    await self._sleep_if_idle(session.key)
                elif self._runtime(session.key).leftover:
                    await self._close_leftover(session.key)
            except Exception:
                log.exception("looking at the Master of %s failed", session.label)

    async def _start_owed(self, key: MasterKey) -> None:
        """The fresh conversation of a person's own Master that lost its last one, once its wait is over."""
        runtime = self._runtime(key)
        async with runtime.lock:
            current = await self._sessions.get(key)
            if (
                current is None
                or current.after_loss is not AfterLoss.OWED
                or runtime.starting
                or self._clock() < runtime.retry_at
                or current.live
                or current.launching
            ):
                return
            try:
                await self._start(
                    key, fresh=False, by=current.by or Actor(key.person, "")
                )
            except StartRefused as refused:
                # No project to run in: only its settings, then its person's Start, change that.
                await self._save(_held(current))
                runtime.error = str(refused)
                self._changed()

    def _owed_again(self, runtime: _Runtime, why: str) -> str | None:
        """The fresh start owed after a loss failed: what the panel says of the next one by itself, or None when there
        is none, its last wait at the limit: its person's Start then."""
        wait = self._failed_once(runtime)
        if wait >= RETRY_LIMIT:
            return None
        return RETRY_OWED.format(why=why, wait=_duration(wait))

    async def _sleep_if_idle(self, key: MasterKey) -> None:
        runtime = self._runtime(key)
        async with runtime.lock:
            session = await self._sessions.get(key)
            if session is None or not session.live or not session.session_id:
                return
            now = self._clock()
            if self._requests is not None:
                try:
                    waiting = any(
                        request.asked_by(session)
                        for request in await self._requests.pending()
                    )
                except Exception:
                    log.exception(
                        "could not read what the Master of %s waits for", session.label
                    )
                    return
                if waiting:
                    runtime.clear_since = now
                    return
            seen = await self._launcher.seen(session.session_id)
            if seen is None or not seen.ready:
                return
            started = (
                session.started_at.timestamp()
                if session.started_at is not None
                else 0.0
            )
            if now - max(seen.since, started, runtime.clear_since) < self._idle_stop:
                return
            log.info(
                "the Master of %s has had nothing to do: stopping it", session.label
            )
            try:
                await self._stop(key, MasterEnd.IDLE)
            except StartRefused as refused:
                runtime.error = str(refused)
        self._changed()

    # The agent session service's reports

    def sessions_changed(self, session_ids: Iterable[str]) -> None:
        """The service reported a change of these agent sessions: each Master's is looked at again. A person's own
        Master saved not live, whose session runs again, was started again from outside: it is looked at to be live
        again (`_back`)."""
        changed = set(session_ids)
        for session in list(self._saved.values()):
            if session.session_id not in changed:
                continue
            if session.live:
                self._spawn(self._reconcile(session.key))
            elif self._runtime(session.key).leftover:
                self._spawn(self._close_leftover(session.key))
            elif session.key.personal and not session.launching:
                self._spawn(self._back(session.key))

    async def _back(self, key: MasterKey) -> None:
        """A person's own Master whose stopped session was started again from outside the work service (a prompt on
        the agent sessions page): the service resumes it, and its agent lists its tools as it starts. It is live again,
        as a Start makes it, so that its agent gets its work tools and its calls answer; each call is still checked.
        Only when the service now says its agent starts (or, for a session the service had stopped itself, that it
        runs), never one starting or stopped by the work service, and never one the host refuses (`revivable`: its
        person left)."""
        runtime = self._runtime(key)
        async with runtime.lock:
            current = await self._sessions.get(key)
            if (
                current is None
                or current.live
                or current.launching
                or not current.session_id
                or runtime.starting
            ):
                return
            if not self.revivable(key, current.session_id):
                return
            seen = await self._launcher.seen(current.session_id)
            if seen is None or seen.ended:
                return
            starts = seen.state in (AgentState.STARTING, AgentState.RESUMING)
            if not starts and not runtime.service_stopped:
                return
            runtime.service_stopped = False
            runtime.error = None  # why it stopped: it runs again
            runtime.unseen_until = asyncio.get_running_loop().time() + self._sight_grace
            runtime.unsettled = True
            await self._save(replace(current, live=True, resume=True))
            log.info("the Master of %s runs again: its session was resumed", key)
        self._changed()

    async def _close_leftover(self, key: MasterKey) -> None:
        """A coordinator's Master that ended but may still run: its agent session is stopped again, unless the service
        says it ended or no longer knows it."""
        runtime = self._runtime(key)
        async with runtime.lock:
            session = await self._sessions.get(key)
            if (
                not runtime.leftover
                or session is None
                or session.live
                or session.launching
                or not session.session_id
            ):
                runtime.leftover = False
                return
            runtime.leftover = False
            try:
                seen = await self._launcher.seen(session.session_id)
                if seen is not None and not seen.ended:
                    await self._launcher.stop(session.session_id)
            except Exception as error:
                log.warning(
                    "could not stop the agent session of %s's Master",
                    session.label,
                    exc_info=True,
                )
                runtime.leftover = True
                runtime.error = _stop_error(error)
                self._changed()
                return
            if runtime.error is not None:
                runtime.error = None
                self._changed()

    async def _reconcile_later(self, key: MasterKey, delay: float) -> None:
        """A session the service doesn't know yet may be on its way: look once more when its time is up."""
        await asyncio.sleep(delay)
        self._runtime(key).recheck = None
        await self._reconcile(key)

    async def _reconcile(self, key: MasterKey) -> None:
        """What the service says of its session now: it ended, or it runs on. A start the restart cut is asked again."""
        runtime = self._runtime(key)
        gone = failed = None
        said = ""
        async with runtime.lock:
            current = await self._sessions.get(key)
            if current is None or not current.live or not current.session_id:
                return
            try:
                seen = await self._launcher.seen(current.session_id)
            except Exception as error:  # noqa: BLE001 - decides nothing: `tick` reads again
                log.warning("the session of %s's Master was not read: %r", key, error)
                runtime.unsettled = True
                return
            runtime.unsettled = seen is not None and not seen.ended and not seen.up
            if seen is not None and not seen.ended:
                if seen.up:
                    if current.after_loss not in (None, AfterLoss.RAN):
                        await self._save(replace(current, after_loss=AfterLoss.RAN))
                    # Its agent really started: the next failure waits the least again. Not one still starting,
                    # which may fail yet: the wait after each failure grows.
                    runtime.failures = 0
                return
            if (
                seen is None
                and (left := runtime.unseen_until - asyncio.get_running_loop().time())
                > 0
            ):
                if runtime.recheck is None:
                    runtime.recheck = self._spawn(self._reconcile_later(key, left))
                return
            if seen is not None and seen.lost and key.personal:
                await self._lost(current, runtime, seen)
            elif seen is not None and seen.failed:
                # Its agent never started (no login of its person can run it, …): that conversation never runs again,
                # so Start starts a fresh one, and the panel says why.
                why = _sentence(seen.error)
                after_loss = current.after_loss
                if key.personal:
                    said = FAILED.format(why=why)  # its person's Start always tries
                    again = None
                    if after_loss is AfterLoss.OWED and not seen.lasting:
                        again = self._owed_again(runtime, f"It couldn't start: {why}")
                    if again is not None:
                        said = again
                    elif after_loss is not None:
                        after_loss = AfterLoss.HELD  # nothing by itself any more
                elif seen.lasting:
                    runtime.lasting = True
                    runtime.retry_at = self._clock() + LASTING_RECHECK
                    said = LASTING_FOR.format(why=why)
                else:
                    said = RETRY_FOR.format(
                        why=why, wait=_duration(self._failed_once(runtime))
                    )
                runtime.error = said
                failed = replace(
                    current,
                    live=False,
                    session_id=None,
                    resume=False,
                    ended=None if key.personal else MasterEnd.FAILED,
                    after_loss=after_loss,
                )
                await self._save(failed)
                log.info("the Master of %s couldn't start: %s", failed.label, said)
            else:
                # A fresh one that was owed has started: it is its person's Start that picks it up now.
                gone = (
                    replace(_held(current), live=False)
                    if key.personal
                    else replace(current, live=False, ended=MasterEnd.GONE)
                )
                runtime.service_stopped = True
                if key.personal and seen is not None and seen.error is not None:
                    # It stopped on an error that is no loss: its conversation is kept, and so is what the panel says
                    # of a loss before it, for the next Start.
                    if gone.after_loss is not None:
                        gone = replace(gone, after_loss=AfterLoss.HELD)
                    runtime.error = STOPPED.format(why=_sentence(seen.error))
                    log.info("the Master of %s stopped: %s", key, runtime.error)
                await self._save(gone)
        self._changed()
        if failed is not None:
            self._tell_event(failed, MasterLife.FAILED, said)
        elif gone is not None:
            self._tell_event(gone, MasterLife.GONE)

    async def _lost(
        self, current: MasterSession, runtime: _Runtime, seen: SeenAgent
    ) -> None:
        """Under its lock: the agent of a person's own Master no longer has its conversation. It is forgotten, its panel
        says so, and a fresh one is owed: `tick` starts it once the wait is over, or its person's Start does."""
        if seen.replaced and current.session_id:
            # Its sandbox is gone with its files. Closed before it is forgotten: its launcher reads whose session it is.
            try:
                await self._launcher.close(current.session_id)
            except Exception:
                log.warning(
                    "the lost session of %s's Master was not closed",
                    current.key,
                    exc_info=True,
                )
        runtime.error = None
        wait = self._failed_once(runtime)
        # The session of an earlier loss stays named: its files may still be there.
        earlier = current.kept_sessions
        notice = LOST_REPLACED if seen.replaced else LOST_KEPT
        kept = () if seen.replaced or not current.session_id else (current.session_id,)
        await self._save(
            replace(
                current,
                live=False,
                session_id=None,
                resume=False,
                notice=notice + (EARLIER_KEPT if earlier else ""),
                kept_sessions=(*earlier, *kept),
                after_loss=AfterLoss.OWED,
            )
        )
        log.warning(
            "the Master of %s lost its conversation (session %s, its sandbox %s): a fresh one starts in %s",
            current.key,
            current.session_id,
            "replaced" if seen.replaced else "kept",
            _duration(wait),
        )

    def logins_changed(self, person: str) -> None:
        """The person's logins changed: a refusal of their coordinators' Masters for want of a login no longer stands."""
        changed = False
        for key, runtime in self._runtimes.items():
            if key.person == person and runtime.lasting:
                _clear_failures(runtime)
                runtime.error = None
                changed = True
        if changed:
            self._changed()

    def _failed_once(self, runtime: _Runtime) -> float:
        """One more failed start in a row: the wait before the next, in seconds."""
        runtime.failures += 1
        wait = min(RETRY_FIRST * 2 ** (runtime.failures - 1), RETRY_LIMIT)
        runtime.retry_at = self._clock() + wait
        return wait

    # Helpers

    async def settled(self) -> None:
        """Waits for the starts, stops and events under way: for tests."""
        while running := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*running, return_exceptions=True)

    async def close(self) -> None:
        tasks = [*self._pending, *([self._loop] if self._loop else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop = None

    def _runtime(self, key: MasterKey) -> _Runtime:
        if (runtime := self._runtimes.get(key)) is None:
            runtime = self._runtimes[key] = _Runtime()
        return runtime

    def _spawn(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return task

    async def _save(self, session: MasterSession) -> None:
        before = self._marks()
        await self._sessions.save(session)
        self._saved[session.key] = session
        if self._marks() != before:
            self._tell(self._session_listeners)

    def _marks(self) -> dict[str, MasterKey]:
        return {
            session_id: session.key for session_id, session in self.sessions().items()
        }

    def _tell_event(
        self, session: MasterSession, life: MasterLife, detail: str | None = None
    ) -> None:
        """Tells listeners of a coordinator's Master, one event after the other, outside every lock."""
        if self._events is None or session.key.personal:
            return
        event = MasterEvent(
            session.key,
            session.label or str(session.key),
            session.request_id,
            life,
            detail,
        )
        previous, events = self._last_told, self._events

        async def tell() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            try:
                await events.told(event)
            except Exception:
                log.exception(
                    "telling that the Master of %s is %s failed",
                    event.label,
                    life.value,
                )

        self._last_told = self._spawn(tell())

    def _changed(self) -> None:
        self._tell(self._listeners)

    def _tell(self, listeners: list[Callable[[], None]]) -> None:
        for listener in listeners:
            try:
                listener()
            except Exception:
                log.exception("a Master listener failed")


def _notice(session: MasterSession, starting: bool) -> str | None:
    """What the panel says of a loss: what was lost, and what comes next as it is now, never a start that does not
    come."""
    if session.notice is None or session.after_loss is None:
        return session.notice
    if session.after_loss is AfterLoss.RAN:
        return session.notice + FRESH_STARTED
    if session.live or starting:
        return session.notice + FRESH_STARTING
    owed = session.after_loss is AfterLoss.OWED
    return session.notice + (FRESH_OWED if owed else FRESH_HELD)


def _held(session: MasterSession) -> MasterSession:
    """No fresh conversation is owed after its loss any more: its person's Start starts it."""
    if session.after_loss is not AfterLoss.OWED:
        return session
    return replace(session, after_loss=AfterLoss.HELD)


def _resumable(session: MasterSession | None, settings: MasterSettings) -> str | None:
    """The conversation a person's Start picks up again: the last one, by the same provider in the same project."""
    if session is None or not session.session_id:
        return None
    if (
        session.provider != settings.provider
        or session.project_id != settings.project_id
    ):
        return None
    return session.session_id


def _runs_for(session: MasterSession | None, by: Actor | None) -> bool:
    """Whether the Master's session runs for `by`: the same principal, or no one named either time."""
    if session is None:
        return True
    return (session.by.id if session.by else None) == (by.id if by else None)


def _stop_error(error: Exception) -> str:
    return (
        str(error)
        if isinstance(error, StartRefused)
        else f"Its agent session couldn't be stopped: {error}"
    )


def _sentence(text: str | None) -> str:
    """The service's reason as a sentence of its own."""
    said = (text or "").strip() or FAILED_UNSAID
    return said if said.endswith((".", "!", "?")) else f"{said}."


def _clear_failures(runtime: _Runtime) -> None:
    runtime.lasting, runtime.failures, runtime.retry_at = False, 0, 0.0


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return f"{round(seconds)} seconds"
    return "1 minute" if minutes == 1 else f"{minutes} minutes"
