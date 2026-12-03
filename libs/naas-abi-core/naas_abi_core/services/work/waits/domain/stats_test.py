from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from naas_abi_core.services.work.waits.domain.models import (
    Hand,
    History,
    InvalidStatsRange,
    LongWait,
    On,
    ProjectPlace,
    Totals,
    Uptime,
    WaitKind,
    WaitSpan,
    WorkspacePlace,
    WorkSpan,
)
from naas_abi_core.services.work.waits.domain.stats import (
    days_of,
    intersected,
    merged,
    range_stats,
    without,
)

pytestmark = pytest.mark.anyio

UTC_ZONE = ZoneInfo("UTC")
PARIS = ZoneInfo("Europe/Paris")
DAY = date(2026, 11, 10)
T0 = datetime(2026, 11, 10, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
HOUR = timedelta(hours=1)
WEB = ProjectPlace(10, "web", "w2", "Globex")
DOCS = ProjectPlace(20, "docs", "w1", "Acme")
API = ProjectPlace(30, "api", "w2", "Globex")
PLACES = {10: WEB, 20: DOCS, 30: API}
ALWAYS_UP = (
    Uptime(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)),
)  # the latest run: up until now
NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)


def wait(
    wait_id: str = "agent:session-1",
    opened: datetime = T0,
    closed: datetime | None = T0 + 30 * MIN,
    hands: tuple[Hand, ...] | None = None,
    task_id: int | None = 12,
    project_id: int | None = 10,
    kind: WaitKind = WaitKind.BLOCKED,
) -> WaitSpan:
    hands = hands or (Hand(On.YOU, opened, closed),)
    session = wait_id.removeprefix("agent:") if wait_id.startswith("agent:") else None
    return WaitSpan(
        wait_id, kind, task_id, project_id, "w2", session, opened, closed, hands
    )


def stats(
    waits=(),
    work=(),
    uptimes=ALWAYS_UP,
    first=DAY,
    last=DAY,
    tz=UTC_ZONE,
    now=NOW,
    places=PLACES,
):
    return list(
        range_stats(
            History(tuple(waits), tuple(work), tuple(uptimes)),
            places,
            days_of(first, last, tz),
            now,
        ).days
    )


def only(rows):
    [row] = rows
    return row


def test_intervals_merge_intersect_and_subtract():
    a, b, c, d = T0, T0 + MIN, T0 + 2 * MIN, T0 + 3 * MIN
    assert merged([(c, d), (a, b), (b, c), (d, d)]) == [(a, d)]
    assert intersected([(a, c)], [(b, d)]) == [(b, c)]
    assert without([(a, d)], [(b, c)]) == [(a, b), (c, d)]
    assert without([(a, b)], [(a, d)]) == []


def test_a_wait_on_you_counts_its_time_once_with_its_unblock_time():
    row = only(stats([wait()]))

    assert (
        row.day,
        row.project,
        row.waiting_on_you,
        row.waiting_on_coordinator,
        row.working,
    ) == (DAY, WEB, 1800, 0, 0)
    assert (row.waits, row.unblock_median, row.unblock_p90) == (1, 1800, 1800)
    assert row.longest == (
        LongWait("agent:session-1", 12, WaitKind.BLOCKED, 1800, False),
    )


def test_two_agents_of_one_task_waiting_at_once_count_the_time_once():
    row = only(
        stats(
            [
                wait("agent:session-1", T0, T0 + 30 * MIN),
                wait("agent:session-2", T0 + 15 * MIN, T0 + 45 * MIN),
            ]
        )
    )

    assert row.waiting_on_you == 45 * 60
    assert row.waits == 2
    assert row.unblock_median == 30 * 60


def test_two_tasks_waiting_at_once_count_each_its_own():
    row = only(
        stats([wait("task:12:held", task_id=12), wait("task:13:held", task_id=13)])
    )

    assert row.waiting_on_you == 2 * 1800


def test_a_wait_changing_hands_counts_each_hand_where_it_was():
    handed = wait(
        closed=T0 + 40 * MIN,
        hands=(
            Hand(On.YOU, T0, T0 + 10 * MIN),
            Hand(On.COORDINATOR, T0 + 10 * MIN, T0 + 30 * MIN),
            Hand(On.YOU, T0 + 30 * MIN, T0 + 40 * MIN),
        ),
    )
    row = only(stats([handed]))

    assert (row.waiting_on_you, row.waiting_on_coordinator) == (20 * 60, 20 * 60)
    assert row.unblock_median == 40 * 60


def test_a_moment_with_any_wait_of_the_task_on_you_counts_on_you():
    on_coordinator = wait(
        "agent:session-1", T0, T0 + 30 * MIN, (Hand(On.COORDINATOR, T0, T0 + 30 * MIN),)
    )
    on_you = wait("task:12:held", T0 + 10 * MIN, T0 + 20 * MIN)
    row = only(stats([on_coordinator, on_you]))

    assert (row.waiting_on_you, row.waiting_on_coordinator) == (10 * 60, 20 * 60)


