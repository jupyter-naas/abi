"""Where a task lands, and whether a move lands it: the rules a person's own move and a request's steps share, read
on one workspace's work (`WorkspaceWork`)."""

from __future__ import annotations

from collections.abc import Mapping

from naas_abi_core.services.work.board.domain import models as board_models
from naas_abi_core.services.work.host.composition import WorkspaceWork
from naas_abi_core.services.work.projects.domain import models as project_models


async def landing_target(
    work: WorkspaceWork, card: board_models.Task
) -> tuple[str | None, int | None]:
    """The repository a task lands in, and its pull request's number there: the record's when it has one (it lands
    there, whatever became of the project's), else its project's repository, with no number."""
    if work.pulls is not None:
        record = await work.pulls.pull_request(card.id)
        if record is not None and record.number is not None and record.forge:
            return record.forge.repository, record.number
    return (await work.projects.project(card.project_id)).repository, None


def says_it_lands(
    task: board_models.Task, projects: Mapping[int, project_models.Project]
) -> bool:
    """What a task says of itself (`WorkPorts.Task.lands`): it has not landed, its landing is on, and its project names a
    repository to land in. A project that `projects` leaves out names none."""
    project = projects.get(task.project_id)
    return (
        task.lands
        and not task.landed
        and project is not None
        and project.repository is not None
    )


async def landable(
    work: WorkspaceWork, task: board_models.Task
) -> tuple[str | None, int | None] | None:
    """Where the task lands when it enters the column that lands, landing on or off aside: None when nothing would
    land (no landing service, landed already, archived, or no repository)."""
    if work.landing is None or task.landed or task.archived:
        return None
    repository, number = await landing_target(work, task)
    return (repository, number) if repository is not None else None


async def lands_on_entering(
    work: WorkspaceWork,
    task: board_models.Task,
    workflow: board_models.Workflow,
    target: str,
) -> tuple[str | None, int | None] | None:
    """Where a move of `task` into `target` lands it (its repository, and its pull request there), when the move
    enters the column that lands and the task lands in a repository; else None."""
    # Nothing lands: not its column, landing off, landed already, or archived.
    if (
        workflow.landing is None
        or target != workflow.landing
        or task.stage == target
        or not task.lands
    ):
        return None
    return await landable(work, task)
