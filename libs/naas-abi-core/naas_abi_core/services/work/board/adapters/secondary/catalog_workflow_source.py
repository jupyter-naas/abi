"""The workflows tasks follow, from the workflows domain's catalog, and the one each project's new tasks follow, from the
projects domain's."""

from collections.abc import Callable
from typing import Any, cast

from naas_abi_core.services.work.board.adapters.secondary.workflow_view import (
    board_workflow,
)
from naas_abi_core.services.work.board.domain.models import Workflow
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog
from naas_abi_core.services.work.workflows.domain.standard import STANDARD, family_of


class CatalogWorkflowSource:
    def __init__(
        self, catalog: Callable[[], WorkflowCatalog], projects: ProjectCatalog
    ) -> None:
        """`catalog` gives the workflows catalog when it is first needed: it reads the board's tasks, so it is built
        after the board. The workflows are read and converted once, then again after each change the catalog makes:
        a board snapshot reads them for every task."""
        self._make_catalog = catalog
        self._projects = projects
        self._read: list[Workflow] | None = None
        self._changes = 0  # a read that a change overtook isn't kept
        self._listening = False

    def _catalog(self) -> WorkflowCatalog:
        catalog = self._make_catalog()
        if not self._listening:
            catalog.on_change(self._changed)
            self._listening = True
        return catalog

    def _changed(self) -> None:
        self._changes += 1
        self._read = None

    async def workflows(self) -> list[Workflow]:
        if self._read is not None:
            return list(self._read)
        catalog, changes = self._catalog(), self._changes
        read = [board_workflow(workflow) for workflow in await catalog.workflows()]
        if changes == self._changes:
            self._read = read
        return list(read)

    async def project_workflow(self, project_id: int) -> int | None:
        try:
            return (await self._projects.project(project_id)).workflow_id
        except LookupError:
            return None

    async def standard(self) -> Workflow | None:
        """Standard as seeded, by its name; the default once it is renamed. Read from the workflows as converted."""
        workflows = await self.workflows()
        return next((w for w in workflows if w.name == STANDARD), None) or next(
            (w for w in workflows if w.default), None
        )

    async def standard_family(self) -> frozenset[int]:
        # The board's workflows keep the names and links seeding gave them, which `family_of` reads.
        family = family_of(
            cast(Any, await self.workflows())
        )  # read by names and links only
        return frozenset(w.id for w in family.members) if family else frozenset()
