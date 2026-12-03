"""The default workflow of the workspace, as the workflows catalog says."""

from collections.abc import Callable

from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog


class CatalogWorkflowDefaults:
    def __init__(self, workflows: Callable[[], WorkflowCatalog]) -> None:
        """`workflows` is read late: the workflows catalog is built after the projects one, which it reads."""
        self._workflows = workflows

    async def default_workflow(self) -> int | None:
        default = await self._workflows().default()
        return default.id if default else None
