from collections.abc import Collection, Mapping

from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    BranchesUnavailable,
    Project,
    RepositoryUnreachable,
)


class InMemoryBranchLister:
    """Branches by project id, for tests. `unreachable`: projects whose repository doesn't answer; `failing`: the reason
    a fetch fails, by project id. A fetch adds the branches in `fetched`."""

    def __init__(
        self,
        branches: Mapping[int, tuple[Branch, ...]] | None = None,
        unreachable: Collection[int] = (),
        failing: Mapping[int, str] | None = None,
        fetched: Mapping[int, tuple[Branch, ...]] | None = None,
    ) -> None:
        self.listed = dict(branches or {})
        self.unreachable = set(unreachable)
        self.failing = dict(failing or {})
        self.fetched = dict(fetched or {})
        self.fetches: list[int] = []

    async def branches(self, project: Project) -> tuple[Branch, ...]:
        if project.id in self.unreachable:
            raise RepositoryUnreachable(project.id)
        if project.id not in self.listed:
            raise BranchesUnavailable(f"{project.name} has no git repository.")
        return self.listed[project.id]

    async def fetch(self, project: Project) -> None:
        if project.id in self.unreachable:
            raise RepositoryUnreachable(project.id)
        self.fetches.append(project.id)
        self.listed[project.id] = (
            *self.listed.get(project.id, ()),
            *self.fetched.pop(project.id, ()),
        )
        if project.id in self.failing:
            raise BranchesUnavailable(self.failing[project.id])
