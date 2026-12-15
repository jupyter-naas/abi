"""`BranchHeads` on the engine's `source_control` service: the head commit of a branch of a project's repository, read
with `list_branches` in a worker thread with the `CallContext` of the work operation (the person who moved the task,
or the one a run acts for). No token passes: `source_control` holds each forge's login, and IAM decides the read."""

from __future__ import annotations

import asyncio
from typing import Protocol

from naas_abi_core.services.source_control.SourceControlPorts import Branch


class SourceControlBranches(Protocol):
    """The `source_control` service, as reading a branch's head uses it."""

    def list_branches(self, *, repo_id: str) -> list[Branch]: ...


class SourceControlBranchHeads:
    def __init__(self, source_control: SourceControlBranches) -> None:
        self._source_control = source_control

    async def head(self, repository: str, branch: str) -> str | None:
        found = await asyncio.to_thread(
            self._source_control.list_branches, repo_id=repository
        )
        return next((b.commit_sha for b in found if b.name == branch), None)
