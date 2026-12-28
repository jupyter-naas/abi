"""A coordinator (or a thread's agent) whose agent session stopped: with no error, on an error, or because its
conversation is lost. One fresh session after a loss, the same conversation after anything else, and a wait that grows
after each failure."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_conversation_log import (
    InMemoryConversationLog,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.runs_coordinator_launcher import (
    RunsCoordinatorLauncher,
)
from naas_abi_core.services.work.coordinators.domain.conversations import Conversations
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    LIVE,
    WEB,
    WEB_PLACE,
    Parts,
    briefs,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    ChatKey,
    CoordinatorNotFound,
    CoordinatorSession,
    EntryKind,
    LostSession,
    NewThread,
    Opener,
    StartRefused,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.domain.models import SessionFailed, SessionState

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
OLD = "session-1"  # its last agent session; the launcher starts from `session-5`
GATEWAY = "The sandbox gateway does not answer"


class Chat:
    """A coordinator's main chat, or one of its threads, whose agent session `OLD` was stopped when idle."""

    def __init__(self, thread: bool) -> None:
        self.parts = Parts()
        self._threaded = thread
        self.thread: int | None = None
        self.log = InMemoryConversationLog()

    async def open(self) -> "Chat":
        if self._threaded:
            kept = await self.parts.threads.add(
                NewThread(WEB, "A subject", "Look at it", Opener("Ada"), (3,), (), NOW)
            )
            self.thread = kept.id
        self.coordinators = self.parts.coordinators()
        self.conversations = Conversations(
            self.log,
            self.coordinators,
            self.parts.places,
            self.parts.items,
            lambda: NOW,
        )
        self.coordinators.on_lost(self.conversations.lost)
        await self.parts.sessions.save(
            replace(LIVE, live=False, session_id=OLD, thread_id=self.thread, label="It")
        )
        await self.coordinators.adopt()
        self.parts.launcher.idle_stop(OLD)
        self.parts.launcher.resumes_to = SessionState.STARTING
        return self

    async def wake(self, reason: str = "a task is blocked", **given) -> None:
        if self.thread is None:
            await self.coordinators.wake(WEB, reason, **given)
        else:
            await self.coordinators.wake_thread(WEB, self.thread, reason, **given)
        await self.coordinators.settled()

    async def stops(self, session: str = OLD, **why) -> None:
        """The service reports that the session stopped, and why."""
        self.parts.launcher.still_open.add(session)
        self.parts.launcher.report(session, SessionState.CLOSED, **why)
        self.coordinators.sessions_changed({session})
        await self.coordinators.settled()

    async def loses(self, session: str = OLD, replaced: bool = True) -> None:
        await self.stops(
            session, error="Resource not found", lost=True, replaced=replaced
        )

    async def restarts(self) -> None:
        """The engine restarts: what only its process knew is gone."""
        await self.coordinators.close()
        self.coordinators = self.parts.coordinators()
        self.coordinators.on_lost(self.conversations.lost)
        await self.coordinators.adopt()
        await self.coordinators.settled()

    async def stop(self) -> None:
        """Its person's Stop; a thread's agent has none of its own, and stops as its coordinator goes off."""
        await self.coordinators.stop(WEB, "ann")

    async def after(self, seconds: float) -> None:
        self.parts.clock.now += seconds
        await self.coordinators.tick()
        await self.coordinators.settled()

    async def idle(self, session: str) -> None:
        self.parts.clock.now += 1
        self.parts.launcher.report(session, SessionState.IDLE)
        self.coordinators.sessions_changed({session})
        await self.coordinators.settled()

    @property
    def launches(self) -> list[str | None]:
        """What each start resumed: None for a fresh one."""
        return [launch.resume for launch in self.parts.launcher.launches]

    async def saved(self) -> CoordinatorSession:
        session = await self.parts.sessions.get(WEB, self.thread)
        assert session is not None
        return session

    async def error(self) -> str | None:
        if self.thread is None:
            return (await self.coordinators.state(WEB)).error
        return self.coordinators.thread_runs()[self.thread].error

    async def handed_to_person(self) -> bool:
        """What routing reads: its waits go to its person."""
        if self.thread is None:
            return (await self.coordinators.state(WEB)).failed_to_start
        return self.coordinators.thread_runs()[self.thread].failed

    def holds(self, items: int) -> None:
        """What it still has to do: the waits it holds, messages with no reply."""
        self.parts.items.counts = {WEB: items}
        if self.thread is not None:
            self.parts.items.threads = {self.thread: items}

    async def waiting(self) -> list[str]:
        return [r.text for r in await self.parts.reasons.pending(WEB, self.thread)]


