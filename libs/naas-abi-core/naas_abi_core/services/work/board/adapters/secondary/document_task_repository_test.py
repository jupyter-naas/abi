"""The task repository on the document service (SQLite and PostgreSQL): the contract, the documents it writes, and what
readers see of a family change stopped after each of its writes."""

import asyncio
import dataclasses
import threading
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from naas_abi_core.services.document.DocumentPort import (
    DocumentError,
    DocumentStorageError,
)
from naas_abi_core.services.document.DocumentPort import Put as PortPut
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.work.board.adapters.contracts.task_repository_contract import (
    TaskRepositoryContract,
)
from naas_abi_core.services.work.board.adapters.secondary import (
    document_task_repository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    AGENTS,
    BODIES,
    BODY_OVERHEAD,
    CARDS,
    LEASE,
    DocumentTaskRepository,
    _Bodies,
)
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    InvalidTask,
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


def one_at_a_time(documents, operations) -> list:
    """A batch written one document at a time through `documents`, as `WorkStore.write` writes past the limits of a
    batch: a refusal names its operation, and the operations before it stay written."""
    written: list = []
    for index, operation in enumerate(operations):
        try:
            if isinstance(operation, PortPut):
                written.append(
                    documents.put(
                        operation.collection,
                        operation.id,
                        operation.data,
                        if_version=operation.if_version,
                    )
                )
            else:
                documents.delete(
                    operation.collection, operation.id, if_version=operation.if_version
                )
                written.append(None)
        except DocumentError as refused:
            refused.index = index
            raise
    return written


class StopsAfter:
    """The document service of a process that stops after `writes` writes. A batch is all or none: the process stops
    before it when no write is left; else it commits, and the process stops before its reply when it took the last
    writes. With `one_at_a_time`, a batch is written one document at a time, each a write: the states between them
    are those of a write past the limits of a batch."""

    def __init__(self, documents, writes: int, one_at_a_time: bool = False) -> None:
        self._documents = documents
        self._left = writes
        self._one_at_a_time = one_at_a_time

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        return self._write(self._documents.put, *args, **kwargs)

    def delete(self, *args, **kwargs):
        return self._write(self._documents.delete, *args, **kwargs)

    def batch(self, partition, operations, **kwargs):
        if self._one_at_a_time:
            return one_at_a_time(self, operations)
        if self._left == 0:
            raise Stopped()
        documents = self._documents.batch(partition, operations, **kwargs)
        if self._left < len(operations):
            self._left = 0
            raise Stopped()
        self._left -= len(operations)
        return documents

    def _write(self, write, *args, **kwargs):
        if self._left == 0:
            raise Stopped()
        self._left -= 1
        return write(*args, **kwargs)


# How a stopped write is written: as one batch, or one document at a time (past the limits of a batch).
MODES = pytest.mark.parametrize(
    "one_at_a_time", [False, True], ids=["batch", "one at a time"]
)


