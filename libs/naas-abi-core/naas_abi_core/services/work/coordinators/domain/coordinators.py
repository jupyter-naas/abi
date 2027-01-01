"""Coordinators' settings, and starting, waking and stopping them, on the Master's rules.

Each person has a chain of their own: a coordinator of each project, of each workspace and of the organisation, each off
until that person switches it on, and each following that person's tasks alone. Only its person switches it, and the
switch-on records their consent that it acts for them (`CoordinatorConfig.consent`); a switch-off revokes it. One
`Coordinators` serves one organisation: no coordinator spans organisations. `wake(key, reason)` starts one that isn't live: it resumes its last agent session when there is one with
the same provider, else it starts fresh and gets its brief as its first prompt. A session the service refuses to resume
(closed on the agent sessions page, or failed: `ResumeRefused`) is forgotten, and a fresh one starts at once, as a
Master's New does: a coordinator never stays stuck on a conversation that can't run again. A session that failed (its
agent never started) is forgotten too, and its state's `error` says why. A refusal that a retry cannot clear (no login
of its person can run it, logins not offered: `SessionFailure.lasting`) stops every start by itself (a wake of the work
service, a sweep), or it would fail again at once, over and over: a change starts it again (its person's logins change
in this process: `logins_changed`; the settings change; a switch), or its person's own act (a message, a thread's
message, their Wake). A change this process is not told of (logins offered in the workspace, its profile, logins in
another process) is checked every `LASTING_RECHECK` seconds: the sweep starts it once, with reasons waiting. Any other failure, in the service or of its session, waits longer before each start by
itself (`RETRY_FIRST` seconds, doubled each time up to `RETRY_LIMIT`).

A session that stopped is read with why (`SeenAgent`). With no error (an idle stop, a restart), it resumes at its next
start. On an error, its conversation is kept and resumed later, after the same waits: a service or a gateway that is
down for some minutes loses no conversation. Only when the service says that the conversation itself is lost
(`SeenAgent.lost`: its agent no longer finds it) is the session forgotten: the next start is a fresh one, after the same
wait, with its brief and the reasons that wait, and `on_lost` tells its person. The lost session is closed only when its
sandbox is known to be gone (`replaced`); else it stays as it is, since files that were not pushed may still be in it.
A read that fails decides nothing: the next look reads again.

The reason (what woke it) waits in its queue and goes in as a prompt once its agent's turn ended, one at a time: a coordinator starting, or working on its
brief or on the last reason, gets the next once its turn ended again. The next is a message first, then the reason about
the task closest to Done, then the rest. It stops once it has had no open item, no reason waiting, and its agent has
been idle for the idle stop (15 minutes). Switching it off stops it.

As the Master's, a start is saved before the agent session service is asked (`launching`), with its run id: a restart
that cuts the start asks again with the same run id, which gives the session the first ask made, if any. The service's
reports (`sessions_changed`) and the state it tells (`CoordinatorLauncher.seen`) keep it live, or end it when its
session ended. One start at a time per coordinator.

Each open thread of a coordinator has an agent session of its own, with a runtime of its own, keyed by its `ChatKey`
beside the coordinator's main session: it starts at once on the thread's opening, fresh and never forked from the
coordinator's conversation, on its coordinator's place and recipe, takes what is written in the thread as reasons,
stops after the idle stop, resumes its own conversation when written to again, and is adopted after a restart.
Switching its coordinator off stops it, and nothing starts it again until the coordinator is back on. A thread wrapped
up or closed stops its agent, and one whose thread isn't open any more is stopped on the next look.

A coordinator whose person may no longer have it act for them is halted (`halt`). A halt for the person's right alone
(`lifts`) ends when the right is back (`lift`): each check of the rights reads it again, and so does a wake (`rights`).
What the halt cut starts again then: its session was kept as `owed` (and `cut`), saved, so a restart changes nothing. A
wake whose start was refused as the right was lost is owed too, also before the halt. A right that can't be read ends no
halt."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.work.coordinators.domain.models import (
    COULD_NOT_START,
    MAX_MINUTES,
    MAX_OPEN_THREADS_SETTING,
    MAX_REASON,
    ChatKey,
    Consent,
    CoordinatorConfig,
    CoordinatorKey,
    CoordinatorLaunch,
    CoordinatorNotFound,
    CoordinatorSession,
    CoordinatorSettings,
    CoordinatorState,
    CoordinatorThread,
    InvalidRequest,
    Kind,
    NotDelivered,
    OutOfScope,
    PersonsRightLost,
    Place,
    Reason,
    Recipe,
    ResumeRefused,
    SeenAgent,
    SettingsChanged,
    StartRefused,
    ThreadLaunch,
    ThreadRun,
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.progress import (
    next_reason,
    read_left,
)
from naas_abi_core.services.work.coordinators.ports import (
    CoordinatorLauncher,
    CoordinatorModels,
    CoordinatorPlaces,
    CoordinatorReasons,
    CoordinatorSessions,
    CoordinatorSettingsStore,
    CoordinatorThreads,
    OpenItems,
)
from naas_abi_core.services.work.coordinators.progress_ports import TaskProgress
from naas_abi_core.services.work.runs.domain.models import SessionState

log = logging.getLogger(__name__)

OFF = "Its coordinator is off: switch it on first."
NOT_YOURS = "Only its person switches a coordinator on or off, or sets its profile."
NOT_YOURS_TO_STOP = "Only its person stops a coordinator."
ANYONE = "anyone"  # a person in a key that only names a place, which is the same for everyone
LASTING = (
    COULD_NOT_START
    + "{why} It starts again once that changes (your logins, its profile), when you write to it or "
    "wake it, and it checks again by itself every 30 minutes."
)
RETRY = (
    COULD_NOT_START
    + "{why} It tries again in {wait}, or when you write to it or wake it."
)
# Its session stopped on an error that is no loss: the next start picks the same conversation up again.
STOPPED = (
    "It stopped: {why} Its conversation is kept. It picks it up again in {wait} if something waits for it, or when you "
    "write to it or wake it."
)
# It stopped on an error again while it went on with what it holds: nothing by itself any more, so its waits go on to
# its person.
STOPPED_AGAIN = (
    "It stopped again on what it holds: {why} Its conversation is kept. It picks it up again when you write to it or "
    "wake it."
)
# What goes in after a stop on an error or a loss, when the prompt it cut had left the queue.
GO_ON = (
    "Your agent session stopped on an error, maybe in the middle of a turn, and runs again. You still hold {items} "
    "(waits on you, messages with no reply yet, proposals): read `coordinator_status` and `coordinator_log`, check "
    "what is done already, and go on."
)
# What goes in when its person's right is back, when nothing else waits and it still holds something.
BACK = (
    "You were stopped because your person could not have you act for them. That is over, and you run again. You still "
    "hold {items} (waits on you, messages with no reply yet, proposals): read `coordinator_status` and "
    "`coordinator_log`, check what changed meanwhile, and go on."
)
RIGHT_UNREAD = "{why} Whether that is over could not be read now: try again later."
# A lasting refusal is checked again this often, by one start by itself: a change this process is not told of.
LASTING_RECHECK = 30 * 60.0
RETRY_FIRST = 30.0  # seconds before the first start by itself after a failed one
RETRY_LIMIT = 30 * 60.0  # the longest wait between two starts by itself
FAILED_UNSAID = "its agent session failed."
CUT = "Its start was cut by a restart of the work service, and could not be asked again: it starts again when next woken."
NO_THREAD = "There is no thread {thread}."
NOT_OPEN = "Thread {thread} is {status}: write in it to open it again."


@dataclass(frozen=True)
class _Halt:
    """Why a coordinator is halted. `lifts`: for its person's right alone, so it ends when the right is back."""

    why: str
    lifts: bool = False


