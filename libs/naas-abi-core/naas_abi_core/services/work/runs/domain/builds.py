"""What the stage engine and landing both read from a task's runs: its build, its family branch, and whether its work
has landed."""

from collections.abc import Iterable

from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    Role,
    Run,
    TaskInfo,
    TaskLanding,
    Workflow,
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


def cloned(run: Run) -> bool:
    """Whether a run's session cloned a repository of its project. A run stored before that was recorded did when it
    recorded the base it was cut from."""
    return run.cloned if run.cloned is not None else run.base is not None


def landed_for_good(landing: TaskLanding | None, names_repository: bool) -> bool:
    """Whether a landing is done with: nothing lands the task again, keeps its work or discards it. One that finished
    with nothing on a branch (`TaskLanding.nothing`) is only while its project names no repository: once it names one,
    the work has a place to land."""
    return (
        landing is not None
        and landing.status is LandingStatus.LANDED
        and (landing.nothing is None or not names_repository)
    )


def builders(workflow: Workflow, build: Run | None) -> str | None:
    """Where a task goes back to its builder: the column its build worked for, while the workflow has it with a
    builder there; else the first column with a builder."""
    if build is not None and any(
        a.role is Role.BUILDS for a in workflow.agents_in(build.column)
    ):
        return build.column
    return next(
        (
            c.id
            for c in workflow.columns
            if any(a.role is Role.BUILDS for a in c.agents)
        ),
        None,
    )


def no_clone(task: TaskInfo, build: Run) -> str | None:
    """`has_no_clone`, for a build whose session has none. None: it cloned one, or nobody recorded it."""
    return has_no_clone(task, build) if build.cloned is False else None


def has_no_clone(task: TaskInfo, build: Run) -> str:
    """What a person does about a task whose work can never be pushed: its sessions started when the project named no
    repository, and a session gets its clone only when it starts. `build`: `build_to_land`, or a parent's family branch
    (`family_work`), which a reviewer opened, or nobody: only a column that builds starts a session that can push."""
    column = builders(task.workflow, build)
    then = (
        f"Move the task to {task.workflow.label(column)}: a new build starts there, with a clone."
        if column is not None
        else "No column of its workflow builds, so nothing of it can land."
    )
    left = "What was made before is only in the task's sandbox and files"
    if task.subtasks:
        left += ", and in those of its subtasks"
    return (
        f"#{task.id} has no clone of the repository, as the project named none when its agents started, so its work is "
        f"not on the forge. {then} {left}: keep what you need of it."
    )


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


def whole_cut_from(owner: TaskInfo, default_branch: str | None) -> str | None:
    """The branch of the project's repository that the work of a task (no subtask), or the family branch of a parent,
    is cut from. A new branch is not on the forge before the task's pull request opens, and is then made at the task's
    own head: the work is compared with the branch the new one is made from. None: the repository's default branch."""
    if owner.new_branch and owner.base in (None, owner.target):
        return owner.made_from or owner.new_from or default_branch
    return owner.base or owner.target or default_branch


def cut_from(
    task: TaskInfo, parent: TaskInfo | None, default_branch: str | None
) -> tuple[str | None, ...]:
    """The branches of the project's repository that a task's branch is cut from, the first one that the repository has:
    the order of its sandbox (`cut_points`). A subtask's family branch is there only once a first subtask landed: until
    then the subtask is cut from where the family branch is. `parent`: a subtask's. None: the default branch."""
    if parent is None or parent.family_branch is None:
        return (whole_cut_from(task, default_branch),)
    return tuple(
        dict.fromkeys((parent.family_branch, whole_cut_from(parent, default_branch)))
    )
