from collections.abc import Iterable
from typing import Any

from naas_abi_core.services.work.runs.domain.models import Checkout


class InMemoryRetargetGit:
    """A project's checkout as a change of branch sees it, for tests: its branches with the base each remembers, its
    remotes and remote branches. Every commit is held unless `unheld` names it."""

    def __init__(
        self,
        branches: dict[str, str | None],
        remotes: tuple[str, ...] = ("origin",),
        remote_branches: Iterable[str] = (),
        unheld: Iterable[str] = (),
    ) -> None:
        self.branches = dict(branches)
        self._remotes = remotes
        self.remote_branches = set(remote_branches)
        self.unheld = set(unheld)
        self.cut_remotes: dict[str, str | None] = {}
        self.calls: list[tuple[Any, ...]] = []

    async def remotes(self, repo: Checkout) -> tuple[str, ...]:
        return self._remotes

    async def has_branch(self, repo: Checkout, branch: str) -> bool:
        return branch in self.branches

    async def has_remote_branch(self, repo: Checkout, name: str) -> bool:
        return name in self.remote_branches

    async def track(self, repo: Checkout, branch: str, remote_branch: str) -> str:
        self.calls.append(("track", branch, remote_branch))
        self.branches[branch] = None
        return "c0ffee"

    async def create_branch(self, repo: Checkout, branch: str, start: str) -> str:
        self.calls.append(("create", branch, start))
        self.branches[branch] = None
        return "c0ffee"

    async def delete_branch(self, repo: Checkout, branch: str, commit: str) -> None:
        self.calls.append(("delete", branch, commit))
        self.branches.pop(branch, None)

    async def merge_base(self, repo: Checkout, branch: str, other: str) -> str | None:
        return "5ta7t"

    async def holds(self, repo: Checkout, branch: str, commit: str) -> bool:
        return commit not in self.unheld

    async def cut_from(self, repo: Checkout, branch: str) -> str | None:
        return self.branches.get(branch)

    async def cut_remote(self, repo: Checkout, branch: str) -> str | None:
        return self.cut_remotes.get(branch)

    async def remember_base(
        self,
        repo: Checkout,
        branch: str,
        base: str,
        remote: str | None = None,
    ) -> None:
        self.calls.append(("remember", branch, base))
        self.branches[branch] = base
        self.cut_remotes[branch] = remote
