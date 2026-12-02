"""Where the Master's git runs: a task's sandbox, or its project's checkout. One sandbox per task: git never runs
anywhere else."""

from collections.abc import Sequence
from dataclasses import dataclass

from naas_abi_core.services.work.master.domain.models import InvalidRequest, Place


@dataclass(frozen=True)
class ProjectRef:
    """A project as the Master names it: by id, or by name."""

    id: int
    name: str


def find_project(projects: Sequence[ProjectRef], wanted: str) -> ProjectRef:
    """By id, or by name ignoring case. Raises InvalidRequest."""
    text = wanted.strip()
    if text.isdigit():
        found = [p for p in projects if p.id == int(text)]
    else:
        found = [p for p in projects if p.name.lower() == text.lower()]
    if len(found) > 1:
        ids = ", ".join(str(p.id) for p in found)
        raise InvalidRequest(
            f"Several projects are named {wanted!r} (ids {ids}): name one by its id."
        )
    if not found:
        names = ", ".join(f"{p.name} ({p.id})" for p in projects) or "none"
        raise InvalidRequest(f"No project {wanted!r}. Projects: {names}.")
    return found[0]


def project_place(projects: Sequence[ProjectRef], wanted: str) -> Place:
    """The project's checkout."""
    project = find_project(projects, wanted)
    return Place(project.id, None, f"project {project.name}'s checkout")


def task_place(task_id: int, project: ProjectRef) -> Place:
    """The task's sandbox, in its project."""
    return Place(project.id, task_id, f"task {task_id}'s sandbox ({project.name})")
