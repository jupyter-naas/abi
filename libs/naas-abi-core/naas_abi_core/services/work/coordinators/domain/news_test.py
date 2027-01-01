from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_agents import (
    STANDARD,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_marks import (
    InMemoryTaskMarks,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    MAX_REASON,
    CoordinatorConfig,
    EntryKind,
    Opener,
    TaskMark,
)
from naas_abi_core.services.work.coordinators.domain.news import (
    SAID,
    ThreadNews,
    mark_of,
    news,
    told,
)
from naas_abi_core.services.work.coordinators.domain.threads_test import AT, WEB, Setup
from naas_abi_core.services.work.waits.domain.models import Wait, WaitKind

pytestmark = pytest.mark.anyio

LANDING_AT = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)


class Newsroom:
    """Threads over in-memory parts, with the news of the tasks they follow. `waits`: what is open now, routed again
    before the news asks whether a thread holds one (as the API reads its waits again)."""

    def __init__(self, *configs) -> None:
        self.setup = Setup(*configs)
        self.coordinators, self.threads, self.routing = self.setup.routed()
        self.marks = InMemoryTaskMarks()
        self.waits: list[Wait] = []
        for task_id in list(self.setup.tasks.tasks):
            self.setup.tasks.tasks[task_id] = replace(
                self.setup.tasks.tasks[task_id], columns=STANDARD, stage="review"
            )
        self.sees: Any = None
        self.news = self.build()

    def build(self) -> ThreadNews:
        return ThreadNews(
            self.setup.threads,
            self.marks,
            self.setup.tasks,
            self.coordinators,
            self.threads._conversations,
            clock=lambda: self.setup.now,
            taken=self.taken,
            sees=self._sees,
        )

    async def _sees(self, person: str, project_id: int) -> bool:
        return True if self.sees is None else await self.sees(person, project_id)

    async def taken(self, thread_id: int, task_id: int, kinds: frozenset[str]) -> bool:
        for wait in self.waits:
            self.routing.route(wait)
        return self.routing.holds(thread_id, task_id, kinds)

    async def opened(self, tasks=(44,)):
        thread = await self.threads.open(
            WEB, "Fix the CI", "Find why.", Opener("Ada", "ann"), tasks=list(tasks)
        )
        await self.coordinators.settled()
        await self.news.check()
        return thread

    def change(self, task_id: int = 44, **changes) -> None:
        self.setup.tasks.tasks[task_id] = replace(
            self.setup.tasks.tasks[task_id], **changes
        )

    async def heard(self, thread) -> list[str]:
        await self.coordinators.settled()
        return [
            e.text
            for e in self.setup.log.entries
            if e.thread_id == thread.id
            and e.kind is EntryKind.WOKE
            and e.task_id is not None
        ]


@pytest.fixture
async def room():
    room = Newsroom()
    await room.routing.start()
    yield room
    await room.news.close()
    await room.routing.close()
    await room.coordinators.close()


async def test_a_task_a_thread_starts_following_is_marked_as_it_is_with_no_wake(room):
    thread = await room.opened()

    assert await room.marks.all() == [TaskMark(thread.id, 44, "review", project_id=3)]
    assert await room.heard(thread) == []


async def test_a_move_wakes_the_thread_once_with_a_line_in_its_log(room):
    thread = await room.opened()
    room.change(stage="security")

    await room.news.check()
    await room.news.check()

    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It moved from Review to Security.'
    ]
    [entry] = [
        e
        for e in room.setup.log.entries
        if e.thread_id == thread.id and e.kind is EntryKind.WOKE
    ]
    assert entry.task_id == 44 and entry.key == WEB
    assert [
        (r.text, r.task_id) for r in await room.setup.reasons.pending(WEB, thread.id)
    ] == [(entry.text, 44)]
    assert room.setup.log._of(WEB) and not any(
        e.kind is EntryKind.WOKE for e in room.setup.log._of(WEB)
    )


async def test_a_landing_wakes_it_once(room):
    thread = await room.opened()
    room.change(stage="done", landing="landing", landing_at=LANDING_AT)
    await room.news.check()
    room.change(landing="landed")
    await room.news.check()

    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It moved from Review to Done.',
        '#44 "A task", which this thread follows:\n- It landed.',
    ]


async def test_a_task_with_nothing_to_land_is_never_told_as_landed(room):
    thread = await room.opened()
    room.change(
        stage="done", landing="landed", landing_at=LANDING_AT, nothing="no_repository"
    )

    await room.news.check()

    [heard] = await room.heard(thread)
    assert "It finished with nothing to land" in heard and "It landed" not in heard


