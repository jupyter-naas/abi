"""What the stage engine and landing both read from a task's runs: its build, its family branch, and whether its work
has landed."""

from collections.abc import Iterable

from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    Role,
    Run,
    TaskInfo,
    TaskLanding,
)


def build_to_land(sessions: Iterable[Run]) -> Run | None:
    """The task's latest build on a branch of its own: what lands, and what its landing agent works on. `sessions` are
    newest first. A build whose sandbox never cut its branch (it has no agent session and recorded no base: it failed
    before its session started) built nothing, as `RunsTargetRules.built` says."""
    return next(
        (r for r in sessions if r.role is Role.BUILDS and r.branch and cut(r)), None
    )


def cut(run: Run) -> bool:
    """Whether a run's sandbox cut its branch: its agent session started, or it recorded the base it was cut from."""
    return bool(run.session_id or run.base)


def has_landed(
    stage: str,
    landing: TaskLanding | None,
    sessions: Iterable[Run],
    lands: str | None,
    family: bool = False,
) -> bool:
    """Whether a task's work has landed: it is in the column that lands, `lands` (Done, on Standard; None for a workflow
    that never lands), and its branch landed, or it had nothing to land (the work service never built it on a branch,
    and no landing was tried). A subtask holds its slot until then. A parent with a `family` branch always has the whole
    job to land."""
    if lands is None or stage != lands:
        return False
    if landing is not None:
        return landing.status is LandingStatus.LANDED
    return build_to_land(sessions) is None and not family


def parent_family_branch(task: TaskInfo) -> str | None:
    """The family branch a task lands as its own: a parent's, whatever became of its subtasks since they landed there.
    None for a subtask, whose `family_branch` is its parent's, and for a task without one."""
    if task.parent_id is not None:
        return None
    return task.family_branch or None


def lands_on_new_branch(task: TaskInfo, base: str | None) -> bool:
    """Whether work cut from, or landing onto, `base` lands on the new branch its task made: the whole job, for a
    parent. Not a subtask's, which lands on its family branch."""
    return task.new_branch and bool(base) and base == task.target
