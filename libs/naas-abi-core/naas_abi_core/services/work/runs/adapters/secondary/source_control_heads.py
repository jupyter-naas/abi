"""`BranchHeads` on the engine's `source_control` service: the head commit of a branch of a project's repository, read
with `list_branches` in a worker thread with the `CallContext` of the work operation (the person who moved the task,
or the one a run acts for), and whether the branch still holds a commit. No token passes: `source_control` holds each
forge's login, and IAM decides the read.

**Whether a branch holds a commit.** Each forge compares two commits from their merge base (GitHub's and Forgejo's
`base...head`, GitLab's `compare` with `straight` false, the in-memory forge's commits of `head` that `base` lacks).
So `get_diff(base=<branch head>, head=<commit>)` lists no file when the commit is the branch's head or one of its
ancestors: the branch holds it. After a rebase, the old commit is no ancestor of the new head, and the diff lists the
files of the commits the rebase made again. A forge that no longer has the commit refuses the diff (`ValidationError`):
the branch does not hold it either. A file list the forge cut is not empty."""

from __future__ import annotations

import asyncio
from typing import Protocol

from naas_abi_core.services.source_control.SourceControlPorts import (
    Branch,
    Diff,
    ValidationError,
)


class SourceControlBranches(Protocol):
    """The `source_control` service, as reading a branch's head uses it."""

    def list_branches(self, *, repo_id: str) -> list[Branch]: ...

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff: ...


def holds_commit(
    source_control: SourceControlBranches, repository: str, head: str, commit: str
) -> bool:
    """Whether the branch at `head` holds `commit` (see the module). Raises what `get_diff` raises but
    `ValidationError`."""
    if head == commit:
        return True
    try:
        back = source_control.get_diff(repo_id=repository, base=head, head=commit)
    except ValidationError:
        return False  # the forge no longer has the commit
    return not back.files and not back.truncated


class SourceControlBranchHeads:
    def __init__(self, source_control: SourceControlBranches) -> None:
        self._source_control = source_control

    async def head(self, repository: str, branch: str) -> str | None:
        found = await asyncio.to_thread(
            self._source_control.list_branches, repo_id=repository
        )
        return next((b.commit_sha for b in found if b.name == branch), None)

    async def holds(self, repository: str, branch: str, commit: str) -> bool:
        head = await self.head(repository, branch)
        if head is None:
            return False
        return await asyncio.to_thread(
            holds_commit, self._source_control, repository, head, commit
        )