@dataclass
class _Runtime:
    """What this process knows of one coordinator beyond its saved session."""

    lock: asyncio.Lock = field(
        default_factory=asyncio.Lock
    )  # every change to its session: one start at a time
    starting: bool = False
    launching: bool = False  # this process waits for the service's answer to a start: that answer decides
    error: str | None = None  # why its last start was refused or failed
    # The `error` that says its session stopped with its conversation kept: no failed start while it is still the error
    # shown, so what it holds stays with it.
    stopped: str | None = None
    # Why a stop the service didn't answer may have left its session open: no failed start, so its waits and proposals
    # stay with it. Kept until a start goes through, or its settings change.
    stop_error: str | None = None
    # When its brief or its last reason went in: it works on that until its turn ended again, after that time.
    sent_at: float | None = None
    clear_since: float = 0.0  # since when it has had no open item and no reason waiting
    # A fresh start that stopped at a request: its brief goes in once someone answers it, so nothing else goes in until
    # its agent was seen working on it (or stayed idle `settle` seconds after the request was answered).
    brief_pending: bool = False
    unblocked_at: float | None = None  # when its agent was first seen past that request
    # Its last start was refused in a way a retry cannot clear: only a change, or its person's own act, starts it again.
    lasting: bool = False
    failures: int = 0  # starts that failed in a row: each waits longer before the next start by itself
    retry_at: float = 0.0  # in the clock's time: nothing starts it by itself before
    # It was told to go on with what it holds (`GO_ON`), and ended no turn since: a stop on an error now is the second
    # one, and it is not told so again.
    going_on: bool = False
    # The session a start resumes, as it is saved once the service answers: its agent may start and list its tools
    # before that answer comes back, and it is this coordinator's from the start (`live_sessions`).
    resuming: CoordinatorSession | None = None
    # Its session ended by the service (an idle stop, a restart), not by a stop of the work service: a report that it
    # runs again is a resume from outside (`sessions_changed`).
    service_stopped: bool = False

    @property
    def is_stopped(self) -> bool:
        return self.error is not None and self.error == self.stopped


