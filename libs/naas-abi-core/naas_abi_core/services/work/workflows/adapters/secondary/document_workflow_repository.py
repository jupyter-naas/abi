"""The workflows of one workspace, in the work service's documents.

- `workflows`: one document per workflow, id `<workspace>:<number>`, in the workspace's partition. `number` is the
  workflow's id in its workspace, from the workspace's counter `workflows`. `name_lower` keeps names unique ignoring
  case (unique together with `workspace`).
- `workspace_workflows`: one document per workspace, id `<workspace>`: the default workflow, and the seed's marker.
  So taking the default over is one write, and the workspace has one default at most.

The seed raises the counter past its ids, writes each workflow create-only, then the workspace document with the
default and the marker, last: a seed that stopped in between is written again, the same, by the next one.
"""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    UniqueViolation,
    VersionConflict,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Partition,
    Put,
    Stored,
    WorkStore,
)
from naas_abi_core.services.work.workflows.adapters.workflow_codec import decode, encode
from naas_abi_core.services.work.workflows.domain.models import (
    InvalidWorkflow,
    Workflow,
    WorkflowChanged,
    WorkflowError,
)

WORKFLOWS = Collection(
    "workflows",
    "workspace",
    (
        FieldSpec(name="number", type="int", indexed=True),
        FieldSpec(name="name_lower", type="string"),
    ),
    unique_together=(("workspace", "name_lower"),),
)
WORKSPACE_WORKFLOWS = Collection("workspace_workflows", "workspace")
COUNTER = "workflows"
MAX_ATTEMPTS = 10  # CAS attempts on the workspace document


class DocumentWorkflowRepository:
    def __init__(self, store: WorkStore, workspace: str) -> None:
        self._store = store
        self._workspace = workspace
        self._partition = Partition.workspace(workspace)

    async def workflows(self) -> list[Workflow]:
        stored = await self._store.all(
            WORKFLOWS,
            [("workspace", "eq", self._workspace)],
            order_by=("number", "asc"),
        )
        default = (await self._settings()).get("default")
        return [self._decoded(document, default) for document in stored]

    async def workflow(self, workflow_id: int) -> Workflow | None:
        document = await self._store.get(WORKFLOWS, self._id(workflow_id))
        return (
            self._decoded(document, (await self._settings()).get("default"))
            if document
            else None
        )

    async def add(self, workflow: Workflow) -> Workflow:
        number = await self._store.next_number(self._partition, COUNTER)
        workflow = replace(workflow, id=number)
        writes: list[Put | Delete] = [
            Put(
                WORKFLOWS,
                self._id(number),
                self._partition,
                _data(workflow),
                if_version=0,
            )
        ]
        versions = await self._write(writes)
        if workflow.default:
            try:
                await self._make_default(number)
            except BaseException:
                # The add is undone, so that a repeat of it starts afresh (a new number, the same name).
                await self._store.delete(WORKFLOWS, self._id(number))
                raise
        return replace(workflow, version=versions[0] or 0)

    async def _make_default(self, number: int) -> None:
        """The workspace document names `number` as the default, by CAS on the version read each time: another
        writer of the document in between makes it read and try again."""
        for _ in range(MAX_ATTEMPTS):
            try:
                await self._store.write([await self._settings_put(default=number)])
                return
            except VersionConflict:
                continue
        raise WorkflowChanged(
            "The workspace's workflows changed while the default was set: try again."
        )

    async def save(self, workflows: Sequence[Workflow]) -> None:
        stored = {
            document.data["number"]: document for document in await self._stored()
        }
        if missing := [w.id for w in workflows if w.id not in stored]:
            raise LookupError(f"no workflow {missing[0]}")
        if changed := [
            w for w in workflows if w.version and w.version != stored[w.id].version
        ]:
            raise WorkflowChanged(
                f"{changed[0].name} was saved since it was read: read it again."
            )
        writes: list[Put | Delete] = []
        for workflow in workflows:
            data, there = _data(workflow), stored[workflow.id]
            if data != _without_partition(there.data):
                writes.append(
                    Put(
                        WORKFLOWS,
                        self._id(workflow.id),
                        self._partition,
                        data,
                        if_version=workflow.version or there.version,
                    )
                )
        settings = await self._settings()
        default = settings.get("default")
        if defaults := [w.id for w in workflows if w.default]:
            default = defaults[-1]
        elif default in {w.id for w in workflows}:
            default = None
        if default != settings.get("default"):
            writes.append(await self._settings_put(default=default))
        await self._write(writes)

    async def delete(self, workflow_id: int) -> None:
        writes: list[Put | Delete] = [
            Delete(WORKFLOWS, self._id(workflow_id), self._partition)
        ]
        if (await self._settings()).get("default") == workflow_id:
            writes.append(await self._settings_put(default=None))
        await self._write(writes)

    async def seeded(self) -> bool:
        return bool((await self._settings()).get("seeded"))

    async def seed(self, workflows: Sequence[Workflow]) -> bool:
        if await self.seeded():
            return False
        await self._store.raise_number(
            self._partition, COUNTER, max((w.id for w in workflows), default=0)
        )
        writes: list[Put | Delete] = [
            Put(WORKFLOWS, self._id(w.id), self._partition, _data(w), if_version=0)
            for w in workflows
        ]
        default = next((w.id for w in workflows if w.default), None)
        writes.append(await self._settings_put(default=default, seeded=True))
        try:
            await self._store.write(writes)
        except (VersionConflict, UniqueViolation) as taken:
            raise WorkflowError(
                "Another workflow holds an id or a name of the seed: seed before adding workflows."
            ) from taken
        return True

    async def _write(self, writes: list[Put | Delete]) -> list[int | None]:
        try:
            return await self._store.write(writes)
        except VersionConflict as conflict:
            raise WorkflowChanged(
                "A workflow was saved since it was read: read it again."
            ) from conflict
        except UniqueViolation as taken:
            raise InvalidWorkflow(
                "A workflow with that name already exists: choose another name."
            ) from taken

    async def _stored(self) -> list[Stored]:
        return await self._store.all(WORKFLOWS, [("workspace", "eq", self._workspace)])

    async def _settings(self) -> dict[str, Any]:
        document = await self._store.get(WORKSPACE_WORKFLOWS, self._workspace)
        return (
            {**document.data, "_version": document.version}
            if document
            else {"_version": 0}
        )

    async def _settings_put(
        self, *, default: int | None, seeded: bool | None = None
    ) -> Put:
        """The workspace document with `default`, and the marker kept unless `seeded` sets it, written with CAS on the
        version read now."""
        settings = await self._settings()
        data = {
            "default": default,
            "seeded": bool(settings.get("seeded")) if seeded is None else seeded,
        }
        return Put(
            WORKSPACE_WORKFLOWS,
            self._workspace,
            self._partition,
            data,
            if_version=settings["_version"],
        )

    def _id(self, workflow_id: int) -> str:
        return f"{self._workspace}:{workflow_id}"

    def _decoded(self, document: Stored, default: int | None) -> Workflow:
        data = document.data
        workflow = decode(data, data["number"])
        return replace(
            workflow,
            default=data["number"] == default,
            owner_id=data.get("owner_id"),
            version=document.version,
        )


def _data(workflow: Workflow) -> dict[str, Any]:
    data = encode(workflow)
    del data["id"], data["default"], data["version"]
    return {**data, "number": workflow.id, "name_lower": workflow.name.lower()}


def _without_partition(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key != "workspace"}
