import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_owner_access import (
    InMemoryOwnerAccess,
)
from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_schedule_jobs import (
    InMemoryScheduleJobs,
)
from naas_abi_core.services.work.schedules.adapters.secondary.in_memory_schedule_repository import (
    InMemoryScheduleRepository,
)
from naas_abi_core.services.work.schedules.adapters.secondary.native_cron import (
    NativeCron,
)
from naas_abi_core.services.work.schedules.domain.models import (
    InvalidSchedule,
    LastRun,
    RunFailed,
    ScheduleBusy,
    ScheduleChanged,
    ScheduleFileNotFound,
    ScheduleJob,
    ScheduleNotFound,
    StartChoice,
    Template,
)
from naas_abi_core.services.work.schedules.domain.schedules import OWNER_LOST, Schedules
from naas_abi_core.services.work.sizes import MB

pytestmark = pytest.mark.anyio


def utc(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


PARIS = "Europe/Paris"
TEMPLATE = Template(
    1,
    None,
    None,
    "Security audit",
    "Look at the diff",
    ("https://example.com/policy",),
    choice=StartChoice("codex", "gpt-6.1-sol", "high"),
)


@dataclasses.dataclass
class Made:
    id: int
    template: Template
    title: str
    schedule_id: int
    scheduled_for: datetime
    files: list[FileUpload]
    owner_id: str | None = None


class FakeTasks:
    """The board, as runs see it: it makes tasks, which stay open until the test closes them."""

    def __init__(self) -> None:
        self.made: list[Made] = []
        self.open_ids: set[int] = set()
        self.refusal: str | None = None
        self.crash: Exception | None = None
        self.meanwhile = (
            None  # run once before the next task is made, as another process would
        )
        self.lost_answer = False  # the next task is made, and its answer lost
        self.crash_title: str | None = (
            None  # only runs of this template crash; none: all
        )
        self.next_id = 230

    async def check(self, template: Template) -> Template:
        if template.project_id == 404:
            raise InvalidSchedule("There is no project 404.")
        if template.stage not in (None, "ready", "scoping"):
            raise InvalidSchedule(f"Standard has no column {template.stage!r}.")
        return dataclasses.replace(
            template,
            workflow_id=template.workflow_id or 1,
            stage=template.stage or "scoping",
        )

    async def create(
        self, template, title, schedule_id, scheduled_for, files, owner_id=None
    ) -> int:
        if self.crash and self.crash_title in (None, template.title):
            raise self.crash
        if self.meanwhile is not None:
            meanwhile, self.meanwhile = self.meanwhile, None
            await meanwhile()
        if self.refusal:
            raise RunFailed(self.refusal)
        self.next_id += 1
        self.made.append(
            Made(
                self.next_id,
                template,
                title,
                schedule_id,
                scheduled_for,
                list(files),
                owner_id,
            )
        )
        self.open_ids.add(self.next_id)
        if self.lost_answer:
            self.lost_answer = False
            raise ConnectionError("the board made the task, and its answer was lost")
        return self.next_id

    async def existing(self, schedule_id: int, scheduled_for: datetime) -> int | None:
        return next(
            (
                m.id
                for m in self.made
                if (m.schedule_id, m.scheduled_for) == (schedule_id, scheduled_for)
            ),
            None,
        )

    async def open(self, task_id: int) -> bool:
        return task_id in self.open_ids

    def close(self, task_id: int) -> None:
        self.open_ids.discard(task_id)


@pytest.fixture
def clock():
    return [utc(2026, 10, 18, 9, 0)]  # a Sunday


@pytest.fixture
def tasks():
    return FakeTasks()


@pytest.fixture
def repository():
    return InMemoryScheduleRepository()


@pytest.fixture
def schedules(repository, tasks, clock):
    return Schedules(repository, NativeCron(), tasks, clock=lambda: clock[0])


@pytest.fixture
def heard(schedules):
    heard = []
    schedules.on_change(lambda: heard.append(1))
    return heard


async def tick(schedules, clock, when: datetime):
    """Runs what is due at `when`, for every schedule at once."""
    clock[0] = when
    return await schedules.run_due()


# Making and reading schedules


async def test_a_schedule_is_made_from_a_template_and_creates_no_task_at_once(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)

    assert schedule.id == 1
    assert (
        schedule.cron,
        schedule.timezone,
        schedule.paused,
        schedule.last_run,
        schedule.latest_task,
    ) == ("0 8 * * 1", PARIS, False, None, None)
    # The template as the board checked it: the workflow and column it fills in.
    assert (schedule.template.workflow_id, schedule.template.stage) == (1, "scoping")
    assert schedule.template.choice == StartChoice("codex", "gpt-6.1-sol", "high")
    assert (schedule.created_at, schedule.updated_at, schedule.cursor) == (
        clock[0],
    ) * 3
    assert tasks.made == []
    assert await schedules.run_due() == utc(2026, 10, 19, 6)
    assert tasks.made == []
    assert await schedules.schedule(1) == schedule
    assert await schedules.schedules() == [schedule]


async def test_its_next_due_time_is_the_first_after_the_cursor_and_none_while_paused(
    schedules, clock
):
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)

    assert schedules.next_run(schedule) == utc(2026, 10, 19, 6)
    assert schedules.next_run(dataclasses.replace(schedule, paused=True)) is None


async def test_a_schedule_whose_zone_cannot_be_read_any_more_has_no_next_run_and_breaks_nothing(
    schedules, repository
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    unreadable = dataclasses.replace(schedule, timezone="Mars/Olympus")

    assert schedules.next_run(unreadable) is None


async def test_an_expression_that_is_wrong_is_refused_with_why(schedules, tasks):
    with pytest.raises(InvalidSchedule, match="has 4"):
        await schedules.create(TEMPLATE, "0 8 * *", PARIS)
    with pytest.raises(InvalidSchedule, match="@reboot"):
        await schedules.create(TEMPLATE, "@reboot", PARIS)
    with pytest.raises(InvalidSchedule, match="Seconds"):
        await schedules.create(TEMPLATE, "0 0 8 * * 1", PARIS)
    with pytest.raises(InvalidSchedule, match="time zone"):
        await schedules.create(TEMPLATE, "@daily", "Mars/Olympus")
    assert await schedules.schedules() == []


@pytest.mark.parametrize(
    "expression", ["@hourly", "@daily", "@weekly", "@monthly", "@yearly", "@annually"]
)
async def test_every_macro_makes_a_schedule(schedules, expression):
    assert (await schedules.create(TEMPLATE, expression, "UTC")).cron == expression


async def test_the_template_is_checked_by_the_board_before_it_is_saved(schedules):
    with pytest.raises(InvalidSchedule, match="no project 404"):
        await schedules.create(
            dataclasses.replace(TEMPLATE, project_id=404), "@daily", "UTC"
        )
    with pytest.raises(InvalidSchedule, match="no column 'nope'"):
        await schedules.create(
            dataclasses.replace(TEMPLATE, stage="nope"), "@daily", "UTC"
        )
    assert await schedules.schedules() == []


async def test_the_title_needs_room_for_the_date_each_run_adds(schedules):
    with pytest.raises(InvalidSchedule, match="1 to 170 characters"):
        await schedules.create(
            dataclasses.replace(TEMPLATE, title="  "), "@daily", "UTC"
        )
    with pytest.raises(InvalidSchedule, match="1 to 170 characters"):
        await schedules.create(
            dataclasses.replace(TEMPLATE, title="x" * 171), "@daily", "UTC"
        )
    assert (
        await schedules.create(
            dataclasses.replace(TEMPLATE, title=" " + "x" * 170 + " "), "@daily", "UTC"
        )
    ).template.title == "x" * 170


async def test_a_new_branch_is_never_named_it_is_named_after_each_run_s_task(schedules):
    with pytest.raises(
        InvalidSchedule, match=r"named after each run's task \(<id>-<slug>\)"
    ):
        await schedules.create(
            dataclasses.replace(TEMPLATE, new_branch=True, target="release"),
            "@daily",
            "UTC",
        )
    made = await schedules.create(
        dataclasses.replace(TEMPLATE, new_branch=True, target="  ", new_from="develop"),
        "@daily",
        "UTC",
    )
    assert (made.template.new_branch, made.template.target, made.template.new_from) == (
        True,
        None,
        "develop",
    )
    other = await schedules.create(
        dataclasses.replace(TEMPLATE, target="release"), "@daily", "UTC"
    )
    assert (other.template.new_branch, other.template.target) == (False, "release")


# Runs


async def test_every_monday_at_8_in_paris_creates_its_task_across_both_daylight_saving_changes(
    schedules, tasks, clock
):
    clock[0] = utc(2026, 3, 20, 12)
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)
    spring = [utc(2026, 3, 23, 7), utc(2026, 3, 30, 6), utc(2026, 4, 6, 6)]

    for due in spring:
        assert await tick(schedules, clock, due - timedelta(seconds=1)) == due
        assert len(tasks.made) == spring.index(due)
        await tick(schedules, clock, due + timedelta(seconds=2))
        tasks.close(tasks.made[-1].id)  # a task is done before the next week's run
    assert [m.scheduled_for for m in tasks.made] == spring
    assert {m.schedule_id for m in tasks.made} == {schedule.id}

    clock[0] = utc(2026, 10, 10)
    await schedules.edit(
        schedule.id, {"cron": "0 8 * * 1"}
    )  # the schedule goes on from here
    autumn = [utc(2026, 10, 12, 6), utc(2026, 10, 19, 6), utc(2026, 10, 26, 7)]
    before = len(tasks.made)
    for due in autumn:
        await tick(schedules, clock, due + timedelta(seconds=2))
        tasks.close(tasks.made[-1].id)
    assert [m.scheduled_for for m in tasks.made[before:]] == autumn