@pytest.fixture(params=[False, True], ids=["coordinator", "thread"])
async def chat(request):
    chat = await Chat(request.param).open()
    yield chat
    await chat.coordinators.close()


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "kept"])
async def test_a_lost_conversation_gives_one_fresh_session_with_what_waits(
    chat, replaced
):
    await chat.wake()
    await chat.loses(replaced=replaced)

    # Forgotten, with what woke it still waiting, and no refusal: its waits stay with it.
    assert (await chat.saved()).session_id is None
    assert await chat.waiting() == ["a task is blocked"]
    assert await chat.error() is None and not await chat.handed_to_person()
    # It waits as after any failure: never at once.
    await chat.after(29)
    assert chat.launches == [OLD]
    await chat.after(1)
    assert chat.launches == [OLD, None]
    [_, fresh] = chat.parts.launcher.launches
    assert fresh.place == WEB_PLACE  # its brief, its tools and its place
    assert (fresh.thread is not None) is (chat.thread is not None)

    session = (await chat.saved()).session_id
    assert session not in (None, OLD)
    await chat.idle(session)
    assert briefs(chat.parts) == ["a task is blocked"]
    # And no other, however often it is looked at.
    chat.coordinators.sessions_changed({OLD})
    for _ in range(3):
        await chat.after(60)
    assert chat.launches == [OLD, None]


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "kept"])
async def test_only_a_session_whose_sandbox_is_gone_is_closed(chat, replaced):
    await chat.wake()
    await chat.loses(replaced=replaced)
    await chat.after(30)

    assert chat.parts.launcher.closes == ([OLD] if replaced else [])
    assert chat.launches == [OLD, None]


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "kept"])
async def test_its_chat_says_once_what_was_lost_and_keeps_saying_it(chat, replaced):
    await chat.wake()
    await chat.loses(replaced=replaced)
    await chat.after(30)

    [said] = [e for e in chat.log.entries if e.kind is EntryKind.LOST]
    assert (said.key, said.thread_id) == (WEB, chat.thread)
    assert said.lost == LostSession(OLD, replaced)
    assert said.unread and not said.addressed
    # Only a sandbox known to be another one is said to be gone.
    assert ("is gone" in said.text) is replaced
    assert ("was not deleted" in said.text) is not replaced


async def test_a_close_that_fails_does_not_stop_the_fresh_start(chat):
    await chat.wake()

    async def refuses(session_id):
        raise RuntimeError("no answer")

    chat.parts.launcher.close_session = refuses
    await chat.loses()
    await chat.after(30)

    assert chat.launches == [OLD, None]


async def test_a_line_that_is_not_written_does_not_stop_the_fresh_start(chat):
    async def refuses(session, replaced):
        raise RuntimeError("no store")

    chat.coordinators.on_lost(refuses)
    await chat.wake()
    await chat.loses()
    await chat.after(30)

    assert chat.launches == [OLD, None]


async def test_a_fresh_start_that_fails_waits_longer_each_time(chat):
    await chat.wake()
    await chat.loses()
    await chat.after(30)

    for wait in (60, 120, 240):
        session = (await chat.saved()).session_id
        chat.parts.launcher.report(session, SessionState.FAILED, error=GATEWAY)
        chat.coordinators.sessions_changed({session})
        await chat.coordinators.settled()
        starts = len(chat.launches)
        await chat.after(wait - 1)
        assert len(chat.launches) == starts, wait
        await chat.after(1)
        assert len(chat.launches) == starts + 1, wait
        assert chat.launches[-1] is None


