from collections.abc import Sequence
from dataclasses import replace

from naas_abi_core.services.work.workflows.domain.models import (
    InvalidWorkflow,
    Workflow,
    WorkflowChanged,
    WorkflowError,
)


class InMemoryWorkflowRepository:
    """The workflows of one workspace, in memory: as the document adapter, a workflow keeps a version, the default is
    one value, and the seed has a marker."""

    def __init__(self) -> None:
        self._workflows: dict[int, Workflow] = {}
        self._default: int | None = None
        self._next_id = 1
        self._seeded = False

    async def workflows(self) -> list[Workflow]:
        return [self._read(workflow_id) for workflow_id in sorted(self._workflows)]

    async def workflow(self, workflow_id: int) -> Workflow | None:
        return self._read(workflow_id) if workflow_id in self._workflows else None

    async def add(self, workflow: Workflow) -> Workflow:
        workflow = replace(workflow, id=self._next_id, version=1)
        self._check_names([workflow])
        self._workflows[workflow.id] = replace(workflow, default=False)
        self._next_id += 1
        if workflow.default:
            self._default = workflow.id
        return workflow

    async def save(self, workflows: Sequence[Workflow]) -> None:
        if missing := [w.id for w in workflows if w.id not in self._workflows]:
            raise LookupError(f"no workflow {missing[0]}")
        if changed := [
            w
            for w in workflows
            if w.version and w.version != self._workflows[w.id].version
        ]:
            raise WorkflowChanged(
                f"{changed[0].name} was saved since it was read: read it again."
            )
        self._check_names(workflows)
        for workflow in workflows:
            there = self._workflows[workflow.id]
            # As in the document adapter: the default is the workspace's, so a change of the default alone leaves the
            # workflow's version as it is.
            if replace(workflow, default=False) != there:
                self._workflows[workflow.id] = replace(
                    workflow, default=False, version=there.version + 1
                )
        defaults = [w.id for w in workflows if w.default]
        if defaults:
            self._default = defaults[-1]
        elif self._default in {w.id for w in workflows}:
            self._default = None

    async def delete(self, workflow_id: int) -> None:
        self._workflows.pop(workflow_id, None)
        if self._default == workflow_id:
            self._default = None

    async def seeded(self) -> bool:
        return self._seeded

    async def seed(self, workflows: Sequence[Workflow]) -> bool:
        if self._seeded:
            return False
        for workflow in workflows:
            there = self._workflows.get(workflow.id)
            if there is not None and there != replace(workflow, default=False):
                raise WorkflowError(
                    f"Workflow {workflow.id} exists already: seed before adding workflows."
                )
        for workflow in workflows:
            self._workflows.setdefault(
                workflow.id, replace(workflow, default=False, version=1)
            )
            if workflow.default:
                self._default = workflow.id
        self._next_id = max(self._next_id, max(self._workflows, default=0) + 1)
        self._seeded = True
        return True

    def _check_names(self, workflows: Sequence[Workflow]) -> None:
        """Names are unique ignoring case, as the document adapter's unique key keeps them."""
        names = {w.id: w.name.lower() for w in self._workflows.values()} | {
            w.id: w.name.lower() for w in workflows
        }
        if len(set(names.values())) < len(names):
            raise InvalidWorkflow(
                "A workflow with that name already exists: choose another name."
            )

    def _read(self, workflow_id: int) -> Workflow:
        return replace(
            self._workflows[workflow_id], default=workflow_id == self._default
        )