async def test_nothing_is_created_before_the_due_time_and_a_due_time_runs_once(
    schedules, tasks, clock
):
    await schedules.create(TEMPLATE, "@daily", "UTC")

    await tick(schedules, clock, utc(2026, 10, 18, 23, 59, 59))
    assert tasks.made == []
    assert await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1)) == utc(2026, 10, 20)
    assert [m.scheduled_for for m in tasks.made] == [utc(2026, 10, 19)]
    # Woken again for the same due time (a change of schedules does it): no second task.
    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 30))
    assert len(tasks.made) == 1


async def test_a_run_creates_the_task_from_the_template_titled_with_the_due_time_s_date(
    schedules, tasks, clock, heard
):
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)
    heard.clear()

    await tick(schedules, clock, utc(2026, 10, 19, 6, 0, 3))

    [made] = tasks.made
    assert (made.title, made.scheduled_for, made.schedule_id) == (
        "Security audit · 19 Oct",
        utc(2026, 10, 19, 6),
        schedule.id,
    )
    assert made.template == schedule.template
    ran = await schedules.schedule(schedule.id)
    assert ran.last_run.outcome == f"created #{made.id}"
    assert (ran.last_run.due, ran.last_run.at, ran.last_run.task_id) == (
        utc(2026, 10, 19, 6),
        utc(2026, 10, 19, 6, 0, 3),
        made.id,
    )
    assert (ran.latest_task, ran.cursor) == (made.id, utc(2026, 10, 19, 6))
    assert heard == [1]


async def test_a_schedule_that_can_be_due_twice_a_day_titles_its_runs_with_the_time(
    schedules, tasks, clock
):
    await schedules.create(TEMPLATE, "0 8,20 * * *", PARIS)

    await tick(schedules, clock, utc(2026, 10, 18, 18, 0, 1))
    tasks.close(tasks.made[-1].id)
    await tick(schedules, clock, utc(2026, 10, 19, 6, 0, 1))

    assert [m.title for m in tasks.made] == [
        "Security audit · 18 Oct 20:00",
        "Security audit · 19 Oct 08:00",
    ]


async def test_a_run_in_the_year_of_its_due_time_has_no_year_in_its_title(
    schedules, tasks, clock
):
    clock[0] = utc(2026, 12, 20)
    await schedules.create(TEMPLATE, "0 0 1 1 *", "UTC")

    await tick(schedules, clock, utc(2027, 1, 1, 0, 0, 5))

    assert [m.title for m in tasks.made] == ["Security audit · 1 Jan"]


async def test_a_catch_up_from_another_year_titles_its_task_with_the_year(
    schedules, tasks, clock
):
    clock[0] = utc(2026, 12, 20)
    await schedules.create(TEMPLATE, "0 0 2 1 *", "UTC")

    await tick(schedules, clock, utc(2028, 1, 1, 12))  # stopped for more than a year

    assert [(m.title, m.scheduled_for) for m in tasks.made] == [
        ("Security audit · 2 Jan 2027", utc(2027, 1, 2))
    ]


async def test_the_one_run_a_task_still_open_blocks_is_skipped_and_the_next_creates_once_it_is_done(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
    [first] = tasks.made

    wake = await tick(schedules, clock, utc(2026, 10, 20, 0, 0, 1))

    assert len(tasks.made) == 1
    skipped = await schedules.schedule(schedule.id)
    assert skipped.last_run.outcome == f"skipped: #{first.id} still open"
    assert (skipped.last_run.task_id, skipped.last_run.due, skipped.latest_task) == (
        first.id,
        utc(2026, 10, 20),
        first.id,
    )
    assert wake == utc(2026, 10, 21)

    await tick(schedules, clock, utc(2026, 10, 21, 0, 0, 1))
    assert len(tasks.made) == 1  # still open

    tasks.close(first.id)  # in its final column, archived or deleted: not open
    await tick(schedules, clock, utc(2026, 10, 22, 0, 0, 1))
    assert [m.scheduled_for for m in tasks.made] == [
        utc(2026, 10, 19),
        utc(2026, 10, 22),
    ]
    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == f"created #{tasks.made[-1].id}"


async def test_a_failed_run_leaves_the_task_before_it_for_the_next_run_to_wait_for(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
    [first] = tasks.made
    tasks.refusal = "codex no longer offers gpt-6.1-sol."
    tasks.close(first.id)
    await tick(schedules, clock, utc(2026, 10, 20, 0, 0, 1))
    tasks.refusal = None
    tasks.open_ids.add(first.id)  # it was reopened

    await tick(schedules, clock, utc(2026, 10, 21, 0, 0, 1))

    # The failed run made no task, so the latest task is still the first, which is open again: skipped.
    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == f"skipped: #{first.id} still open"
    assert len(tasks.made) == 1


async def test_a_run_that_the_board_refuses_records_why_and_the_schedule_goes_on(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    tasks.refusal = "codex no longer offers gpt-6.1-sol."

    wake = await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))

    failed = await schedules.schedule(schedule.id)
    assert failed.last_run.outcome == "failed: codex no longer offers gpt-6.1-sol."
    assert (failed.last_run.task_id, failed.latest_task, failed.paused) == (
        None,
        None,
        False,
    )
    assert wake == utc(2026, 10, 20)
    tasks.refusal = None
    await tick(schedules, clock, utc(2026, 10, 20, 0, 0, 1))
    assert len(tasks.made) == 1
    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == f"created #{tasks.made[0].id}"


async def test_a_run_that_breaks_does_not_stop_the_other_schedules_from_running(
    schedules, tasks, clock
):
    broken = await schedules.create(
        dataclasses.replace(TEMPLATE, title="Broken"), "@daily", "UTC"
    )
    await schedules.create(
        dataclasses.replace(TEMPLATE, title="Other"), "@daily", "UTC"
    )
    tasks.crash, tasks.crash_title = (
        ConnectionError("the machine did not answer"),
        "Broken",
    )

    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))

    assert [m.template.title for m in tasks.made] == ["Other"]
    # The board did not answer: nothing is recorded, and the due time stays for the next run.
    kept = await schedules.schedule(broken.id)
    assert (kept.last_run, kept.cursor) == (None, broken.cursor)


