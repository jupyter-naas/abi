"""The workflows tasks follow, from the workflows domain's catalog: what runs start, and the moves their briefs list."""

from collections.abc import Callable

from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import (
    run_workflow,
)
from naas_abi_core.services.work.runs.domain.models import Workflow
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog
from naas_abi_core.services.work.workflows.domain.models import WorkflowNotFound


class CatalogRunWorkflows:
    def __init__(self, catalog: Callable[[], WorkflowCatalog]) -> None:
        """`catalog` gives the workflows catalog when it is first needed: it is built after the runs domain."""
        self._catalog = catalog

    async def workflow(self, workflow_id: int) -> Workflow:
        try:
            return run_workflow(await self._catalog().workflow(workflow_id))
        except WorkflowNotFound as missing:
            raise LookupError(f"There is no workflow {workflow_id}.") from missing
