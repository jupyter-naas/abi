from collections.abc import Iterable

from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.models import Workflow


class InMemoryRunWorkflows:
    """Workflows held in memory: Standard (1) and Standard subtasks (2) unless given others."""

    def __init__(self, workflows: Iterable[Workflow] | None = None) -> None:
        self.saved = {
            workflow.id: workflow
            for workflow in (seeded() if workflows is None else workflows)
        }

    def put(self, workflow: Workflow) -> None:
        self.saved[workflow.id] = workflow

    async def workflow(self, workflow_id: int) -> Workflow:
        if workflow_id not in self.saved:
            raise LookupError(f"There is no workflow {workflow_id}.")
        return self.saved[workflow_id]