async def test_an_unexpected_break_records_nothing_and_the_next_run_makes_the_task(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    tasks.crash = ConnectionError("the machine did not answer")

    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
    assert (await schedules.schedule(schedule.id)).last_run is None
    tasks.crash = None
    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 30))

    [made] = tasks.made
    assert made.scheduled_for == utc(2026, 10, 19)
    assert (await schedules.schedule(schedule.id)).latest_task == made.id


async def test_a_run_after_a_long_stop_is_one_catch_up_whatever_was_missed(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "0 * * * *", "UTC")  # every hour
    # The API is stopped for 5 days: 120 due times pass.
    wake = await tick(schedules, clock, utc(2026, 10, 23, 9, 30))

    assert [m.scheduled_for for m in tasks.made] == [utc(2026, 10, 23, 9)]
    caught = await schedules.schedule(schedule.id)
    assert caught.last_run.outcome == "caught up"
    assert (caught.last_run.task_id, caught.latest_task) == (
        tasks.made[0].id,
        tasks.made[0].id,
    )
    assert wake == utc(2026, 10, 23, 10)
    # Then it follows its times.
    tasks.close(tasks.made[0].id)
    await tick(schedules, clock, utc(2026, 10, 23, 10, 0, 5))
    assert [m.scheduled_for for m in tasks.made] == [
        utc(2026, 10, 23, 9),
        utc(2026, 10, 23, 10),
    ]
    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == f"created #{tasks.made[-1].id}"


async def test_one_due_time_missed_while_down_is_a_catch_up_too(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)

    await tick(schedules, clock, utc(2026, 10, 19, 12))  # started four hours late

    assert [m.scheduled_for for m in tasks.made] == [utc(2026, 10, 19, 6)]
    assert (await schedules.schedule(schedule.id)).last_run.outcome == "caught up"


async def test_a_catch_up_obeys_the_overlap_rule(schedules, tasks, clock):
    schedule = await schedules.create(TEMPLATE, "@hourly", "UTC")
    await tick(schedules, clock, utc(2026, 10, 18, 10, 0, 1))
    [open_task] = tasks.made

    await tick(schedules, clock, utc(2026, 10, 20, 12))

    assert len(tasks.made) == 1
    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == f"skipped: #{open_task.id} still open"


async def test_a_schedule_that_never_missed_anything_is_not_caught_up(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@hourly", "UTC")

    await tick(schedules, clock, utc(2026, 10, 18, 10, 0, 40))

    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == f"created #{tasks.made[0].id}"


async def test_the_next_wake_is_the_earliest_due_time_of_the_active_schedules(
    schedules, clock
):
    assert await schedules.run_due() is None
    await schedules.create(TEMPLATE, "@weekly", "UTC")
    monthly = await schedules.create(TEMPLATE, "0 12 * * *", "UTC")
    assert await schedules.run_due() == utc(2026, 10, 18, 12)
    await schedules.pause(monthly.id)
    assert await schedules.run_due() == utc(2026, 10, 25)


# Run now


async def test_run_now_creates_a_task_now_and_leaves_the_next_due_time_alone(
    schedules, tasks, clock, heard
):
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)
    clock[0] = utc(2026, 10, 18, 15, 30)
    heard.clear()

    ran = await schedules.run_now(schedule.id)

    [made] = tasks.made
    assert (made.title, made.scheduled_for, made.schedule_id) == (
        "Security audit · 18 Oct",
        utc(2026, 10, 18, 15, 30),
        schedule.id,
    )
    assert ran.last_run.outcome == f"created #{made.id}"
    assert (ran.last_run.due, ran.last_run.task_id, ran.latest_task) == (
        utc(2026, 10, 18, 15, 30),
        made.id,
        made.id,
    )
    assert (ran.cursor, schedules.next_run(ran)) == (
        schedule.cursor,
        utc(2026, 10, 19, 6),
    )
    assert heard == [1]


async def test_run_now_is_refused_naming_the_open_task(schedules, tasks, clock, heard):
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)
    await schedules.run_now(schedule.id)
    [first] = tasks.made
    before = await schedules.schedule(schedule.id)
    heard.clear()

    with pytest.raises(ScheduleBusy, match=f"#{first.id} is still open") as refused:
        await schedules.run_now(schedule.id)

    assert refused.value.task_id == first.id
    assert len(tasks.made) == 1
    assert await schedules.schedule(schedule.id) == before
    assert heard == []

    tasks.close(first.id)
    clock[0] += timedelta(minutes=5)
    await schedules.run_now(schedule.id)
    assert len(tasks.made) == 2


async def test_a_run_now_task_that_is_open_skips_the_scheduled_run(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    ran = await schedules.run_now(schedule.id)

    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))

    assert len(tasks.made) == 1
    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == f"skipped: #{ran.latest_task} still open"


