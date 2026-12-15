"""`BranchLister` on `source_control`: the branches of the project's repository (`Project.repository`), as the forge
has them, read as the caller (`asyncio.to_thread` carries its `CallContext`): only what the caller may list shows."""

import asyncio
from typing import Protocol

from naas_abi_core.services.iam.IAMPorts import IAMError
from naas_abi_core.services.source_control.SourceControlPorts import (
    Branch as ForgeBranch,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    RepoNotFoundError,
    SourceControlError,
)
from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    BranchesUnavailable,
    Project,
    RepositoryUnreachable,
)


class Branches(Protocol):
    """The `source_control` service, as the lister uses it."""

    def list_branches(self, *, repo_id: str) -> list[ForgeBranch]: ...


class SourceControlBranchLister:
    def __init__(self, source_control: Branches) -> None:
        self._source_control = source_control

    async def branches(self, project: Project) -> tuple[Branch, ...]:
        if not project.repository:
            raise BranchesUnavailable(f"{project.name} names no repository.")
        repository = project.repository
        try:
            listed = await asyncio.to_thread(
                self._source_control.list_branches, repo_id=repository
            )
        except (RepoNotFoundError, IAMError):
            raise BranchesUnavailable(
                f"{repository} isn't in source control, or you may not read it."
            ) from None
        except (OSError, TimeoutError) as exc:
            raise RepositoryUnreachable(project.id) from exc
        except SourceControlError as exc:
            if exc.status in (502, 503, 504):
                raise RepositoryUnreachable(project.id) from exc
            raise BranchesUnavailable(
                f"{repository}'s branches can't be listed: {exc}"
            ) from exc
        return tuple(Branch(branch.name) for branch in listed)

    async def fetch(self, project: Project) -> None:
        """Nothing to bring up to date: `branches` reads the forge as it is. A project without a repository, or with
        one that doesn't answer, fails as `branches` does."""
        await self.branches(project)
