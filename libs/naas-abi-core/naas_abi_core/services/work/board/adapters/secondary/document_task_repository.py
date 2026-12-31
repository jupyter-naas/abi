"""The board's tasks, in the work service's documents.

A task is three kinds of documents, all in its project's partition:

- `task_cards`, id `<task id>`: what the board shows (its stage, rank, title, agents, `stage_ops`, ...), about 1 KB. Its
  version is the task's version: every save of the task writes its card, by CAS.
- `task_bodies`, id `<task id>:<nonce>`: the rest (description, summary, choices, `after`, edge counts, votes, stays).
  A body is never changed: a save that changes it writes a new body first, then the card naming it, then deletes the
  old one. So a reader never sees a card with half a body, and a save that loses its CAS leaves an orphan body only.
  And so a repository keeps the bodies it read (`_Bodies`): a board read again reads its cards alone.
- `task_agents`, id `<agent session id>`: the task each agent works on, written before the card that names the agent,
  and deleted after the card that drops it. A reservation counts only while its task's card names the agent: one left
  by a stopped write is taken over.

Task ids come from the platform's counter `tasks`, so a task id is unique on the platform.

**A family change** (a split, a family archived or unarchived together, a retarget of a family) is one op: each
subtask's card first gets the change `staged` (its new state, the op and the parent's version), then the parent's card
takes the op into `family_ops` by CAS: the commit. Then each subtask's card is settled. A reader shows a staged state
only once the op is in its parent's `family_ops`: before, the subtask as it was (a new one not at all); a staged change
whose parent moved past its version without it is an orphan. A save refuses a subtask whose family is being changed by
another writer, until `LEASE` has passed.

`sweep` settles what a stopped write left: committed changes, orphan cards and bodies, stale reservations.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4
from weakref import WeakKeyDictionary

from naas_abi_core.services.document.DocumentPort import (
    DocumentStorageError,
    FieldSpec,
    UniqueViolation,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.board.domain.models import (
    AgentChoice,
    AgentLink,
    AgentStay,
    InvalidTask,
    SubtaskDraft,
    Task,
    TaskChanged,
    TaskExists,
    TaskNotFound,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Partition,
    Put,
    Stored,
    WorkStore,
    Write,
)
from naas_abi_core.services.work.store.ops import (
    STAGE_OPS_KEPT,
    kept_stage_ops,
    new_op_id,
    stage_op,
)

# `idempotency_key`, and `schedule_id` with `scheduled_for`, are unique in a project only (the partition): `_made`
# finds them in any project first, but two creates with one key at the same time in two projects can both go through
# (for a schedule, two fires of one due time on the two sides of a move to another project).
CARDS = Collection(
    "task_cards",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="parent_id", type="int", indexed=True),
        FieldSpec(name="stage", type="string"),
        FieldSpec(name="schedule_id", type="int"),
        FieldSpec(name="scheduled_for", type="datetime"),
        FieldSpec(name="idempotency_key", type="string", unique=True),
    ),
    unique_together=(("schedule_id", "scheduled_for"),),
)
BODIES = Collection(
    "task_bodies", "project", (FieldSpec(name="task", type="int", indexed=True),)
)
AGENTS = Collection(
    "task_agents", "project", (FieldSpec(name="task", type="int", indexed=True),)
)
COUNTER = "tasks"
# How long a family change may stay staged before it counts as stopped, and an orphan body or reservation may wait for
# the write that made it: longer than a statement.
LEASE = timedelta(seconds=60)
FAMILY_OPS_KEPT = STAGE_OPS_KEPT
SETTLE_ATTEMPTS = 10
# The characters of bodies kept for one store, by all its repositories together, and what one body counts for besides its texts.
BODIES_KEPT = 16_000_000
BODY_OVERHEAD = 1_000
# The bodies missing for a project's tasks that are read one by one: more are one read of the project's.
READ_ONE_BY_ONE = 5

CARD_FIELDS = (
    "title",
    "stage",
    "rank",
    "created_at",
    "updated_at",
    "stage_since",
    "in_progress_since",
    "started_at",
    "send_backs",
    "landing_refusals",
    "archived_at",
    "archived_by",
    "parent_id",
    "parallel",
    "target",
    "base",
    "base_remote",
    "family_branch",
    "new_branch",
    "new_from",
    "made_from",
    "lands",
    "landed",
    "workflow_id",
    "disputed",
    "merged_pull",
    "merged_pull_in",
    "schedule_id",
    "scheduled_for",
    "from_task_id",
    "owner_id",
    "idempotency_key",
)
BODY_FIELDS = ("description", "summary", "summary_by", "summary_at")


def card_data(
    task: Task, body: str, stage_ops: Sequence[str], family_ops: Sequence[str]
) -> dict[str, Value]:
    """The card of `task`, naming its body `body`."""
    data: dict[str, Value] = {name: getattr(task, name) for name in CARD_FIELDS}
    data.update(
        task=task.id,
        agents=[agent.session_id for agent in task.agents],
        stage_ops=list(stage_ops),
        edits=dict(task.edits),
        body=body,
        family_ops=list(family_ops),
    )
    return data


def body_data(task: Task) -> dict[str, Value]:
    data: dict[str, Value] = {name: getattr(task, name) for name in BODY_FIELDS}
    data.update(
        task=task.id,
        links=list(task.links),
        choices={
            agent: {"provider": c.provider, "model": c.model, "effort": c.effort}
            for agent, c in task.choices.items()
        },
        after=list(task.after),
        stays=[
            [agent.session_id, stay.stage, stay.since, stay.by_hand, stay.agent]
            for agent, stay in task.stays.items()
        ],
        edge_counts=[
            [source, target, n] for (source, target), n in task.edge_counts.items()
        ],
        votes=dict(task.votes),
    )
    return data


def task_of(
    card: Mapping[str, Any], body: Mapping[str, Any], project_id: int, version: int
) -> Task:
    """The task a card in effect and its body hold."""
    return Task(
        id=card["task"],
        project_id=project_id,
        title=card["title"],
        description=body["description"],
        links=tuple(body["links"]),
        stage=card["stage"],
        rank=float(card["rank"]),
        agents=tuple(AgentLink(agent) for agent in card["agents"]),
        created_at=card["created_at"],
        updated_at=card["updated_at"],
        choices={
            agent: AgentChoice(c["provider"], c["model"], c["effort"])
            for agent, c in body["choices"].items()
        },
        stage_since=card["stage_since"],
        in_progress_since=card["in_progress_since"],
        started_at=card["started_at"],
        send_backs=card["send_backs"],
        landing_refusals=card["landing_refusals"],
        archived_at=card["archived_at"],
        archived_by=card["archived_by"],
        parent_id=card["parent_id"],
        after=tuple(body["after"]),
        parallel=card["parallel"],
        stays={
            AgentLink(agent): AgentStay(stage, since, by_hand, as_agent)
            for agent, stage, since, by_hand, as_agent in body["stays"]
        },
        target=card["target"],
        base=card["base"],
        base_remote=card["base_remote"],
        family_branch=card["family_branch"],
        new_branch=card["new_branch"],
        new_from=card["new_from"],
        made_from=card["made_from"],
        lands=card["lands"],
        landed=card["landed"],
        workflow_id=card["workflow_id"],
        edge_counts={(source, target): n for source, target, n in body["edge_counts"]},
        votes=body["votes"],
        disputed=card["disputed"],
        merged_pull=card["merged_pull"],
        merged_pull_in=card["merged_pull_in"],
        summary=body["summary"],
        summary_by=body["summary_by"],
        summary_at=body["summary_at"],
        schedule_id=card["schedule_id"],
        scheduled_for=card["scheduled_for"],
        from_task_id=card["from_task_id"],
        owner_id=card["owner_id"],
        idempotency_key=card["idempotency_key"],
        version=version,
        stage_ops=tuple(card["stage_ops"]),
        edits=card["edits"],
    )


@dataclasses.dataclass(frozen=True)
class _Reservation:
    """A reservation this writer made: undone only while it is still this one (its nonce)."""

    agent: AgentLink
    version: int
    nonce: str


@dataclasses.dataclass(frozen=True)
class _Read:
    """A card as stored, and what a reader sees of it: `effect` is its state in effect (None: hidden), `staged` says
    whether a change of its family is under way (`in_flight`) or done but not settled (`committed`)."""

    card: Stored
    effect: dict[str, Any] | None
    in_flight: bool = False
    committed: bool = False


# The reads of a card and its body that `get` makes, at most, while saves change the body between the two.
_READS = 3


class _Bodies:
    """The bodies read last, by id, at most `size` characters of them. A body is never changed: one kept is right as
    long as a card names it."""

    def __init__(self, size: int = BODIES_KEPT) -> None:
        self._size = size
        self._used = 0
        self._kept: OrderedDict[str, tuple[Mapping[str, Any], int]] = OrderedDict()

    def get(self, body: str) -> Mapping[str, Any] | None:
        if (kept := self._kept.get(body)) is None:
            return None
        self._kept.move_to_end(body)
        return kept[0]

    def keep(self, body: str, data: Mapping[str, Any]) -> None:
        if body in self._kept:
            return
        size = BODY_OVERHEAD + sum(len(v) for v in data.values() if isinstance(v, str))
        self._kept[body] = (data, size)
        self._used += size
        while self._used > self._size:
            _, (_, freed) = self._kept.popitem(last=False)
            self._used -= freed


# One for each store, which all the workspaces of a host share: a repository is made for each workspace.
_BODIES: WeakKeyDictionary[WorkStore, _Bodies] = WeakKeyDictionary()


class DocumentTaskRepository:
    """TaskRepository on the work service's documents (see the module's docstring)."""

    def __init__(
        self,
        store: WorkStore,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._clock = clock
        self._bodies = _BODIES.setdefault(store, _Bodies())

    # Reads

    async def get(self, task_id: int) -> Task | None:
        read = await self._read(task_id)
        for _ in range(_READS):
            if read is None or read.effect is None:
                return None
            task = await self._task(read)
            if task is not None:
                return task
            # A save between the two reads wrote a new body and deleted the one this card names: read the card again.
            self._store.look_again()
            again = await self._read(task_id)
            if again is None or again.card.version == read.card.version:
                return None
            read = again
        return None

    async def of_agent(self, agent: AgentLink) -> Task | None:
        reservation = await self._store.get(AGENTS, agent.session_id)
        if reservation is None:
            return None
        task = await self.get(reservation.data["task"])
        return task if task is not None and agent in task.agents else None

    async def of_project(self, project_id: int) -> list[Task]:
        cards = await self._store.all(CARDS, [("project", "eq", project_id)])
        by_id = {card.data["task"]: card for card in cards}
        reads = [
            (card, self._resolve(card, by_id.get(card.data.get("parent_id") or -1)))
            for card in sorted(cards, key=lambda card: card.data["task"])
        ]
        bodies = await self._bodies_of(
            project_id, [read.effect["body"] for _, read in reads if read.effect]
        )
        tasks = []
        for card, read in reads:
            if read.effect is None:
                continue
            if read.effect["body"] not in bodies:
                # A save between the two reads replaced the body: read the task again, as `get` does.
                self._store.look_again()
                again = await self.get(card.data["task"])
                if again is not None:
                    tasks.append(again)
                continue
            tasks.append(
                task_of(
                    read.effect, bodies[read.effect["body"]], project_id, card.version
                )
            )
        return tasks

    async def _bodies_of(
        self, project_id: int, named: Sequence[str]
    ) -> dict[str, Mapping[str, Any]]:
        """The bodies of the project that these cards name, those that still exist: the ones kept, and the others read,
        a few one by one, more in one read of the project's."""
        found = {
            body: data for body in named if (data := self._bodies.get(body)) is not None
        }
        missing = [body for body in named if body not in found]
        if len(missing) > READ_ONE_BY_ONE:
            for stored in await self._store.all(
                BODIES, [("project", "eq", project_id)]
            ):
                found[stored.id] = stored.data
        else:
            for body in missing:
                if (data := await self._body(body)) is not None:
                    found[body] = data
        for body in missing:
            if body in found:
                self._bodies.keep(body, found[body])
        return found

    async def _body(self, body: str) -> Mapping[str, Any] | None:
        if (data := self._bodies.get(body)) is not None:
            return data
        if (stored := await self._store.get(BODIES, body)) is None:
            return None
        self._bodies.keep(body, stored.data)
        return stored.data

    async def last_rank(
        self, project_id: int, stage: str, but: Sequence[int] = ()
    ) -> float | None:
        # The column's cards alone, no task's text: a card counts in the column it is saved in, also while a change of
        # its family is on its way to another.
        cards = await self._store.all(
            CARDS, [("project", "eq", project_id), ("stage", "eq", stage)]
        )
        ranks = []
        for card in cards:
            effect = (await self._settled(card)).effect
            if (
                effect is not None
                and effect["stage"] == stage
                and effect["archived_at"] is None
                and effect["task"] not in but
            ):
                ranks.append(float(effect["rank"]))
        return max(ranks, default=None)

    async def of_family(self, task_id: int) -> list[Task]:
        # The card of the task, then its subtasks' by `parent_id` (indexed): never the rest of its project.
        first = await self._read(task_id)
        if first is None:
            return []
        card = first.card
        children = await self._store.all(CARDS, [("parent_id", "eq", task_id)])
        reads = [first, *(self._resolve(child, card) for child in children)]
        tasks = []
        for read in sorted(reads, key=lambda r: r.card.data["task"]):
            if read.effect is None:
                continue
            task = await self._task(read)
            if task is None:
                # A save between the two reads replaced the body: read the task again, as `get` does.
                self._store.look_again()
                task = await self.get(read.card.data["task"])
            if task is not None:
                tasks.append(task)
        return tasks

    async def with_key(self, idempotency_key: str) -> Task | None:
        return await self._made(idempotency_key, None, None)

    async def made_by(self, schedule_id: int, scheduled_for: datetime) -> Task | None:
        found = await self._store.all(
            CARDS,
            [
                ("schedule_id", "eq", schedule_id),
                ("scheduled_for", "eq", scheduled_for),
            ],
        )
        for card in found:
            if (task := await self.get(card.data["task"])) is not None:
                return task
        return None

    # Writes

    async def add(
        self,
        project_id: int,
        title: str,
        description: str,
        links: tuple[str, ...],
        stage: str,
        rank: float,
        now: datetime,
        agent: AgentLink | None = None,
        choices: Mapping[str, AgentChoice] | None = None,
        *,
        target: str | None = None,
        lands: bool = True,
        workflow_id: int | None = None,
        new_branch: bool = False,
        new_from: str | None = None,
        schedule_id: int | None = None,
        scheduled_for: datetime | None = None,
        from_task_id: int | None = None,
        owner_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Task:
        if (
            made := await self._made(idempotency_key, schedule_id, scheduled_for)
        ) is not None:
            raise TaskExists(made)
        task_id = await self._store.next_number(Partition.platform(), COUNTER)
        agents, stays = (
            ((agent,), {agent: AgentStay(stage, now, by_hand=True)})
            if agent
            else ((), {})
        )
        task = Task(
            task_id,
            project_id,
            title,
            description,
            links,
            stage,
            rank,
            agents,
            now,
            now,
            choices=choices or {},
            stage_since=now,
            stays=stays,
            target=target,
            new_branch=new_branch,
            new_from=new_from,
            lands=lands,
            workflow_id=workflow_id,
            schedule_id=schedule_id,
            scheduled_for=scheduled_for,
            from_task_id=from_task_id,
            owner_id=owner_id,
            idempotency_key=idempotency_key,
        )
        partition = Partition.project(project_id)
        reserved = await self._reserve(task, list(task.agents))
        body = _body_id(task_id)
        try:
            # Its body, then its card: a reader ignores a body without a card.
            _, version = await self._store.write(
                [
                    Put(BODIES, body, partition, body_data(task), if_version=0),
                    Put(
                        CARDS,
                        str(task_id),
                        partition,
                        card_data(task, body, (), ()),
                        if_version=0,
                    ),
                ]
            )
        except UniqueViolation:
            await self._store.delete(BODIES, body)
            await self._release(reserved)
            if (
                made := await self._made(idempotency_key, schedule_id, scheduled_for)
            ) is not None:
                raise TaskExists(made) from None
            raise
        assert version is not None
        return dataclasses.replace(task, version=version)

    async def add_subtasks(
        self,
        parent: Task,
        drafts: Sequence[SubtaskDraft],
        stage: str,
        ranks: Sequence[float],
        now: datetime,
        replacing: Sequence[int] = (),
        workflow_id: int | None = None,
        owner_id: str | None = None,
    ) -> list[Task]:
        gone = set(replacing)
        for draft in drafts:
            for other in draft.after:
                if other in gone or await self.get(other) is None:
                    raise TaskNotFound(other)
        ids = [
            await self._store.next_number(Partition.platform(), COUNTER) for _ in drafts
        ]
        added = [
            Task(
                task_id,
                parent.project_id,
                draft.title,
                draft.description,
                (),
                stage,
                rank,
                (),
                now,
                now,
                stage_since=now,
                parent_id=parent.id,
                after=tuple(
                    sorted(
                        {
                            *draft.after,
                            *(ids[position] for position in draft.after_drafts),
                        }
                    )
                ),
                workflow_id=workflow_id,
                owner_id=owner_id,
                idempotency_key=draft.idempotency_key,
            )
            for task_id, draft, rank in zip(ids, drafts, ranks, strict=True)
        ]
        # The kept siblings that came after a replaced one lose that link, in the same change.
        siblings = [
            t
            for t in await self.of_project(parent.project_id)
            if t.parent_id == parent.id and t.id not in gone and gone & set(t.after)
        ]
        changed = [
            dataclasses.replace(t, after=tuple(i for i in t.after if i not in gone))
            for t in siblings
        ]
        versions = await self._family_write(
            parent.id, parent.project_id, added, changed, sorted(gone), None
        )
        return [dataclasses.replace(task, version=versions[task.id]) for task in added]

    async def save_many(
        self, tasks: Sequence[Task], op: str | None = None
    ) -> list[Task]:
        if not tasks:
            return []
        reads = {}
        for task in tasks:
            read = await self._read(task.id)
            if read is None or read.effect is None:
                raise TaskNotFound(task.id)
            self._check_fresh(task, read)
            reads[task.id] = read
        ids = {task.id for task in tasks}
        parents = [
            t
            for t in tasks
            if t.parent_id is None and any(o.parent_id == t.id for o in tasks)
        ]
        if len(parents) == 1 and all(
            t.id == parents[0].id or t.parent_id == parents[0].id for t in tasks
        ):
            parent = parents[0]
            children = [t for t in tasks if t.id != parent.id]
            versions = await self._family_write(
                parent.id, parent.project_id, [], children, [], op, parent, reads
            )
            return [self._saved(t, reads[t.id], op, versions[t.id]) for t in tasks]
        # Tasks of no one family: each alone, in order, all checked first.
        saved = []
        for task in tasks:
            saved.append(await self._save_one(task, reads[task.id], op, ids))
        return saved

    async def delete(self, task_id: int) -> None:
        await self.delete_many([task_id])

    async def delete_many(self, task_ids: Sequence[int]) -> None:
        reads = [(task_id, await self._read(task_id)) for task_id in task_ids]
        found = [(task_id, read) for task_id, read in reads if read is not None]
        # Subtasks before their parent: a reader sees a family shrink, never subtasks without their parent.
        found.sort(key=lambda pair: pair[1].card.data.get("parent_id") is None)
        gone = {task_id for task_id, _ in found}
        projects = set()
        for task_id, read in found:
            card = read.card.data
            projects.add(card["project"])
            bodies = {card["body"]}
            if (state := (card.get("staged") or {}).get("state")) is not None:
                bodies.add(state["body"])
            partition = read.card.partition
            writes: list[Write] = [Delete(CARDS, str(task_id), partition)]
            writes += [Delete(BODIES, body, partition) for body in sorted(bodies)]
            await self._store.write(writes)
            await self._free(task_id, set(card["agents"]))
        # The tasks that came after them don't any more.
        for project_id in projects:
            for task in await self.of_project(project_id):
                if gone & set(task.after):
                    await self._settle_after(task.id, gone)

    # The sweep rule

    async def sweep(self, project_id: int, now: datetime | None = None) -> int:
        """Settles what stopped writes left in the project: family changes done but not settled are settled, orphan
        family changes are dropped, orphan cards of new subtasks are deleted, and bodies and reservations no card names
        are deleted once older than `LEASE`. How many documents it changed."""
        now = now or self._clock()
        changed = 0
        cards = await self._store.all(CARDS, [("project", "eq", project_id)])
        by_id = {card.data["task"]: card for card in cards}
        named = set()
        for card in cards:
            read = self._resolve(card, by_id.get(card.data.get("parent_id") or -1))
            staged = card.data.get("staged")
            named.add(card.data["body"])
            if staged and staged.get("state"):
                named.add(staged["state"]["body"])
            if staged is None:
                continue
            stopped = now - staged["at"] > LEASE
            if read.committed:
                changed += await self._settle(card.data["task"], staged["op"])
            elif not read.in_flight or stopped:
                changed += await self._drop_staged(card)
        for body in await self._store.all(BODIES, [("project", "eq", project_id)]):
            if body.id not in named and now - body.updated_at > LEASE:
                await self._store.delete(BODIES, body.id, if_version=body.version)
                changed += 1
        for reservation in await self._store.all(
            AGENTS, [("project", "eq", project_id)]
        ):
            task = await self.get(reservation.data["task"])
            if (
                task is None or AgentLink(reservation.id) not in task.agents
            ) and now - reservation.updated_at > LEASE:
                await self._store.delete(
                    AGENTS, reservation.id, if_version=reservation.version
                )
                changed += 1
        return changed

    # Inside

    async def _read(self, task_id: int) -> _Read | None:
        card = await self._store.get(CARDS, str(task_id))
        return await self._settled(card) if card is not None else None

    async def _settled(self, card: Stored) -> _Read:
        """The card by the rule for readers, its parent's read when a family change is staged on it."""
        parent = None
        if card.data.get("staged") and card.data.get("parent_id") is not None:
            parent = await self._store.get(CARDS, str(card.data["parent_id"]))
        return self._resolve(card, parent)

    def _resolve(self, card: Stored, parent: Stored | None) -> _Read:
        """The rule for readers of a family change (see the module's docstring)."""
        staged = card.data.get("staged")
        current = None if card.data.get("pending") else _current(card.data)
        if not staged:
            return _Read(card, current)
        if parent is not None and staged["op"] in parent.data.get("family_ops", []):
            state = staged["state"]
            return _Read(
                card,
                None if state is None else {**state, "task": card.data["task"]},
                committed=True,
            )
        in_flight = parent is not None and parent.version <= staged["parent_version"]
        return _Read(card, current, in_flight=in_flight)

    async def _task(self, read: _Read) -> Task | None:
        assert read.effect is not None
        body = await self._body(read.effect["body"])
        if body is None:
            return None
        return task_of(read.effect, body, read.card.data["project"], read.card.version)

    def _check_fresh(self, task: Task, read: _Read) -> None:
        if read.in_flight and self._clock() - read.card.data["staged"]["at"] <= LEASE:
            raise TaskChanged(
                f"#{task.id}'s family is being changed right now: try again in a moment."
            )
        if task.version and task.version != read.card.version:
            effect = read.effect or {}
            won = next(
                (
                    entry
                    for entry in effect.get("stage_ops", ())
                    if entry not in task.stage_ops
                ),
                None,
            )
            raise TaskChanged(
                f"#{task.id} changed since it was read: read it again.", won
            )

    def _saved(self, task: Task, read: _Read, op: str | None, version: int) -> Task:
        effect = read.effect or {}
        stage_ops = tuple(effect.get("stage_ops", ()))
        if op is not None:
            stage_ops, _ = kept_stage_ops(
                stage_ops, stage_op(op, task.version or read.card.version)
            )
        return dataclasses.replace(task, version=version, stage_ops=stage_ops)

    async def _save_one(
        self, task: Task, read: _Read, op: str | None, saving: set[int]
    ) -> Task:
        """One task, by CAS on the card it was read at: its new body first when it changed, then its card, then its old
        body and the reservations of the agents it dropped."""
        effect = read.effect or {}
        stored_agents = set(effect.get("agents", ()))
        reserved = await self._reserve(
            task, [a for a in task.agents if a.session_id not in stored_agents], saving
        )
        body, new_body = await self._body_for(task, effect)
        stage_ops = tuple(effect.get("stage_ops", ()))
        if op is not None:
            stage_ops, _ = kept_stage_ops(
                stage_ops, stage_op(op, task.version or read.card.version)
            )
        partition = Partition.project(task.project_id)
        card = card_data(task, body, stage_ops, read.card.data.get("family_ops", ()))
        writes: list[Write] = []
        if new_body:
            writes.append(Put(BODIES, body, partition, body_data(task), if_version=0))
        writes.append(
            Put(CARDS, str(task.id), partition, card, if_version=read.card.version)
        )
        if new_body:
            writes.append(Delete(BODIES, effect["body"], partition))
        freed = stored_agents - {a.session_id for a in task.agents}
        try:
            versions = await self._store.write(writes)
        except VersionConflict:
            await self._release(reserved)
            again = await self._read(task.id)
            won = None
            if again is not None and again.effect is not None:
                won = next(
                    (e for e in again.effect["stage_ops"] if e not in stage_ops), None
                )
            raise TaskChanged(
                f"#{task.id} changed since it was read: read it again.", won
            ) from None
        await self._free(task.id, freed)
        version = versions[1 if new_body else 0]
        assert version is not None
        return dataclasses.replace(task, version=version, stage_ops=stage_ops)

    async def _body_for(
        self, task: Task, effect: Mapping[str, Any]
    ) -> tuple[str, bool]:
        """The body the task's card names: the stored one when the task's body is the same, else a new one."""
        stored = await self._body(effect["body"]) if effect.get("body") else None
        if stored is not None and _same_body(stored, body_data(task)):
            return effect["body"], False
        return _body_id(task.id), True

    async def _family_write(
        self,
        parent_id: int,
        project_id: int,
        added: Sequence[Task],
        changed: Sequence[Task],
        deleted: Sequence[int],
        op: str | None,
        parent_task: Task | None = None,
        reads: Mapping[int, _Read] | None = None,
    ) -> dict[int, int]:
        """One family change: each subtask's change staged, then the parent's card takes the family op (the commit,
        with the parent's own change when it is saved too), then each subtask settled. The version of each task saved.

        Staging and the commit are one multi-document write, so one batch when they fit one: a conflict there fails
        the change and writes nothing. Past the limits of a batch they go one document at a time, and what a failed
        change staged is an orphan. After the commit the change is done: each subtask is settled and each old body and
        reservation cleaned on its own, and a conflict there (a subtask saved meanwhile from its committed state) is
        left to the sweep. A subtask whose earlier family change is committed but not settled is staged from that
        change's state."""
        family_op = new_op_id()
        partition = Partition.project(project_id)
        reads = dict(reads or {})
        parent_read = reads.get(parent_id) or await self._read(parent_id)
        if parent_read is None or parent_read.effect is None:
            raise TaskNotFound(parent_id)
        parent_version = parent_read.card.version
        at = self._clock()
        staging: list[Write] = []
        settling: list[tuple[int, Write]] = []  # with the task each settles
        old_bodies: list[str] = []
        freed: list[tuple[int, set[str]]] = []
        expected: dict[int, int] = {}  # the version each task has once staged
        reserved: list[_Reservation] = []
        saving = {t.id for t in [*added, *changed]} | {parent_id}

        def staged(state: dict[str, Value] | None) -> dict[str, Value]:
            return {
                "op": family_op,
                "parent_version": parent_version,
                "at": at,
                "state": state,
            }

        try:
            for task in added:
                body = _body_id(task.id)
                state = card_data(task, body, (), ())
                staging.append(
                    Put(BODIES, body, partition, body_data(task), if_version=0)
                )
                staging.append(
                    Put(
                        CARDS,
                        str(task.id),
                        partition,
                        {**state, "pending": True, "staged": staged(state)},
                        if_version=0,
                    )
                )
                settling.append(
                    (task.id, Put(CARDS, str(task.id), partition, state, if_version=1))
                )
                expected[task.id] = 1
            for task in changed:
                read = reads.get(task.id) or await self._read(task.id)
                if read is None or read.effect is None:
                    raise TaskNotFound(task.id)
                self._check_fresh(task, read)
                effect = read.effect
                reserved += await self._reserve(
                    task,
                    [a for a in task.agents if a.session_id not in effect["agents"]],
                    saving,
                )
                body, new_body = await self._body_for(task, effect)
                stage_ops = tuple(effect["stage_ops"])
                if op is not None:
                    stage_ops, _ = kept_stage_ops(
                        stage_ops, stage_op(op, task.version or read.card.version)
                    )
                state = card_data(task, body, stage_ops, effect.get("family_ops", ()))
                if new_body:
                    staging.append(
                        Put(BODIES, body, partition, body_data(task), if_version=0)
                    )
                    old_bodies.append(effect["body"])
                staging.append(
                    Put(
                        CARDS,
                        str(task.id),
                        partition,
                        {**_current(effect), "staged": staged(state)},
                        if_version=read.card.version,
                    )
                )
                settling.append(
                    (
                        task.id,
                        Put(
                            CARDS,
                            str(task.id),
                            partition,
                            state,
                            if_version=read.card.version + 1,
                        ),
                    )
                )
                freed.append(
                    (
                        task.id,
                        set(effect["agents"]) - {a.session_id for a in task.agents},
                    )
                )
                expected[task.id] = read.card.version + 1
            for task_id in deleted:
                read = reads.get(task_id) or await self._read(task_id)
                if read is None or read.effect is None:
                    continue
                staging.append(
                    Put(
                        CARDS,
                        str(task_id),
                        partition,
                        {**_current(read.effect), "staged": staged(None)},
                        if_version=read.card.version,
                    )
                )
                settling.append(
                    (
                        task_id,
                        Delete(
                            CARDS,
                            str(task_id),
                            partition,
                            if_version=read.card.version + 1,
                        ),
                    )
                )
                old_bodies.append(read.effect["body"])
                freed.append((task_id, set(read.effect["agents"])))
            # The commit: the parent's card with the family op, by CAS.
            parent_effect = parent_read.effect
            family_ops, leaving = kept_stage_ops(
                parent_effect.get("family_ops", ()), family_op
            )
            for old in leaving:
                await self._settle_children(parent_id, project_id, old)
            if parent_task is not None:
                reserved += await self._reserve(
                    parent_task,
                    [
                        a
                        for a in parent_task.agents
                        if a.session_id not in parent_effect["agents"]
                    ],
                    saving,
                )
                body, new_body = await self._body_for(parent_task, parent_effect)
                stage_ops = tuple(parent_effect["stage_ops"])
                if op is not None:
                    stage_ops, _ = kept_stage_ops(
                        stage_ops, stage_op(op, parent_task.version or parent_version)
                    )
                commit_card = card_data(parent_task, body, stage_ops, family_ops)
                if new_body:
                    staging.append(
                        Put(
                            BODIES,
                            body,
                            partition,
                            body_data(parent_task),
                            if_version=0,
                        )
                    )
                    old_bodies.append(parent_effect["body"])
                freed.append(
                    (
                        parent_id,
                        set(parent_effect["agents"])
                        - {a.session_id for a in parent_task.agents},
                    )
                )
            else:
                commit_card = {
                    **_current(parent_read.card.data),
                    "family_ops": list(family_ops),
                }
            commit = Put(
                CARDS, str(parent_id), partition, commit_card, if_version=parent_version
            )
            writing = asyncio.ensure_future(self._store.write([*staging, commit]))
            try:
                await asyncio.shield(writing)
            except asyncio.CancelledError:
                # The write goes on in its thread: wait for its end before deciding what to undo.
                await asyncio.wait({writing})
                if not writing.cancelled():
                    writing.exception()
                raise
        except VersionConflict:
            await self._release(reserved)
            # Staged changes whose commit failed are orphans: readers ignore them, and the next writer drops them.
            raise TaskChanged(
                f"#{parent_id}'s family changed since it was read: read it again."
            ) from None
        except BaseException:
            # The write failed with no answer (a lost reply, a cancelled caller): its commit may have landed. Undo
            # the reservations only when the parent's card shows the op did not commit; when that can't be read
            # either, keep them: cards that never committed don't name the agents, so the lease frees them.
            if await asyncio.shield(self._uncommitted(parent_id, family_op)):
                await asyncio.shield(self._release(reserved))
            raise
        expected[parent_id] = parent_version + 1
        # Done for every reader: settle and clean, each on its own; the sweep takes what conflicts.
        for task_id, write in settling:
            try:
                [version] = await self._store.write([write])
            except VersionConflict:
                continue
            if version is not None:
                expected[task_id] = version
        for body in old_bodies:
            await self._store.delete(BODIES, body)
        for task_id, agents in freed:
            await self._free(task_id, agents)
        return expected

    async def _uncommitted(self, parent_id: int, family_op: str) -> bool:
        """Whether the family op is known not to be on the parent's card: False when it is, or when the card can't
        be read."""
        try:
            card = await self._store.get(CARDS, str(parent_id))
        except DocumentStorageError:
            return False
        return card is not None and family_op not in card.data.get("family_ops", [])

    async def _settle(self, task_id: int, op: str) -> int:
        """Writes a committed family change into its card for good (or deletes a card it deleted): safe to repeat."""
        for _ in range(SETTLE_ATTEMPTS):
            card = await self._store.get(CARDS, str(task_id))
            staged = card.data.get("staged") if card is not None else None
            if card is None or not staged or staged["op"] != op:
                return 0
            try:
                if staged["state"] is None:
                    await self._store.write(
                        [
                            Delete(
                                CARDS,
                                str(task_id),
                                card.partition,
                                if_version=card.version,
                            ),
                            Delete(BODIES, card.data["body"], card.partition),
                        ]
                    )
                    await self._free(task_id, set(card.data["agents"]))
                else:
                    partition = Partition.project(card.data["project"])
                    await self._store.put(
                        CARDS,
                        str(task_id),
                        partition,
                        staged["state"],
                        if_version=card.version,
                    )
                    if card.data["body"] != staged["state"]["body"]:
                        await self._store.delete(BODIES, card.data["body"])
            except VersionConflict:
                continue
            return 1
        return 0

    async def _drop_staged(self, card: Stored) -> int:
        """Drops an orphan family change: the card as it was, or no card for a new subtask that never was."""
        try:
            if card.data.get("pending"):
                staged = card.data["staged"]
                await self._store.write(
                    [
                        Delete(CARDS, card.id, card.partition, if_version=card.version),
                        Delete(BODIES, staged["state"]["body"], card.partition),
                    ]
                )
            else:
                partition = Partition.project(card.data["project"])
                await self._store.put(
                    CARDS,
                    card.id,
                    partition,
                    _current(card.data),
                    if_version=card.version,
                )
        except VersionConflict:
            return 0
        return 1

    async def _settle_children(self, parent_id: int, project_id: int, op: str) -> None:
        """Settles the subtasks of a family op that leaves the parent's `family_ops`: after that, no reader needs it."""
        for card in await self._store.all(
            CARDS, [("project", "eq", project_id), ("parent_id", "eq", parent_id)]
        ):
            staged = card.data.get("staged")
            if staged and staged["op"] == op:
                await self._settle(card.data["task"], op)

    async def _settle_after(self, task_id: int, gone: set[int]) -> None:
        """Takes the deleted tasks out of what a task comes after, reading it again on a conflict."""
        for _ in range(SETTLE_ATTEMPTS):
            task = await self.get(task_id)
            if task is None or not gone & set(task.after):
                return
            try:
                await self.save_many(
                    [
                        dataclasses.replace(
                            task, after=tuple(i for i in task.after if i not in gone)
                        )
                    ]
                )
            except TaskChanged:
                continue
            return

    async def _reserve(
        self, task: Task, agents: Iterable[AgentLink], saving: set[int] | None = None
    ) -> list[_Reservation]:
        """Reserves each agent for the task, create-only. Refused while another task's card names the agent, unless that
        task is saved in the same call and gives it up. A reservation whose task's card does not name the agent is
        taken over only once `LEASE` has passed: until then, its task may be writing its card. The reservations made."""
        reserved: list[_Reservation] = []
        partition = Partition.project(task.project_id)
        for agent in agents:
            nonce = uuid4().hex
            data: dict[str, Value] = {"task": task.id, "nonce": nonce}
            for _ in range(SETTLE_ATTEMPTS):
                try:
                    version = await self._store.put(
                        AGENTS, agent.session_id, partition, data, if_version=0
                    )
                except VersionConflict:
                    there = await self._store.get(AGENTS, agent.session_id)
                    if there is None:
                        continue
                    holder = there.data["task"]
                    if holder == task.id:
                        break
                    if holder not in (saving or set()):
                        other = await self.get(holder)
                        if other is not None and agent in other.agents:
                            await self._release(reserved)
                            raise InvalidTask(
                                f"That agent already works on task #{holder}."
                            ) from None
                        if self._clock() - there.updated_at <= LEASE:
                            await self._release(reserved)
                            raise InvalidTask(
                                f"That agent is being linked to task #{holder} right now: try again in a moment."
                            ) from None
                    try:
                        # A stale reservation, or one a task saved in the same call gives up: taken over.
                        await self._store.delete(
                            AGENTS, agent.session_id, if_version=there.version
                        )
                    except VersionConflict:
                        pass
                    continue
                reserved.append(_Reservation(agent, version, nonce))
                break
            else:
                await self._release(reserved)
                raise TaskChanged(
                    f"The reservation of an agent of #{task.id} kept changing: try again."
                )
        return reserved

    async def _release(self, reserved: Iterable[_Reservation]) -> None:
        """Undoes reservations this writer made, each only while it is still this writer's (its nonce)."""
        for reservation in reserved:
            there = await self._store.get(AGENTS, reservation.agent.session_id)
            if there is None or there.data.get("nonce") != reservation.nonce:
                continue
            try:
                await self._store.delete(AGENTS, there.id, if_version=there.version)
            except VersionConflict:
                pass

    async def _free(self, task_id: int, agents: Iterable[str]) -> None:
        """Deletes the reservations of agents a task no longer names, each only while it is still that task's: another
        task may have taken the agent over in the same call."""
        for agent in sorted(agents):
            there = await self._store.get(AGENTS, agent)
            if there is None or there.data["task"] != task_id:
                continue
            try:
                await self._store.delete(AGENTS, agent, if_version=there.version)
            except VersionConflict:
                pass

    async def _made(
        self, key: str | None, schedule_id: int | None, scheduled_for: datetime | None
    ) -> Task | None:
        """The task the same work made already: by its idempotency key, or its schedule and due time."""
        if key is not None:
            for card in await self._store.all(CARDS, [("idempotency_key", "eq", key)]):
                if (task := await self.get(card.data["task"])) is not None:
                    return task
        if schedule_id is not None and scheduled_for is not None:
            return await self.made_by(schedule_id, scheduled_for)
        return None


def _current(card: Mapping[str, Any]) -> dict[str, Any]:
    """A card's own state, without a staged family change."""
    return {
        key: value
        for key, value in card.items()
        if key not in ("staged", "pending", "project")
    }


def _body_id(task_id: int) -> str:
    return f"{task_id}:{uuid4().hex[:16]}"


def _same_body(stored: Mapping[str, Any], data: Mapping[str, Any]) -> bool:
    return {k: v for k, v in stored.items() if k != "project"} == {
        k: v for k, v in data.items() if k != "project"
    }