async def test_a_gateway_down_for_some_minutes_loses_no_conversation(chat):
    """Five minutes of failed resumes: as many tries as the growing wait allows (at 0, 30, 90 and 210 s), all on the same
    conversation, which continues with what waits once the gateway is back."""
    down = chat.parts.launcher.launch

    async def fails(launch):
        launched = await down(launch)
        chat.parts.launcher.still_open.add(launched.session_id)
        chat.parts.launcher.report(
            launched.session_id, SessionState.CLOSED, error=GATEWAY
        )
        return launched

    chat.parts.launcher.launch = fails
    await chat.wake()
    for _ in range(30):
        await chat.after(10)
    assert chat.launches == [OLD] * 4
    assert GATEWAY in (await chat.error() or "")
    assert (await chat.saved()).session_id == OLD
    assert chat.parts.launcher.closes == []

    chat.parts.launcher.launch = down
    chat.parts.launcher.resumes_to = SessionState.IDLE
    for _ in range(24):
        await chat.after(10)
    assert chat.launches == [OLD] * 5
    assert (await chat.saved()).live and await chat.error() is None
    assert briefs(chat.parts) == ["a task is blocked"]
    assert chat.log.entries == []


async def test_its_person_s_act_starts_it_at_once_after_a_loss_and_after_an_error(chat):
    await chat.wake()
    await chat.stops(error=GATEWAY)
    await chat.wake("news")  # the work service's own wake waits
    assert chat.launches == [OLD]
    await chat.wake("From Ada: hello", message=True, again=True)
    assert chat.launches == [OLD, OLD]

    await chat.loses()
    await chat.wake("From Ada: hello?", message=True, again=True)
    assert chat.launches == [OLD, OLD, None]


async def test_a_login_gone_during_a_resume_waits_for_a_change_and_keeps_the_conversation(
    chat,
):
    await chat.wake()
    await chat.stops(error="No login of yours can run this profile", lasting=True)

    assert "No login of yours can run this profile." in (await chat.error() or "")
    for _ in range(29):
        await chat.after(60)
    assert chat.launches == [OLD]
    assert (await chat.saved()).session_id == OLD

    chat.coordinators.logins_changed("ann")
    await chat.coordinators.settled()
    assert chat.launches == [OLD, OLD]
    assert await chat.error() is None


async def test_a_session_the_service_continues_itself_is_live_again_with_no_error(chat):
    """At a usage limit, the service resumes the session by itself once the limit is over."""
    await chat.wake()
    await chat.stops(error="The usage limit is reached")
    assert await chat.error()

    chat.parts.launcher.resume_outside(OLD)
    chat.coordinators.sessions_changed({OLD})
    await chat.coordinators.settled()

    assert (await chat.saved()).live and await chat.error() is None
    assert not await chat.handed_to_person()


async def test_a_stop_with_no_error_resumes_at_once_with_what_waits(chat):
    await chat.wake()
    await chat.parts.reasons.add(WEB, "more", chat.thread)
    await chat.stops()

    assert chat.launches == [OLD, OLD]
    assert await chat.error() is None


async def test_a_read_that_fails_decides_nothing_until_the_next_look(chat):
    await chat.wake()
    chat.parts.launcher.unreadable = True
    await chat.loses()
    for _ in range(3):
        await chat.after(30)

    assert (await chat.saved()).live and chat.launches == [OLD]
    assert chat.parts.launcher.closes == [] and chat.log.entries == []
    assert await chat.error() is None

    chat.parts.launcher.unreadable = False
    await chat.after(30)
    assert (await chat.saved()).session_id is None
    # Counted once: the least wait.
    await chat.after(30)
    assert chat.launches == [OLD, None]
    assert len(chat.log.entries) == 1


async def test_after_a_restart_during_the_wait_the_fresh_one_still_starts(chat):
    await chat.wake()
    await chat.loses()
    await chat.restarts()
    await chat.after(1)

    assert chat.launches == [OLD, None]


@pytest.mark.parametrize("lasting", [False, True], ids=["gateway", "login"])
async def test_after_a_restart_during_the_wait_after_an_error_what_waits_goes_in(
    chat, lasting
):
    """A deploy that restarts the gateway and the engine together: the resume failed, then the wait is cut."""
    await chat.wake("From Ada: hello", message=True, again=True)
    await chat.stops(error=GATEWAY, lasting=lasting)
    await chat.restarts()
    chat.parts.launcher.resumes_to = SessionState.IDLE
    await chat.after(1)

    assert chat.launches == [OLD, OLD]
    assert briefs(chat.parts) == ["From Ada: hello"] and await chat.waiting() == []


