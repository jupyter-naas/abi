from collections.abc import Iterable
from typing import Any, cast

from naas_abi_core.services.work.board.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.board.domain.models import Workflow
from naas_abi_core.services.work.workflows.domain.standard import STANDARD, family_of


class InMemoryWorkflowSource:
    """Workflows held in memory: Standard and Standard subtasks unless given others. Projects follow the ones `projects`
    names, by project id; any other project has none."""

    def __init__(
        self,
        workflows: Iterable[Workflow] | None = None,
        projects: dict[int, int] | None = None,
    ) -> None:
        self.saved = list(seeded() if workflows is None else workflows)
        self.projects = dict(projects or {})

    def put(self, workflow: Workflow) -> None:
        """Saves the workflow over the one with its id, or adds it."""
        self.saved = [w for w in self.saved if w.id != workflow.id] + [workflow]
        self.saved.sort(key=lambda w: w.id)

    async def workflows(self) -> list[Workflow]:
        return list(self.saved)

    async def project_workflow(self, project_id: int) -> int | None:
        return self.projects.get(project_id)

    async def standard(self) -> Workflow | None:
        return next((w for w in self.saved if w.name == STANDARD), None) or next(
            (w for w in self.saved if w.default), None
        )

    async def standard_family(self) -> frozenset[int]:
        family = family_of(
            cast(Any, self.saved)
        )  # by the names and links seeding gives them, which the board's workflows keep
        return frozenset(w.id for w in family.members) if family else frozenset()
