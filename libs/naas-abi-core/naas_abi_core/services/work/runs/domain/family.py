"""A split task's family as the runs domain sees it: each subtask's stage, branch and landed work, for the briefs of its
builders and reviewers, and to hold the parent's builder until every subtask has landed."""

from naas_abi_core.services.work.runs.domain.briefs import Family, Member
from naas_abi_core.services.work.runs.domain.builds import (
    build_to_land,
    has_landed,
    whole_cut_from,
)
from naas_abi_core.services.work.runs.domain.models import TaskInfo, is_real_run
from naas_abi_core.services.work.runs.ports import (
    LandingRepository,
    RunRepository,
    TaskSource,
)


async def family_of(
    task: TaskInfo,
    tasks: TaskSource,
    runs: RunRepository,
    landings: LandingRepository | None,
    default_branch: str | None = None,
    clone: bool = False,
) -> Family | None:
    """The family of a parent or of one of its subtasks; None for a task with neither. Without `landings`, nothing has
    landed. `default_branch`: its project's, where the whole job lands with no branch chosen for the parent. `clone`:
    its project has a repository (`Family.clone`)."""
    try:
        parent = task if task.parent_id is None else await tasks.task(task.parent_id)
    except LookupError:
        return None  # deleted meanwhile
    members: list[Member] = []
    base: str | None = None
    for subtask_id in parent.subtasks:
        try:
            subtask = await tasks.task(subtask_id)
        except LookupError:
            continue
        sessions = [
            run
            for run in await runs.of_task(subtask_id)
            if is_real_run(run, subtask.stage_ops)
        ]
        landing = await landings.get(subtask_id) if landings is not None else None
        build = build_to_land(sessions)
        lands = subtask.workflow.landing
        landed = landings is not None and has_landed(
            subtask.stage, landing, sessions, lands.id if lands else None
        )
        base = base or (landing and landing.base) or (build and build.base) or None
        members.append(
            Member(
                subtask.id,
                subtask.title,
                subtask.workflow.label(subtask.stage),
                build.branch if build else None,
                subtask.after,
                landed,
                landing.onto if landed and landing else None,
                landing.commit if landed and landing else None,
                subtask.summary,
                landing.nothing if landed and landing else None,
            )
        )
    if not members:
        return None
    # Its subtasks land on its family branch, and the whole job on the parent's branch once approved.
    lands_on = parent.base or parent.target or default_branch
    return Family(
        parent.id,
        parent.title,
        parent.description,
        tuple(members),
        base or parent.family_branch,
        parent.family_branch,
        lands_on,
        parent.base_remote if parent.base and parent.family_branch else None,
        clone,
        whole_cut_from(parent, default_branch),
    )


def unlanded(family: Family | None) -> list[Member]:
    return [member for member in family.subtasks if not member.landed] if family else []
