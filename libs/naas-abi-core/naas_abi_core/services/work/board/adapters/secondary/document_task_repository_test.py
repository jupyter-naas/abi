"""The task repository on the document service (SQLite and PostgreSQL): the contract, the documents it writes, and what
readers see of a family change stopped after each of its writes."""

import dataclasses
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.work.board.adapters.contracts.task_repository_contract import (
    TaskRepositoryContract,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    AGENTS,
    BODIES,
    CARDS,
    LEASE,
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    SubtaskDraft,
    TaskChanged,
)
from naas_abi_core.services.work.store.documents import WorkStore

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class TestDocumentTaskRepository(TaskRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentTaskRepository(work_store)


class Stopped(Exception):
    """The process stopped between two writes."""


class StopsAfter:
    """The document service of a process that stops after `writes` writes."""

    def __init__(self, documents, writes: int) -> None:
        self._documents = documents
        self._left = writes

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        return self._write(self._documents.put, *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._write(self._documents.delete, *args, **kwargs)

    def _write(self, write, *args, **kwargs):
        if self._left == 0:
            raise Stopped()
        self._left -= 1
        return write(*args, **kwargs)


def stopping(
    work_store: WorkStore, writes: int, clock=lambda: T0
) -> DocumentTaskRepository:
    return DocumentTaskRepository(
        WorkStore(cast(DocumentService, StopsAfter(work_store.documents, writes))),
        clock,
    )


async def test_a_task_is_a_card_and_a_body_in_its_project(work_store):
    repository = DocumentTaskRepository(work_store)
    task = await repository.add(
        7, "Fix login", "## Why\nIt fails.", (), "ready", 1.0, T0, AgentLink("s1")
    )

    card = work_store.documents.get(CARDS.name, str(task.id))
    body = work_store.documents.get(BODIES.name, card.data["body"])
    agent = work_store.documents.get(AGENTS.name, "s1")

    assert (card.data["_partition"], card.data["title"], card.data["agents"]) == (
        "project:7",
        "Fix login",
        ["s1"],
    )
    assert (
        "description" not in card.data
        and body.data["description"] == "## Why\nIt fails."
    )
    assert (body.data["_partition"], agent.data["_partition"], agent.data["task"]) == (
        "project:7",
        "project:7",
        task.id,
    )


async def test_a_card_stays_small_with_its_last_stage_ops(work_store):
    repository = DocumentTaskRepository(work_store)
    task = await repository.add(
        7, "t" * 200, "x" * 50_000, (), "ready", 1.0, T0, AgentLink("s1")
    )
    for _ in range(20):
        [task] = await repository.save_many(
            [dataclasses.replace(task, rank=task.rank + 1)], "a" * 32
        )

    card = work_store.documents.get(CARDS.name, str(task.id))

    assert len(str(card.data)) < 2048 and len(card.data["stage_ops"]) == 16


async def test_a_change_of_the_body_writes_a_new_body_and_drops_the_old(work_store):
    repository = DocumentTaskRepository(work_store)
    task = await repository.add(7, "t", "first", (), "ready", 1.0, T0)
    old = work_store.documents.get(CARDS.name, str(task.id)).data["body"]

    [task] = await repository.save_many([dataclasses.replace(task, rank=2.0)])
    same = work_store.documents.get(CARDS.name, str(task.id)).data["body"]
    await repository.save_many([dataclasses.replace(task, description="second")])
    new = work_store.documents.get(CARDS.name, str(task.id)).data["body"]

    assert same == old != new
    assert [body.id for body in await work_store.all(BODIES)] == [new]
    assert (await repository.get(task.id)).description == "second"


@pytest.mark.parametrize("writes", range(3))
async def test_a_save_stopped_half_way_leaves_the_task_as_it_was_or_as_saved(
    work_store, writes
):
    repository = DocumentTaskRepository(work_store)
    task = await repository.add(7, "t", "first", (), "ready", 1.0, T0)

    with pytest.raises(Stopped):
        await stopping(work_store, writes).save_many(
            [dataclasses.replace(task, description="second", stage="review")]
        )

    seen = await repository.get(task.id)
    assert (seen.description, seen.stage) in [("first", "ready"), ("second", "review")]
    # The sweep removes the orphan body once the lease is over; the task reads the same after.
    await repository.sweep(7, T0 + timedelta(days=1))
    assert (await repository.get(task.id)) == seen
    assert len(await work_store.all(BODIES)) == 1


async def test_a_reservation_left_by_a_stopped_add_is_taken_over(work_store):
    agent = AgentLink("s1")
    with pytest.raises(Stopped):
        await stopping(work_store, 2).add(
            7, "t", "", (), "ready", 1.0, T0, agent
        )  # its number, its reservation
    repository = DocumentTaskRepository(work_store)

    task = await repository.add(7, "u", "", (), "ready", 1.0, T0, agent)

    assert (await repository.of_agent(agent)).id == task.id


async def test_a_reservation_no_card_names_is_no_task_of_the_agent(work_store):
    agent = AgentLink("s1")
    with pytest.raises(Stopped):
        await stopping(work_store, 2).add(
            7, "t", "", (), "ready", 1.0, T0, agent
        )  # its number, its reservation

    repository = DocumentTaskRepository(work_store)
    assert await repository.of_agent(agent) is None
    assert (
        await repository.sweep(7, T0) == 0
    )  # within the lease: it may still be under way
    assert await repository.sweep(7, datetime.now(UTC) + LEASE * 2) == 1
    assert await work_store.all(AGENTS) == []


async def family(repository) -> tuple:
    parent = await repository.add(7, "Big job", "", (), "scoping", 1.0, T0)
    a, b = await repository.add_subtasks(
        parent,
        [SubtaskDraft("A"), SubtaskDraft("B", after_drafts=(0,))],
        "ready",
        [1.0, 2.0],
        T0,
    )
    return await repository.get(parent.id), a, b


async def shown(repository, parent_id: int) -> dict:
    """What a reader sees of the family: each task's title, stage and archive mark, by id, from the project's tasks."""
    return {
        t.id: (t.title, t.stage, t.archived)
        for t in await repository.of_project(7)
        if t.id == parent_id or t.parent_id == parent_id
    }


@pytest.mark.parametrize("writes", range(12))
async def test_a_reader_never_sees_half_a_split(work_store, writes):
    repository = DocumentTaskRepository(work_store)
    parent, a, b = await family(repository)
    before = await shown(repository, parent.id)

    try:
        added = await stopping(work_store, writes).add_subtasks(
            parent,
            [SubtaskDraft("C"), SubtaskDraft("D")],
            "ready",
            [3.0, 4.0],
            T0,
            replacing=[a.id, b.id],
        )
    except Stopped:
        added = None

    now = await shown(repository, parent.id)
    one_by_one = {t: (await repository.get(t)) for t in now}
    assert {t: (x.title, x.stage, x.archived) for t, x in one_by_one.items()} == now
    titles = sorted(title for title, _, _ in now.values())
    assert titles in (["A", "B", "Big job"], ["Big job", "C", "D"])
    if added is not None:
        assert titles == ["Big job", "C", "D"]
    if titles == ["A", "B", "Big job"]:
        assert now == before
    # Whatever is left, the sweep settles it and the family reads the same.
    await repository.sweep(7, datetime.now(UTC) + LEASE * 2)
    assert await shown(repository, parent.id) == now


@pytest.mark.parametrize("writes", range(10))
async def test_a_reader_never_sees_half_a_family_archived(work_store, writes):
    repository = DocumentTaskRepository(work_store)
    parent, a, b = await family(repository)
    a, b = await repository.get(a.id), await repository.get(b.id)
    archived = [
        dataclasses.replace(t, archived_at=T0, archived_by="you", stage="done")
        for t in (parent, a, b)
    ]

    try:
        await stopping(work_store, writes).save_many(archived)
    except Stopped:
        pass

    now = await shown(repository, parent.id)
    marks = {archived for _, _, archived in now.values()}
    assert (
        len(now) == 3 and len(marks) == 1
    )  # all of the family archived, or none of it
    for task_id, seen in now.items():
        task = await repository.get(task_id)
        assert (task.title, task.stage, task.archived) == seen


async def test_a_save_of_a_subtask_waits_while_its_family_is_being_changed(work_store):
    repository = DocumentTaskRepository(work_store)
    parent, a, _b = await family(repository)
    a = await repository.get(a.id)
    archived = [
        dataclasses.replace(t, archived_at=T0, archived_by="you") for t in (parent, a)
    ]
    now = datetime.now(UTC)
    with pytest.raises(Stopped):
        # a's change is staged; the parent's commit never came.
        await stopping(work_store, 1, lambda: now).save_many(archived)
    a = await repository.get(a.id)

    with pytest.raises(TaskChanged, match="family is being changed"):
        await DocumentTaskRepository(work_store, lambda: now).save_many(
            [dataclasses.replace(a, title="A2")]
        )
    # Once the lease is over, the stopped change is an orphan: the save goes through.
    later = DocumentTaskRepository(work_store, lambda: now + LEASE * 2)
    [saved] = await later.save_many([dataclasses.replace(a, title="A2")])
    assert (saved.title, (await later.get(a.id)).archived) == ("A2", False)


async def test_a_committed_family_change_reads_the_same_before_and_after_it_is_settled(
    work_store,
):
    repository = DocumentTaskRepository(work_store)
    parent, a, b = await family(repository)
    a, b = await repository.get(a.id), await repository.get(b.id)
    archived = [
        dataclasses.replace(t, archived_at=T0, archived_by="you")
        for t in (parent, a, b)
    ]
    # Two staged subtasks, then the parent's commit: stopped before either subtask is settled.
    with pytest.raises(Stopped):
        await stopping(work_store, 3).save_many(archived)

    staged = await shown(repository, parent.id)
    assert {mark for _, _, mark in staged.values()} == {True}
    assert await repository.sweep(7) == 2
    assert await shown(repository, parent.id) == staged
    assert all("staged" not in card.data for card in await work_store.all(CARDS))