async def test_a_failed_landing_wakes_it_with_why_and_each_attempt_counts(room):
    thread = await room.opened()
    room.change(
        stage="done",
        landing="failed",
        landing_at=LANDING_AT,
        landing_error="origin/main rejected the push.",
    )
    await room.news.check()
    room.change(
        landing_at=LANDING_AT + timedelta(minutes=5)
    )  # Retried, and refused again for the same reason
    await room.news.check()

    first, second = await room.heard(thread)
    assert first == (
        '#44 "A task", which this thread follows:\n- It moved from Review to Done.\n'
        "- Its landing failed: origin/main rejected the push."
    )
    assert (
        second
        == '#44 "A task", which this thread follows:\n- Its landing failed: origin/main rejected the push.'
    )


async def test_a_conflict_counts_as_a_failed_landing(room):
    thread = await room.opened()
    room.change(stage="in_progress", landing="conflict", landing_at=LANDING_AT)
    await room.news.check()

    [heard] = await room.heard(thread)
    assert (
        "- It moved from Review to In progress.\n- Its landing failed: its rebase hit a conflict."
        in heard
    )


async def test_a_long_reason_is_cut_short_as_a_wake_s_are(room):
    thread = await room.opened()
    room.change(held="x" * 5_000)
    await room.news.check()

    [heard] = await room.heard(thread)
    line = heard.split("\n- It is held: ")[1]
    assert len(line) <= SAID and line.endswith(
        "(cut short: `coordinator_show(task=44)` has it whole)"
    )


async def test_a_hold_wakes_it_once_and_its_lifting_says_nothing(room):
    thread = await room.opened()
    room.change(held="Sent back 3 times.")
    await room.news.check()
    room.change(held=None)
    await room.news.check()
    await room.news.check()

    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It is held: Sent back 3 times.'
    ]
    assert (await room.marks.all())[0].held is False


async def test_a_restart_neither_repeats_a_wake_nor_loses_one(room):
    thread = await room.opened()
    room.change(stage="security")
    await room.news.check()
    await room.news.close()

    room.change(stage="qa")  # while the API was down
    again = room.build()
    await again.check()
    await again.check()

    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It moved from Review to Security.',
        '#44 "A task", which this thread follows:\n- It moved from Security to QA.',
    ]


async def test_news_waits_while_its_coordinator_is_off_and_goes_in_once_it_is_on(room):
    thread = await room.opened()
    await room.coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")
    room.change(stage="security")
    await room.news.check()
    assert await room.heard(thread) == []

    await room.coordinators.configure(CoordinatorConfig(WEB, enabled=True), by="ann")
    await room.news.check()

    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It moved from Review to Security.'
    ]


async def test_unfollowed_and_ended_threads_hear_nothing_and_lose_their_marks(room):
    thread = await room.opened(tasks=(44, 45))
    await room.threads.unfollow(thread, 44)
    await room.news.check()
    assert [m.task_id for m in await room.marks.all()] == [45]

    room.change(44, stage="security")
    await room.news.check()
    await room.threads.close(WEB, thread.id, "Ada", "ann")
    room.change(45, stage="security")
    await room.news.check()

    assert await room.heard(thread) == [] and await room.marks.all() == []


async def test_a_task_gone_from_the_board_is_skipped(room):
    thread = await room.opened()
    del room.setup.tasks.tasks[44]

    await room.news.check()

    assert await room.heard(thread) == [] and len(await room.marks.all()) == 1


async def test_changed_checks_in_the_background_once_for_a_burst(room):
    thread = await room.opened()
    room.change(stage="security")

    room.news.changed()
    room.news.changed()
    await room.news.settled()

    assert len(await room.heard(thread)) == 1


def test_news_names_each_change_and_nothing_else():
    task = replace(Setup().tasks.tasks[44], columns=STANDARD, stage="review")
    before = mark_of(7, task)

    assert news(before, task) == []
    assert (
        news(before, replace(task, landing="landing", landing_at=LANDING_AT)) == []
    )  # landing: no news yet
    assert news(before, replace(task, held="Held.")) == [("held", "It is held: Held.")]
    assert news(replace(before, held=True), replace(task, held="Held.")) == []


def test_a_wake_stays_within_what_a_coordinator_takes():
    task = Setup().tasks.tasks[44]
    assert len(told(task, ["y" * 6_000, "z" * 6_000])) <= MAX_REASON