async def test_run_now_that_the_board_refuses_records_the_failure_and_says_why(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    tasks.refusal = "codex no longer offers gpt-6.1-sol."

    with pytest.raises(RunFailed, match="no longer offers"):
        await schedules.run_now(schedule.id)

    failed = await schedules.schedule(schedule.id)
    assert failed.last_run.outcome == "failed: codex no longer offers gpt-6.1-sol."
    assert (failed.latest_task, failed.cursor) == (None, schedule.cursor)


async def test_run_now_works_on_a_paused_schedule_and_unknown_ones_are_not_found(
    schedules, tasks
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    await schedules.pause(schedule.id)

    ran = await schedules.run_now(schedule.id)

    assert ran.paused is True and len(tasks.made) == 1
    with pytest.raises(ScheduleNotFound):
        await schedules.run_now(404)


# Pausing, editing, deleting


async def test_a_paused_schedule_never_runs_and_resuming_does_not_catch_up(
    schedules, tasks, clock, heard
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    paused = await schedules.pause(schedule.id)
    assert paused.paused is True
    heard.clear()

    await tick(schedules, clock, utc(2026, 10, 25, 12))
    assert tasks.made == []

    resumed = await schedules.resume(schedule.id)
    assert (resumed.paused, resumed.cursor) == (False, utc(2026, 10, 25, 12))
    assert heard == [1]
    assert await schedules.run_due() == utc(2026, 10, 26)
    assert tasks.made == []
    await tick(schedules, clock, utc(2026, 10, 26, 0, 0, 1))
    assert [m.scheduled_for for m in tasks.made] == [utc(2026, 10, 26)]


async def test_pausing_and_resuming_twice_changes_nothing_the_second_time(
    schedules, clock, heard
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    once = await schedules.pause(schedule.id)
    heard.clear()

    assert await schedules.pause(schedule.id) == once
    assert heard == []
    clock[0] += timedelta(hours=1)
    resumed = await schedules.resume(schedule.id)
    assert await schedules.resume(schedule.id) == resumed
    assert heard == [1]


async def test_editing_changes_future_runs_only(schedules, tasks, clock):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
    tasks.close(tasks.made[0].id)

    edited = await schedules.edit(
        schedule.id,
        {"title": "Renamed", "description": "New", "choice": StartChoice("claude")},
    )

    assert (
        edited.template.title,
        edited.template.description,
        edited.template.choice,
    ) == ("Renamed", "New", StartChoice("claude"))
    assert (edited.last_run.outcome, edited.cron) == (
        f"created #{tasks.made[0].id}",
        "@daily",
    )
    assert edited.updated_at == clock[0]
    assert edited.cursor == utc(2026, 10, 19)  # the due time the last run handled
    await tick(schedules, clock, utc(2026, 10, 20, 0, 0, 1))
    assert [m.title for m in tasks.made] == [
        "Security audit · 19 Oct",
        "Renamed · 20 Oct",
    ]


async def test_editing_the_expression_recomputes_the_next_run_from_now(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 20, 12)  # two daily runs would be pending

    edited = await schedules.edit(schedule.id, {"cron": "0 8 * * 1", "timezone": PARIS})

    assert (edited.cron, edited.timezone, edited.cursor) == (
        "0 8 * * 1",
        PARIS,
        utc(2026, 10, 20, 12),
    )
    assert schedules.next_run(edited) == utc(2026, 10, 26, 7)
    assert await schedules.run_due() == utc(2026, 10, 26, 7)
    assert tasks.made == []


async def test_editing_the_zone_alone_recomputes_the_next_run_too(schedules, clock):
    schedule = await schedules.create(TEMPLATE, "0 8 * * *", "UTC")
    clock[0] = utc(2026, 10, 18, 10)

    edited = await schedules.edit(schedule.id, {"timezone": "America/New_York"})

    assert (edited.cursor, schedules.next_run(edited)) == (
        clock[0],
        utc(2026, 10, 18, 12),
    )


async def test_editing_something_else_keeps_the_cursor(schedules, clock):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 20, 12)

    assert (
        await schedules.edit(schedule.id, {"title": "Other"})
    ).cursor == schedule.cursor


async def test_an_edit_that_is_refused_changes_nothing(schedules, tasks):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")

    with pytest.raises(InvalidSchedule, match="has 3"):
        await schedules.edit(schedule.id, {"cron": "* * *"})
    with pytest.raises(InvalidSchedule, match="no column 'nope'"):
        await schedules.edit(schedule.id, {"stage": "nope"})
    with pytest.raises(InvalidSchedule, match="named after each run's task"):
        await schedules.edit(schedule.id, {"new_branch": True, "target": "release"})
    with pytest.raises(InvalidSchedule, match="Nothing to change|can't be changed"):
        await schedules.edit(schedule.id, {"id": 9})
    with pytest.raises(ScheduleNotFound):
        await schedules.edit(404, {"title": "x"})
    assert await schedules.schedule(schedule.id) == schedule


async def test_a_schedule_with_a_new_branch_cannot_be_given_a_name_by_an_edit_either(
    schedules,
):
    schedule = await schedules.create(
        dataclasses.replace(TEMPLATE, new_branch=True), "@daily", "UTC"
    )

    with pytest.raises(InvalidSchedule, match="named after each run's task"):
        await schedules.edit(schedule.id, {"target": "release"})
    unnamed = await schedules.edit(
        schedule.id, {"new_branch": False, "target": "release"}
    )
    assert (unnamed.template.new_branch, unnamed.template.target) == (False, "release")


async def test_deleting_a_schedule_keeps_the_tasks_it_made_and_drops_its_files(
    schedules, tasks, repository, clock, heard
):
    schedule = await schedules.create(
        TEMPLATE, "@daily", "UTC", [FileUpload("spec.pdf", "application/pdf", b"%PDF")]
    )
    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
    heard.clear()

    await schedules.delete(schedule.id)

    assert await schedules.schedules() == []
    assert await repository.read_file(schedule.files[0].id) is None
    assert len(tasks.made) == 1 and tasks.made[0].schedule_id == schedule.id
    assert heard == [1]
    with pytest.raises(ScheduleNotFound):
        await schedules.delete(schedule.id)
    with pytest.raises(ScheduleNotFound):
        await schedules.schedule(schedule.id)
    assert await tick(schedules, clock, utc(2026, 10, 20, 0, 0, 1)) is None
    assert len(tasks.made) == 1


# Files


async def test_each_run_gets_its_own_copy_of_the_schedule_s_files(
    schedules, tasks, clock
):
    schedule = await schedules.create(
        TEMPLATE,
        "@daily",
        "UTC",
        [
            FileUpload("../spec.pdf", "application/pdf", b"%PDF"),
            FileUpload("spec.pdf", "text/plain", b"notes"),
        ],
    )
    assert [(f.name, f.size) for f in schedule.files] == [
        ("spec.pdf", 4),
        ("spec (2).pdf", 5),
    ]

    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
    tasks.close(tasks.made[0].id)
    await tick(schedules, clock, utc(2026, 10, 20, 0, 0, 1))

    for made in tasks.made:
        assert [(f.name, f.content_type, f.data) for f in made.files] == [
            ("spec.pdf", "application/pdf", b"%PDF"),
            ("spec (2).pdf", "text/plain", b"notes"),
        ]
    assert tasks.made[0].files is not tasks.made[1].files


async def test_files_are_added_and_removed_for_future_runs_only(
    schedules, tasks, clock, heard
):
    schedule = await schedules.create(
        TEMPLATE, "@daily", "UTC", [FileUpload("a.txt", "text/plain", b"a")]
    )
    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
    tasks.close(tasks.made[0].id)
    heard.clear()

    [b] = await schedules.add_files(
        schedule.id, [FileUpload("b.txt", "text/plain", b"b")]
    )
    removed = await schedules.remove_file(schedule.id, schedule.files[0].id)
    await tick(schedules, clock, utc(2026, 10, 20, 0, 0, 1))

    assert removed.name == "a.txt"
    assert [f.name for f in tasks.made[0].files] == ["a.txt"]
    assert [f.name for f in tasks.made[1].files] == ["b.txt"]
    assert heard[:2] == [1, 1]
    assert [f.name for f in (await schedules.schedule(schedule.id)).files] == ["b.txt"]
    assert b.name == "b.txt"


async def test_added_files_follow_the_task_rules_and_none_is_added_when_one_is_refused(
    schedules,
):
    schedule = await schedules.create(
        TEMPLATE, "@daily", "UTC", [FileUpload("a.txt", "text/plain", b"a")]
    )

    [again] = await schedules.add_files(
        schedule.id, [FileUpload("A.TXT", "text/plain", b"a")]
    )
    assert again.name == "A (2).TXT"
    with pytest.raises(InvalidSchedule, match="big.bin is more than 25 MB"):
        await schedules.add_files(
            schedule.id,
            [
                FileUpload("ok.txt", "text/plain", b"ok"),
                FileUpload("big.bin", "x/y", b"0" * (25 * MB + 1)),
            ],
        )
    with pytest.raises(InvalidSchedule, match="Choose at least one file"):
        await schedules.add_files(schedule.id, [])
    assert [f.name for f in (await schedules.schedule(schedule.id)).files] == [
        "a.txt",
        "A (2).TXT",
    ]


async def test_files_a_schedule_is_made_with_follow_the_rules_and_nothing_is_made_when_one_is_refused(
    schedules,
):
    with pytest.raises(InvalidSchedule, match="big.bin is more than 25 MB"):
        await schedules.create(
            TEMPLATE,
            "@daily",
            "UTC",
            [FileUpload("big.bin", "x/y", b"0" * (25 * MB + 1))],
        )
    with pytest.raises(InvalidSchedule, match="These files add up to"):
        await schedules.create(
            TEMPLATE,
            "@daily",
            "UTC",
            [FileUpload(f"{i}.bin", "x/y", b"0" * (25 * MB)) for i in range(5)],
        )
    assert await schedules.schedules() == []


async def test_a_file_is_read_from_its_schedule_only(schedules):
    one = await schedules.create(
        TEMPLATE, "@daily", "UTC", [FileUpload("a.txt", "text/plain", b"hello world")]
    )
    other = await schedules.create(TEMPLATE, "@daily", "UTC")

    file, data = await schedules.read_file(one.id, one.files[0].id, 6, 5)

    assert (file.name, data) == ("a.txt", b"world")
    with pytest.raises(ScheduleFileNotFound):
        await schedules.read_file(other.id, one.files[0].id)
    with pytest.raises(ScheduleFileNotFound):
        await schedules.remove_file(other.id, one.files[0].id)
    with pytest.raises(ScheduleFileNotFound):
        await schedules.read_file(one.id, 404)
    with pytest.raises(ScheduleNotFound):
        await schedules.read_file(404, 1)


async def test_a_file_that_cannot_be_read_when_a_run_needs_it_fails_the_run(
    schedules, tasks, clock, repository
):
    schedule = await schedules.create(
        TEMPLATE, "@daily", "UTC", [FileUpload("a.txt", "text/plain", b"a")]
    )
    repository._data.clear()

    await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))

    assert tasks.made == []
    assert (
        await schedules.schedule(schedule.id)
    ).last_run.outcome == "failed: a.txt can't be read."


# Preview


def test_the_next_due_times_of_an_expression_in_a_zone(schedules, clock):
    assert schedules.preview("0 8 * * 1", PARIS) == [
        utc(2026, 10, 19, 6),
        utc(2026, 10, 26, 7),
        utc(2026, 11, 2, 7),
    ]
    assert schedules.preview("@daily", "UTC", 2) == [
        utc(2026, 10, 19),
        utc(2026, 10, 20),
    ]
    with pytest.raises(InvalidSchedule, match="has 2"):
        schedules.preview("0 8", PARIS)
    with pytest.raises(InvalidSchedule, match="time zone"):
        schedules.preview("@daily", "Mars/Olympus")


# A run whose outcome never got saved


class FlakyRepository(InMemoryScheduleRepository):
    """Fails the next `fail` saves, as a locked database does."""

    fail = 0

    async def save(self, schedule):
        if self.fail:
            self.fail -= 1
            raise OSError("database is locked")
        return await super().save(schedule)


@pytest.fixture
def flaky():
    return FlakyRepository()


@pytest.fixture
def flaky_schedules(flaky, tasks, clock):
    return Schedules(flaky, NativeCron(), tasks, clock=lambda: clock[0])


async def test_a_run_whose_outcome_could_not_be_saved_makes_no_second_task_for_its_due_time(
    flaky_schedules, flaky, tasks, clock
):
    schedule = await flaky_schedules.create(TEMPLATE, "@daily", "UTC")
    flaky.fail = 1

    await tick(
        flaky_schedules, clock, utc(2026, 10, 19, 0, 0, 1)
    )  # the task is made, its outcome not saved
    [first] = tasks.made
    assert (await flaky_schedules.schedule(schedule.id)).last_run is None
    tasks.close(
        first.id
    )  # it is done before the next wake: nothing open holds the next run back
    await tick(flaky_schedules, clock, utc(2026, 10, 19, 0, 0, 30))
    await tick(flaky_schedules, clock, utc(2026, 10, 19, 0, 1, 0))

    assert len(tasks.made) == 1
    saved = await flaky_schedules.schedule(schedule.id)
    assert (saved.last_run.outcome, saved.last_run.task_id, saved.latest_task) == (
        f"created #{first.id}",
        first.id,
        first.id,
    )
    assert saved.cursor == utc(2026, 10, 19)


async def test_a_save_that_keeps_failing_still_makes_one_task_for_the_due_time(
    flaky_schedules, flaky, tasks, clock
):
    await flaky_schedules.create(TEMPLATE, "@daily", "UTC")
    flaky.fail = 3

    for second in (1, 30, 59):
        await tick(flaky_schedules, clock, utc(2026, 10, 19, 0, 0, second))
        tasks.close(tasks.made[0].id)

    assert len(tasks.made) == 1


async def test_a_run_now_whose_outcome_could_not_be_saved_says_so_and_the_schedule_is_unchanged(
    flaky_schedules, flaky, tasks
):
    schedule = await flaky_schedules.create(TEMPLATE, "@daily", "UTC")
    flaky.fail = 1

    with pytest.raises(OSError):
        await flaky_schedules.run_now(schedule.id)

    assert await flaky_schedules.schedule(schedule.id) == schedule


# Runs that are slow, and edits made meanwhile


@pytest.mark.alone
async def test_a_slow_task_creation_holds_up_neither_edits_nor_the_workflow_guard(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    release = asyncio.Event()
    creating = asyncio.Event()
    original = tasks.create

    async def slow(*args):
        creating.set()
        await release.wait()
        return await original(*args)

    tasks.create = slow
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    running = asyncio.create_task(schedules.run_due())
    await creating.wait()

    async with asyncio.timeout(1):
        async with schedules.still():
            pass
        paused = await schedules.pause(schedule.id)
        edited = await schedules.edit(
            schedule.id, {"title": "Renamed while a run was going"}
        )
        listed = await schedules.schedules()
    release.set()
    await running

    assert (
        paused.paused
        and edited.template.title == "Renamed while a run was going"
        and len(listed) == 1
    )
    saved = await schedules.schedule(schedule.id)
    # The run's outcome was saved on top of the edit: nothing the edit changed is lost, the pause stays.
    assert (saved.template.title, saved.paused, saved.last_run.outcome) == (
        "Renamed while a run was going",
        True,
        f"created #{tasks.made[0].id}",
    )
    assert saved.cursor == utc(2026, 10, 19)


async def test_two_runs_of_one_schedule_never_go_at_once(schedules, tasks, clock):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    release = asyncio.Event()
    original = tasks.create
    inside = []

    async def slow(*args):
        inside.append(1)
        await release.wait()
        return await original(*args)

    tasks.create = slow
    first = asyncio.create_task(schedules.run_due())
    await asyncio.sleep(0.01)
    second = asyncio.create_task(schedules.run_now(schedule.id))
    await asyncio.sleep(0.01)
    assert inside == [1]  # the second waits for the first
    release.set()
    await first
    with pytest.raises(ScheduleBusy):
        await second

    assert len(tasks.made) == 1


async def test_a_schedule_deleted_while_its_run_goes_leaves_the_task_and_nothing_else(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    release = asyncio.Event()
    creating = asyncio.Event()
    original = tasks.create

    async def slow(*args):
        creating.set()
        await release.wait()
        return await original(*args)

    tasks.create = slow
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    running = asyncio.create_task(schedules.run_due())
    await creating.wait()
    await schedules.delete(schedule.id)
    release.set()

    assert await running is None
    assert await schedules.schedules() == [] and len(tasks.made) == 1


async def test_a_resume_made_while_a_run_goes_keeps_its_cursor(schedules, tasks, clock):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    await schedules.pause(schedule.id)
    clock[0] = utc(2026, 10, 19, 12)
    await schedules.resume(schedule.id)
    # A run for 00:00 that began before the resume and finishes after it must not take the cursor back.
    saved = await schedules._record(
        schedule.id,
        LastRun(utc(2026, 10, 19), clock[0], None, "failed: x"),
        None,
        cursor=utc(2026, 10, 19),
    )

    assert saved.cursor == utc(2026, 10, 19, 12)


# Reading what no longer can be read


async def test_a_schedule_whose_zone_cannot_be_read_says_so_once_and_the_others_still_run(
    schedules, tasks, clock, repository, caplog
):
    broken = await schedules.create(TEMPLATE, "@daily", "UTC")
    await repository.save(
        dataclasses.replace(
            await schedules.schedule(broken.id), timezone="Mars/Olympus"
        )
    )
    other = await schedules.create(
        dataclasses.replace(TEMPLATE, title="Other"), "@daily", "UTC"
    )
    heard = []
    schedules.on_change(lambda: heard.append(1))

    with caplog.at_level("ERROR"):
        wake = await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 1))
        tasks.close(tasks.made[0].id)
        first = (await schedules.schedule(broken.id)).last_run
        await tick(schedules, clock, utc(2026, 10, 19, 0, 0, 30))
        await tick(schedules, clock, utc(2026, 10, 19, 0, 1, 30))

    assert (
        first.outcome.startswith(
            "failed: 'Mars/Olympus' isn't a time zone the work service knows"
        )
        and first.task_id is None
    )
    assert (await schedules.schedule(broken.id)).last_run == first  # said once
    assert [m.template.title for m in tasks.made] == ["Other"] and wake == utc(
        2026, 10, 20
    )
    assert heard == [1]  # one change: the first wake's
    assert caplog.text == ""  # no traceback at each wake
    assert (
        await schedules.schedule(other.id)
    ).last_run.outcome == f"created #{tasks.made[0].id}"
    assert not (await schedules.schedule(broken.id)).paused


# Edits that hang on one another


async def test_changing_the_project_chooses_its_workflow_and_column_again(schedules):
    schedule = await schedules.create(
        dataclasses.replace(TEMPLATE, workflow_id=2, stage="ready"), "@daily", "UTC"
    )

    edited = await schedules.edit(schedule.id, {"project_id": 2})

    assert (
        edited.template.project_id,
        edited.template.workflow_id,
        edited.template.stage,
    ) == (2, 1, "scoping")


async def test_changing_the_workflow_chooses_its_first_column_again(schedules):
    schedule = await schedules.create(
        dataclasses.replace(TEMPLATE, workflow_id=1, stage="ready"), "@daily", "UTC"
    )

    edited = await schedules.edit(schedule.id, {"workflow_id": 3})

    assert (edited.template.workflow_id, edited.template.stage) == (3, "scoping")


async def test_an_edit_that_names_the_workflow_and_column_with_the_project_keeps_them(
    schedules,
):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")

    edited = await schedules.edit(
        schedule.id, {"project_id": 2, "workflow_id": 3, "stage": "ready"}
    )

    assert (
        edited.template.project_id,
        edited.template.workflow_id,
        edited.template.stage,
    ) == (2, 3, "ready")


async def test_sending_the_same_project_or_workflow_again_changes_nothing_else(
    schedules,
):
    schedule = await schedules.create(
        dataclasses.replace(TEMPLATE, workflow_id=2, stage="ready"), "@daily", "UTC"
    )

    edited = await schedules.edit(schedule.id, {"project_id": 1, "workflow_id": 2})

    assert (edited.template.workflow_id, edited.template.stage) == (2, "ready")


# Owners


async def test_a_schedule_belongs_to_its_creator_and_so_do_the_tasks_its_runs_make(
    schedules, tasks, clock
):
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:3")

    await tick(schedules, clock, utc(2026, 10, 19, 6))

    assert (
        schedule.owner_id
        == (await schedules.schedule(schedule.id)).owner_id
        == "user:3"
    )
    assert [m.owner_id for m in tasks.made] == ["user:3"]


async def test_a_schedule_is_handed_over_and_its_owners_are_listed(schedules, heard):
    no_one_s = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS)
    grace = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:2")
    lin = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:3")
    heard.clear()

    await schedules.hand_over(grace.id, "user:1")

    assert [
        (await schedules.schedule(s.id)).owner_id for s in (no_one_s, grace, lin)
    ] == [None, "user:1", "user:3"]
    assert [s.id for s in await schedules.owned_by("user:1")] == [grace.id]
    assert await schedules.owners() == {"user:1", "user:3"}
    assert heard == [1]
    with pytest.raises(ScheduleNotFound):
        await schedules.hand_over(404, "user:1")


