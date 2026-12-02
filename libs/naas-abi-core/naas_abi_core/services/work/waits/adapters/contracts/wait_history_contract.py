"""Generic tests every WaitHistory adapter must pass. Subclass and provide a `history` fixture."""

from datetime import UTC, datetime, timedelta, timezone

from naas_abi_core.services.work.waits.domain.models import (
    Hand,
    On,
    TaskPlace,
    Uptime,
    Wait,
    WaitKind,
    WaitSpan,
    WorkSpan,
)

T0 = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
PARIS = timezone(timedelta(hours=1))


def blocked(
    session: str = "session-1", task_id: int | None = 12, on: On = On.YOU
) -> Wait:
    return Wait(
        f"agent:{session}", WaitKind.BLOCKED, task_id, 10, "w1", T0 - MIN, session, on
    )


def held(task_id: int = 12) -> Wait:
    return Wait(f"task:{task_id}:held", WaitKind.HELD, task_id, 10, "w1", T0)


class WaitHistoryContract:
    async def test_it_starts_empty(self, history):
        assert await history.open_waits() == []
        assert await history.working() == []
        assert await history.history(
            T0 - timedelta(days=1), T0 + timedelta(days=1)
        ) == (await history.history(T0, T0))

    async def test_an_opened_wait_is_open_on_whom_it_waits_since_it_opened(
        self, history
    ):
        await history.open(blocked(), T0)

        assert await history.open_waits() == [
            WaitSpan(
                "agent:session-1",
                WaitKind.BLOCKED,
                12,
                10,
                "w1",
                "session-1",
                T0,
                None,
                (Hand(On.YOU, T0),),
            )
        ]

    async def test_a_wait_on_no_task_keeps_its_agent_session_and_project(self, history):
        await history.open(blocked(task_id=None), T0)

        [span] = await history.open_waits()
        assert (span.task_id, span.project_id, span.session_id) == (
            None,
            10,
            "session-1",
        )

    async def test_times_come_back_in_utc_whatever_zone_they_were_given_in(
        self, history
    ):
        await history.open(held(), T0.astimezone(PARIS))

        [span] = await history.open_waits()
        assert span.opened == T0 and span.opened.utcoffset() == timedelta(0)

    async def test_opening_a_wait_open_already_changes_nothing(self, history):
        await history.open(held(), T0)
        await history.open(held(), T0 + MIN)

        assert [(span.id, span.opened) for span in await history.open_waits()] == [
            ("task:12:held", T0)
        ]

    async def test_a_closed_wait_ends_with_its_hand_and_can_open_again(self, history):
        await history.open(held(), T0)
        await history.close(["task:12:held", "task:99:held"], T0 + 5 * MIN)

        assert await history.open_waits() == []
        await history.open(held(), T0 + 10 * MIN)
        [again] = await history.open_waits()
        assert again.opened == T0 + 10 * MIN

        record = await history.history(T0, T0 + timedelta(hours=1))
        assert [(span.opened, span.closed, span.hands) for span in record.waits] == [
            (T0, T0 + 5 * MIN, (Hand(On.YOU, T0, T0 + 5 * MIN),)),
            (T0 + 10 * MIN, None, (Hand(On.YOU, T0 + 10 * MIN),)),
        ]

    async def test_a_wait_changing_hands_keeps_each_hand(self, history):
        await history.open(blocked(), T0)
        await history.hand_over("agent:session-1", On.COORDINATOR, T0 + MIN)
        await history.hand_over(
            "agent:session-1", On.COORDINATOR, T0 + 2 * MIN
        )  # on it already
        await history.hand_over("agent:session-1", On.YOU, T0 + 3 * MIN)
        await history.hand_over(
            "task:404:held", On.COORDINATOR, T0 + 3 * MIN
        )  # not open
        await history.close(["agent:session-1"], T0 + 4 * MIN)

        [span] = (await history.history(T0, T0 + MIN)).waits
        assert span.hands == (
            Hand(On.YOU, T0, T0 + MIN),
            Hand(On.COORDINATOR, T0 + MIN, T0 + 3 * MIN),
            Hand(On.YOU, T0 + 3 * MIN, T0 + 4 * MIN),
        )

    async def test_a_wait_opened_on_a_coordinator_starts_on_it(self, history):
        await history.open(blocked(on=On.COORDINATOR), T0)

        [span] = await history.open_waits()
        assert span.on is On.COORDINATOR

    async def test_open_waits_come_oldest_first(self, history):
        await history.open(held(13), T0 + MIN)
        await history.open(held(12), T0)

        assert [span.id for span in await history.open_waits()] == [
            "task:12:held",
            "task:13:held",
        ]

    async def test_a_task_works_once_until_it_stops(self, history):
        await history.start_work(TaskPlace(12, 10, "w1"), T0)
        await history.start_work(TaskPlace(12, 10, "w1"), T0 + MIN)
        await history.start_work(TaskPlace(13, 20, None), T0 + MIN)

        assert await history.working() == [
            WorkSpan(12, 10, "w1", T0),
            WorkSpan(13, 20, None, T0 + MIN),
        ]
        await history.stop_work([12, 99], T0 + 2 * MIN)
        assert await history.working() == [WorkSpan(13, 20, None, T0 + MIN)]

        await history.start_work(TaskPlace(12, 10, "w1"), T0 + 3 * MIN)
        record = await history.history(T0, T0 + timedelta(hours=1))
        assert sorted((s.task_id, s.start, s.end) for s in record.work) == [
            (12, T0, T0 + 2 * MIN),
            (12, T0 + 3 * MIN, None),
            (13, T0 + MIN, None),
        ]

    async def test_history_holds_what_overlaps_the_range(self, history):
        await history.open(held(1), T0)
        await history.close(
            ["task:1:held"], T0 + 10 * MIN
        )  # ends where the range starts: out
        await history.open(held(2), T0 + 5 * MIN)
        await history.close(["task:2:held"], T0 + 15 * MIN)  # overlaps
        await history.open(held(3), T0 + 30 * MIN)  # starts where the range ends: out
        await history.open(held(4), T0)  # open: overlaps
        await history.start_work(TaskPlace(5, 10, "w1"), T0 + 30 * MIN)  # out
        await history.start_work(TaskPlace(6, 10, "w1"), T0 + 20 * MIN)  # in

        record = await history.history(T0 + 10 * MIN, T0 + 30 * MIN)
        assert sorted(span.task_id for span in record.waits) == [2, 4]
        assert [span.task_id for span in record.work] == [6]

    async def test_each_run_of_the_service_is_kept_until_its_last_sign_of_life(
        self, history
    ):
        assert await history.begin(T0) is None
        await history.alive(T0 + 5 * MIN)
        await history.alive(T0 + 2 * MIN)  # never back in time

        assert await history.begin(T0 + 10 * MIN) == Uptime(T0, T0 + 5 * MIN)
        record = await history.history(T0, T0 + MIN)
        assert record.uptimes == (
            Uptime(T0, T0 + 5 * MIN),
            Uptime(T0 + 10 * MIN, T0 + 10 * MIN),
        )

    async def test_history_holds_the_runs_under_its_spans_and_the_latest(self, history):
        await history.begin(
            T0 - timedelta(days=30)
        )  # long before anything in the range: out
        await history.alive(T0 - timedelta(days=29))
        await history.begin(
            T0 - timedelta(days=2)
        )  # under a wait opened before the range: in
        await history.alive(T0 - timedelta(days=1))
        await history.open(held(), T0 - timedelta(days=2))
        await history.begin(T0)
        await history.alive(T0 + MIN)
        await history.begin(
            T0 + timedelta(days=5)
        )  # the latest: always in, it is the API's run now
        await history.close(["task:12:held"], T0 + 10 * MIN)

        record = await history.history(T0, T0 + timedelta(hours=1))
        assert [u.start for u in record.uptimes] == [
            T0 - timedelta(days=2),
            T0,
            T0 + timedelta(days=5),
        ]

        empty = await history.history(T0 + timedelta(days=3), T0 + timedelta(days=4))
        assert (empty.waits, [u.start for u in empty.uptimes]) == (
            (),
            [T0 + timedelta(days=5)],
        )
