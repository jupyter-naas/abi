"""What the board says when a started task's work moves onto another branch."""

from naas_abi_core.services.work.board.domain.models import Retarget, Retargeted, Task


def moved_note(change: Retarget, done: Retargeted, told: Task, task: Task) -> str:
    """The note on `told` (the task you changed, or a subtask of it from before family branches) for its agents: notes
    written before name the old branch, a landing note `git rebase <old>` among them."""
    old, new = f"`{change.old}`", f"`{done.base}`"
    if told.id != task.id:
        what = f"The branch #{task.id}'s family lands on changed from {old} to {new}."
    elif change.family_branch is not None:
        what = (
            f"The branch the whole job lands on changed from {old} to {new}. Subtasks still land on the family branch "
            f"`{change.family_branch}`; the whole job lands on {new} from it."
        )
    elif change.subtask_ids:
        what = f"The branch this family lands on changed from {old} to {new}: each subtask lands there now."
    else:
        what = f"The branch this task lands on changed from {old} to {new}."
    rebase = (
        f"Rebase onto {new} from now on (`git rebase {done.base}`), never onto {old}: notes written before this one that "
        f"name {old} are out of date. Nothing was rewritten: the next landing replays its commits onto {new}."
    )
    if told.id == task.id and change.family_branch is not None:
        rebase = (
            f"Rebase the family branch onto {new} from now on, never onto {old}: notes written before this one that name "
            f"{old} are out of date. Nothing was rewritten: the whole job's landing replays its commits onto {new}."
        )
    made = (
        f" {new} is a new local branch, made at {old}'s commit: it tracks no remote, so landings on it aren't pushed."
        if done.made is not None and change.create
        else ""
    )
    return f"{what} {rebase}{made}"


def refused_meanwhile(change: Retarget, current: Retarget, task: Task) -> str:
    """Why a change the sandbox accepted can't be saved: the task or its family moved on while it was asked (`current`
    is the change as it would be asked now)."""
    if task.base != change.old:
        return f"Its branch changed to {task.base} meanwhile: choose the branch again."
    before = {state[0]: state for state in change.subtask_states}
    for task_id, base, landed in current.subtask_states:
        if landed and not before.get(task_id, (task_id, base, False))[2]:
            return f"#{task_id} landed meanwhile: choose the branch again, so its sandbox checks the work it landed."
    return "A build in its family started meanwhile: choose the branch again."