# A schedule whose owner lost its project


@pytest.fixture
def owners():
    owners = InMemoryOwnerAccess()
    owners.allow("user:3", TEMPLATE.project_id)
    return owners


@pytest.fixture
def guarded(repository, tasks, clock, owners):
    return Schedules(
        repository, NativeCron(), tasks, clock=lambda: clock[0], owners=owners
    )


async def test_a_schedule_whose_owner_lost_its_project_pauses_with_why_and_makes_no_task(
    guarded, tasks, clock, owners
):
    heard = []
    guarded.on_change(lambda: heard.append(1))
    schedule = await guarded.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:3")
    owners.lose("user:3", TEMPLATE.project_id)

    await tick(
        guarded, clock, utc(2026, 10, 18, 9, 1)
    )  # not due: it pauses all the same, as soon as it is looked at

    paused = await guarded.schedule(schedule.id)
    assert (paused.paused, paused.paused_reason) == (
        True,
        "Paused: its owner no longer works on its project.",
    )
    assert heard == [1, 1]
    await tick(guarded, clock, utc(2026, 10, 19, 6, 1))
    assert tasks.made == []


async def test_it_resumes_and_runs_only_once_its_owner_works_on_its_project_again(
    guarded, clock, owners
):
    schedule = await guarded.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:3")
    owners.lose("user:3", TEMPLATE.project_id)
    await tick(guarded, clock, utc(2026, 10, 18, 9, 1))

    with pytest.raises(InvalidSchedule, match="no longer works on its project"):
        await guarded.resume(schedule.id)
    with pytest.raises(InvalidSchedule, match="no longer works on its project"):
        await guarded.run_now(schedule.id)

    owners.allow("user:3", TEMPLATE.project_id)
    resumed = await guarded.resume(schedule.id)
    assert (resumed.paused, resumed.paused_reason) == (False, None)