async def test_a_restart_that_cuts_a_start_that_was_owed_still_owes_it(chat):
    await chat.wake()
    await chat.stops(error=GATEWAY)
    asked = chat.parts.launcher.launch

    async def refuses(launch):
        await asked(launch)
        raise StartRefused("no answer")

    chat.parts.launcher.launch = refuses
    chat.parts.clock.now += 30
    await chat.coordinators.tick()
    await chat.restarts()  # asked again with its run id, and refused
    chat.parts.launcher.launch = asked
    assert not (await chat.saved()).live
    await chat.after(120)

    assert (await chat.saved()).live


@pytest.mark.parametrize("why", ["loss", "error"])
async def test_stopped_by_its_person_during_the_wait_it_sleeps_after_a_restart_too(why):
    chat = await Chat(False).open()
    await chat.wake()
    await (chat.loses() if why == "loss" else chat.stops(error=GATEWAY))
    await chat.stop()

    # It no longer says that it starts again by itself.
    assert await chat.error() is None
    for _ in range(3):
        await chat.after(600)
    await chat.restarts()
    for _ in range(3):
        await chat.after(600)
    assert chat.launches == [OLD]
    assert await chat.waiting() == ["a task is blocked"]

    await chat.wake("news")  # a wake starts it, on what is left of its conversation
    assert chat.launches == [OLD, None if why == "loss" else OLD]
    await chat.coordinators.close()


async def test_its_end_during_the_wait_owes_nothing_any_more(chat):
    await chat.wake()
    await chat.loses()
    await chat.coordinators.end(WEB)
    await chat.restarts()
    await chat.after(600)

    assert chat.launches == [OLD]


async def test_a_fresh_start_the_service_refuses_is_tried_again_and_waits_longer(chat):
    await chat.wake()
    await chat.loses()
    launcher = chat.parts.launcher
    launcher.failure = "The agent session service did not answer"
    await chat.after(30)
    assert chat.launches == [OLD, None]
    assert "It tries again in 1 minute" in (await chat.error() or "")

    launcher.failure = "The agent session service did not answer"
    await chat.after(59)
    assert chat.launches == [OLD, None]
    await chat.after(1)
    assert chat.launches == [OLD, None, None]
    assert "It tries again in 2 minutes" in (await chat.error() or "")

    await chat.after(120)
    assert chat.launches == [OLD, None, None, None]
    assert (await chat.saved()).live and await chat.error() is None
    await chat.idle((await chat.saved()).session_id)
    assert await chat.waiting() == []


async def test_a_reason_that_comes_during_the_wait_of_a_start_refused_goes_in_after_it(
    chat,
):
    chat.parts.launcher.failure = "no sandbox is free"
    await chat.wake()
    await chat.wake("news")
    assert chat.launches == [OLD]
    chat.parts.launcher.resumes_to = SessionState.IDLE
    await chat.after(30)

    assert chat.launches == [OLD, OLD] and (await chat.saved()).live


async def test_a_turn_cut_by_an_error_goes_on_with_what_it_holds(chat):
    """What woke it went in, so nothing waits in the queue; the wait it was about is still its to settle."""
    chat.parts.launcher.resumes_to = SessionState.IDLE
    await chat.wake("a wait on #3")
    assert await chat.waiting() == []
    chat.holds(1)
    await chat.stops(error="The agent stopped (exit status 1)")
    assert not await chat.handed_to_person()
    [go_on] = await chat.waiting()
    assert "You still hold 1 item " in go_on

    await chat.restarts()  # saved with what waits: an engine restart changes nothing
    await chat.after(30)
    assert chat.launches == [OLD, OLD]
    assert briefs(chat.parts) == ["a wait on #3", go_on]
    # It ended that turn, still holding it (a wait on someone else, say): no start of its own any more.
    await chat.idle(OLD)
    assert await chat.waiting() == [] and await chat.error() is None


async def test_an_agent_that_breaks_again_on_what_it_holds_hands_it_to_its_person(chat):
    """No loop: one start by itself, then its waits go on to its person, and its state says why."""
    chat.parts.launcher.resumes_to = SessionState.IDLE
    chat.holds(2)
    await chat.wake("a wait on #3")
    await chat.stops(error="The agent stopped (exit status 1)")
    await chat.after(30)
    assert chat.launches == [OLD, OLD]
    await chat.stops(error="The agent stopped (exit status 1)")

    assert await chat.handed_to_person()
    assert "It stopped again on what it holds" in (await chat.error() or "")
    for _ in range(5):
        await chat.after(600)
    assert chat.launches == [OLD, OLD] and await chat.waiting() == []

    # Its person's message starts it, on the same conversation.
    await chat.wake("From Ada: try now", message=True, again=True)
    assert chat.launches == [OLD, OLD, OLD]