class Coordinators:
    def __init__(
        self,
        store: CoordinatorSettingsStore,
        sessions: CoordinatorSessions,
        reasons: CoordinatorReasons,
        places: CoordinatorPlaces,
        models: CoordinatorModels,
        launcher: CoordinatorLauncher,
        items: OpenItems,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
        clock: Callable[[], float] = time.time,
        settle: float = 60.0,
        every: float = 30.0,
        threads: CoordinatorThreads | None = None,
        progress: TaskProgress | None = None,
        rights: Callable[[CoordinatorKey], Awaitable[str | None]] | None = None,
    ) -> None:
        """`settle`: how long after a reason went in an agent that never showed working counts as done with it (a report
        may have missed the turn). `every`: how often idle coordinators are looked at. `threads`: the coordinators'
        threads, whose agents it runs too; none without them, and briefs then say nothing of threads. `progress`: how
        close tasks are to Done, which orders what goes in; without it, messages go first, then the rest oldest
        first. `rights`: why a coordinator may not act for its person now, as a `halt` says it, None when it may: asked
        at a wake of one halted for that (it raises when it can't be read); without it, only `lift` ends such a halt."""
        self._rights = rights
        self._threads = threads
        self._progress = progress
        self._store = store
        self._sessions = sessions
        self._reasons = reasons
        self._places = places
        self._models = models
        self._launcher = launcher
        self._items = items
        self._new_id = new_id
        self._clock = clock
        self._settle = settle
        self._every = every
        # One runtime per chat: each coordinator's main session, and each of its threads' agents.
        self._runtimes: dict[ChatKey, _Runtime] = {}
        self._saved: dict[
            ChatKey, CoordinatorSession
        ] = {}  # as saved, for the service's reports
        self._pending: set[asyncio.Task] = set()
        self._loop: asyncio.Task | None = None
        self._listeners: list[Callable[[], None]] = []
        self._session_listeners: list[Callable[[], None]] = []
        self._switch_listeners: list[Callable[[CoordinatorKey, bool], None]] = []
        self._lost_listeners: list[
            Callable[[CoordinatorSession, bool], Awaitable[object]]
        ] = []
        # Coordinators halted (`halt`), with why: no wake starts them until their person switches them again, or their
        # person's right is back (`lift`).
        self._halted: dict[CoordinatorKey, _Halt] = {}

    @property
    def organisation_id(self) -> str:
        """The organisation these coordinators are in."""
        return self._places.organisation_id

    def organisation(self, person: str) -> CoordinatorKey:
        """The person's organisation coordinator: the top of their chain."""
        return organisation_key(self._places.organisation_id, person)

    def on_switch(self, listener: Callable[[CoordinatorKey, bool], None]) -> None:
        """Hears a coordinator switched on (True) or off (False) as it happens, only when its switch changed: a quiet
        project's stretch starts again when its coordinator is switched on, even off and on between two reads."""
        self._switch_listeners.append(listener)

    async def switched_on(self) -> set[CoordinatorKey]:
        """The coordinators switched on, every person's, from their settings alone: lighter than `states`."""
        return {config.key for config in await self._store.configs() if config.enabled}

    async def switched_on_configs(self) -> list[CoordinatorConfig]:
        """The configs of the coordinators switched on, each with the consent its person gave at its switch-on."""
        return [config for config in await self._store.configs() if config.enabled]

    def on_change(self, listener: Callable[[], None]) -> None:
        """Hears a coordinator start, stop, fail to start, take a reason, or its settings change."""
        self._listeners.append(listener)

    def on_lost(
        self, listener: Callable[[CoordinatorSession, bool], Awaitable[object]]
    ) -> None:
        """Hears a coordinator's (or a thread's) agent session whose conversation was lost, as it was saved before it is
        forgotten, and whether its sandbox is known to be gone: its chat says so to its person."""
        self._lost_listeners.append(listener)

    def on_session(self, listener: Callable[[], None]) -> None:
        """Hears the live coordinators' agent sessions change (`live_sessions()`)."""
        self._session_listeners.append(listener)

    def live_sessions(self) -> dict[str, CoordinatorSession]:
        """Each live coordinator by its agent session id: that session is a coordinator's, no task's. A thread's agent
        is its coordinator's too, its session naming the thread."""
        live = {
            s.session_id: s for s in self._saved.values() if s.live and s.session_id
        }
        for chat, runtime in self._runtimes.items():
            resuming = runtime.resuming
            # A resume still asked for: its coordinator's, but not once halted (a switch-off or a thread's end clears
            # it, as a halt does: `_stop`).
            if (
                resuming is not None
                and resuming.session_id
                and chat.coordinator not in self._halted
            ):
                live.setdefault(resuming.session_id, resuming)
        return live

    # Settings

    async def settings(self) -> CoordinatorSettings:
        return await self._store.settings()

    async def configure_settings(
        self, settings: CoordinatorSettings
    ) -> CoordinatorSettings:
        """Checks each default recipe as stage recipes are. Live coordinators run on as they are: the next start
        follows. Raises InvalidRequest."""
        for name, minutes in (
            ("wait timeout", settings.wait_timeout_minutes),
            ("idle stop", settings.idle_stop_minutes),
        ):
            if (
                isinstance(minutes, bool)
                or not isinstance(minutes, int)
                or not 1 <= minutes <= MAX_MINUTES
            ):
                raise InvalidRequest(
                    f"The {name} is a whole number of minutes, from 1 to {MAX_MINUTES}."
                )
        cap = settings.max_open_threads
        if (
            isinstance(cap, bool)
            or not isinstance(cap, int)
            or not 1 <= cap <= MAX_OPEN_THREADS_SETTING
        ):
            raise InvalidRequest(
                f"Open threads per coordinator is a whole number, from 1 to {MAX_OPEN_THREADS_SETTING}."
            )
        quiet = settings.quiet_minutes
        if (
            isinstance(quiet, bool)
            or not isinstance(quiet, int)
            or not 0 <= quiet <= MAX_MINUTES
        ):
            raise InvalidRequest(
                f"The quiet time is a whole number of minutes, from 0 (never) to {MAX_MINUTES}."
            )
        home = settings.home_project
        if home is not None:
            if isinstance(home, bool) or not isinstance(home, int):
                raise InvalidRequest("The home project is a project's number.")
            try:
                # A place is the same for every person: any key of it names it.
                await self._places.place(project_key(home, ANYONE))
            except LookupError:
                raise InvalidRequest(
                    f"There is no project {home} in this organisation to be its coordinators' home."
                ) from None
        settings = replace(
            settings,
            project_recipe=await self._models.check_recipe(settings.project_recipe),
            workspace_recipe=await self._models.check_recipe(settings.workspace_recipe),
            organisation_recipe=await self._models.check_recipe(
                settings.organisation_recipe
            ),
        )
        # A version read with them must still be the stored one; a save over a newer one is refused.
        stored = (await self._store.settings()).version
        if settings.version and settings.version != stored:
            raise SettingsChanged(
                "The coordinators' settings changed since you read them: read them again."
            )
        await self._store.save_settings(settings, if_version=stored)
        for runtime in self._runtimes.values():
            runtime.error = runtime.stop_error = (
                None  # a refusal of the last start no longer stands: the next one says again
            )
            _clear_failures(runtime)
        self._changed()
        return settings

    async def configure(self, config: CoordinatorConfig, by: str) -> CoordinatorState:
        """A coordinator's switch and recipe (None: the default of its kind), set by `by`, who must be its person.
        Switching it on records their consent (who, when) that it acts for them; switching it off revokes it (none
        kept), stops it and drops what woke it. Raises OutOfScope (another person's), InvalidRequest or
        CoordinatorNotFound."""
        key = config.key
        if by != key.person:
            raise OutOfScope(NOT_YOURS)
        config = replace(
            config,
            consent=Consent(by, datetime.fromtimestamp(self._clock(), UTC))
            if config.enabled
            else None,
        )
        try:
            await self._place(key)
        except CoordinatorNotFound:
            if not config.enabled:
                # Its project or workspace is gone: it still stops, and so do its threads' agents.
                for chat in (ChatKey(key), *self._thread_chats(key)):
                    await self._retire(chat)
            raise
        if config.recipe is not None:
            config = replace(
                config, recipe=await self._models.check_recipe(config.recipe)
            )
        main = ChatKey(key)
        runtime = self._runtime(main)
        before: CoordinatorConfig | None = None  # set once the new config is saved
        try:
            async with runtime.lock:
                was = await self._store.config(key)
                if config.version and config.version != was.version:
                    raise SettingsChanged(
                        f"{key} changed since you read it: read it again."
                    )
                if config.enabled and was.enabled and was.consent is not None:
                    # Still on: the consent stands as it was given.
                    config = replace(config, consent=was.consent)
                await self._store.save_config(config, if_version=was.version)
                before = was
                self._halted.pop(
                    key, None
                )  # switched again by its person: a halt no longer stands
                runtime.error = runtime.stop_error = (
                    None  # a refusal of the last start no longer stands: the next one says again
                )
                _clear_failures(runtime)
                if not config.enabled:
                    await self._reasons.clear(key)
                    await self._stop_quietly(main, runtime)
            for chat in self._thread_chats(key):
                self._runtime(chat).error = None
                _clear_failures(self._runtime(chat))
                if not config.enabled:
                    # Its threads stay open, their agents stopped: nothing reaches them until it is on again.
                    await self._retire(chat)
        finally:
            # Saved, the switch stands whatever its stop did: its listeners hear it.
            if before is not None:
                if before.enabled != config.enabled:
                    for listener in list(self._switch_listeners):
                        try:
                            listener(key, config.enabled)
                        except Exception:
                            log.exception("a listener of coordinator switches failed")
                self._changed()
        return await self.state(key)

    async def halt(
        self,
        key: CoordinatorKey,
        why: str,
        read: CoordinatorConfig | None = None,
        *,
        lifts: bool = False,
    ) -> bool:
        """Stops a coordinator that may no longer act for its person (its person lost the right to it, its account
        can't act), and its threads' agents, with `why` as its state's error. Nothing starts it again, a wake or an
        adoption included, until its person switches it again (`configure`): what woke it waits. `read`: its config
        as the caller read it before it found `why`; a coordinator switched again since (a newer version, or off) is
        not halted. `lifts`: its person's right is all it stopped for, so it also ends when that is back (`lift`, a
        wake), and what it cut starts again then. Halting a halted one for the same reason changes nothing; another
        reason replaces the first. True when it halts it."""
        halt = _Halt(why, lifts)
        main = self._runtime(ChatKey(key))
        async with main.lock:
            if self._halted.get(key) == halt:
                # As just read again: a wake meanwhile may have said that it could not be read.
                for chat in (ChatKey(key), *self._thread_chats(key)):
                    if self._runtime(chat).error != why:
                        self._runtime(chat).error = why
                        self._changed()
                return False
            if read is not None:
                config = await self._store.config(key)
                if not config.enabled or config.version != read.version:
                    return False
            self._halted[key] = halt
        for chat in (ChatKey(key), *self._thread_chats(key)):
            if self._halted.get(key) is not halt:
                break  # switched again, or lifted, meanwhile: what is left runs
            await self._retire(chat, drop=False)
            if self._halted.get(key) is halt:
                self._runtime(chat).error = why
        self._changed()
        return True

    def lift(self, key: CoordinatorKey) -> bool:
        """Its person's right is back, as the caller just read it: a halt for that alone ends, and each of its agents
        that the halt cut (its session `owed`) starts again, with what waited for it, else with what it still holds;
        with neither, it sleeps until the next wake. Any other halt stands, and one its person stopped or switched off
        stays so. True when it ends a halt."""
        halt = self._halted.get(key)
        if halt is None or not halt.lifts:
            return False
        del self._halted[key]
        for chat in (ChatKey(key), *self._thread_chats(key)):
            runtime = self._runtime(chat)
            runtime.error = (
                None  # the halt, or a start it refused: the next one says again
            )
            _clear_failures(runtime)
            self._spawn(self._revive(chat))
        self._changed()
        return True

    def saved(self) -> list[CoordinatorSession]:
        """Every coordinator's and thread's agent session ever started, live or not, as last saved."""
        return list(self._saved.values())

    def halted(self, key: CoordinatorKey) -> str | None:
        """Why the coordinator is halted (`halt`); None when it isn't."""
        halt = self._halted.get(key)
        return None if halt is None else halt.why

    def lifts(self, key: CoordinatorKey) -> bool:
        """Whether it is halted for its person's right alone: the halt ends when that is back (`lift`)."""
        halt = self._halted.get(key)
        return halt is not None and halt.lifts

    async def _retire(self, chat: ChatKey, drop: bool = True) -> None:
        """Stops a coordinator whose project or workspace is gone, or a thread's agent whose coordinator went off or
        whose thread ended, and drops what was waiting to go in (`drop`; a halt keeps it)."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            if drop:
                await self._reasons.clear(chat.coordinator, chat.thread)
            await self._stop_quietly(chat, runtime, halted=not drop)
            if not drop and self.lifts(chat.coordinator) and runtime.failures:
                # A wake's start failed before the halt, and its reason waits: it goes in once the right is back.
                session = await self._sessions.get(chat.coordinator, chat.thread)
                if (
                    session is not None
                    and not (session.live or session.launching or session.owed)
                    and await self._reasons.pending(chat.coordinator, chat.thread)
                ):
                    await self._save(replace(session, owed=True))
        self._changed()

    def _thread_chats(self, key: CoordinatorKey) -> list[ChatKey]:
        """The coordinator's threads that have had an agent."""
        return [
            chat
            for chat in self._saved
            if chat.coordinator == key and chat.thread is not None
        ]

    # State

    async def state(self, key: CoordinatorKey) -> CoordinatorState:
        """Raises CoordinatorNotFound."""
        place = await self._place(key)
        session = await self._sessions.get(key)
        queued = len(await self._reasons.pending(key))
        return self._state(
            place,
            await self._store.config(key),
            await self._store.settings(),
            session,
            queued,
        )

    def thread_runs(self) -> dict[int, ThreadRun]:
        """Each thread whose agent ever started, by id: live or starting, its agent session, why its last start failed,
        or that a stop the service didn't answer may have left its session open (`stop_unanswered`, no failed start, as
        a main session's state says it). One never started isn't listed."""
        runs = {}
        for chat, session in self._saved.items():
            if chat.thread is None:
                continue
            runtime = self._runtimes.get(chat)
            live = session.live
            error = (runtime.error or runtime.stop_error) if runtime else None
            runs[chat.thread] = ThreadRun(
                live,
                runtime.starting if runtime else False,
                session.session_id if live else None,
                error,
                stop_unanswered=runtime is not None
                and runtime.error is None
                and runtime.stop_error is not None,
                stopped=runtime is not None and runtime.is_stopped,
            )
        for chat, runtime in self._runtimes.items():
            if (
                chat.thread is not None
                and chat.thread not in runs
                and (runtime.error or runtime.starting)
            ):
                runs[chat.thread] = ThreadRun(
                    False, runtime.starting, None, runtime.error
                )
        return runs

    async def states(self, person: str) -> list[CoordinatorState]:
        """The person's chain: their organisation coordinator, every workspace's coordinator, then every project's."""
        return await self._states(await self._places.places(person))

    async def configured(self, person: str) -> list[CoordinatorKey]:
        """The person's coordinators that were ever set, on or off now: no other ever asked for anything."""
        return [c.key for c in await self._store.configs() if c.key.person == person]

    async def every_state(self) -> list[CoordinatorState]:
        """Every person's coordinators that were ever set or started, by key: what routing reads. One never set is off,
        and holds nothing. The places are read once, for everyone: a place is the same for each person (as `states`
        reads them, the organisation's without its instructions, which only a start reads)."""
        known = {c.key for c in await self._store.configs()} | {
            s.key for s in await self._sessions.all()
        }
        by_scope = {p.key.scope: p for p in await self._places.places(ANYONE)}
        places = [
            replace(by_scope[key.scope], key=key)
            for key in sorted(known)
            if key.scope in by_scope  # else its project or workspace is gone
        ]
        return await self._states(places)

    async def _states(self, places: list[Place]) -> list[CoordinatorState]:
        settings = await self._store.settings()
        configs = {c.key: c for c in await self._store.configs()}
        # The main sessions alone: a thread's agent is no state of its coordinator's.
        sessions = {s.key: s for s in await self._sessions.all() if s.thread_id is None}
        queued = (
            await self._reasons.counts()
        )  # one read for them all: the board reads every state on each build
        return [
            self._state(
                place,
                configs.get(place.key, CoordinatorConfig(place.key)),
                settings,
                sessions.get(place.key),
                queued.get(place.key, 0),
            )
            for place in places
        ]

    def _state(
        self,
        place: Place,
        config: CoordinatorConfig,
        settings: CoordinatorSettings,
        session: CoordinatorSession | None,
        queued: int,
    ) -> CoordinatorState:
        key = place.key
        runtime = self._runtimes.get(ChatKey(key))
        live = session is not None and session.live
        recipe = self._recipe(config, settings)
        return CoordinatorState(
            key=key,
            label=place.label,
            enabled=config.enabled,
            recipe=recipe,
            inherits=config.recipe is None,
            live=live,
            starting=runtime.starting if runtime else False,
            session_id=session.session_id if live and session is not None else None,
            resumes=not live and _resumable(session, recipe) is not None,
            queued=queued,
            error=(runtime.error or runtime.stop_error) if runtime else None,
            stop_unanswered=runtime is not None
            and runtime.error is None
            and runtime.stop_error is not None,
            stopped=runtime is not None and runtime.is_stopped,
        )

    # Waking

    async def wake(
        self,
        key: CoordinatorKey,
        reason: str,
        task_id: int | None = None,
        message: bool = False,
        again: bool = False,
    ) -> CoordinatorState:
        """Starts the coordinator unless it is live or starting, and queues `reason` to go in once it takes input: about
        `task_id`, or a `message` someone wrote, which order what goes in (`next_reason`). After a failed start, only its
        person's own act (`again`: their message, their Wake) starts it at once; any other wake, a message of another
        agent too (its Master, a coordinator above it), queues its reason alone until a change clears a lasting
        refusal, or the wait after another failure is over. Raises
        StartRefused before anything starts (off), which its state's `error` says too; a failure of the agent session
        service shows in its state's `error` alone. Raises InvalidRequest or CoordinatorNotFound."""
        text = reason.strip()
        if not text:
            raise InvalidRequest("Say what woke it.")
        if len(text) > MAX_REASON:
            raise InvalidRequest(
                f"What woke it is {len(text):,} characters: keep it under {MAX_REASON:,}."
            )
        await self._place(key)
        await self._wake(ChatKey(key), text, task_id, message, again)
        return await self.state(key)

    async def wake_thread(
        self,
        key: CoordinatorKey,
        thread_id: int,
        reason: str | None = None,
        task_id: int | None = None,
        message: bool = False,
        again: bool = False,
    ) -> ThreadRun:
        """Starts the thread's agent unless it is live or starting, and queues `reason` (what was written in the thread,
        news of a task) to go in once it takes input, as `wake` does; none at its opening, which its brief holds.
        Raises StartRefused before anything starts (its coordinator off, its thread not open), which its run's `error`
        says too. `again`: its person's own act, in person, which starts it after a failed start too. Raises
        InvalidRequest or CoordinatorNotFound."""
        text = None if reason is None else reason.strip()
        if text is not None and not text:
            raise InvalidRequest("Say what woke it.")
        if text is not None and len(text) > MAX_REASON:
            raise InvalidRequest(
                f"What woke it is {len(text):,} characters: keep it under {MAX_REASON:,}."
            )
        await self._place(key)
        await self._wake(ChatKey(key, thread_id), text, task_id, message, again)
        return self.thread_runs().get(thread_id, ThreadRun())

    async def _wake(
        self,
        chat: ChatKey,
        text: str | None,
        task_id: int | None,
        message: bool,
        again: bool = False,
    ) -> None:
        runtime = self._runtime(chat)
        async with runtime.lock:
            session = await self._sessions.get(chat.coordinator, chat.thread)
            try:
                await self._check_wake(chat)
            except StartRefused as refused:
                runtime.error = str(refused)
                self._changed()
                raise
            if again:
                _clear_failures(runtime)  # its person's own act: it tries at once
                runtime.going_on = False
            if not runtime.starting and not (
                session is not None and (session.live or session.launching)
            ):
                if self._may_start_by_itself(runtime):
                    try:
                        await self._start(chat, runtime, session)
                    except StartRefused as refused:
                        runtime.error = str(refused)
                        self._changed()
                        raise
                elif session is not None and not session.owed:
                    # Its wait goes on (a failed start, or a Stop during it): the sweep starts it when that is over.
                    await self._save(replace(session, owed=True))
            if text is not None:
                await self._reasons.add(
                    chat.coordinator, text, chat.thread, task_id, message
                )
        self._spawn(self._deliver(chat))
        self._changed()

    async def _check_wake(self, chat: ChatKey) -> None:
        """Its coordinator is on and not halted, and a thread's is open. Raises StartRefused."""
        if not (await self._store.config(chat.coordinator)).enabled:
            raise StartRefused(OFF)
        await self._check_halt(chat.coordinator)
        if chat.thread is not None:
            thread = await self._thread(chat.thread)
            if not thread.is_open:
                raise StartRefused(
                    NOT_OPEN.format(
                        thread=chat.thread, status=thread.status.value.replace("_", " ")
                    )
                )

    async def _check_halt(self, key: CoordinatorKey) -> None:
        """It is not halted. Halted for its person's right alone, the right is read now, not at the next check: when it
        is back, the halt ends here. Raises StartRefused, with why as it was just read; a right that can't be read
        changes nothing."""
        halt = self._halted.get(key)
        if halt is None:
            return
        if halt.lifts and self._rights is not None:
            try:
                why = await self._rights(key)
            except Exception:
                log.exception("the right of %s was not read at a wake", key)
                raise StartRefused(RIGHT_UNREAD.format(why=halt.why)) from None
            now = self._halted.get(key)
            if now is halt and why is None:
                self.lift(key)
                return
            if now is None:
                return  # ended meanwhile: its person switched it, or a check read the right
            # What was just read says it better, unless another halt came meanwhile.
            raise StartRefused(why if now is halt and why is not None else now.why)
        raise StartRefused(halt.why)

    async def check_thread_start(self, key: CoordinatorKey) -> None:
        """Whether a thread of the coordinator could start now: it is on. Opening a thread checks it first, so a thread
        no agent could start isn't kept. Raises StartRefused, saying why, or CoordinatorNotFound."""
        await self._place(key)
        if not (await self._store.config(key)).enabled:
            raise StartRefused(OFF)

    async def thread_queued(self, key: CoordinatorKey, thread_id: int) -> int:
        """What was written in the thread and hasn't gone into its agent yet."""
        return len(await self._reasons.pending(key, thread_id))

    async def stop_thread(self, key: CoordinatorKey, thread_id: int) -> None:
        """Stops the thread's agent, at its wrap-up or Close, and drops what hadn't gone in. Stopping one that doesn't
        run changes nothing; a service that doesn't answer leaves it saved as stopped, its run's `error` saying its
        session may still be open."""
        await self._retire(ChatKey(key, thread_id))

    async def stop(self, key: CoordinatorKey, by: str) -> CoordinatorState:
        """Its person's Stop (`by`, always given: the caller's principal id; another person's is refused with
        OutOfScope): a live coordinator stops now, whatever it was doing, and sleeps until something wakes it
        again, when it resumes its conversation: also one that waits to start again by itself, after an engine restart
        too. What woke it and hasn't gone in yet waits for that start. One still
        starting is refused (StartRefused): stop it once it runs. Stopping one that doesn't run changes nothing. When the
        service doesn't answer, it is saved as stopped, its state's `error` says its session may still be open (marked
        `stop_unanswered`: no failed start), and StartRefused says it too."""
        if by != key.person:
            raise OutOfScope(NOT_YOURS_TO_STOP)
        await self._place(key)
        chat = ChatKey(key)
        runtime = self._runtime(chat)
        async with runtime.lock:
            session = await self._sessions.get(key)
            if runtime.starting or (session is not None and session.launching):
                label = session.label if session is not None else "The coordinator"
                raise StartRefused(f"{label} is starting: stop it once it runs.")
            # It sleeps now, until a wake, which tries at once: a start that failed is not made by itself any more.
            _clear_failures(runtime)
            if session is not None and session.owed:
                # It waited to start again by itself, and said so.
                runtime.error = self.halted(key)  # halted: that stands, its Stop too
            try:
                await self._stop(chat, runtime)
            except StartRefused as refused:
                # Saved as stopped already, but the service didn't answer: its state says so, as every other stop's does,
                # until a start goes through, and its person hears why. No failed start: what it holds stays with it.
                runtime.stop_error = str(refused)
                self._changed()
                raise
        self._changed()
        return await self.state(key)

    async def _start(
        self, chat: ChatKey, runtime: _Runtime, before: CoordinatorSession | None
    ) -> None:
        launch = await self._launch_of(chat, before, self._new_id())
        # Saved before the service is asked: if a restart cuts the start, the next process asks again with its run id.
        await self._save(
            CoordinatorSession(
                chat.coordinator,
                launch.provider,
                launch.model,
                launch.effort,
                session_id=launch.resume,
                run_id=launch.run_id,
                launching=True,
                label=launch.label,
                thread_id=chat.thread,
                resume=launch.resume is not None,
                # Kept until its session is live: a restart that cuts this start changes nothing.
                owed=before is not None and before.owed,
            )
        )
        runtime.starting, runtime.launching, runtime.error = True, True, None
        runtime.stop_error = None
        runtime.resuming = self._resuming(chat, launch)
        self._spawn(self._launch(chat, launch, before))
        self._changed()

    async def _launch_of(
        self,
        chat: ChatKey,
        before: CoordinatorSession | None,
        run_id: str,
        resume: str | None = None,
    ) -> CoordinatorLaunch:
        """What a start asks for. `resume`: the session a start cut by a restart was resuming; else its last one, when
        its recipe's provider is the same."""
        key = chat.coordinator
        config = await self._store.config(key)
        place = await self._place(key)
        recipe = self._recipe(config, await self._store.settings())
        if resume is None:
            resume = _resumable(before, recipe)
        thread = None
        on: tuple[tuple[str, str | None], ...] = ()
        organisation_on = False
        if chat.thread is not None:
            # A thread's agent: fresh, never forked from its coordinator's, its brief the thread's.
            kept = await self._thread(chat.thread)
            thread = ThreadLaunch(
                kept,
                tuple(p for i in kept.projects for p in place.projects if p.id == i),
            )
        elif key.kind is Kind.ORGANISATION:
            on = await self._switched_on(place) if resume is None else ()
        elif resume is None:
            # A fresh project's or workspace's coordinator is told whether it escalates through its person's
            # organisation coordinator.
            organisation_on = (
                await self._store.config(self.organisation(key.person))
            ).enabled
        return CoordinatorLaunch(
            run_id,
            place,
            recipe.provider,
            recipe.model,
            recipe.effort,
            resume,
            on,
            organisation_on,
            thread,
            threads=self._threads is not None,
        )

    async def _switched_on(
        self, organisation: Place
    ) -> tuple[tuple[str, str | None], ...]:
        """Its person's workspaces' and projects' coordinators switched on, each `(workspace, project)` by name (`project`
        None for a workspace's), from the organisation's place: what its brief names."""
        enabled = {c.key for c in await self._store.configs() if c.enabled}
        person = organisation.person
        return (
            *(
                (w.name, None)
                for w in organisation.workspaces
                if workspace_key(w.id, person) in enabled
            ),
            *(
                (p.workspace, p.name)
                for p in organisation.projects
                if project_key(p.id, person) in enabled
            ),
        )

    @staticmethod
    def _session_of(
        chat: ChatKey, launch: CoordinatorLaunch, session_id: str
    ) -> CoordinatorSession:
        """Its live session, as a start saves it."""
        return CoordinatorSession(
            chat.coordinator,
            launch.provider,
            launch.model,
            launch.effort,
            session_id=session_id,
            live=True,
            run_id=launch.run_id,
            label=launch.label,
            thread_id=chat.thread,
        )

    def _resuming(
        self, chat: ChatKey, launch: CoordinatorLaunch
    ) -> CoordinatorSession | None:
        """Under its lock, as the start is decided: the session the start resumes, its coordinator's from then on, until
        the service answers, or the chat is stopped (`_stop`: a switch-off, a halt, a thread's end)."""
        if launch.resume is None:
            return None
        return self._session_of(chat, launch, launch.resume)

    async def _launch(
        self,
        chat: ChatKey,
        launch: CoordinatorLaunch,
        before: CoordinatorSession | None,
    ) -> None:
        runtime = self._runtime(chat)
        try:
            launched = await self._launcher.launch(launch)
        except Exception as error:
            runtime.resuming = None
            if not isinstance(error, StartRefused):
                log.exception("could not start %s", launch.label)
            gone = isinstance(error, ResumeRefused) and launch.resume is not None
            right_lost = not gone and await self._right_lost(chat.coordinator)
            async with runtime.lock:
                # Back to its session before this start, whose conversation the next start resumes.
                current = await self._sessions.get(chat.coordinator, chat.thread)
                kept = before if before is not None else current
                if gone and kept is not None:
                    # Closed or failed: its conversation never runs again. The next start is a fresh one.
                    await self._save(
                        replace(
                            kept,
                            session_id=None,
                            live=False,
                            launching=False,
                            resume=False,
                            owed=True,
                        )
                    )
                elif before is not None:
                    await self._save(before)
                elif current is not None:
                    await self._save(replace(current, launching=False))
                refused = await self._sessions.get(chat.coordinator, chat.thread)
                if refused is not None and self.lifts(chat.coordinator):
                    # Refused as its person lost their right: it starts again with that.
                    await self._save(self._cut(refused))
                elif refused is not None and right_lost and not refused.owed:
                    # The same, before a check halted it: what woke it goes in once the right is back.
                    await self._save(replace(refused, owed=True))
                runtime.starting = runtime.launching = False
                if gone:
                    # Not refused: asleep, it starts a new conversation at once with reasons waiting, else on its
                    # next wake. A refusal of that start says why itself.
                    log.info(
                        "%s: %s; its next start is a new conversation",
                        chat.coordinator,
                        error,
                    )
                runtime.error = (
                    None
                    if gone
                    else str(error)
                    if isinstance(error, StartRefused)
                    else f"{COULD_NOT_START}{error}"
                )
                if not gone:
                    # A wake of the work service waits before it starts it again. A start that was owed (after a loss
                    # or a stop on an error) still is: the sweep asks again once that wait is over.
                    wait = self._failed_once(runtime)
                    if (why := self.halted(chat.coordinator)) is not None:
                        runtime.error = why
                    elif right_lost or (kept is not None and kept.owed):
                        runtime.error = RETRY.format(
                            why=_sentence(str(error).removeprefix(COULD_NOT_START)),
                            wait=_duration(wait),
                        )
            self._changed()
            if gone:
                self._spawn(
                    self._revive(chat)
                )  # with reasons waiting, it starts again, fresh
            return
        async with runtime.lock:
            now = self._clock()
            runtime.sent_at = (
                None if launch.resume else now
            )  # a fresh one works on its brief first
            # Stopped at a request: its brief goes in once someone answers, and nothing goes in before it.
            runtime.brief_pending, runtime.unblocked_at = (
                not launch.resume and launched.waiting,
                None,
            )
            runtime.clear_since = now
            try:
                await self._save(self._session_of(chat, launch, launched.session_id))
            finally:
                runtime.resuming = None
            runtime.starting = runtime.launching = False
            if not await self._wanted(chat):
                # Switched off or halted, or its thread ended, while it started.
                await self._stop_quietly(chat, runtime, halted=True)
        self._changed()
        self._spawn(self._ended_unheard(chat))
        # What woke it, once it takes input.
        self._spawn(self._deliver(chat))

    # What woke it

    async def _deliver(self, chat: ChatKey) -> None:
        """Sends its next reason as a prompt, if it takes input: its turn ended, and it is done with what went in last.
        One at a time: the next once its turn ended again. The next is a message first, then the reason about the task
        closest to Done, as it stands now, then the rest, each oldest first."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            session = await self._sessions.get(chat.coordinator, chat.thread)
            if session is None or not session.live:
                return
            seen = await self._seen(session)
            if seen is not None:
                self._observe(runtime, seen)
            if seen is None or not self._takes_input(runtime, seen):
                return
            pending = await self._reasons.pending(chat.coordinator, chat.thread)
            if not pending:
                return
            reason = await self._next(pending, session.label)
            try:
                sent = await self._launcher.brief(session.session_id or "", reason.text)
            except NotDelivered as error:
                log.warning("%s didn't take what woke it: %s", session.label, error)
                return  # the service's next report, or the next look, tries again
            if not sent:
                log.warning(
                    "%s waits at a request: what woke it goes in once it is answered",
                    session.label,
                )
                return
            await self._reasons.remove(reason.id)
            runtime.sent_at = self._clock()
        self._changed()

    async def _next(self, pending: list[Reason], label: str) -> Reason:
        """The tasks' columns are read now, so a task that moved since its reason was queued ranks where it is; with a
        message waiting, none is read. A read that fails lets the oldest in."""
        if any(r.message for r in pending):
            return next_reason(pending, {})
        tasks = {r.task_id for r in pending if r.task_id is not None}
        return next_reason(
            pending,
            await read_left(
                self._progress, tasks, f"{label}'s reasons go in oldest first"
            ),
        )

    def _observe(self, runtime: _Runtime, seen: SeenAgent) -> None:
        """While its brief waits on a request: seen working, it took its brief; idle `settle` seconds after the request
        was answered, the brief went in unseen, or never will."""
        if not runtime.brief_pending:
            return
        if seen.working:
            runtime.brief_pending, runtime.sent_at = False, seen.since
            return
        now = self._clock()
        if not seen.blocked and runtime.unblocked_at is None:
            runtime.unblocked_at = now
        if (
            seen.ready
            and runtime.unblocked_at is not None
            and now - runtime.unblocked_at >= self._settle
        ):
            log.warning(
                "a coordinator's brief never showed after its request was answered: what woke it goes in all the same"
            )
            runtime.brief_pending, runtime.sent_at = False, runtime.unblocked_at

    def _takes_input(self, runtime: _Runtime, seen: SeenAgent) -> bool:
        if runtime.brief_pending or not seen.ready:
            return False
        if runtime.sent_at is None:
            return True
        return (
            seen.since >= runtime.sent_at
            or self._clock() - runtime.sent_at >= self._settle
        )

    # Sleeping

    async def tick(self) -> None:
        """One look at every coordinator: what woke it goes in, and one with nothing to do for the idle stop stops."""
        for session in list(self._saved.values()):
            chat = session.chat
            try:
                if session.launching:
                    if not self._runtime(chat).launching:
                        await self._relaunch(chat)
                    continue
                if (session.live or session.owed) and not await self._has_place(
                    chat.coordinator
                ):
                    log.info(
                        "%s has no project or workspace any more: stopping it",
                        session.label,
                    )
                    await self._retire(chat)
                    continue
                if (
                    session.live
                    and chat.thread is not None
                    and not await self._wanted(chat)
                ):
                    log.info(
                        "%s isn't open, or its coordinator is off: stopping it",
                        session.label,
                    )
                    # A halt keeps what waits to go in.
                    await self._retire(chat, drop=self.halted(chat.coordinator) is None)
                    continue
                if session.live:
                    await self._reconcile(chat)
                    await self._deliver(chat)
                    await self._sleep_if_idle(chat)
                elif session.owed:
                    await self._revive(chat)
            except Exception:
                log.exception("looking at %s failed", session.label)

    async def _has_place(self, key: CoordinatorKey) -> bool:
        try:
            await self._places.place(key)
        except LookupError:
            return False
        return True

    async def _wanted(self, chat: ChatKey) -> bool:
        """Whether its agent may run: its coordinator on and not halted, and a thread's still open."""
        if chat.coordinator in self._halted:
            return False
        if not (await self._store.config(chat.coordinator)).enabled:
            return False
        if chat.thread is None:
            return True
        thread = (
            await self._threads.get(chat.thread) if self._threads is not None else None
        )
        return thread is not None and thread.is_open

    async def _revive(self, chat: ChatKey) -> None:
        """A coordinator whose session ended by itself, with reasons waiting, starts again (resuming as usual), so none
        is lost: `CoordinatorSession.owed`, saved, so that an engine restart changes nothing. A refusal is tried again
        on the next look; a start that fails in the service, once its wait is over."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            session = await self._sessions.get(chat.coordinator, chat.thread)
            if (
                session is None
                or not session.owed
                or runtime.starting
                or session.live
                or session.launching
            ):
                return
            if self.lifts(chat.coordinator):
                return  # still owed: it starts again once its person's right is back
            if not self._may_start_by_itself(runtime):
                return  # a failed start waits: a lasting refusal, LASTING_RECHECK; another failure, its wait
            if not await self._wanted(chat) or not await self._has_reason(session):
                # The next wake does.
                await self._save(replace(session, owed=False, cut=False))
                if runtime.is_stopped:
                    # It stopped on an error, its wait is over and nothing waits for it: it sleeps, as after any stop.
                    runtime.error = None
                    self._changed()
                return
            log.info("%s ended with reasons waiting: starting it again", session.label)
            try:
                await self._start(chat, runtime, session)
            except StartRefused as refused:
                runtime.error = str(refused)
                self._changed()

    async def _has_reason(self, session: CoordinatorSession) -> bool:
        """Under its lock: whether something waits to go in. One that a halt cut, with nothing waiting, is told of what it
        still holds. A count that fails raises: the next look counts again."""
        key, thread = session.key, session.thread_id
        if await self._reasons.pending(key, thread):
            return True
        if not session.cut or not (items := await self._held_items(session.chat)):
            return False
        await self._reasons.add(key, BACK.format(items=_counted(items)), thread)
        return True

    async def _right_lost(self, key: CoordinatorKey) -> bool:
        """Whether a start that just failed may have failed for its person's right alone, which can come back. One that
        can't be read counts: the start is only asked again later, and refused again while the right is lost."""
        if self._rights is None:
            return False
        try:
            return isinstance(await self._rights(key), PersonsRightLost)
        except Exception:
            log.exception("the right of %s was not read after a failed start", key)
            return True

    async def _sleep_if_idle(self, chat: ChatKey) -> None:
        runtime = self._runtime(chat)
        key = chat.coordinator
        async with runtime.lock:
            session = await self._sessions.get(key, chat.thread)
            if session is None or not session.live:
                return
            try:
                items = await self._held_items(chat)
                busy = bool(await self._reasons.pending(key, chat.thread)) or items > 0
            except Exception:
                log.exception("could not count what %s has to do", session.label)
                return
            now = self._clock()
            if busy:
                runtime.clear_since = now
                return
            seen = await self._seen(session)
            if seen is None or not seen.ready:
                return
            quiet_since = max(seen.since, runtime.sent_at or 0.0, runtime.clear_since)
            if (
                now - quiet_since
                < (await self._store.settings()).idle_stop_minutes * 60
            ):
                return
            log.info("%s has had nothing to do: stopping it", session.label)
            await self._stop_quietly(chat, runtime)
        self._changed()

    async def _stop_quietly(
        self, chat: ChatKey, runtime: _Runtime, halted: bool = False
    ) -> None:
        try:
            await self._stop(chat, runtime, halted)
        except StartRefused as refused:
            runtime.stop_error = str(refused)

    async def _stop(
        self, chat: ChatKey, runtime: _Runtime, halted: bool = False
    ) -> None:
        """Under its lock. Saved first: it is no longer live, whether the service answers or not. Its session stays
        named, for the next start to resume. `halted`: a halt may be what stops it; one for its person's right alone
        keeps it owed, so it starts again when that is back. Any other stop is on purpose: nothing starts it again but
        a wake."""
        current = await self._sessions.get(chat.coordinator, chat.thread)
        runtime.sent_at, runtime.brief_pending = None, False
        runtime.resuming = (
            None  # a resume still asked for is no longer its: no work tools for it
        )
        runtime.service_stopped = False
        if current is None or not (current.live or current.owed):
            return
        owed = halted and self.lifts(chat.coordinator)
        cut = owed and (current.live or current.cut)
        await self._save(replace(current, live=False, owed=owed, cut=cut))
        if not current.live:
            return
        self._changed()
        if current.session_id:
            await self._launcher.stop(current.session_id)

    def _may_start_by_itself(self, runtime: _Runtime) -> bool:
        """Whether a wake of the work service or a sweep may start it: no wait after a failed start still running (a
        lasting refusal's is `LASTING_RECHECK`)."""
        return self._clock() >= runtime.retry_at

    def _failed_once(self, runtime: _Runtime) -> float:
        """One more failed start in a row: the wait before its next start by itself, in seconds."""
        runtime.failures += 1
        wait = min(RETRY_FIRST * 2 ** (runtime.failures - 1), RETRY_LIMIT)
        runtime.retry_at = self._clock() + wait
        return wait

    def logins_changed(self, person: str) -> None:
        """The person's logins changed (one added, replaced, back in, or their order): a refusal for want of a login no
        longer stands. Each of their coordinators and threads' agents with a lasting refusal starts again, with reasons
        waiting."""
        for chat, runtime in list(self._runtimes.items()):
            if chat.coordinator.person != person or not runtime.lasting:
                continue
            _clear_failures(runtime)
            runtime.error = None
            self._spawn(self._owe(chat))
        self._changed()

    async def _owe(self, chat: ChatKey) -> None:
        """What held its start back is gone: it starts again now, with reasons waiting."""
        async with self._runtime(chat).lock:
            session = await self._sessions.get(chat.coordinator, chat.thread)
            if session is None or session.live or session.launching:
                return
            if not session.owed:
                await self._save(replace(session, owed=True))
        await self._revive(chat)

    # The service's reports

    async def adopt(self) -> None:
        """After a restart: a coordinator saved live stays live until the service says its session ended. One whose start
        the restart cut is starting until the next look asks again with its run id. One that waited to start by itself
        (`CoordinatorSession.owed`) is tried at the next look; one stopped on purpose sleeps on."""
        now = self._clock()
        for session in await self._sessions.all():
            self._saved[session.chat] = session
            runtime = self._runtime(session.chat)
            runtime.clear_since = now
            if (why := self.halted(session.chat.coordinator)) is not None:
                # Halted before its adoption: not started again while it is, a live one stopped.
                runtime.error = why
                if session.launching:
                    self._spawn(self._unstart(session.chat))
                if session.live:
                    self._spawn(self._retire(session.chat, drop=False))
            elif session.launching:
                runtime.starting = True
                self._spawn(self._relaunch(session.chat))
        if self.live_sessions():
            self._tell(self._session_listeners)

    def sessions_changed(self, session_ids: set[str]) -> None:
        """The service reported a change of these agent sessions: each coordinator's of them is looked at now. One saved
        not live whose session runs again was started again from outside: it is looked at to be live again (`_back`)."""
        for session in list(self._saved.values()):
            if session.session_id not in session_ids:
                continue
            if session.live:
                self._spawn(self._reconcile(session.chat))
                self._spawn(self._deliver(session.chat))
            elif not session.launching:
                self._spawn(self._back(session.chat))

    async def _back(self, chat: ChatKey) -> None:
        """A coordinator (or a thread's agent) whose stopped session was started again from outside the work service (a
        prompt on the agent sessions page): the service resumes it, and its agent lists its tools as it starts. It is
        live again, as a start makes it, so that its agent gets its work tools; each call is still checked. Only when
        it may run (`_wanted`: switched on, not halted, a thread still open), and when the service now says its agent
        starts (or, for a session the service had stopped itself, that it runs): never one the work service stopped
        or is starting."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            current = await self._sessions.get(chat.coordinator, chat.thread)
            if (
                current is None
                or current.live
                or current.launching
                or not current.session_id
                or runtime.starting
            ):
                return
            if not await self._wanted(chat):
                return
            seen = await self._seen(current)
            if seen is None or seen.state.ended:
                return
            starts = seen.state in (SessionState.STARTING, SessionState.RESUMING)
            if not starts and not runtime.service_stopped:
                return
            runtime.service_stopped = False
            runtime.sent_at, runtime.brief_pending = None, False
            runtime.error = None  # why it stopped: it runs again
            await self._save(replace(current, live=True, owed=False, cut=False))
            log.info("%s runs again: its session was resumed", current.label)
        self._changed()

    async def end(self, key: CoordinatorKey) -> bool:
        """Closes every agent session of a coordinator whose person has no role left (its main session and its threads'),
        live or not: their agents and sandboxes stop, and they never resume. Each closed is then saved not live and
        without its session, so a later start is a fresh one, and a later check has nothing to close. Whether it closed
        one still open. They close at the same time: each waits for its sandbox to go. Raises StartRefused when the
        service doesn't answer or refuses: the session stays named, and the next check asks again; the others close."""
        chats = (ChatKey(key), *self._thread_chats(key))
        ended = await asyncio.gather(
            *(self._end(chat) for chat in chats), return_exceptions=True
        )
        self._changed()
        for one in ended:
            if isinstance(one, BaseException):
                raise one
        return any(ended)

    async def _end(self, chat: ChatKey) -> bool:
        """`end`, for one of its sessions."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            current = await self._sessions.get(chat.coordinator, chat.thread)
            if current is None:
                return False
            # What a halt for its person's right cut starts again, fresh, if they come back.
            owed = current.owed and self.lifts(chat.coordinator)
            if not current.session_id:
                if current.owed != owed:  # its fresh start, after a loss: no more
                    await self._save(replace(current, owed=owed, cut=False))
                return False
            # Its launcher reads whose session it is (to close it as that account): closed before it is forgotten.
            closed = await self._launcher.close_session(current.session_id)
            runtime.resuming, runtime.service_stopped = None, False
            runtime.sent_at, runtime.brief_pending = None, False
            await self._save(
                replace(
                    current,
                    live=False,
                    session_id=None,
                    resume=False,
                    owed=owed,
                    cut=owed and current.cut,
                )
            )
            return closed

    async def _unstart(self, chat: ChatKey) -> None:
        """A start a restart cut whose coordinator is halted: no longer starting."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            current = await self._sessions.get(chat.coordinator, chat.thread)
            if current is not None and current.launching:
                await self._save(self._cut(current))
            runtime.starting = False
        self._changed()

    def _cut(self, session: CoordinatorSession) -> CoordinatorSession:
        """A start under way that a halt ends: owed when the halt is for its person's right alone."""
        lifts = self.lifts(session.key)
        return replace(
            session,
            launching=False,
            owed=session.owed or lifts,
            cut=session.cut or lifts,
        )

    async def _relaunch(self, chat: ChatKey) -> None:
        """A start a restart cut: asked again with its run id, which gives the session the first ask made, if any. When
        it can't be asked again (its place is gone), it is no longer starting, and its state says why."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            current = await self._sessions.get(chat.coordinator, chat.thread)
            if current is None or not current.launching or runtime.launching:
                return
            if (why := self.halted(chat.coordinator)) is not None:
                await self._save(self._cut(current))
                runtime.starting, runtime.error = False, why
                self._changed()
                return
            try:
                launch = await self._launch_of(
                    chat,
                    None,
                    current.run_id or self._new_id(),
                    resume=current.session_id if current.resume else None,
                )
            except CoordinatorNotFound:
                await self._save(replace(current, launching=False))
                runtime.starting, runtime.error = False, CUT
                self._changed()
                return
            runtime.starting = runtime.launching = True
            runtime.resuming = self._resuming(chat, launch)
        await self._launch(chat, launch, None)

    async def _ended_unheard(self, chat: ChatKey) -> None:
        """After a start: its session may have failed before it was saved here, and that report was no one's. Only one
        that ended is looked at: one that is up is no news, and keeps the wait after the failures before it. Under its
        lock, as each read of its session: a read dates what it sees, and one between a prompt and its `sent_at` would
        date the end of that turn before the prompt."""
        async with self._runtime(chat).lock:
            current = await self._sessions.get(chat.coordinator, chat.thread)
            if current is None or not current.live:
                return
            seen = await self._seen(current)
        if seen is not None and seen.ended:
            await self._reconcile(chat)

    async def _reconcile(self, chat: ChatKey) -> None:
        """What the service says of its session now: ended (closed, failed or unknown), it is no longer live, and with
        reasons waiting it starts again: at once after a stop with no error, and after a wait after an error, on the
        same conversation unless that one is lost."""
        runtime = self._runtime(chat)
        async with runtime.lock:
            current = await self._sessions.get(chat.coordinator, chat.thread)
            if current is None or not current.live:
                return
            seen = await self._seen(current)
            if seen is not None and seen.failed:
                # Its agent never started: that conversation never runs again. A lasting refusal (no login of its
                # person can run it, …) waits for a change; any other failure waits longer each time. Never at once:
                # it would fail again at once, over and over.
                runtime.sent_at, runtime.brief_pending = None, False
                why = _sentence(seen.error)
                if seen.lasting:
                    # The sweep checks it again in LASTING_RECHECK seconds, with reasons waiting.
                    runtime.lasting = True
                    runtime.retry_at = self._clock() + LASTING_RECHECK
                    runtime.error = LASTING.format(why=why)
                else:
                    # The sweep starts it again once its wait is over, with reasons waiting.
                    wait = self._failed_once(runtime)
                    runtime.error = RETRY.format(why=why, wait=_duration(wait))
                await self._save(_forgotten(current))
                log.info("%s couldn't start: %s", current.label, runtime.error)
                self._changed()
                return
            if seen is not None and seen.lost:
                await self._lost(current, runtime, seen)
                self._changed()
                return
            if seen is not None and seen.ended and seen.error is not None:
                # It stopped on an error that is no loss (the sandbox gateway is down, a login is gone, its agent
                # exited): its conversation is kept, and resumed after the same waits as a failed start.
                runtime.sent_at, runtime.brief_pending = None, False
                runtime.service_stopped = True
                why = _sentence(seen.error)
                owed = await self._go_on(chat, runtime) or seen.lasting
                if seen.lasting:
                    runtime.lasting = True
                    runtime.retry_at = self._clock() + LASTING_RECHECK
                    runtime.error = LASTING.format(why=why)
                elif not owed:
                    self._failed_once(runtime)
                    runtime.error = STOPPED_AGAIN.format(why=why)
                else:
                    # What it holds stays with it: it goes on by itself, and a wait reaches its person at the
                    # waits' own timeout at the latest.
                    runtime.error = runtime.stopped = STOPPED.format(
                        why=why, wait=_duration(self._failed_once(runtime))
                    )
                await self._save(replace(current, live=False, owed=owed))
                log.info("%s stopped: %s", current.label, runtime.error)
                self._changed()
                return
            if seen is not None:
                self._observe(runtime, seen)
                if seen.up:
                    # Its agent really started: the next failure waits the least again. Not one still starting,
                    # which may fail yet: the wait after each failure grows.
                    _clear_failures(runtime)
                if (
                    seen.ready
                    and runtime.sent_at is not None
                    and seen.since >= runtime.sent_at
                ):
                    runtime.going_on = False  # it ended a turn
                if not seen.ended:
                    return
            runtime.sent_at, runtime.brief_pending = None, False
            runtime.service_stopped = True
            await self._save(replace(current, live=False, owed=True))
            self._spawn(self._revive(chat))  # with reasons waiting, it starts again
        self._changed()

    async def _go_on(self, chat: ChatKey, runtime: _Runtime) -> bool:
        """Under its lock, as its session stopped on an error or lost its conversation. The prompt that the stop cut
        left the queue, so with none waiting, what it still holds (`OpenItems`) becomes a reason, and it goes on by
        itself. Once: False when it stopped again before it ended a turn, so an agent that breaks on what it holds makes
        no loop. A count that fails raises: nothing is decided, and the next look reads again."""
        key, thread = chat.coordinator, chat.thread
        if await self._reasons.pending(key, thread) or not await self._wanted(chat):
            return True
        items = await self._held_items(chat)
        if not items:
            return True
        if runtime.going_on:
            return False
        await self._reasons.add(key, GO_ON.format(items=_counted(items)), thread)
        runtime.going_on = True
        return True

    async def _held_items(self, chat: ChatKey) -> int:
        """What it still has to do."""
        if chat.thread is None:
            return await self._items.count(chat.coordinator)
        return await self._items.count_thread(chat.coordinator, chat.thread)

    async def _lost(
        self, current: CoordinatorSession, runtime: _Runtime, seen: SeenAgent
    ) -> None:
        """Under its lock: its agent no longer has its conversation, which no resume brings back. The session is
        forgotten, so the next start is a fresh one, and its person is told. That start waits as after any failure, so
        a loss that repeats never makes a fast loop. Its state shows no refusal: what it holds stays with it."""
        runtime.going_on = (
            False  # a fresh one: what the last one broke on is told to it once
        )
        await self._go_on(current.chat, runtime)
        if seen.replaced and current.session_id:
            # Its sandbox is gone with its files: nothing is lost with the empty one. Closed before it is forgotten,
            # as `end` does: its launcher reads whose session it is.
            try:
                await self._launcher.close_session(current.session_id)
            except Exception:
                log.warning(
                    "the lost session of %s was not closed",
                    current.label,
                    exc_info=True,
                )
        runtime.sent_at, runtime.brief_pending = None, False
        runtime.error = None
        wait = self._failed_once(runtime)
        await self._save(_forgotten(current))
        log.warning(
            "%s lost its conversation (session %s, its sandbox %s): its next start is a fresh one, in %s",
            current.label,
            current.session_id,
            "replaced" if seen.replaced else "kept",
            _duration(wait),
        )
        for listener in self._lost_listeners:
            self._spawn(self._tell_lost(listener, current, seen.replaced))

    @staticmethod
    async def _tell_lost(
        listener: Callable[[CoordinatorSession, bool], Awaitable[object]],
        session: CoordinatorSession,
        replaced: bool,
    ) -> None:
        try:
            await listener(session, replaced)
        except Exception:
            log.exception("telling that %s lost its conversation failed", session.label)

    # The loop

    async def start(self) -> None:
        """Looks at every coordinator every `every` seconds until `close`."""
        if self._loop is None:
            self._loop = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._every)
            await self.tick()

    async def settled(self) -> None:
        """Waits for the starts and deliveries under way: for tests."""
        while running := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*running, return_exceptions=True)

    async def close(self) -> None:
        tasks = [*self._pending, *([self._loop] if self._loop else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop = None

    # Helpers

    def _runtime(self, chat: ChatKey) -> _Runtime:
        if (runtime := self._runtimes.get(chat)) is None:
            runtime = self._runtimes[chat] = _Runtime()
        return runtime

    async def _thread(self, thread_id: int) -> CoordinatorThread:
        """The thread, as kept. Raises CoordinatorNotFound."""
        thread = (
            await self._threads.get(thread_id) if self._threads is not None else None
        )
        if thread is None:
            raise CoordinatorNotFound(NO_THREAD.format(thread=thread_id))
        return thread

    async def _place(self, key: CoordinatorKey) -> Place:
        try:
            return await self._places.place(key)
        except LookupError:
            raise CoordinatorNotFound(
                f"There is no {key.kind.value} {key.id}."
            ) from None

    async def home_project(self) -> int | None:
        """Where the organisation's coordinators run: Settings → Coordinators' home project, None until chosen."""
        return (await self._store.settings()).home_project

    @staticmethod
    def _recipe(config: CoordinatorConfig, settings: CoordinatorSettings) -> Recipe:
        return (
            config.recipe
            if config.recipe is not None
            else settings.default_recipe(config.key.kind)
        )

    async def _seen(self, session: CoordinatorSession) -> SeenAgent | None:
        """Its agent session as the service last reported it; None when the service doesn't know it."""
        if not session.session_id:
            return None
        return await self._launcher.seen(session.session_id)

    def _spawn(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._pending.add(task)
        task.add_done_callback(self._looked)
        return task

    def _looked(self, task: asyncio.Task) -> None:
        self._pending.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            # A read of the service that failed decides nothing: the next look (`tick`) reads again.
            log.warning("a look at a coordinator failed: %r", error)

    async def _save(self, session: CoordinatorSession) -> None:
        before = self.live_sessions()
        await self._sessions.save(session)
        self._saved[session.chat] = session
        if self.live_sessions() != before:
            self._tell(self._session_listeners)

    def _changed(self) -> None:
        self._tell(self._listeners)

    def _tell(self, listeners: list[Callable[[], None]]) -> None:
        for listener in listeners:
            try:
                listener()
            except Exception:
                log.exception("a coordinators listener failed")


def _forgotten(session: CoordinatorSession) -> CoordinatorSession:
    """Its agent session never runs again: a fresh one is owed, with reasons waiting."""
    return replace(session, live=False, session_id=None, resume=False, owed=True)


def _resumable(session: CoordinatorSession | None, recipe: Recipe) -> str | None:
    """The conversation a start picks up again: its last agent session, by the same provider."""
    if session is None or not session.session_id:
        return None
    if session.provider != recipe.provider:
        return None
    return session.session_id


def _sentence(text: str | None) -> str:
    """The service's reason as a sentence of its own."""
    said = (text or "").strip() or FAILED_UNSAID
    return said if said.endswith((".", "!", "?")) else f"{said}."


def _clear_failures(runtime: _Runtime) -> None:
    """A change, or its person's own act: the next start goes at once."""
    runtime.lasting, runtime.failures, runtime.retry_at = False, 0, 0.0


def _counted(items: int) -> str:
    return f"{items} item{'s' if items != 1 else ''}"


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return f"{round(seconds)} seconds"
    return "1 minute" if minutes == 1 else f"{minutes} minutes"