async def test_a_schedule_paused_by_hand_says_no_reason_and_one_with_no_owner_always_runs(
    guarded, tasks, clock
):
    mine = await guarded.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:3")
    no_one_s = await guarded.create(TEMPLATE, "0 8 * * 1", PARIS)

    assert (await guarded.pause(mine.id)).paused_reason is None
    await tick(guarded, clock, utc(2026, 10, 19, 6, 1))

    assert [made.schedule_id for made in tasks.made] == [no_one_s.id]


async def lost(guarded, clock, owners, owner_id="user:3"):
    """A schedule of `owner_id`'s that the work service paused: they lost its project."""
    schedule = await guarded.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id=owner_id)
    owners.lose(owner_id, TEMPLATE.project_id)
    await tick(guarded, clock, utc(2026, 10, 18, 9, 1))
    assert (await guarded.schedule(schedule.id)).paused_reason is not None
    return schedule


async def test_the_reason_goes_once_its_owner_works_on_its_project_again_and_it_stays_paused(
    guarded, clock, owners
):
    heard = []
    schedule = await lost(guarded, clock, owners)
    guarded.on_change(lambda: heard.append(1))
    owners.allow("user:3", TEMPLATE.project_id)

    await tick(guarded, clock, utc(2026, 10, 18, 9, 2))

    back = await guarded.schedule(schedule.id)
    assert (back.paused, back.paused_reason) == (True, None)
    assert heard == [1]
    await tick(guarded, clock, utc(2026, 10, 18, 9, 3))
    assert heard == [1]  # nothing more to say