def stopping(
    work_store: WorkStore, writes: int, clock=lambda: T0, one_at_a_time: bool = False
) -> DocumentTaskRepository:
    documents = StopsAfter(work_store.documents, writes, one_at_a_time)
    return DocumentTaskRepository(
        WorkStore(cast(DocumentService, documents)),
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


class SavesBeforeBodies(WorkStore):
    """The store as a reader sees it when another process saves a task between the reader's read of its card and its
    read of the body: `saves` runs before each of the first `times` reads of a body."""

    def __init__(self, store: WorkStore, saves, times: int) -> None:
        super().__init__(store.documents)
        self._saves, self._left = saves, times

    async def get(self, collection, document_id):
        if collection is BODIES and self._left > 0:
            self._left -= 1
            await self._saves()
        return await super().get(collection, document_id)


@pytest.mark.parametrize("saves", [1, 2])
async def test_a_read_during_a_change_of_the_body_gives_the_task(work_store, saves):
    writer = DocumentTaskRepository(work_store)
    task = await writer.add(7, "t", "first", (), "ready", 1.0, T0)
    descriptions = iter(["second", "third"])

    async def save() -> None:
        [current] = [t for t in await writer.of_project(7) if t.id == task.id]
        await writer.save_many(
            [dataclasses.replace(current, description=next(descriptions))]
        )

    reader = DocumentTaskRepository(SavesBeforeBodies(work_store, save, saves))

    read = await reader.get(task.id)

    assert read is not None
    assert read.description == ("second" if saves == 1 else "third")


class SavesBeforeAllBodies(WorkStore):
    """The store as a reader of a project sees it when another process saves a task between
    the reader's read of the cards and its read of the bodies: `saves` runs once, before it."""

    def __init__(self, store: WorkStore, saves) -> None:
        super().__init__(store.documents)
        self._saves, self._left = saves, 1

    async def all(self, collection, where=(), *args, **kwargs):
        if collection is BODIES and self._left > 0:
            self._left -= 1
            await self._saves()
        return await super().all(collection, where, *args, **kwargs)


async def _saving(writer: DocumentTaskRepository, task_id: int, description: str):
    async def save() -> None:
        current = await writer.get(task_id)
        assert current is not None
        await writer.save_many([dataclasses.replace(current, description=description)])

    return save


async def test_a_family_read_during_a_change_of_a_body_gives_each_task(work_store):
    """A named read of the board reads a task's family: a save between the card read and the
    body read does not leave the task out."""
    writer = DocumentTaskRepository(work_store)
    parent, a, b = await family(writer)

    for named in (parent.id, a.id):
        save = await _saving(writer, named, f"changed {named}")
        reader = DocumentTaskRepository(SavesBeforeBodies(work_store, save, 1))
        read = {t.id: t for t in await reader.of_family(named)}
        assert named in read
        assert read[named].description == f"changed {named}"
    assert {t.id for t in await writer.of_family(parent.id)} == {parent.id, a.id, b.id}


class CountsReads(WorkStore):
    """The store, with the kinds of documents that were read, in order."""

    def __init__(self, store: WorkStore) -> None:
        super().__init__(store.documents)
        self.read: list[str] = []

    async def get(self, collection, document_id):
        self.read.append(collection.name)
        return await super().get(collection, document_id)

    async def all(self, collection, where=(), *args, **kwargs):
        self.read.append(collection.name)
        return await super().all(collection, where, *args, **kwargs)


async def test_a_board_read_again_reads_its_cards_alone_and_the_new_bodies(work_store):
    writer = DocumentTaskRepository(work_store)
    tasks = [
        await writer.add(7, f"t{n}", "first", (), "ready", float(n), T0)
        for n in range(8)
    ]
    store = CountsReads(work_store)
    reader = DocumentTaskRepository(store)
    await reader.of_project(7)
    assert store.read == [CARDS.name, BODIES.name]  # one read of all the bodies

    store.read.clear()
    await reader.of_project(7)
    assert store.read == [CARDS.name]

    await (await _saving(writer, tasks[0].id, "second"))()
    store.read.clear()
    read = {t.id: t.description for t in await reader.of_project(7)}
    assert store.read == [CARDS.name, BODIES.name]  # one read of the one new body
    assert read == {t.id: "first" for t in tasks[1:]} | {tasks[0].id: "second"}


async def test_the_last_rank_of_a_column_reads_no_body(work_store):
    writer = DocumentTaskRepository(work_store)
    task = await writer.add(7, "t", "", (), "ready", 5.0, T0)
    store = CountsReads(work_store)
    reader = DocumentTaskRepository(store)

    assert await reader.last_rank(7, "ready") == 5.0
    assert await reader.last_rank(7, "ready", but=(task.id,)) is None
    assert store.read == [CARDS.name] * 2


async def test_the_workspaces_of_a_store_share_the_bodies_kept(work_store):
    store = CountsReads(work_store)
    one, other = DocumentTaskRepository(store), DocumentTaskRepository(store)
    await DocumentTaskRepository(work_store).add(7, "t", "d", (), "ready", 1.0, T0)

    await one.of_project(7)
    store.read.clear()
    [task] = await other.of_project(7)

    assert task.description == "d"
    assert store.read == [CARDS.name]


def test_the_bodies_kept_have_a_limit_and_the_oldest_used_goes_first():
    bodies = _Bodies(size=2 * (BODY_OVERHEAD + 10))
    for name in ("a", "b"):
        bodies.keep(name, {"description": "x" * 10})
    assert bodies.get("a") is not None

    bodies.keep("c", {"description": "x" * 10})

    assert bodies.get("b") is None
    assert bodies.get("a") is not None and bodies.get("c") is not None


@pytest.mark.parametrize("one_by_one", [0, 5])
async def test_a_project_read_during_a_change_of_a_body_gives_each_task(
    work_store, one_by_one, monkeypatch
):
    monkeypatch.setattr(document_task_repository, "READ_ONE_BY_ONE", one_by_one)
    writer = DocumentTaskRepository(work_store)
    first = await writer.add(7, "one", "first", (), "ready", 1.0, T0)
    other = await writer.add(7, "two", "first", (), "ready", 2.0, T0)
    save = await _saving(writer, first.id, "second")
    reader = DocumentTaskRepository(
        SavesBeforeBodies(work_store, save, 1)
        if one_by_one
        else SavesBeforeAllBodies(work_store, save)
    )

    read = {t.id: t for t in await reader.of_project(7)}

    assert set(read) == {first.id, other.id}
    assert read[first.id].description == "second"


async def test_a_read_finds_no_task_when_its_body_is_gone_and_its_card_did_not_change(
    work_store,
):
    repository = DocumentTaskRepository(work_store)
    task = await repository.add(7, "t", "first", (), "ready", 1.0, T0)
    card = work_store.documents.get(CARDS.name, str(task.id))
    work_store.documents.delete(BODIES.name, card.data["body"])

    assert await repository.get(task.id) is None


@MODES
@pytest.mark.parametrize("writes", range(3))
async def test_a_save_stopped_half_way_leaves_the_task_as_it_was_or_as_saved(
    work_store, writes, one_at_a_time
):
    repository = DocumentTaskRepository(work_store)
    task = await repository.add(7, "t", "first", (), "ready", 1.0, T0)

    with pytest.raises(Stopped):
        await stopping(work_store, writes, one_at_a_time=one_at_a_time).save_many(
            [dataclasses.replace(task, description="second", stage="review")]
        )

    seen = await repository.get(task.id)
    assert (seen.description, seen.stage) in [("first", "ready"), ("second", "review")]
    # The sweep removes the orphan body once the lease is over; the task reads the same after. The store stamps a
    # body with its own clock, so the lease runs from now, not from T0.
    await repository.sweep(7, datetime.now(UTC) + timedelta(days=1))
    assert (await repository.get(task.id)) == seen
    assert len(await work_store.all(BODIES)) == 1


async def test_a_reservation_left_by_a_stopped_add_is_taken_over_after_the_lease(
    work_store,
):
    agent = AgentLink("s1")
    with pytest.raises(Stopped):
        await stopping(work_store, 2).add(
            7, "t", "", (), "ready", 1.0, T0, agent
        )  # its number, its reservation
    now = datetime.now(UTC)

    # Within the lease, its task may still be writing its card: the agent is not taken.
    with pytest.raises(InvalidTask, match="being linked to task"):
        await DocumentTaskRepository(work_store, lambda: now).add(
            7, "u", "", (), "ready", 1.0, T0, agent
        )
    later = DocumentTaskRepository(work_store, lambda: now + LEASE * 2)
    task = await later.add(7, "u", "", (), "ready", 1.0, T0, agent)

    assert (await later.of_agent(agent)).id == task.id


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


@MODES
@pytest.mark.parametrize("writes", range(12))
async def test_a_reader_never_sees_half_a_split(work_store, writes, one_at_a_time):
    repository = DocumentTaskRepository(work_store)
    parent, a, b = await family(repository)
    before = await shown(repository, parent.id)

    try:
        added = await stopping(
            work_store, writes, one_at_a_time=one_at_a_time
        ).add_subtasks(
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


@MODES
@pytest.mark.parametrize("writes", range(10))
async def test_a_reader_never_sees_half_a_family_archived(
    work_store, writes, one_at_a_time
):
    repository = DocumentTaskRepository(work_store)
    parent, a, b = await family(repository)
    a, b = await repository.get(a.id), await repository.get(b.id)
    archived = [
        dataclasses.replace(t, archived_at=T0, archived_by="you", stage="done")
        for t in (parent, a, b)
    ]

    try:
        await stopping(work_store, writes, one_at_a_time=one_at_a_time).save_many(
            archived
        )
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
        # a's change is staged; the parent's commit never came (a write past the limits of a batch).
        await stopping(work_store, 1, lambda: now, one_at_a_time=True).save_many(
            archived
        )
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


class Paused(DocumentTaskRepository):
    """A writer that stops between its reservations and its card, until `go` is set."""

    def __init__(self, store, reserved, go) -> None:
        super().__init__(store)
        self._reserved, self._go = reserved, go

    async def _reserve(self, task, agents, saving=None):
        made = await super()._reserve(task, agents, saving)
        self._reserved.set()
        await self._go.wait()
        return made


async def test_two_writers_never_put_one_agent_on_two_tasks(work_store):
    agent = AgentLink("s1")
    reserved, go = asyncio.Event(), asyncio.Event()
    first = asyncio.ensure_future(
        Paused(work_store, reserved, go).add(7, "A", "", (), "ready", 1.0, T0, agent)
    )
    await reserved.wait()  # A holds the reservation; its card is not written

    with pytest.raises(InvalidTask, match="being linked to task"):
        await DocumentTaskRepository(work_store).add(
            7, "B", "", (), "ready", 2.0, T0, agent
        )
    go.set()
    a = await first

    repository = DocumentTaskRepository(work_store)
    assert [t.title for t in await repository.of_project(7) if agent in t.agents] == [
        "A"
    ]
    assert (await repository.of_agent(agent)).id == a.id


async def test_a_refused_save_undoes_only_its_own_reservation(work_store):
    repository = DocumentTaskRepository(work_store)
    agent = AgentLink("s1")
    task = await repository.add(7, "t", "", (), "ready", 1.0, T0)
    await repository.save_many(
        [dataclasses.replace(task, rank=2.0)]
    )  # `task` is stale now

    with pytest.raises(TaskChanged):
        await repository.save_many([dataclasses.replace(task, agents=(agent,))])
    other = await repository.add(7, "u", "", (), "ready", 2.0, T0, agent)

    assert (await repository.of_agent(agent)).id == other.id


async def test_a_family_change_keeps_an_earlier_committed_change_that_is_not_settled(
    work_store,
):
    repository = DocumentTaskRepository(work_store)
    parent, a, _ = await family(repository)
    parent, a = await repository.get(parent.id), await repository.get(a.id)
    # Change 1 renames A: staged, then committed on the parent, then stopped before A is settled.
    with pytest.raises(Stopped):
        await stopping(work_store, 2).save_many(
            [
                dataclasses.replace(parent, title="Big job 2"),
                dataclasses.replace(a, title="A2"),
            ]
        )
    assert (await repository.get(a.id)).title == "A2"
    parent, a = await repository.get(parent.id), await repository.get(a.id)
    # Change 2 archives A: staged from change 1's state, then stopped before its commit (a write past the limits of
    # a batch).
    with pytest.raises(Stopped):
        await stopping(work_store, 1, one_at_a_time=True).save_many(
            [parent, dataclasses.replace(a, archived_at=T0, archived_by="you")]
        )

    seen = await repository.get(a.id)
    assert (seen.title, seen.archived) == ("A2", False)
    # Change 2 is an orphan once the lease is over: the sweep drops it, and change 1 stays.
    await repository.sweep(7, datetime.now(UTC) + LEASE * 2)
    seen = await repository.get(a.id)
    assert (seen.title, seen.archived) == ("A2", False)


class SavedMeanwhile:
    """A document service where a subtask is saved from its committed state just after its parent's commit."""

    def __init__(self, documents, parent_id: int, subtask_id: int) -> None:
        self._documents = documents
        self._parent, self._subtask = str(parent_id), str(subtask_id)
        self.done = False

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, collection, document_id, data, if_version=None):
        stored = self._documents.put(
            collection, document_id, data, if_version=if_version
        )
        self._after(collection, document_id, data)
        return stored

    def batch(self, partition, operations, **kwargs):
        documents = self._documents.batch(partition, operations, **kwargs)
        for operation in operations:
            if isinstance(operation, PortPut):
                self._after(operation.collection, operation.id, operation.data)
        return documents

    def _after(self, collection, document_id, data) -> None:
        if (
            collection == CARDS.name
            and document_id == self._parent
            and not self.done
            and "family_ops" in data
        ):
            self.done = True
            card = self._documents.get(CARDS.name, self._subtask)
            state = {k: v for k, v in card.data["staged"]["state"].items()}
            state.update(
                project=card.data["project"],
                _partition=card.data["_partition"],
                _schema=card.data["_schema"],
            )
            self._documents.put(
                CARDS.name, self._subtask, state, if_version=card.version
            )


async def test_a_committed_family_change_is_done_even_when_a_subtask_is_saved_before_it_is_settled(
    work_store,
):
    repository = DocumentTaskRepository(work_store)
    parent, a, _ = await family(repository)
    a = await repository.get(a.id)
    meanwhile = SavedMeanwhile(work_store.documents, parent.id, a.id)
    writer = DocumentTaskRepository(WorkStore(cast(DocumentService, meanwhile)))
    agent = AgentLink("s9")

    saved = await writer.save_many(
        [
            dataclasses.replace(parent, title="Big job 2", agents=(agent,)),
            dataclasses.replace(a, title="A2"),
        ]
    )

    assert meanwhile.done
    assert [t.title for t in saved] == ["Big job 2", "A2"]
    assert (await repository.get(a.id)).title == "A2"
    assert (await repository.of_agent(agent)).id == parent.id  # its reservation stays


class ParentCommit:
    """A document service where the write of a parent's card with a family op fails with no answer: `after` the
    commit landed (a lost reply), or `before` it; or, with `hold`, waits in its thread until `release` is set."""

    def __init__(self, documents, parent_id: int, when: str) -> None:
        self._documents = documents
        self._parent = str(parent_id)
        self._when = when
        self.entered, self.release = threading.Event(), threading.Event()

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, collection, document_id, data, if_version=None):
        return self._write(
            self._commit(collection, document_id, data),
            lambda: self._documents.put(
                collection, document_id, data, if_version=if_version
            ),
        )

    def batch(self, partition, operations, **kwargs):
        """A batch with the commit fails as a whole: before it is written, or after (all of it)."""
        commit = any(
            isinstance(o, PortPut) and self._commit(o.collection, o.id, o.data)
            for o in operations
        )
        return self._write(
            commit, lambda: self._documents.batch(partition, operations, **kwargs)
        )

    def _commit(self, collection, document_id, data) -> bool:
        return bool(
            collection == CARDS.name
            and document_id == self._parent
            and data.get("family_ops")
        )

    def _write(self, commit: bool, write):
        if not commit or self._when == "done":
            return write()
        if self._when == "before":
            raise DocumentStorageError("the connection dropped")
        if self._when == "hold":
            self.entered.set()
            self.release.wait(10)
            self._when = "done"
            return write()
        write()
        raise DocumentStorageError("the reply of the commit was lost")


