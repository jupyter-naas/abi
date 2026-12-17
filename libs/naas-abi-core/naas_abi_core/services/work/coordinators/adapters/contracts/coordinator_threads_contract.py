"""Generic tests every CoordinatorThreads adapter must pass. Provide a `threads` fixture."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.coordinators.domain.models import (
    NewThread,
    Opener,
    ThreadStatus,
    organisation_key,
    project_key,
    workspace_key,
)

WEB = project_key(3, "ann")
ACME = workspace_key("3", "ann")  # the same id as a project: another coordinator
ORG = organisation_key("o1", "ann")
AT = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)
ADA = Opener("Ada")


def new(
    key=WEB, title="Fix the CI", minutes=0, projects=(3,), tasks=(), opener=ADA
) -> NewThread:
    return NewThread(
        key,
        title,
        "The CI fails on main: find why.",
        opener,
        projects,
        tasks,
        AT + timedelta(minutes=minutes),
    )


class CoordinatorThreadsContract:
    async def test_there_are_none_at_first(self, threads):
        assert await threads.get(1) is None
        assert await threads.of(WEB) == []
        assert await threads.opened() == []
        assert await threads.listed(5) == []

    async def test_a_thread_is_kept_whole_and_open(self, threads):
        opener = Opener("Grace « G »", principal_id="user:4")
        added = await threads.add(
            new(
                title="Clear task 44 🚀", projects=(3, 4), tasks=(44, 45), opener=opener
            )
        )

        assert (added.key, added.title, added.opener, added.projects, added.tasks) == (
            WEB,
            "Clear task 44 🚀",
            opener,
            (3, 4),
            (44, 45),
        )
        assert (
            added.status,
            added.opened_at,
            added.updated_at,
            added.summary,
            added.ended_at,
        ) == (
            ThreadStatus.OPEN,
            AT,
            AT,
            "",
            None,
        )
        assert added.opening == "The CI fails on main: find why."
        assert await threads.get(added.id) == added

    async def test_ids_grow_across_every_coordinator(self, threads):
        first = await threads.add(new())
        second = await threads.add(new(key=ACME))
        third = await threads.add(
            new(
                key=ORG, opener=Opener("The organisation coordinator", coordinator=True)
            )
        )

        assert first.id < second.id < third.id
        assert await threads.of(WEB) == [first]
        assert await threads.of(ACME) == [second]
        assert (await threads.get(third.id)).opener.coordinator is True

    async def test_a_saved_thread_replaces_the_one_of_its_id(self, threads):
        thread = await threads.add(new())
        ended = AT + timedelta(hours=1)
        wrapped = replace(
            thread,
            status=ThreadStatus.WRAPPED_UP,
            summary="Green again.",
            projects=(3, 4),
            tasks=(44,),
            updated_at=ended,
            ended_at=ended,
        )

        await threads.save(wrapped)

        assert await threads.get(thread.id) == wrapped
        assert await threads.opened() == []

    async def test_since_when_it_follows_each_task_is_kept(self, threads):
        """A task followed after the opening keeps its time; the others follow since the opening."""
        thread = await threads.add(new(tasks=(44,)))
        later = AT + timedelta(minutes=7)

        await threads.save(thread.with_tasks((44, 45), since=later))

        kept = await threads.get(thread.id)
        assert (kept.tasks, kept.followed) == ((44, 45), ((44, AT), (45, later)))
        assert (
            kept.follows_since(44),
            kept.follows_since(45),
            kept.follows_since(46),
        ) == (AT, later, None)

    async def test_opened_lists_the_open_threads_of_every_coordinator_by_id(
        self, threads
    ):
        first = await threads.add(new())
        closed = await threads.add(new(title="Old"))
        third = await threads.add(new(key=ACME))
        await threads.save(replace(closed, status=ThreadStatus.CLOSED, ended_at=AT))

        assert await threads.opened() == [first, third]

    async def test_unclosed_lists_the_open_and_wrapped_up_threads_by_id(self, threads):
        first = await threads.add(new())
        wrapped = await threads.add(new(title="Wrapped"))
        closed = await threads.add(new(title="Closed"))
        wrapped = replace(wrapped, status=ThreadStatus.WRAPPED_UP, ended_at=AT)
        await threads.save(wrapped)
        await threads.save(replace(closed, status=ThreadStatus.CLOSED, ended_at=AT))

        assert await threads.unclosed() == [first, wrapped]

    async def test_listed_keeps_every_open_thread_and_each_coordinator_s_last_ended_ones(
        self, threads
    ):
        opened = await threads.add(new(title="Open"))
        ended = []
        for minutes in range(3):
            thread = await threads.add(new(title=f"Ended {minutes}"))
            ended.append(
                replace(
                    thread,
                    status=ThreadStatus.WRAPPED_UP,
                    ended_at=AT + timedelta(minutes=minutes),
                )
            )
            await threads.save(ended[-1])
        other = await threads.add(new(key=ACME, title="Theirs"))
        await threads.save(replace(other, status=ThreadStatus.CLOSED, ended_at=AT))

        listed = await threads.listed(2)

        assert [t.title for t in listed] == ["Open", "Ended 1", "Ended 2", "Theirs"]
        assert listed[0] == opened
        assert [t.title for t in await threads.listed(0)] == ["Open"]
