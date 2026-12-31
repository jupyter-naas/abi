import dataclasses
import itertools
from collections.abc import Mapping, Sequence
from datetime import datetime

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
from naas_abi_core.services.work.store.ops import kept_stage_ops, stage_op


class InMemoryTaskRepository:
    """Tasks held in memory, with the store's rules: a version per task, saves by CAS, one task per agent, and one task
    per idempotency key and per schedule's due time. Each call changes everything or nothing."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._tasks: dict[int, Task] = {}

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
        for task in self._tasks.values():
            if idempotency_key is not None and task.idempotency_key == idempotency_key:
                raise TaskExists(task)
            if (
                schedule_id is not None
                and scheduled_for is not None
                and (task.schedule_id, task.scheduled_for)
                == (
                    schedule_id,
                    scheduled_for,
                )
            ):
                raise TaskExists(task)
        if agent is not None:
            self._check_free([agent], None)
        agents, stays = (
            ((agent,), {agent: AgentStay(stage, now, by_hand=True)})
            if agent
            else ((), {})
        )
        task = Task(
            next(self._ids),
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
            version=1,
        )
        self._tasks[task.id] = task
        return task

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
        staying = set(self._tasks) - set(replacing)
        for draft in drafts:
            if missing := next(
                (other for other in draft.after if other not in staying), None
            ):
                raise TaskNotFound(missing)
        await self.delete_many(replacing)
        ids = [next(self._ids) for _ in drafts]
        added = [
            Task(
                id,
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
                version=1,
            )
            for id, draft, rank in zip(ids, drafts, ranks, strict=True)
        ]
        for task in added:
            self._tasks[task.id] = task
        return added

    async def save_many(
        self, tasks: Sequence[Task], op: str | None = None
    ) -> list[Task]:
        for task in tasks:
            stored = self._tasks.get(task.id)
            if stored is None:
                raise TaskNotFound(task.id)
            if task.version and task.version != stored.version:
                won = next(
                    (
                        entry
                        for entry in stored.stage_ops
                        if entry not in task.stage_ops
                    ),
                    None,
                )
                raise TaskChanged(
                    f"#{task.id} changed since it was read: read it again.", won
                )
        self._check_free(
            [agent for task in tasks for agent in task.agents],
            {task.id for task in tasks},
        )
        saved = []
        for task in tasks:
            stored = self._tasks[task.id]
            stage_ops = stored.stage_ops
            if op is not None:
                stage_ops, _ = kept_stage_ops(
                    stage_ops, stage_op(op, task.version or stored.version)
                )
            saved.append(
                dataclasses.replace(
                    task, version=stored.version + 1, stage_ops=stage_ops
                )
            )
        for task in saved:
            self._tasks[task.id] = task
        return saved

    async def get(self, task_id: int) -> Task | None:
        return self._tasks.get(task_id)

    async def of_agent(self, agent: AgentLink) -> Task | None:
        return next(
            (task for task in self._tasks.values() if agent in task.agents), None
        )

    async def of_project(self, project_id: int) -> list[Task]:
        return [task for task in self._tasks.values() if task.project_id == project_id]

    async def last_rank(
        self, project_id: int, stage: str, but: Sequence[int] = ()
    ) -> float | None:
        return max(
            (
                task.rank
                for task in self._tasks.values()
                if task.project_id == project_id
                and task.stage == stage
                and not task.archived
                and task.id not in but
            ),
            default=None,
        )

    async def of_family(self, task_id: int) -> list[Task]:
        if task_id not in self._tasks:
            return []
        return [
            t for t in self._tasks.values() if t.id == task_id or t.parent_id == task_id
        ]

    async def with_key(self, idempotency_key: str) -> Task | None:
        return next(
            (t for t in self._tasks.values() if t.idempotency_key == idempotency_key),
            None,
        )

    async def made_by(self, schedule_id: int, scheduled_for: datetime) -> Task | None:
        return next(
            (
                task
                for task in self._tasks.values()
                if (task.schedule_id, task.scheduled_for)
                == (schedule_id, scheduled_for)
            ),
            None,
        )

    async def delete(self, task_id: int) -> None:
        await self.delete_many([task_id])

    async def delete_many(self, task_ids: Sequence[int]) -> None:
        gone = set(task_ids)
        for task_id in gone:
            self._tasks.pop(task_id, None)
        for task in list(self._tasks.values()):
            if gone & set(task.after):
                self._tasks[task.id] = dataclasses.replace(
                    task,
                    after=tuple(id for id in task.after if id not in gone),
                    version=task.version + 1,
                )

    def _check_free(self, agents: Sequence[AgentLink], saving: set[int] | None) -> None:
        """Each agent works on one task: the tasks being saved may take the agents of each other."""
        for agent in agents:
            for task in self._tasks.values():
                if agent in task.agents and (saving is None or task.id not in saving):
                    raise InvalidTask(f"That agent already works on task #{task.id}.")