async def test_a_loss_after_the_prompt_went_in_tells_the_fresh_one_what_it_holds(chat):
    chat.parts.launcher.resumes_to = SessionState.IDLE
    await chat.wake("a wait on #3")
    chat.holds(1)
    await chat.loses()
    await chat.after(30)

    assert chat.launches == [OLD, None]
    assert ["You still hold 1 item " in text for text in await chat.waiting()] == [True]


async def test_a_count_of_what_it_holds_that_fails_decides_nothing(chat):
    chat.parts.launcher.resumes_to = SessionState.IDLE
    await chat.wake("a wait on #3")
    count, count_thread = chat.parts.items.count, chat.parts.items.count_thread

    async def fails(*args):
        raise RuntimeError("no store")

    chat.parts.items.count = chat.parts.items.count_thread = fails
    await chat.stops(error=GATEWAY)
    await chat.after(30)
    assert (await chat.saved()).live and await chat.error() is None

    chat.parts.items.count, chat.parts.items.count_thread = count, count_thread
    chat.holds(1)
    await chat.after(30)
    assert "in 30 seconds" in (await chat.error() or "")
    assert len(await chat.waiting()) == 1


async def test_a_clean_stop_with_items_held_sleeps_on(chat):
    """The service stops an idle agent whose coordinator holds a wait: no start each time it is idle."""
    chat.parts.launcher.resumes_to = SessionState.IDLE
    await chat.wake("a wait on #3")
    chat.holds(1)
    await chat.stops()
    for _ in range(5):
        await chat.after(600)

    assert chat.launches == [OLD]


async def test_one_whose_place_is_gone_during_the_wait_owes_nothing_any_more(
    chat, caplog
):
    await chat.wake()
    await chat.stops(error=GATEWAY)
    place = chat.parts.places.place

    async def gone(key):
        raise CoordinatorNotFound(f"There is no project {key.id}.")

    chat.parts.places.place = gone
    for _ in range(20):
        await chat.after(60)

    assert not (await chat.saved()).owed and await chat.waiting() == []
    assert chat.launches == [OLD]
    assert [r for r in caplog.records if r.exc_info] == []
    chat.parts.places.place = place


async def test_a_refusal_of_the_runs_launcher_is_said_once(chat):
    """`RunsCoordinatorLauncher` says "It couldn't start: ..." itself."""
    await chat.wake()
    await chat.loses()

    class Refusing(InMemoryRuns):
        async def start(self, spec):
            raise SessionFailed("no answer")

    asked = RunsCoordinatorLauncher(Refusing(), chat.parts.clock)
    chat.parts.launcher.launch = asked.launch
    await chat.after(30)

    assert await chat.error() == (
        "It couldn't start: no answer. It tries again in 1 minute, or when you write to it or wake it."
    )


async def test_its_waits_stay_with_it_while_it_goes_on_by_itself(chat):
    """A short outage hands nothing to its person: its waits reach them at the waits' own timeout. A refusal that only
    a change clears does."""
    await chat.wake()
    await chat.stops(error=GATEWAY)
    assert await chat.error() and not await chat.handed_to_person()

    await chat.after(30)
    await chat.stops(error="No login of yours can run this profile", lasting=True)
    assert await chat.handed_to_person()


async def test_stopped_on_an_error_with_nothing_waiting_it_sleeps_once_its_wait_is_over(
    chat,
):
    chat.parts.launcher.resumes_to = SessionState.IDLE
    await chat.wake()  # what woke it went in at once
    assert await chat.waiting() == []
    await chat.stops(error="The agent stopped (exit status 1)")
    assert "exit status 1" in (await chat.error() or "")

    await chat.after(31)

    assert chat.launches == [OLD]
    assert await chat.error() is None and not await chat.handed_to_person()
    assert ChatKey(WEB, chat.thread) == (await chat.saved()).chat