async def family_with_agent(work_store, when: str):
    repository = DocumentTaskRepository(work_store)
    parent, a, _ = await family(repository)
    a = await repository.get(a.id)
    assert a is not None
    failing = ParentCommit(work_store.documents, parent.id, when)
    writer = DocumentTaskRepository(WorkStore(cast(DocumentService, failing)))
    change = [
        dataclasses.replace(parent, agents=(AgentLink("s1"),)),
        dataclasses.replace(a, title="A2"),
    ]
    return repository, parent, failing, writer, change


async def test_a_family_change_committed_with_its_reply_lost_keeps_its_reservations(
    work_store,
):
    repository, parent, _, writer, change = await family_with_agent(work_store, "after")

    with pytest.raises(DocumentStorageError):
        await writer.save_many(change)

    assert AgentLink("s1") in (await repository.get(parent.id)).agents  # committed
    assert (await repository.of_agent(AgentLink("s1"))).id == parent.id
    with pytest.raises(InvalidTask, match="already works on task"):
        await repository.add(7, "other", "", (), "ready", 9.0, T0, AgentLink("s1"))


async def test_a_family_change_whose_caller_is_cancelled_during_its_commit_keeps_its_reservations(
    work_store,
):
    repository, parent, failing, writer, change = await family_with_agent(
        work_store, "hold"
    )
    saving = asyncio.ensure_future(writer.save_many(change))
    while not failing.entered.is_set():
        await asyncio.sleep(0.01)

    saving.cancel()
    await asyncio.sleep(
        0.05
    )  # the coroutine is cancelled; the write still runs in its thread
    failing.release.set()
    with pytest.raises(asyncio.CancelledError):
        await saving

    assert AgentLink("s1") in (await repository.get(parent.id)).agents
    with pytest.raises(InvalidTask, match="already works on task"):
        await repository.add(7, "other", "", (), "ready", 9.0, T0, AgentLink("s1"))


