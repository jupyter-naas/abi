"""The board, as schedules' runs see it: they create tasks through `TaskBoard.create`, as a person does. A run names
its schedule and due time, which the board holds unique together: a repeat for the same due time gives the task made
before."""

from collections.abc import Sequence
from datetime import datetime

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import (
    AgentChoice,
    FileUpload,
    InvalidTask,
    TaskError,
    TaskNotFound,
    UnknownProject,
)
from naas_abi_core.services.work.schedules.domain.models import (
    InvalidSchedule,
    RunFailed,
    StartChoice,
    Template,
)


def _choice(choice: StartChoice | None) -> AgentChoice | None:
    return AgentChoice(choice.provider, choice.model, choice.effort) if choice else None


def _reason(error: TaskError, template: Template) -> str:
    return (
        f"There is no project {template.project_id}."
        if isinstance(error, UnknownProject)
        else str(error)
    )


class BoardTaskMaker:
    def __init__(self, board: TaskBoard) -> None:
        self._board = board

    async def check(self, template: Template) -> Template:
        try:
            plan = await self._board.check_new(
                template.project_id,
                template.title,
                template.description,
                template.links,
                template.stage,
                _choice(template.choice),
                target=template.target,
                new_branch=template.new_branch,
                new_from=template.new_from,
                workflow_id=template.workflow_id,
            )
        except (InvalidTask, UnknownProject) as refused:
            raise InvalidSchedule(_reason(refused, template)) from refused
        choice = (
            StartChoice(plan.choice.provider, plan.choice.model, plan.choice.effort)
            if plan.choice
            else None
        )
        return Template(
            template.project_id,
            plan.workflow_id,
            plan.stage,
            plan.title,
            plan.description,
            plan.links,
            plan.target,
            template.lands,
            template.new_branch,
            plan.new_from,
            choice,
        )

    async def create(
        self,
        template: Template,
        title: str,
        schedule_id: int,
        scheduled_for: datetime,
        files: Sequence[FileUpload],
        owner_id: str | None = None,
    ) -> int:
        try:
            task = await self._board.create(
                template.project_id,
                title,
                template.description,
                template.links,
                template.stage,
                None,
                _choice(template.choice),
                target=template.target,
                lands=template.lands,
                files=files,
                new_branch=template.new_branch,
                new_from=template.new_from,
                workflow_id=template.workflow_id,
                schedule_id=schedule_id,
                scheduled_for=scheduled_for,
                owner_id=owner_id,
            )
        except TaskError as refused:
            raise RunFailed(_reason(refused, template)) from refused
        return task.id

    async def existing(self, schedule_id: int, scheduled_for: datetime) -> int | None:
        task = await self._board.made_by(schedule_id, scheduled_for)
        return task.id if task else None

    async def open(self, task_id: int) -> bool:
        try:
            task = await self._board.task(task_id)
        except TaskNotFound:
            return False
        if task.archived:
            return False
        column = (await self._board.workflow_of(task)).column(task.stage)
        return column is None or not column.final
