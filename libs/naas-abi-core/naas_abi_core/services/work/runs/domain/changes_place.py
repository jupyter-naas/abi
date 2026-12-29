"""Where a task's changes are: the branch its reviewers read, from the runs' records, and the branches that it was cut
from. The same places as `Changes` tells a reviewer, and the QA helper's place: a build's branch, a parent's family
branch."""

from collections.abc import Iterable

from naas_abi_core.services.work.runs.domain.builds import parent_family_branch
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    ChangesPlace,
    LandingStatus,
    NoChanges,
    Run,
    TaskInfo,
    TaskLanding,
)


def changes_place(
    task: TaskInfo,
    build: Run | None,
    opened: Run | None,
    landing: TaskLanding | None,
    cut_from: Iterable[str | None],
) -> ChangesPlace:
    """`build` is the task's latest build on a branch, `opened` the latest session on a parent's family branch, and
    `cut_from` the branches that `builds.cut_from` gives for the task. The recorded base only says that a branch was cut:
    it is where the work lands, which the repository may not have yet, or has at the head of the task's own work. Raises
    NoChanges."""
    points = tuple(point for point in cut_from if point)
    if landing is not None and landing.nothing == NO_REPOSITORY:
        raise NoChanges(
            "Nothing to land: the project named no repository when it finished. Its work is only in its sandbox and files.",
            NO_REPOSITORY,
        )
    if task.landed:
        raise NoChanges(
            "It has landed: its work is on the branch it landed on.",
            "landed",
            landing.commit if landing else None,
        )
    if build is None:
        if parent_family_branch(task) and opened is not None and opened.branch:
            if opened.base or task.base:
                return ChangesPlace(opened.branch, points)
        raise NoChanges(
            "Nothing to show yet: the work service never built this task, so it has no branch."
        )
    if (
        landing is not None
        and landing.status is LandingStatus.DISCARDED
        and build.started_at <= landing.started_at
    ):
        raise NoChanges("Its work was discarded: its branch is gone.", "gone")
    if not (build.base or task.base) or not build.branch:
        raise NoChanges(
            "Nothing to compare: the work service didn't record the branch this task was cut from."
        )
    return ChangesPlace(build.branch, points)


def remote_for(base: str | None, run: Run | None, task: TaskInfo) -> str | None:
    """The remote branch of `base` the work on it was cut from: as the session recorded it with that base, where None
    means cut from the local branch; else, for a session that recorded another base or none, as the task recorded it.
    None when neither did."""
    if run is not None and run.base == base:
        return run.base_remote
    return task.base_remote if base and task.base == base else None
