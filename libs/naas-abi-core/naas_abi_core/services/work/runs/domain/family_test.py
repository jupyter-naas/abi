import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.briefs import Family, Member
from naas_abi_core.services.work.runs.domain.family import family_of, unlanded
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    LandingStatus,
    Role,
    Run,
    RunStatus,
    TaskInfo,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.store.ops import new_op_id, op_document_id

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
STANDARD, SUBTASKS = seeded()
ONTO, COMMIT = "0f1e2d3c4b5a", "1a2b3c4d5e6f"


def info(id, title, stage="ready", **family):
    workflow = SUBTASKS if family.get("parent_id") else STANDARD
    return TaskInfo(
        id,
        10,
        title,
        f"About {title}",
        (),
        {},
        stage=stage,
        workflow=workflow,
        **family,
    )


class Tasks:
    def __init__(self, *tasks):
        self.by_id = {t.id: t for t in tasks}

    async def task(self, task_id):
        if task_id not in self.by_id:
            raise LookupError(task_id)
        return self.by_id[task_id]


PARENT = info(31, "Big job", "in_progress", subtasks=(32, 33, 34))
TASKS = Tasks(
    PARENT,
    info(32, "A", "done", parent_id=31),
    info(33, "B", "in_progress", parent_id=31, after=(32,)),
    info(34, "C", "ready", parent_id=31, after=(32, 33)),
)


def build(task_id: int, **changes) -> Run:
    run = Run(
        f"r{task_id}",
        task_id,
        10,
        Role.BUILDS,
        AgentPreset("claude"),
        RunStatus.RUNNING,
        T0,
        "in_progress",
        "build",
        branch=f"work/{task_id}-x",
        base="main",
    )
    return dataclasses.replace(run, **changes)


async def world():
    runs, landings = InMemoryRunRepository(), InMemoryLandingRepository()
    for task_id in (32, 33):
        await runs.save(build(task_id))
    await landings.save(
        TaskLanding(
            32,
            1,
            LandingStatus.LANDED,
            "work/32-x",
            T0,
            "main",
            COMMIT,
            onto=ONTO,
            ended_at=T0,
        )
    )
    return runs, landings


async def test_a_family_is_seen_from_the_parent_or_any_subtask():
    runs, landings = await world()

    family = await family_of(PARENT, TASKS, runs, landings)

    assert family == Family(
        31,
        "Big job",
        "About Big job",
        (
            Member(32, "A", "Done", "work/32-x", (), True, ONTO, COMMIT),
            Member(33, "B", "In progress", "work/33-x", (32,)),
            Member(34, "C", "Ready", None, (32, 33)),
        ),
        "main",
    )
    assert await family_of(TASKS.by_id[33], TASKS, runs, landings) == family
    assert [m.id for m in unlanded(family)] == [33, 34]


async def test_a_task_with_no_family_has_none():
    runs, landings = await world()

    assert await family_of(info(40, "Alone"), TASKS, runs, landings) is None
    assert unlanded(None) == []


async def test_without_landings_nothing_has_landed():
    runs, _ = await world()

    family = await family_of(PARENT, TASKS, runs, None)

    assert family is not None
    assert [m.landed for m in family.subtasks] == [False, False, False]


async def test_with_no_branch_chosen_for_the_parent_the_whole_job_lands_on_the_project_s_default_branch():
    runs, landings = await world()

    family = await family_of(PARENT, TASKS, runs, landings, "dev")
    assert family is not None and family.lands_on == "dev"
    chosen = Tasks(
        *(
            dataclasses.replace(t, target="release") if t.id == 31 else t
            for t in TASKS.by_id.values()
        )
    )
    family = await family_of(chosen.by_id[31], chosen, runs, landings, "dev")
    assert family is not None and family.lands_on == "release"


async def test_a_build_of_a_move_that_never_saved_is_no_subtask_s_build():
    runs, landings = await world()
    op = new_op_id()
    await runs.save(
        build(
            34,
            id=op_document_id(34, 0, op, "run"),
            status=RunStatus.STARTING,
            op=op,
            task_version=0,
            real=False,
        )
    )

    family = await family_of(PARENT, TASKS, runs, landings)

    assert family is not None and family.subtasks[2].branch is None


async def test_a_subtask_that_finished_with_no_repository_carries_why_nothing_landed():
    runs, landings = await world()
    stored = await landings.get(32)
    await landings.save(
        dataclasses.replace(stored, commit=None, onto=None, nothing=NO_REPOSITORY)
    )

    family = await family_of(PARENT, TASKS, runs, landings)

    assert family is not None
    assert [m.nothing for m in family.subtasks] == [NO_REPOSITORY, None, None]