async def test_a_family_change_that_failed_before_its_commit_frees_its_reservations(
    work_store,
):
    repository, parent, _, writer, change = await family_with_agent(
        work_store, "before"
    )

    with pytest.raises(DocumentStorageError):
        await writer.save_many(change)

    assert (await repository.get(parent.id)).agents == ()
    other = await repository.add(7, "other", "", (), "ready", 9.0, T0, AgentLink("s1"))
    assert (await repository.of_agent(AgentLink("s1"))).id == other.id


async def test_an_agent_joins_a_task_of_another_project_once_its_first_task_frees_it(
    work_store,
):
    """A reservation lives in its task's project: the next one, in another project, is a create there after the delete
    of the first. While the first is there, the create in the other partition is refused."""
    repository = DocumentTaskRepository(work_store)
    agent = AgentLink("s1")
    first = await repository.add(7, "a", "", (), "ready", 1.0, T0, agent)

    with pytest.raises(InvalidTask, match=f"already works on task #{first.id}"):
        await repository.add(8, "b", "", (), "ready", 1.0, T0, agent)
    await repository.save_many([dataclasses.replace(first, agents=(), stays={})])
    other = await repository.add(8, "b", "", (), "ready", 2.0, T0, agent)

    assert (await repository.of_agent(agent)).id == other.id
    assert work_store.documents.get(AGENTS.name, "s1").data["_partition"] == "project:8"


async def test_a_reservation_a_stopped_add_left_in_one_project_is_taken_over_by_another(
    work_store,
):
    agent = AgentLink("s1")
    with pytest.raises(Stopped):
        await stopping(work_store, 2).add(
            7, "t", "", (), "ready", 1.0, T0, agent
        )  # its number, its reservation
    now = datetime.now(UTC)

    with pytest.raises(InvalidTask, match="being linked to task"):
        await DocumentTaskRepository(work_store, lambda: now).add(
            8, "u", "", (), "ready", 1.0, T0, agent
        )
    later = DocumentTaskRepository(work_store, lambda: now + LEASE * 2)
    task = await later.add(8, "u", "", (), "ready", 1.0, T0, agent)

    assert (await later.of_agent(agent)).id == task.id
    assert work_store.documents.get(AGENTS.name, "s1").data["_partition"] == "project:8"