def test_the_mark_is_what_the_task_is_now():
    task = replace(
        Setup().tasks.tasks[44],
        stage="done",
        landing="failed",
        landing_at=AT,
        held="Held.",
    )

    assert mark_of(7, task) == TaskMark(7, 44, "done", "failed", AT, True, 3)


# One wake per event (review round 1): a failed landing or a hold whose wait is the thread's wakes it with the wait alone.


async def test_a_hold_whose_wait_the_thread_takes_wakes_it_once_with_the_wait(room):
    thread = await room.opened()
    room.setup.now = AT + timedelta(minutes=2)
    room.change(held="Sent back 3 times.")
    room.waits = [
        Wait(
            "task:44:held",
            WaitKind.HELD,
            44,
            3,
            "w1",
            AT + timedelta(minutes=1),
            person="ann",
            task_owner="ann",
        )
    ]

    await room.news.check()
    await room.routing.settled()
    await room.news.check()

    [woke] = await room.heard(thread)
    assert woke.startswith('#44 "A task" (web) waits on someone: the task is held.')
    assert "It is held:" not in woke
    assert (await room.marks.all())[0].held is True  # heard: no news of it later


async def test_a_failed_landing_whose_wait_the_thread_takes_is_told_once_beside_its_move(
    room,
):
    thread = await room.opened()
    room.setup.now = AT + timedelta(minutes=2)
    room.change(
        stage="done",
        landing="failed",
        landing_at=LANDING_AT,
        landing_error="origin/main rejected the push.",
    )
    room.waits = [
        Wait(
            "task:44:landing",
            WaitKind.LANDING,
            44,
            3,
            "w1",
            AT + timedelta(minutes=1),
            person="ann",
            task_owner="ann",
        )
    ]

    await room.news.check()
    await room.routing.settled()

    heard = await room.heard(thread)
    assert (
        '#44 "A task", which this thread follows:\n- It moved from Review to Done.'
        in heard
    )
    assert (
        len([h for h in heard if "Landing failed: origin/main rejected the push." in h])
        == 1
    )  # the wait's
    assert not any("Its landing failed" in h for h in heard)


async def test_a_hold_whose_wait_isn_t_the_thread_s_is_told_by_the_news(room):
    """A wait that began before the thread followed the task stays with its coordinator: the news is the thread's only
    word of it."""
    thread = await room.opened()
    room.change(held="Sent back 3 times.")
    room.waits = [
        Wait(
            "task:44:held",
            WaitKind.HELD,
            44,
            3,
            "w1",
            AT - timedelta(minutes=1),
            person="ann",
            task_owner="ann",
        )
    ]

    await room.news.check()

    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It is held: Sent back 3 times.'
    ]


async def test_when_whose_wait_it_is_can_t_be_read_the_news_tells_it(room):
    thread = await room.opened()
    room.change(held="Held.")

    async def broken(*args):
        raise RuntimeError("the waits can't be read")

    room.news._taken = broken
    await room.news.check()

    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It is held: Held.'
    ]


async def test_while_its_coordinator_is_off_a_hold_reads_no_waits_until_it_can_wake(
    room,
):
    thread = await room.opened()
    await room.coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")
    room.change(held="Held.")
    asked = []

    async def counted(*args):
        asked.append(args)
        return False

    room.news._taken = counted
    for _ in range(3):  # every board change checks again
        await room.news.check()
    assert (asked, await room.heard(thread)) == ([], [])

    await room.coordinators.configure(CoordinatorConfig(WEB, enabled=True), by="ann")
    await room.news.check()

    assert len(asked) == 1
    assert await room.heard(thread) == [
        '#44 "A task", which this thread follows:\n- It is held: Held.'
    ]


async def test_a_person_who_left_the_place_hears_nothing_of_its_task_until_they_are_back(
    room,
):
    thread = await room.opened()
    asked = []

    async def left(person: str, project_id: int) -> bool:
        asked.append((person, project_id))
        return False

    async def unread(person: str, project_id: int) -> bool:
        raise TimeoutError("IAM did not answer")

    room.sees = left
    room.change(title="A new name they may not read", stage="security")
    await room.news.check()
    room.sees = unread
    await room.news.check()
    assert await room.heard(thread) == []
    assert asked == [(WEB.person, 3)]

    room.sees = None
    await room.news.check()
    [told] = await room.heard(thread)
    assert "It moved from Review to Security." in told
