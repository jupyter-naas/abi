"""The forges landing runs against in tests: `source_control`'s own service on its in-memory adapter, with what the
landing tests set on a forge (file contents by commit, so a diff has patches; checks; a conflict; a merge the forge
refuses; a cut file list; a binary file; a branch it won't delete; a pull request closed with its head branch, as GitHub
and Forgejo close it) on a default forge and a forge named `github`, both behind one `source_control` service, which routes
a repository id to its forge (`github:acme/web` is `acme/web` on the forge named `github`)."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Any

from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    CHECK_FAILURE,
    CHECK_PENDING,
    CHECK_SUCCESS,
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
    Check,
    Commit,
    Diff,
    DiffFile,
    FileContent,
    FileWrite,
    MergeBlockedError,
    MergeConflictError,
    MergeResult,
    Proposal,
    ProposalHeadChangedError,
    RepoNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    PullCheck,
    PullState,
)

CHECKS = {
    CheckState.PASSING: (CHECK_SUCCESS, "success"),
    CheckState.FAILING: (CHECK_FAILURE, "failure"),
    CheckState.PENDING: (CHECK_PENDING, None),
    CheckState.SKIPPED: (CHECK_SUCCESS, "skipped"),
}


class ForgeDouble(InMemoryAdapter):
    """`source_control`'s in-memory adapter, with each commit's files (so a diff carries the patch of what each file
    has at its head, or none with `patches` False, as a forge gives none for a file too large), checks, conflicts and
    merge refusals by pull request.

    - `per_commit`: a diff lists each commit's files, oldest first, with no patch and no merging of entries, as
      Forgejo's compare does (a file added then removed is two entries; a rename is the new path, `renamed`).
    - `max_files`: a diff lists that many files at most, and says it is `truncated` (GitHub's compare stops at 300).
    - `binary`: paths whose patch is git's "Binary files … differ" line, with no hunk (as GitLab gives it).
    - `undecided`: source branches whose proposals the forge does not call mergeable, though they merge (a GitLab
      pipeline still running, a forge still checking).
    - `blank`: paths the forge gives with their size but no text and no bytes (GitHub's blob API can).
    - `kept`: branches the forge refuses to delete (protected), with its reason.
    - Deleting a branch closes the open proposals it is the head of, and its coming back reopens none.
    - `down`: each public step raises `ConnectionError`, as a forge that does not answer."""

    down = False

    def __getattribute__(self, name: str) -> Any:
        attribute = object.__getattribute__(self, name)
        if (
            not name.startswith("_")
            and callable(attribute)
            and object.__getattribute__(self, "down")
        ):

            def unanswered(*args: Any, **kwargs: Any) -> Any:
                raise ConnectionError("The forge did not answer.")

            return unanswered
        return attribute

    def __init__(self, patches: bool = True) -> None:
        super().__init__()
        self.patches = patches
        self.checks: dict[tuple[str, int], list[Check]] = {}
        self.conflicting: set[tuple[str, str]] = set()  # repo id, source branch
        # The paths a conflict names, as Forgejo's merge does: repo id, source branch.
        self.conflict_paths: dict[tuple[str, str], tuple[str, ...]] = {}
        self.refusal: str | None = None
        self.pins: dict[tuple[str, int], str | None] = {}
        self.max_files: int | None = None
        self.per_commit = False
        self.renames: dict[
            tuple[str, str], tuple[str, str]
        ] = {}  # repo id, commit: old, new path
        self.binary: set[tuple[str, str]] = set()  # repo id, path
        self.undecided: set[tuple[str, str]] = set()  # repo id, source branch
        self.kept: dict[tuple[str, str], str] = {}  # repo id, branch: the reason
        self.blank: set[tuple[str, str]] = set()  # repo id, path
        self._trees: dict[tuple[str, str], dict[str, str]] = {}

    def _tree(self, repo_id: str, ref: str | None) -> dict[str, str]:
        sha = self._resolve(self._repo(repo_id), ref)
        return dict(self._trees.get((repo_id, sha or ""), {}))

    def upsert_file(
        self,
        *,
        repo_id: str,
        path: str,
        content: str | bytes,
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        tree = self._tree(repo_id, branch)
        commit = super().upsert_file(
            repo_id=repo_id,
            path=path,
            content=content,
            message=message,
            branch=branch,
            author_name=author_name,
            author_email=author_email,
        )
        tree[path] = content if isinstance(content, str) else content.decode()
        self._trees[(repo_id, commit.sha)] = tree
        return commit

    def upsert_files(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
        expected_head: str | None = None,
    ) -> Commit:
        tree = self._tree(repo_id, branch)
        commit = super().upsert_files(
            repo_id=repo_id,
            files=files,
            message=message,
            branch=branch,
            author_name=author_name,
            author_email=author_email,
            expected_head=expected_head,
        )
        for item in files:
            if item.delete:
                tree.pop(item.path, None)
            else:
                content = item.content
                tree[item.path] = (
                    content if isinstance(content, str) else bytes(content).decode()
                )
        self._trees[(repo_id, commit.sha)] = tree
        return commit

    def _each_commit(self, repo_id: str, base: str, head: str) -> Diff:
        repo = self._repo(repo_id)
        files: list[DiffFile] = []
        between = self._between(
            repo, self._resolve(repo, base), self._resolve(repo, head)
        )
        for sha in between:
            old, new = self.renames.get((repo_id, sha), (None, None))
            for path, status in repo["graph"][sha]["changes"].items():
                if path == old:
                    continue
                if path == new:
                    files.append(DiffFile(path, "renamed", 0, 0, old_path=old))
                else:
                    files.append(DiffFile(path, status, 0, 0))
        return Diff(files=tuple(files))

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        diff = super().get_diff(repo_id=repo_id, base=base, head=head)
        if self.per_commit:
            return self._each_commit(repo_id, base, head)
        tree = self._tree(repo_id, head)
        files = []
        for file in diff.files:
            text = tree.get(file.path)
            patch = None
            if (repo_id, file.path) in self.binary:
                patch = f"Binary files a/{file.path} and b/{file.path} differ\n"
            elif self.patches and text is not None and file.status != "removed":
                lines = text.splitlines()
                patch = f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join(
                    f"+{line}" for line in lines
                )
            files.append(dataclasses.replace(file, patch=patch))
        if self.max_files is not None and len(files) > self.max_files:
            return Diff(files=tuple(files[: self.max_files]), truncated=True)
        return Diff(files=tuple(files))

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        if (reason := self.kept.get((repo_id, name))) is not None:
            raise ValidationError(reason)
        super().delete_branch(repo_id=repo_id, name=name)
        for proposal in self.list_proposals(repo_id=repo_id):
            if proposal.source_branch == name:
                self.update_proposal(
                    repo_id=repo_id, number=proposal.number, state=PROPOSAL_CLOSED
                )

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        tree = self._tree(repo_id, ref)
        if path not in tree:
            # As the forges give it: a missing file is the repository's not-found error.
            raise RepoNotFoundError(f"{repo_id}:{path}@{ref}")
        text = tree[path]
        if (repo_id, path) in self.blank:
            return FileContent(path=path, name=path, size=len(text), text=None)
        return FileContent(path=path, name=path, size=len(text), text=text)

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        super().list_checks(repo_id=repo_id, number=number)
        return list(self.checks.get((repo_id, number), []))

    def _to_proposal(self, repo_id: str, record: dict) -> Proposal:
        proposal = super()._to_proposal(repo_id, record)
        if (repo_id, proposal.source_branch) in self.conflicting | self.undecided:
            proposal = dataclasses.replace(proposal, mergeable=False)
        return proposal

    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        head_sha: str | None = None,
        target_branch: str | None = None,
        as_user: str | None = None,
    ) -> MergeResult:
        record = self._proposal(repo_id, number)
        if record["state"] == PROPOSAL_OPEN:
            head = self._heads(repo_id, record)[1]
            if head_sha is not None and head_sha != head:
                raise ProposalHeadChangedError(f"{repo_id}#{number}: head moved")
            if (key := (repo_id, record["source_branch"])) in self.conflicting:
                if paths := self.conflict_paths.get(key):
                    raise MergeConflictError(
                        f"merge conflict: changed on both sides: {', '.join(paths)}"
                    )
                raise MergeConflictError(f"{repo_id}#{number} conflicts")
            if self.refusal:
                raise MergeBlockedError(self.refusal)
        base = self._tree(repo_id, record["target_branch"])
        branch = self._tree(repo_id, record["source_branch"])
        result = super().merge(
            repo_id=repo_id,
            number=number,
            method=method,
            head_sha=head_sha,
            target_branch=target_branch,
            as_user=as_user,
        )
        self._trees[(repo_id, result.sha or "")] = {**base, **branch}
        self.pins[(repo_id, number)] = head_sha
        return result


class SourceControlWorld:
    """A default forge and a forge named `github`, each an in-memory `source_control`, and the steps tests take on a
    repository of one of them: what an agent pushes, what someone does by hand on the forge."""

    def __init__(self, patches: bool = True) -> None:
        self.doubles = {"": ForgeDouble(patches), "github": ForgeDouble(patches)}
        self.source_control = SourceControlService(
            self.doubles[""], forges={"github": self.doubles["github"]}
        )

    def unreachable(self, on: bool = True) -> None:
        """No forge answers (or each answers again)."""
        for double in self.doubles.values():
            double.down = on

    def double(self, repository: str) -> tuple[ForgeDouble, str]:
        forge, separator, rest = repository.partition(":")
        return (
            (self.doubles[forge], rest) if separator else (self.doubles[""], repository)
        )

    def repository(self, repository: str, branches: Sequence[str] = ()) -> str:
        """`repository` on its forge, with `main` and `branches` made from it."""
        double, path = self.double(repository)
        owner, name = path.split("/", 1)
        double.ensure_repo(owner=owner, name=name)
        for branch in branches:
            double.create_branch(repo_id=path, name=branch, from_ref="main")
        return repository

    def head(self, repository: str, branch: str) -> str | None:
        double, path = self.double(repository)
        return {b.name: b.commit_sha for b in double.list_branches(repo_id=path)}.get(
            branch
        )

    def branches(self, repository: str) -> set[str]:
        double, path = self.double(repository)
        return {branch.name for branch in double.list_branches(repo_id=path)}

    def push(
        self,
        repository: str,
        branch: str,
        files: Mapping[str, str] | None = None,
        start: str = "main",
    ) -> str:
        """The agent commits `files` on `branch` (made from `start` the first time) and pushes it: its new head."""
        double, path = self.double(repository)
        if branch not in self.branches(repository):
            double.create_branch(repo_id=path, name=branch, from_ref=start)
        commit = None
        for file, content in (
            files or {f"{branch}.txt": f"work on {branch}\n"}
        ).items():
            commit = double.upsert_file(
                repo_id=path, path=file, content=content, message="work", branch=branch
            )
        assert commit is not None
        return commit.sha

    def file(self, repository: str, branch: str, path: str) -> str | None:
        double, repo = self.double(repository)
        return double._tree(repo, branch).get(path)

    def proposals(self, repository: str, state: str = "all") -> list[Proposal]:
        double, path = self.double(repository)
        return double.list_proposals(repo_id=path, state=state)

    def proposal(self, repository: str, number: int) -> Proposal:
        double, path = self.double(repository)
        return double.get_proposal(repo_id=path, number=number)

    def set_checks(
        self, repository: str, number: int, checks: Sequence[PullCheck]
    ) -> None:
        double, path = self.double(repository)
        double.checks[(path, number)] = [
            Check(
                name=check.name,
                status=CHECKS[check.state][0],
                conclusion=CHECKS[check.state][1],
            )
            for check in checks
        ]

    def per_commit(self, repository: str) -> None:
        """The forge lists each commit's files, with no patch, as Forgejo's compare does."""
        double, _ = self.double(repository)
        double.per_commit = True

    def remove(self, repository: str, branch: str, path: str) -> str:
        """The agent removes `path` on `branch` and pushes it: its new head."""
        double, repo = self.double(repository)
        return double.upsert_files(
            repo_id=repo,
            files=[FileWrite(path=path, content="", delete=True)],
            message="remove",
            branch=branch,
        ).sha

    def rename(self, repository: str, branch: str, old: str, new: str) -> str:
        """The agent renames `old` to `new` on `branch` and pushes it: its new head."""
        double, repo = self.double(repository)
        text = double._tree(repo, branch)[old]
        commit = double.upsert_files(
            repo_id=repo,
            files=[
                FileWrite(path=old, content="", delete=True),
                FileWrite(path=new, content=text),
            ],
            message="rename",
            branch=branch,
        )
        double.renames[(repo, commit.sha)] = (old, new)
        return commit.sha

    def cut(self, repository: str, max_files: int | None) -> None:
        """The forge lists `max_files` files of a diff at most, and says the list is cut."""
        double, _ = self.double(repository)
        double.max_files = max_files

    def binary(self, repository: str, path: str) -> None:
        """The forge gives `path`'s patch as git's binary line, with no hunk."""
        double, repo = self.double(repository)
        double.binary.add((repo, path))

    def undecided(self, repository: str, branch: str) -> None:
        """The forge does not call `branch`'s pull requests mergeable, though they merge."""
        double, repo = self.double(repository)
        double.undecided.add((repo, branch))

    def blank(self, repository: str, path: str) -> None:
        """The forge gives `path` with its size but no text and no bytes."""
        double, repo = self.double(repository)
        double.blank.add((repo, path))

    def keep(self, repository: str, branch: str, reason: str) -> None:
        """The forge refuses to delete `branch`, with `reason`."""
        double, repo = self.double(repository)
        double.kept[(repo, branch)] = reason

    def conflict(
        self, repository: str, branch: str, on: bool = True, paths: tuple[str, ...] = ()
    ) -> None:
        """`branch`'s merge conflicts (`on`), naming `paths` as Forgejo does when given."""
        double, path = self.double(repository)
        (double.conflicting.add if on else double.conflicting.discard)((path, branch))
        if on and paths:
            double.conflict_paths[(path, branch)] = paths
        else:
            double.conflict_paths.pop((path, branch), None)

    def change_by_hand(self, repository: str, number: int, state: PullState) -> None:
        double, path = self.double(repository)
        if state is PullState.MERGED:
            double.merge(repo_id=path, number=number)
        else:
            wanted = PROPOSAL_OPEN if state is PullState.OPEN else PROPOSAL_CLOSED
            double.update_proposal(repo_id=path, number=number, state=wanted)

    def change_base_by_hand(self, repository: str, number: int, base: str) -> None:
        double, path = self.double(repository)
        double.update_proposal(repo_id=path, number=number, target_branch=base)

    def pinned(self, repository: str, number: int) -> str | None:
        double, path = self.double(repository)
        if double.get_proposal(repo_id=path, number=number).state != PROPOSAL_MERGED:
            return None
        return double.pins.get((path, number))

    def comments(self, repository: str, number: int) -> list[str]:
        double, path = self.double(repository)
        return [c.body for c in double.list_comments(repo_id=path, number=number)]