def test_working_time_merges_a_tasks_spans_and_is_apart_from_waiting():
    work = [
        WorkSpan(12, 10, "w2", T0, T0 + HOUR),
        WorkSpan(12, 10, "w2", T0 + 30 * MIN, T0 + 90 * MIN),
        WorkSpan(13, 10, "w2", T0, T0 + HOUR),
    ]
    row = only(stats([wait()], work))

    assert (row.working, row.waiting_on_you) == (150 * 60, 1800)


def test_a_wait_still_open_counts_up_to_now_and_is_marked_open():
    now = T0 + 20 * MIN
    row = only(stats([wait(closed=None, hands=(Hand(On.YOU, T0),))], now=now))

    assert row.waiting_on_you == 20 * 60
    assert (row.unblock_median, row.unblock_p90) == (None, None)
    assert row.longest == (
        LongWait("agent:session-1", 12, WaitKind.BLOCKED, 1200, True),
    )


def test_days_split_at_midnight_and_unblock_counts_on_the_day_it_closed():
    late = wait(
        opened=datetime(2026, 11, 10, 23, 30, tzinfo=UTC),
        closed=datetime(2026, 11, 11, 0, 45, tzinfo=UTC),
    )
    first, second = stats([late], first=DAY, last=date(2026, 11, 11))

    assert (first.day, first.waiting_on_you, first.waits, first.unblock_median) == (
        DAY,
        1800,
        1,
        None,
    )
    assert (second.day, second.waiting_on_you, second.waits, second.unblock_median) == (
        date(2026, 11, 11),
        2700,
        0,
        75 * 60,
    )
    assert second.longest == ()


def test_a_day_in_a_timezone_ends_at_its_own_midnight():
    # 23:30 UTC on the 10th is 00:30 on the 11th in Paris.
    late = wait(
        opened=datetime(2026, 11, 10, 23, 30, tzinfo=UTC),
        closed=datetime(2026, 11, 11, 0, 30, tzinfo=UTC),
    )
    row = only(stats([late], first=DAY, last=date(2026, 11, 11), tz=PARIS))

    assert (row.day, row.waiting_on_you, row.waits) == (date(2026, 11, 11), 3600, 1)


def test_the_day_clocks_go_back_lasts_25_hours_and_the_day_they_go_forward_23():
    autumn = date(2026, 10, 25)  # Paris goes from UTC+2 to UTC+1 at 03:00
    whole = wait(
        opened=datetime(2026, 10, 24, 12, tzinfo=UTC),
        closed=datetime(2026, 10, 26, 12, tzinfo=UTC),
    )
    before, during, after = stats(
        [whole],
        first=autumn - timedelta(days=1),
        last=autumn + timedelta(days=1),
        tz=PARIS,
    )
    assert during.waiting_on_you == 25 * 3600
    # Saturday from 14:00 Paris (12:00 UTC) to midnight, Monday from midnight to 13:00 Paris (12:00 UTC).
    assert (before.waiting_on_you, after.waiting_on_you) == (10 * 3600, 13 * 3600)

    spring = date(2026, 3, 29)
    whole = wait(
        opened=datetime(2026, 3, 28, tzinfo=UTC),
        closed=datetime(2026, 3, 30, tzinfo=UTC),
    )
    assert (
        only(stats([whole], first=spring, last=spring, tz=PARIS)).waiting_on_you
        == 23 * 3600
    )


def test_a_wait_across_midnight_on_a_dst_change_splits_at_local_midnight():
    # 00:00 on the 25th in Paris is 22:00 UTC on the 24th (still summer time).
    span = wait(
        opened=datetime(2026, 10, 24, 21, tzinfo=UTC),
        closed=datetime(2026, 10, 24, 23, tzinfo=UTC),
    )
    saturday, sunday = stats(
        [span], first=date(2026, 10, 24), last=date(2026, 10, 25), tz=PARIS
    )

    assert (saturday.waiting_on_you, sunday.waiting_on_you) == (3600, 3600)
    assert (saturday.waits, sunday.unblock_median) == (1, 7200)


def test_the_time_the_api_was_down_counts_as_neither_working_nor_waiting():
    uptimes = (Uptime(T0 - HOUR, T0 + HOUR), Uptime(T0 + 2 * HOUR, T0 + 2 * HOUR))
    # Open across the restart, carried on after it.
    across = wait(opened=T0 + 30 * MIN, closed=T0 + 150 * MIN)
    work = [WorkSpan(12, 10, "w2", T0, T0 + 3 * HOUR)]
    row = only(stats([across], work, uptimes, now=T0 + 3 * HOUR))

    assert row.waiting_on_you == 60 * 60
    assert row.working == 2 * 3600
    assert row.unblock_median == 60 * 60
    assert row.longest[0].seconds == 60 * 60


