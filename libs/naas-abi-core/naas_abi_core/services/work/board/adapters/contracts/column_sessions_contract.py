"""Generic tests every ColumnSessions adapter must pass. Subclass and provide a `sessions` fixture, and a `given`
fixture: an async function `given(task, agent, column, at, how)` that records a session of `agent` for the task's
`column`, started (or last resumed) at `at`, in the adapter's own world.

`how` is "live" for a session starting or running, "failed" for one that never started, "exited" for one whose agent
left, "stopped" for one the work service stopped, or "linked" for an agent you linked by hand, live."""

from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.board.domain.models import Task

T0 = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)
ENTERED = T0 + timedelta(hours=1)


def in_review(task_id: int = 12, since: datetime | None = ENTERED) -> Task:
    return Task(
        task_id,
        1,
        "Fix login",
        "",
        (),
        "review",
        1.0,
        (),
        T0,
        T0,
        stage_since=since,
        workflow_id=1,
    )


class ColumnSessionsContract:
    async def test_a_task_with_no_session_has_no_started_agent(self, sessions):
        assert await sessions.started(in_review()) == {}

    async def test_started_of_says_it_for_many_tasks_at_once(self, sessions, given):
        first, second, third = in_review(12), in_review(13), in_review(14)
        await given(first, "code", "review", ENTERED + timedelta(minutes=1), "live")
        await given(second, "docs", "review", ENTERED + timedelta(minutes=1), "stopped")
        await given(third, "lint", "review", ENTERED - timedelta(minutes=1), "stopped")

        assert await sessions.started_of([first, second, third]) == {
            12: {"code": True},
            13: {"docs": False},
            14: {},
        }
        assert await sessions.started_of([]) == {}

    async def test_agents_started_during_the_stay_say_whether_they_are_live(
        self, sessions, given
    ):
        task = in_review()
        await given(task, "code", "review", ENTERED + timedelta(minutes=1), "live")
        await given(task, "docs", "review", ENTERED + timedelta(minutes=1), "failed")
        await given(task, "lint", "review", ENTERED + timedelta(minutes=2), "exited")
        await given(task, "perf", "review", ENTERED + timedelta(minutes=2), "stopped")

        assert await sessions.started(task) == {
            "code": True,
            "docs": False,
            "lint": False,
            "perf": False,
        }

    async def test_sessions_of_an_earlier_stay_don_t_count_once_ended(
        self, sessions, given
    ):
        task = in_review()
        await given(task, "docs", "review", ENTERED - timedelta(minutes=5), "stopped")

        assert await sessions.started(task) == {}

    async def test_a_session_of_an_earlier_stay_still_live_counts_until_it_stops(
        self, sessions, given
    ):
        task = in_review()
        await given(task, "docs", "review", ENTERED - timedelta(minutes=5), "live")

        assert await sessions.started(task) == {"docs": True}

    async def test_a_restarted_agent_counts_by_its_latest_session(
        self, sessions, given
    ):
        task = in_review()
        await given(task, "docs", "review", ENTERED + timedelta(minutes=1), "failed")
        await given(task, "docs", "review", ENTERED + timedelta(minutes=3), "live")

        assert await sessions.started(task) == {"docs": True}

    async def test_other_columns_agents_you_linked_and_other_tasks_don_t_count(
        self, sessions, given
    ):
        task = in_review()
        await given(
            task, "build", "in_progress", ENTERED + timedelta(minutes=1), "live"
        )
        await given(task, "code", "review", ENTERED + timedelta(minutes=1), "linked")
        await given(
            in_review(13), "docs", "review", ENTERED + timedelta(minutes=1), "live"
        )

        assert await sessions.started(task) == {}

    async def test_without_a_record_of_when_the_task_entered_its_column_every_session_there_counts(
        self, sessions, given
    ):
        task = in_review(since=None)
        await given(task, "docs", "review", T0, "exited")

        assert await sessions.started(task) == {"docs": False}
