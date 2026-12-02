from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_file_repository import (
    InMemoryTaskFileRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_note_repository import (
    InMemoryTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import (
    AgentChoice,
    FileUpload,
    InvalidTask,
)
from naas_abi_core.services.work.schedules.adapters.secondary.board_task_maker import (
    BoardTaskMaker,
)
from naas_abi_core.services.work.schedules.domain.models import (
    InvalidSchedule,
    RunFailed,
    StartChoice,
    Template,
)
from naas_abi_core.services.work.sizes import MB

pytestmark = pytest.mark.anyio

DUE = datetime(2026, 10, 19, 6, tzinfo=UTC)


class Projects:
    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return project_id == 1

    async def is_git(self, project_id):
        return True


class Choices:
    """What the runs domain would answer: the machine lists one model."""

    async def __call__(self, task, agent, choice):
        if choice.model not in (None, "gpt-6.1-sol"):
            raise InvalidTask(f"{choice.model} isn't offered by codex.")
        return AgentChoice(
            choice.provider, choice.model or "gpt-6.1-sol", choice.effort
        )


@pytest.fixture
def board():
    return TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        files=InMemoryTaskFileRepository(),
        validate_choice=Choices(),
    )


@pytest.fixture
def maker(board):
    return BoardTaskMaker(board)


TEMPLATE = Template(
    1,
    None,
    None,
    "Security audit",
    "Look",
    ("https://example.com/a",),
    choice=StartChoice("codex"),
)


async def test_checking_a_template_fills_in_the_workflow_and_column_a_run_would_use(
    maker, board
):
    checked = await maker.check(
        Template(
            1,
            None,
            None,
            "  Audit  ",
            "d",
            (),
            " develop ",
            False,
            False,
            None,
            StartChoice("codex"),
        )
    )

    assert (checked.workflow_id, checked.stage) == (
        (await board.create(1, "x")).workflow_id,
        "scoping",
    )
    assert (checked.title, checked.target, checked.lands, checked.new_branch) == (
        "Audit",
        "develop",
        False,
        False,
    )
    assert checked.choice == StartChoice("codex", "gpt-6.1-sol")


async def test_a_choice_in_a_column_with_an_agent_comes_back_as_the_runs_domain_validated_it(
    maker,
):
    checked = await maker.check(
        Template(1, None, "in_progress", "Audit", choice=StartChoice("codex"))
    )

    assert checked.choice == StartChoice("codex", "gpt-6.1-sol")
    with pytest.raises(InvalidSchedule, match="gpt-9 isn't offered by codex"):
        await maker.check(
            Template(
                1, None, "in_progress", "Audit", choice=StartChoice("codex", "gpt-9")
            )
        )


async def test_a_template_the_board_would_refuse_is_refused_with_its_reason(
    maker, board
):
    with pytest.raises(InvalidSchedule, match="There is no project 9."):
        await maker.check(Template(9, None, None, "Audit"))
    with pytest.raises(InvalidSchedule, match="no column 'nope'"):
        await maker.check(Template(1, None, "nope", "Audit"))
    with pytest.raises(InvalidSchedule, match="There is no workflow 99"):
        await maker.check(Template(1, 99, None, "Audit"))
    with pytest.raises(InvalidSchedule, match="Links must be http"):
        await maker.check(Template(1, None, None, "Audit", links=("ftp://x",)))
    assert await board.tasks() == []


async def test_a_run_creates_a_task_from_the_template_marked_with_its_schedule(
    maker, board
):
    template = await maker.check(TEMPLATE)

    task_id = await maker.create(
        template,
        "Security audit · 19 Oct",
        7,
        DUE,
        [FileUpload("spec.pdf", "application/pdf", b"%PDF")],
    )

    task = await board.task(task_id)
    assert (task.title, task.description, task.links, task.stage) == (
        "Security audit · 19 Oct",
        "Look",
        ("https://example.com/a",),
        "scoping",
    )
    assert (task.schedule_id, task.scheduled_for, task.workflow_id) == (
        7,
        DUE,
        template.workflow_id,
    )
    assert [(f.name, f.size) for f in await board.files(task_id)] == [("spec.pdf", 4)]


async def test_a_run_s_task_belongs_to_the_schedule_s_owner(maker, board):
    task_id = await maker.create(
        await maker.check(TEMPLATE),
        "Security audit · 19 Oct",
        7,
        DUE,
        [],
        owner_id="user:3",
    )

    assert (await board.task(task_id)).owner_id == "user:3"


async def test_a_run_applies_the_landing_and_branch_choices(maker, board):
    template = await maker.check(
        Template(
            1,
            None,
            None,
            "Audit",
            target=None,
            lands=False,
            new_branch=True,
            new_from="develop",
        )
    )

    first = await board.task(await maker.create(template, "Audit · 19 Oct", 7, DUE, []))
    second = await board.task(
        await maker.create(template, "Audit · 26 Oct", 7, DUE + timedelta(days=7), [])
    )

    assert (first.lands, first.new_branch, first.new_from, first.target) == (
        False,
        True,
        "develop",
        f"{first.id}-audit-19-oct",
    )
    assert second.target == f"{second.id}-audit-26-oct"


async def test_a_run_the_board_refuses_says_why(maker, board):
    template = await maker.check(TEMPLATE)

    with pytest.raises(RunFailed, match="There is no project 9."):
        await maker.create(
            Template(9, template.workflow_id, "scoping", "Audit"),
            "Audit · 19 Oct",
            7,
            DUE,
            [],
        )
    with pytest.raises(
        RunFailed, match="big.bin is 26 MB: a file can be at most 25 MB"
    ):
        await maker.create(
            template,
            "Audit · 19 Oct",
            7,
            DUE,
            [FileUpload("big.bin", "x/y", b"0" * (26 * MB))],
        )
    with pytest.raises(RunFailed, match="gpt-9 isn't offered by codex"):
        await maker.create(
            Template(
                1,
                template.workflow_id,
                "in_progress",
                "Audit",
                choice=StartChoice("codex", "gpt-9"),
            ),
            "t",
            7,
            DUE,
            [],
        )
    assert await board.tasks() == []


async def test_a_task_is_open_until_it_is_in_a_final_column_archived_or_gone(
    maker, board
):
    template = await maker.check(TEMPLATE)
    working = await maker.create(template, "a", 7, DUE, [])
    finished = await maker.create(template, "b", 8, DUE, [])
    archived = await maker.create(template, "c", 9, DUE, [])
    deleted = await maker.create(template, "d", 10, DUE, [])

    assert await maker.open(working) is True
    await board.move(finished, "done")
    await board.move(archived, "done")
    await board.archive(archived)
    await board.delete(deleted)

    assert [
        await maker.open(t) for t in (working, finished, archived, deleted, 404)
    ] == [True, False, False, False, False]


async def test_the_task_made_for_a_due_time_is_found_and_none_for_another(maker, board):
    template = await maker.check(TEMPLATE)
    task_id = await maker.create(template, "Audit · 19 Oct", 7, DUE, [])

    assert await maker.existing(7, DUE) == task_id
    assert await maker.existing(7, DUE.replace(hour=7)) is None
    assert await maker.existing(8, DUE) is None


async def test_a_run_repeated_for_the_same_due_time_gives_the_task_made_before(
    maker, board
):
    template = await maker.check(TEMPLATE)

    first = await maker.create(template, "Security audit · 19 Oct", 7, DUE, [])
    again = await maker.create(template, "Security audit · 19 Oct", 7, DUE, [])

    assert again == first
    assert [t.id for t in await board.tasks()] == [first]
