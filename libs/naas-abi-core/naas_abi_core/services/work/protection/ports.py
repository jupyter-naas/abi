"""What the protection of the landing branches reads and writes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.protection.domain.models import LandingBranch


@runtime_checkable
class LandingBranchRepository(Protocol):
    """The records of one workspace, one for each project, repository and branch chosen."""

    async def all(self) -> list[LandingBranch]: ...

    async def of_project(self, project_id: int) -> list[LandingBranch]: ...

    async def save(self, record: LandingBranch) -> LandingBranch:
        """The record as stored, on the version it was read at (0: a new one). Raises `LandingBranchChanged`."""
        ...

    async def delete(self, record: LandingBranch) -> None:
        """Nothing when it is gone."""
        ...


@runtime_checkable
class BranchProtection(Protocol):
    """The forge's protection of a branch. Each step raises `ProtectionFailed`; `default_branch` raises `NoBranchNamed`
    when the forge answers that there is none, and `protect` raises `BranchNotThere` when the forge protects only a
    branch that exists, and this one does not."""

    async def default_branch(self, repository: str) -> str: ...

    async def protect(self, repository: str, branch: str) -> None:
        """Only the platform's own account pushes to the branch and merges into it, administrators of the repository
        too. What the protection requires beside that stays. Safe to repeat."""
        ...


@runtime_checkable
class ProjectPlaces(Protocol):
    """Where the tasks of the workspace's projects land."""

    async def projects(self) -> dict[int, tuple[str | None, str | None]]:
        """Each project: its repository and its default branch, each None when it names none."""
        ...

    async def chosen_branches(self) -> Mapping[int, Sequence[str]]:
        """By project, the branches its open tasks chose to land on, or recorded when they were built. Those that tasks
        make themselves are left out."""
        ...