async def test_handed_over_it_drops_the_reason_about_its_owner_before(
    guarded, clock, owners
):
    schedule = await lost(guarded, clock, owners)
    owners.allow("user:4", TEMPLATE.project_id)

    handed = await guarded.hand_over(schedule.id, "user:4")

    assert (handed.owner_id, handed.paused, handed.paused_reason) == (
        "user:4",
        True,
        None,
    )
    await tick(guarded, clock, utc(2026, 10, 18, 9, 2))
    assert (await guarded.schedule(schedule.id)).paused_reason is None


async def test_a_schedule_isn_t_paused_for_an_owner_it_was_handed_away_from_while_a_run_looked(
    guarded, clock, owners, repository
):
    """A run lists the schedules, then a hand over saves one to someone who works on its project before the run gets
    to it: it is decided on the schedule as it is then, not on the listing."""
    schedule = await guarded.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:3")
    listed = await repository.schedules()
    owners.lose("user:3", TEMPLATE.project_id)
    owners.allow("user:4", TEMPLATE.project_id)
    await guarded.hand_over(schedule.id, "user:4")

    async def as_listed_before():
        return [dataclasses.replace(s, owner_id="user:3") for s in listed]

    repository.schedules = as_listed_before
    await tick(guarded, clock, utc(2026, 10, 18, 9, 1))

    kept = await guarded.schedule(schedule.id)
    assert (kept.owner_id, kept.paused, kept.paused_reason) == ("user:4", False, None)


# Jobs: what fires the schedules


@pytest.fixture
def jobs():
    return InMemoryScheduleJobs()


@pytest.fixture
def fired(repository, tasks, clock, jobs):
    return Schedules(repository, NativeCron(), tasks, clock=lambda: clock[0], jobs=jobs)


async def test_an_active_schedule_has_a_job_with_its_times_and_a_paused_one_has_none(
    fired, jobs
):
    active = await fired.create(TEMPLATE, "0 8 * * 1", PARIS)
    paused = await fired.create(TEMPLATE, "@daily", "UTC", paused=True)

    assert await jobs.jobs() == [ScheduleJob(active.id, "0 8 * * 1", PARIS)]
    await fired.edit(active.id, {"cron": "@hourly", "timezone": "UTC"})
    await fired.resume(paused.id)
    assert await jobs.jobs() == [
        ScheduleJob(active.id, "@hourly", "UTC"),
        ScheduleJob(paused.id, "@daily", "UTC"),
    ]
    await fired.pause(active.id)
    await fired.delete(paused.id)
    assert await jobs.jobs() == []


async def test_a_schedule_whose_owner_lost_its_project_loses_its_job(
    repository, tasks, clock, jobs
):
    owners = InMemoryOwnerAccess()
    owners.allow("user:3", TEMPLATE.project_id)
    schedules = Schedules(
        repository,
        NativeCron(),
        tasks,
        clock=lambda: clock[0],
        owners=owners,
        jobs=jobs,
    )
    schedule = await schedules.create(TEMPLATE, "0 8 * * 1", PARIS, owner_id="user:3")
    owners.lose("user:3", TEMPLATE.project_id)

    fired_then = await schedules.fire(schedule.id)

    assert (fired_then.paused, fired_then.paused_reason) == (
        True,
        "Paused: its owner no longer works on its project.",
    )
    assert await jobs.jobs() == []
    owners.allow("user:3", TEMPLATE.project_id)
    assert (await schedules.fire(schedule.id)).paused_reason is None


async def test_syncing_the_jobs_puts_right_what_a_stop_left(fired, jobs, repository):
    kept = await fired.create(TEMPLATE, "0 8 * * 1", PARIS)
    edited = await fired.create(TEMPLATE, "@daily", "UTC")
    paused = await fired.create(TEMPLATE, "@daily", "UTC")
    # Stops between a save and its job: a job missing, one with old times, one for a paused or deleted schedule.
    await jobs.remove(kept.id)
    await jobs.register(ScheduleJob(edited.id, "@hourly", "UTC"))
    await repository.save(
        dataclasses.replace(await fired.schedule(paused.id), paused=True)
    )
    await jobs.register(ScheduleJob(404, "@daily", "UTC"))

    assert await fired.sync_jobs() == 4
    assert await jobs.jobs() == [
        ScheduleJob(kept.id, "0 8 * * 1", PARIS),
        ScheduleJob(edited.id, "@daily", "UTC"),
    ]
    assert await fired.sync_jobs() == 0


async def test_a_sync_of_its_own_jobs_only_leaves_the_other_jobs_alone(fired, jobs):
    """The work host reads the jobs once for every workspace, and removes the jobs of schedules gone everywhere
    itself: a workspace's sync then touches only the jobs of its own schedules."""
    kept = await fired.create(TEMPLATE, "@daily", "UTC")
    await jobs.remove(kept.id)
    await jobs.register(ScheduleJob(404, "@daily", "UTC"))
    read_once = await jobs.jobs()

    assert await fired.sync_jobs(read_once, others=False) == 1
    assert await jobs.jobs() == [
        ScheduleJob(kept.id, "@daily", "UTC"),
        ScheduleJob(404, "@daily", "UTC"),
    ]


async def test_a_fire_runs_its_schedule_once_for_its_latest_due_time(
    fired, tasks, clock
):
    schedule = await fired.create(TEMPLATE, "0 8 * * 1", PARIS)
    other = await fired.create(TEMPLATE, "0 8 * * 1", PARIS)
    clock[0] = utc(2026, 10, 19, 6, 0, 1)

    ran = await fired.fire(schedule.id)

    assert [(m.schedule_id, m.scheduled_for) for m in tasks.made] == [
        (schedule.id, utc(2026, 10, 19, 6))
    ]
    assert (ran.last_run.outcome, ran.latest_task, ran.cursor) == (
        f"created #{tasks.made[0].id}",
        tasks.made[0].id,
        utc(2026, 10, 19, 6),
    )
    assert (await fired.schedule(other.id)).last_run is None


async def test_a_job_that_fires_twice_for_one_due_time_makes_one_task(
    fired, tasks, clock
):
    schedule = await fired.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 19, 0, 0, 1)

    first = await fired.fire(schedule.id)
    tasks.close(
        tasks.made[0].id
    )  # even with its task done, the due time it ran for is behind it
    second = await fired.fire(schedule.id)

    assert len(tasks.made) == 1
    assert second == first


async def test_a_fire_whose_outcome_could_not_be_saved_makes_no_second_task_when_it_fires_again(
    flaky, tasks, clock, jobs
):
    schedules = Schedules(flaky, NativeCron(), tasks, clock=lambda: clock[0], jobs=jobs)
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    flaky.fail = 1

    with pytest.raises(OSError):
        await schedules.fire(
            schedule.id
        )  # the task is made, its outcome not saved: the job fires again
    tasks.close(tasks.made[0].id)
    again = await schedules.fire(schedule.id)

    assert len(tasks.made) == 1
    assert (again.last_run.task_id, again.latest_task) == (
        tasks.made[0].id,
        tasks.made[0].id,
    )


async def test_a_fire_of_a_paused_or_gone_schedule_makes_nothing(fired, tasks, clock):
    paused = await fired.create(TEMPLATE, "@daily", "UTC", paused=True)
    clock[0] = utc(2026, 10, 19, 0, 0, 1)

    assert (await fired.fire(paused.id)).last_run is None
    assert await fired.fire(404) is None
    assert tasks.made == []