def test_time_before_the_first_run_counts_for_nothing():
    row = only(stats([wait()], uptimes=(Uptime(T0 + 20 * MIN, T0 + 20 * MIN),)))

    assert row.waiting_on_you == 10 * 60


def test_unblock_median_and_p90_and_the_five_longest():
    spans = [wait(f"task:{n}:held", T0, T0 + n * MIN, task_id=n) for n in range(1, 11)]
    row = only(stats(spans))

    assert (row.waits, row.unblock_median, row.unblock_p90) == (10, 5.5 * 60, 9 * 60)
    assert [w.task_id for w in row.longest] == [10, 9, 8, 7, 6]


def test_rows_go_by_day_then_workspace_then_project_and_leave_out_projects_not_seen():
    spans = [
        wait("task:1:held", task_id=1, project_id=10),
        wait("task:2:held", task_id=2, project_id=20),
        wait("task:3:held", task_id=3, project_id=99),  # deleted, or not yours
        wait("agent:session-9", task_id=None, project_id=None),  # on no project
    ]
    rows = stats(spans)

    assert [row.project for row in rows] == [DOCS, WEB]


def test_a_wait_on_no_task_counts_for_its_project_by_its_agent_session():
    rows = stats(
        [
            wait("agent:session-9", task_id=None),
            wait("agent:session-10", T0 + 10 * MIN, task_id=None),
        ]
    )

    assert only(rows).waiting_on_you == 1800 + 1200  # two agent sessions: not merged


def test_nothing_waited_or_worked_gives_no_row():
    assert stats([]) == []


def test_a_range_must_be_in_order_and_not_too_long():
    with pytest.raises(InvalidStatsRange):
        stats([], first=DAY, last=DAY - timedelta(days=1))
    with pytest.raises(InvalidStatsRange):
        stats([], first=DAY - timedelta(days=400), last=DAY)


def test_a_wait_that_moved_to_a_task_counts_on_its_agent_session_then_merges_into_the_task():
    # Blocked on no task for 10 minutes, then linked to task 12 (another span), while task 12 was held all along.
    on_session = wait("agent:session-1", T0, T0 + 10 * MIN, task_id=None)
    on_task = wait("agent:session-1", T0 + 10 * MIN, T0 + 30 * MIN, task_id=12)
    held = wait("task:12:held", T0, T0 + 30 * MIN, task_id=12, kind=WaitKind.HELD)
    row = only(stats([on_session, on_task, held]))

    # The agent session's 10 minutes, and task 12's 30 once: the moved part merges with the hold.
    assert row.waiting_on_you == 40 * 60
    assert row.waits == 3


def test_days_far_from_today_are_refused_rather_than_overflowing():
    with pytest.raises(InvalidStatsRange, match="from 1970-01-01 to 9998-12-31"):
        days_of(date(9999, 12, 30), date(9999, 12, 31), PARIS)
    with pytest.raises(InvalidStatsRange):
        days_of(date(1, 1, 1), date(1, 1, 2), ZoneInfo("Asia/Tokyo"))
    assert len(days_of(date(1970, 1, 1), date(1970, 1, 1), ZoneInfo("Asia/Tokyo"))) == 1
    assert (
        len(
            days_of(
                date(9998, 12, 31), date(9998, 12, 31), ZoneInfo("Pacific/Kiritimati")
            )
        )
        == 1
    )


def report(
    waits=(),
    work=(),
    first=DAY,
    last=DAY + timedelta(days=2),
    now=NOW + 2 * timedelta(days=1),
):
    return range_stats(
        History(tuple(waits), tuple(work), ALWAYS_UP),
        PLACES,
        days_of(first, last, UTC_ZONE),
        now,
    )


def test_a_range_totals_each_project_its_days_with_time_to_unblock_over_every_wait_closed_in_it():
    day = timedelta(days=1)
    spans = [
        wait("task:1:held", T0, T0 + 10 * MIN, task_id=1),
        wait("task:2:held", T0 + day, T0 + day + 20 * MIN, task_id=2),
        wait("task:3:held", T0 + 2 * day, T0 + 2 * day + 60 * MIN, task_id=3),
    ]
    work = [WorkSpan(1, 10, "w2", T0 - HOUR, T0)]
    result = report(spans, work)

    assert len(result.days) == 3
    assert [r.unblock_median for r in result.days] == [
        600,
        1200,
        3600,
    ]  # each day its own
    assert result.projects == (
        (
            WEB,
            Totals(
                working=3600,
                waiting_on_you=90 * 60,
                waits=3,
                unblock_median=1200,
                unblock_p90=3600,
            ),
        ),
    )


