"""`LandingBranchRepository` in the work service's documents.

`landing_branches/<project>-<digest of the repository and the branch chosen>`, in the workspace's partition. `key` is the
repository as `source_control` compares ids (`repo_key`), indexed: `lands_on` reads the records of every workspace for one
repository, since two projects can land in one.
"""

from __future__ import annotations

import dataclasses
import hashlib
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    Predicate,
    Value,
    VersionConflict,
)
from naas_abi_core.services.source_control.SourceControlService import repo_key
from naas_abi_core.services.work.protection.domain.models import (
    LandingBranch,
    LandingBranchChanged,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

LANDING_BRANCHES = Collection(
    "landing_branches",
    "workspace",
    (
        FieldSpec(name="project", type="int", indexed=True),
        FieldSpec(name="key", type="string", indexed=True),
    ),
)


def _id(record: LandingBranch) -> str:
    named = f"{repo_key(record.repository)}\0{record.chosen or ''}"
    return f"{record.project_id}-{hashlib.sha256(named.encode()).hexdigest()[:24]}"


def _data(record: LandingBranch) -> dict[str, Value]:
    return {
        "project": record.project_id,
        "key": repo_key(record.repository),
        "repository": record.repository,
        "chosen": record.chosen,
        "branch": record.branch,
        "protected_at": record.protected_at,
        "checked_at": record.checked_at,
        "error": record.error,
    }


def _record(stored: Stored) -> LandingBranch:
    data: dict[str, Any] = stored.data
    return LandingBranch(
        data["project"],
        data["repository"],
        data["chosen"],
        data["branch"],
        data["protected_at"],
        data["checked_at"],
        data["error"],
        stored.version,
    )


def lands_on(store: WorkStore, repository: str, branch: str) -> bool:
    """Whether a project of any workspace lands tasks on `branch` of the repository. While the default branch of a
    project's repository is not known, every branch may be it. Read in the caller's thread (`source_control` is sync);
    an error of the document service is raised."""
    records = store.read_all(LANDING_BRANCHES, (("key", "eq", repo_key(repository)),))
    return any(stored.data["branch"] in (None, branch) for stored in records)


class DocumentLandingBranches:
    def __init__(self, store: WorkStore, workspace: str) -> None:
        self._store = store
        self._partition = Partition.workspace(workspace)
        self._workspace: Predicate = ("workspace", "eq", workspace)

    async def all(self) -> list[LandingBranch]:
        return self._records(
            await self._store.all(LANDING_BRANCHES, (self._workspace,))
        )

    async def of_project(self, project_id: int) -> list[LandingBranch]:
        return self._records(
            await self._store.all(
                LANDING_BRANCHES,
                (self._workspace, ("project", "eq", project_id)),
            )
        )

    @staticmethod
    def _records(found: list[Stored]) -> list[LandingBranch]:
        records = [_record(stored) for stored in found]
        return sorted(records, key=lambda r: (r.project_id, r.chosen or ""))

    async def save(self, record: LandingBranch) -> LandingBranch:
        try:
            version = await self._store.put(
                LANDING_BRANCHES,
                _id(record),
                self._partition,
                _data(record),
                if_version=record.version,
            )
        except VersionConflict as conflict:
            raise LandingBranchChanged(_id(record)) from conflict
        return dataclasses.replace(record, version=version)

    async def delete(self, record: LandingBranch) -> None:
        await self._store.delete(LANDING_BRANCHES, _id(record))