class Racing(InMemoryScheduleRepository):
    """Another process changes the schedule before the next `races` saves: each of them is stale."""

    races = 0

    async def save(self, schedule):
        if self.races:
            self.races -= 1
            stored = self._schedules[schedule.id]
            self._schedules[schedule.id] = dataclasses.replace(
                stored, paused_reason=stored.paused_reason, version=stored.version + 1
            )
        return await super().save(schedule)


async def test_a_run_s_outcome_is_saved_by_cas_on_top_of_a_change_another_process_made(
    tasks, clock
):
    racing = Racing()
    schedules = Schedules(racing, NativeCron(), tasks, clock=lambda: clock[0])
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    racing.races = 2

    ran = await schedules.fire(schedule.id)

    assert (ran.last_run.task_id, len(tasks.made)) == (tasks.made[0].id, 1)


async def test_an_edit_of_a_schedule_another_process_changed_is_refused(tasks, clock):
    racing = Racing()
    schedules = Schedules(racing, NativeCron(), tasks, clock=lambda: clock[0])
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")
    racing.races = 1

    with pytest.raises(ScheduleChanged):
        await schedules.edit(schedule.id, {"title": "Renamed"})

    assert (await schedules.schedule(schedule.id)).template.title == "Security audit"


# A fire when the board or the store does not answer


async def test_a_fire_whose_board_did_not_answer_raises_and_the_next_fire_makes_the_task(
    fired, tasks, clock
):
    schedule = await fired.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    tasks.crash = ConnectionError("the board did not answer")

    with pytest.raises(ConnectionError):
        await fired.fire(schedule.id)
    unchanged = await fired.schedule(schedule.id)
    assert (unchanged.last_run, unchanged.cursor, tasks.made) == (
        None,
        schedule.cursor,
        [],
    )
    tasks.crash = None
    again = await fired.fire(schedule.id)

    [made] = tasks.made
    assert made.scheduled_for == utc(2026, 10, 19)
    assert (again.latest_task, again.cursor) == (made.id, utc(2026, 10, 19))


async def test_a_task_the_board_made_before_its_answer_was_lost_is_the_one_the_next_fire_keeps(
    fired, tasks, clock
):
    schedule = await fired.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    tasks.lost_answer = True

    with pytest.raises(ConnectionError):
        await fired.fire(schedule.id)
    again = await fired.fire(schedule.id)

    [made] = tasks.made
    assert (again.latest_task, again.last_run.task_id) == (made.id, made.id)


async def test_a_fire_that_loses_its_owner_s_pause_to_another_change_makes_no_task(
    tasks, clock, jobs
):
    racing = Racing()
    owners = InMemoryOwnerAccess()
    owners.allow("user:3", TEMPLATE.project_id)
    schedules = Schedules(
        racing, NativeCron(), tasks, clock=lambda: clock[0], owners=owners, jobs=jobs
    )
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC", owner_id="user:3")
    owners.lose("user:3", TEMPLATE.project_id)
    clock[0] = utc(2026, 10, 19, 0, 0, 1)
    racing.races = 1

    with pytest.raises(ScheduleChanged):
        await schedules.fire(schedule.id)
    assert tasks.made == []
    racing.races = 1
    await schedules.run_due()  # a run of every schedule skips it too
    assert (tasks.made, (await schedules.schedule(schedule.id)).paused) == ([], False)
    await schedules.run_due()

    paused = await schedules.schedule(schedule.id)
    assert (paused.paused, paused.paused_reason, tasks.made) == (True, OWNER_LOST, [])
    assert await jobs.jobs() == []


async def test_a_task_another_process_recorded_meanwhile_is_kept_when_it_is_newer(
    fired, tasks, clock, repository
):
    schedule = await fired.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 19, 0, 0, 1)

    async def other_process_records_a_newer_task():
        stored = await repository.schedule(schedule.id)
        await repository.save(dataclasses.replace(stored, latest_task=999))

    tasks.meanwhile = other_process_records_a_newer_task
    ran = await fired.fire(schedule.id)

    assert (ran.latest_task, ran.last_run.task_id) == (999, tasks.made[0].id)


async def test_a_job_that_fires_early_by_this_clock_still_runs_for_its_due_time(
    fired, tasks, clock
):
    schedule = await fired.create(TEMPLATE, "@daily", "UTC")
    clock[0] = utc(2026, 10, 18, 23, 59, 59)  # one second behind the job runner's clock

    ran = await fired.fire(schedule.id, at=utc(2026, 10, 19))

    assert [m.scheduled_for for m in tasks.made] == [utc(2026, 10, 19)]
    assert ran.cursor == utc(2026, 10, 19)


async def test_syncing_the_jobs_drops_the_reason_of_a_schedule_whose_owner_is_back(
    repository, tasks, clock, jobs
):
    owners = InMemoryOwnerAccess()
    owners.allow("user:3", TEMPLATE.project_id)
    schedules = Schedules(
        repository,
        NativeCron(),
        tasks,
        clock=lambda: clock[0],
        owners=owners,
        jobs=jobs,
    )
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC", owner_id="user:3")
    owners.lose("user:3", TEMPLATE.project_id)
    await schedules.fire(schedule.id)
    owners.allow("user:3", TEMPLATE.project_id)

    await schedules.sync_jobs()

    back = await schedules.schedule(schedule.id)
    assert (back.paused, back.paused_reason) == (True, None)
    assert await jobs.jobs() == []  # it stays paused, for its owner to resume


async def test_a_fire_of_a_schedule_that_is_gone_keeps_no_lock(fired):
    assert await fired.fire(404) is None
    assert 404 not in fired._running


# The project a change was checked on


@pytest.mark.parametrize(
    "operation",
    [
        "pause",
        "resume",
        "run_now",
        "hand_over",
        "delete",
        "add_files",
        "remove_file",
        "read_file",
    ],
)
async def test_a_change_checked_on_a_project_is_refused_once_the_schedule_moved(
    schedules, tasks, operation
):
    """The caller's rights were checked on project 1; a move to project 2 saved before the change took its lock:
    the change is refused, and the schedule stays as the move left it."""
    schedule = await schedules.create(
        TEMPLATE, "@daily", "UTC", [FileUpload("brief.md", "text/markdown", b"# Brief")]
    )
    if operation == "resume":
        await schedules.pause(schedule.id)
    [file] = schedule.files
    moved = await schedules.edit(schedule.id, {"project_id": 2})
    changes = {
        "pause": lambda: schedules.pause(schedule.id, project_id=1),
        "resume": lambda: schedules.resume(schedule.id, project_id=1),
        "run_now": lambda: schedules.run_now(schedule.id, project_id=1),
        "hand_over": lambda: schedules.hand_over(schedule.id, "bob", project_id=1),
        "delete": lambda: schedules.delete(schedule.id, project_id=1),
        "add_files": lambda: schedules.add_files(
            schedule.id, [FileUpload("more.md", "text/markdown", b"more")], project_id=1
        ),
        "remove_file": lambda: schedules.remove_file(
            schedule.id, file.id, project_id=1
        ),
        "read_file": lambda: schedules.read_file(schedule.id, file.id, project_id=1),
    }

    with pytest.raises(ScheduleChanged, match="moved to another project"):
        await changes[operation]()

    assert await schedules.schedule(schedule.id) == moved
    assert tasks.made == []


async def test_a_change_checked_on_the_schedule_s_project_goes_through(schedules):
    schedule = await schedules.create(TEMPLATE, "@daily", "UTC")

    assert (await schedules.pause(schedule.id, project_id=1)).paused
    assert not (await schedules.resume(schedule.id, project_id=1)).paused
    await schedules.delete(schedule.id, project_id=1)
    assert await schedules.schedules() == []