def test_a_workspace_totals_its_projects_and_the_total_every_workspace():
    spans = [
        wait("task:1:held", T0, T0 + 10 * MIN, task_id=1, project_id=10),
        wait("task:2:held", T0, T0 + 30 * MIN, task_id=2, project_id=30),
        wait(
            "task:3:held", T0, T0 + 50 * MIN, task_id=3, project_id=20,
            hands=(Hand(On.YOU, T0, T0 + 20 * MIN), Hand(On.COORDINATOR, T0 + 20 * MIN, T0 + 50 * MIN)),
        ),
    ]  # fmt: skip
    result = report(spans)

    assert [place for place, _ in result.projects] == [
        DOCS,
        API,
        WEB,
    ]  # by workspace, then project
    assert result.workspaces == (
        (WorkspacePlace("w1", "Acme"), Totals(waiting_on_you=1200, waiting_on_coordinator=1800, waits=1, unblocked_by_coordinator=1, unblock_median=3000, unblock_p90=3000)),
        (WorkspacePlace("w2", "Globex"), Totals(waiting_on_you=2400, waits=2, unblock_median=1200, unblock_p90=1800)),
    )  # fmt: skip
    assert result.total == Totals(
        waiting_on_you=3600,
        waiting_on_coordinator=1800,
        waits=3,
        unblocked_by_coordinator=1,
        unblock_median=1800,
        unblock_p90=3000,
    )


def test_a_range_with_nothing_gives_no_rows_and_a_zero_total():
    assert report() == range_stats(
        History((), (), ALWAYS_UP), PLACES, days_of(DAY, DAY, UTC_ZONE), NOW
    )
    assert report().total == Totals()
    assert report().projects == report().workspaces == ()


def test_a_wait_closed_after_the_range_counts_for_no_unblock_in_it_and_one_opened_before_for_no_wait():
    day = timedelta(days=1)
    spans = [
        wait(
            "task:1:held", T0 - day, T0 + 10 * MIN, task_id=1
        ),  # opened the day before the range
        wait("task:2:held", T0 + 2 * day, T0 + 4 * day, task_id=2),  # closes after it
    ]
    [(place, totals)] = report(spans, now=T0 + 5 * day).projects

    assert (place, totals.waits) == (WEB, 1)
    assert (totals.unblock_median, totals.unblock_p90) == (
        24 * 3600 + 600,
        24 * 3600 + 600,
    )


def test_a_wait_that_ends_on_a_coordinator_counts_as_unblocked_by_it():
    """The stats split time across hand-overs, and a wait closed while on a coordinator is its unblock."""
    by_coordinator = wait(
        "task:12:held",
        hands=(
            Hand(On.YOU, T0, T0 + 5 * MIN),
            Hand(On.COORDINATOR, T0 + 5 * MIN, T0 + 30 * MIN),
        ),
    )
    escalated = wait(
        "task:13:held",
        task_id=13,
        hands=(
            Hand(On.COORDINATOR, T0, T0 + 10 * MIN),
            Hand(On.YOU, T0 + 10 * MIN, T0 + 30 * MIN),
        ),
    )
    row = only(stats([by_coordinator, escalated]))

    assert (row.waiting_on_you, row.waiting_on_coordinator) == (
        (5 + 20) * 60,
        (25 + 10) * 60,
    )
    assert (row.waits, row.unblocked_by_coordinator) == (2, 1)


def test_a_wait_still_open_on_a_coordinator_is_no_unblock_yet():
    row = only(
        stats([wait(closed=None, hands=(Hand(On.COORDINATOR, T0),))], now=T0 + HOUR)
    )

    assert (row.waiting_on_coordinator, row.unblocked_by_coordinator) == (3600, 0)


def test_an_exited_agent_s_wait_counts_like_any_other():
    """An `ended` wait counts its time where it was, its unblock and its place among the longest."""
    ended = wait(
        "task:12:ended",
        kind=WaitKind.ENDED,
        hands=(
            Hand(On.COORDINATOR, T0, T0 + 10 * MIN),
            Hand(On.YOU, T0 + 10 * MIN, T0 + 30 * MIN),
        ),
    )
    row = only(
        stats(
            [
                ended,
                wait(
                    "task:13:held", task_id=13, kind=WaitKind.HELD, closed=T0 + 5 * MIN
                ),
            ]
        )
    )

    assert (row.waiting_on_you, row.waiting_on_coordinator) == (25 * 60, 10 * 60)
    assert (row.waits, row.unblocked_by_coordinator, row.unblock_median) == (
        2,
        0,
        (30 * 60 + 5 * 60) / 2,
    )
    assert row.longest[0] == LongWait("task:12:ended", 12, WaitKind.ENDED, 1800, False)
