from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from naas_abi_core.services.work.runs.domain.models import (
    Checkout,
    CheckState,
    ForgeFound,
    ForgeInfo,
    PullCheck,
    PullChecksFailed,
    PullConflict,
    PullFailed,
    PullGone,
    PullState,
    PullStatus,
    PullUnreachable,
)

HERE = Checkout(1)  # the project's checkout whose remote `remote()` sets
REPO = "acme/web"


@dataclass
class _Pull:
    head: str
    base: str
    title: str
    body: str
    state: PullState = PullState.OPEN
    mergeable: bool | None = True
    checks: tuple[PullCheck, ...] = ()
    comments: list[str] = field(default_factory=list)
    pinned: str | None = None


@dataclass
class InMemoryForges:
    """Forges within a process, for tests: the checkouts' remotes, the branches pushed and the pull requests, one world
    for every repository. It is also the world the shared contract drives. `reachable` False: nothing answers."""

    reachable: bool = True
    found: dict[Checkout, ForgeFound] = field(
        default_factory=dict
    )  # each checkout's forge
    detections: list[tuple[Checkout, str | None]] = field(default_factory=list)
    tokens: list[str | None] = field(
        default_factory=list
    )  # the token of each forge call, in order
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    refusal: str | None = None  # the forge refuses every call with this
    logged_in: bool = True
    merge_refusal: str | None = None  # the forge refuses every merge with this

    def __post_init__(self) -> None:
        self._pushed: dict[tuple[str, str], str] = {}
        self._pulls: dict[tuple[str, int], _Pull] = {}
        self._known: Mapping[str, ForgeFound] = {
            "git@github.com:acme/web.git": ForgeFound(
                ForgeInfo("github", "github.com", "acme", "web")
            )
        }

    # The world
    def push(self, branch: str, commit: str, repo: str = REPO) -> None:
        self._pushed[(repo, branch)] = commit

    def set_checks(
        self, number: int, checks: list[PullCheck], repo: str = REPO
    ) -> None:
        self._pulls[(repo, number)].checks = tuple(checks)

    def set_conflicting(self, number: int, repo: str = REPO) -> None:
        self._pulls[(repo, number)].mergeable = False

    def refuse_merges(self, reason: str | None) -> None:
        self.merge_refusal = reason

    def pinned(self, number: int, repo: str = REPO) -> str | None:
        return self._pulls[(repo, number)].pinned

    def comments(self, number: int, repo: str = REPO) -> list[str]:
        return self._pulls[(repo, number)].comments

    def change_by_hand(self, number: int, state: PullState, repo: str = REPO) -> None:
        self._pulls[(repo, number)].state = state

    def change_base_by_hand(self, number: int, base: str, repo: str = REPO) -> None:
        """Someone changed the branch it merges into on the forge."""
        self._pulls[(repo, number)].base = base

    def forget(self, number: int, repo: str = REPO) -> None:
        del self._pulls[(repo, number)]

    def log_out(self) -> None:
        self.logged_in = False

    def unreachable(self) -> None:
        self.reachable = False

    def remote(self, url: str | None, checkout: Checkout = HERE) -> None:
        self.found[checkout] = self._known.get(
            url or "", ForgeFound(reason="The project's checkout has no git remote.")
        )

    def pull(self, number: int, repo: str = REPO) -> _Pull:
        return self._pulls[(repo, number)]

    # The Forges
    def _answer(self) -> None:
        if not self.reachable:
            raise PullUnreachable("The forge did not answer.")

    def _enter(self, token: str | None) -> None:
        self._answer()
        if self.refusal:
            raise PullFailed(self.refusal)
        if not self.logged_in and not token:
            raise PullFailed("No login here, and no token was given.")
        self.tokens.append(token)

    def _status(self, forge: ForgeInfo, number: int) -> PullStatus:
        pull = self._pulls.get((f"{forge.owner}/{forge.repo}", number))
        if pull is None:
            raise PullGone(
                f"Pull request #{number} isn't on {forge.owner}/{forge.repo}."
            )
        commit = self._pushed.get((f"{forge.owner}/{forge.repo}", pull.head), "")
        return PullStatus(
            number,
            f"{forge.web_url}/pull/{number}",
            pull.state,
            pull.head,
            pull.base,
            commit,
            pull.mergeable,
            pull.checks,
        )

    async def detect(self, repo: Checkout, branch: str | None) -> ForgeFound:
        self._answer()
        self.detections.append((repo, branch))
        return self.found.get(
            repo, ForgeFound(reason="The project's checkout has no git remote.")
        )

    async def open_or_update(
        self,
        forge: ForgeInfo,
        head: str,
        base: str,
        title: str,
        body: str,
        token: str | None,
    ) -> PullStatus:
        self._enter(token)
        self.calls.append(("open_or_update", forge, head, base, title, body))
        repo = f"{forge.owner}/{forge.repo}"
        for (path, number), pull in self._pulls.items():
            if path == repo and (pull.head, pull.base, pull.state) == (
                head,
                base,
                PullState.OPEN,
            ):
                pull.title, pull.body = title, body
                return self._status(forge, number)
        if (repo, head) not in self._pushed:
            raise PullFailed(f"{head} isn't on {repo}: push it first.")
        number = 1 + max((n for (path, n) in self._pulls if path == repo), default=0)
        self._pulls[(repo, number)] = _Pull(head, base, title, body)
        return self._status(forge, number)

    async def pull_request(
        self, forge: ForgeInfo, number: int, token: str | None
    ) -> PullStatus:
        self._enter(token)
        self.calls.append(("pull_request", forge, number))
        return self._status(forge, number)

    async def merge(
        self, forge: ForgeInfo, number: int, head_commit: str, token: str | None
    ) -> None:
        self._enter(token)
        self.calls.append(("merge", forge, number, head_commit))
        status = self._status(forge, number)
        if status.state is PullState.CLOSED:
            raise PullGone(f"Pull request #{number} is closed.")
        if status.state is PullState.MERGED:
            raise PullFailed(f"Pull request #{number} is merged already.")
        if status.head_commit != head_commit:
            raise PullFailed(
                f"Pull request #{number}'s head is {status.head_commit[:8]}, not {head_commit[:8]}."
            )
        if status.mergeable is False:
            raise PullConflict(f"Pull request #{number} conflicts with {status.base}.")
        if failing := [
            check.name for check in status.checks if check.state is CheckState.FAILING
        ]:
            raise PullChecksFailed(
                f"Pull request #{number} has failing checks: {', '.join(failing)}."
            )
        if self.merge_refusal:
            raise PullFailed(self.merge_refusal)
        pull = self._pulls[(f"{forge.owner}/{forge.repo}", number)]
        pull.state, pull.pinned = PullState.MERGED, head_commit

    async def close(
        self, forge: ForgeInfo, number: int, comment: str | None, token: str | None
    ) -> None:
        self._enter(token)
        self.calls.append(("close", forge, number, comment))
        self._status(forge, number)
        pull = self._pulls[(f"{forge.owner}/{forge.repo}", number)]
        if comment:
            pull.comments.append(comment)
        if pull.state is PullState.OPEN:
            pull.state = PullState.CLOSED

    async def reopen(self, forge: ForgeInfo, number: int, token: str | None) -> None:
        self._enter(token)
        self.calls.append(("reopen", forge, number))
        if self._status(forge, number).state is PullState.MERGED:
            raise PullFailed(
                f"Pull request #{number} was merged: it can't be reopened."
            )
        self._pulls[(f"{forge.owner}/{forge.repo}", number)].state = PullState.OPEN

    async def set_base(
        self, forge: ForgeInfo, number: int, base: str, token: str | None
    ) -> None:
        self._enter(token)
        self.calls.append(("set_base", forge, number, base))
        status = self._status(forge, number)
        if status.state is not PullState.OPEN:
            raise PullFailed(
                f"Pull request #{number} is {status.state.value}: its base can't be changed."
            )
        self._pulls[(f"{forge.owner}/{forge.repo}", number)].base = base
