"""The contract every ``ISourceControlAdapter`` test class runs.

A test class subclasses ``GenericSourceControlSecondaryAdapterTest`` and gives
``adapter_class``: the class must have each method of the port.

The landing scenario runs when the class also gives two fixtures:

- ``adapter``: an instance of the adapter;
- ``scratch_repo``: the id (``owner/name``) of a repository with a default
  branch and at least one commit, that the scenario may write to. It is a full
  id (``<forge>:<owner>/<name>``) when ``landing_service`` puts the adapter on
  a named forge.

A class that cannot give them (an adapter tested with a fake HTTP session)
skips the scenario, and the skip says why. The scenario goes through
``SourceControlService`` (no IAM wired), so the service's own checks run too:
``landing_service`` makes it, with the adapter as the default forge unless a
class says otherwise.
It writes on a new branch with a unique name, so two live runs never collide,
and it deletes that branch at the end, whatever happens.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from abc import ABC, abstractmethod
from datetime import UTC, datetime

import pytest
from naas_abi_core.services.source_control.names import full_repo_id
from naas_abi_core.services.source_control.SourceControlPorts import (
    ACCESS_LEVELS,
    GIT_TOKEN_PREFIX,
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
    REVIEW_COMMENT,
    BranchNameConflictError,
    BranchNotFoundError,
    Commit,
    FileWrite,
    HeadMovedError,
    ISourceControlAdapter,
    ProposalHeadChangedError,
    ProposalMergedError,
    ProposalNotFoundError,
    ProposalTargetChangedError,
    RepoNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    ALL_FORGES,
    SourceControlService,
)

REQUIRED_METHODS = (
    "ensure_user",
    "find_user",
    "ensure_repo",
    "create_repo",
    "list_repos",
    "delete_repo",
    "add_collaborator",
    "remove_collaborator",
    "list_collaborators",
    "list_forge_users",
    "list_contents",
    "get_file",
    "upsert_file",
    "upsert_files",
    "list_commits",
    "list_branches",
    "create_branch",
    "delete_branch",
    "get_diff",
    "create_proposal",
    "list_proposals",
    "get_proposal",
    "update_proposal",
    "get_proposal_diff",
    "list_proposal_commits",
    "list_comments",
    "list_reviews",
    "add_comment",
    "submit_review",
    "list_checks",
    "list_workflow_runs",
    "set_branch_protection",
    "merge",
    "mint_git_token",
    "mint_revocable_git_token",
    "revoke_git_token",
    "list_git_tokens",
    "mint_repo_token",
    "revoke_repo_token",
)

# The longest the scenario waits for a forge to compute ``mergeable``.
MERGEABLE_WAIT_SECONDS = 30.0
MERGEABLE_POLL_SECONDS = 2.0

_NOTE = "# Landing scenario\n\nA file the landing scenario writes.\n"
_DATA = "one\ntwo\nthree\n"


class GenericSourceControlSecondaryAdapterTest(ABC):
    @pytest.fixture
    @abstractmethod
    def adapter_class(self):
        raise NotImplementedError()

    @pytest.fixture
    def adapter(self):
        """An adapter instance for the landing scenario. Override it."""
        pytest.skip(
            f"{type(self).__name__} gives no `adapter` fixture: the landing "
            "scenario needs a working adapter (a live forge, a local one or an "
            "in-memory one), not a fake HTTP session"
        )

    @pytest.fixture
    def scratch_repo(self):
        """A repository id with a default branch and one commit. Override it."""
        pytest.skip(
            f"{type(self).__name__} gives no `scratch_repo` fixture: the landing "
            "scenario needs a repository it may write to"
        )

    def landing_service(self, adapter) -> SourceControlService:
        """The service the landing scenario goes through. Override it to put
        ``adapter`` on a named forge (and give ``scratch_repo`` a full id)."""
        return SourceControlService(adapter)

    def test_adapter_has_required_methods(self, adapter_class):
        for method in REQUIRED_METHODS:
            assert callable(getattr(adapter_class, method, None)), (
                f"adapter is missing required method: {method}"
            )

    # -- landing scenario ----------------------------------------------------

    def test_landing_scenario(self, adapter, scratch_repo):
        """Steps 1 to 14: a branch, a commit, a proposal, a review, a close, a
        reopen, a new target and a merge pinned to the head. An adapter without proposals (NotImplementedError
        at a proposal step) runs the branch and file steps, then the test is
        skipped with the reason."""
        service = self.landing_service(adapter)
        repo_id = scratch_repo
        run = uuid.uuid4().hex[:12]
        branch = f"landing/{run}"
        # The proposal's other target in step 9b.
        other_target = f"landing/{run}-target"
        folder = f"landing-{run}"
        note_path, data_path = f"{folder}/note.md", f"{folder}/data.txt"
        default = _default_branch(service, repo_id)
        base_sha = _branch_head(service, repo_id, default)
        assert base_sha, f"the default branch {default} has no commit"
        proposals_skipped: str | None = None
        try:
            # 1. A new branch from the default branch; a second create conflicts.
            created = service.create_branch(
                repo_id=repo_id, name=branch, from_ref=default
            )
            assert created.name == branch
            assert created.commit_sha == base_sha
            with pytest.raises(BranchNameConflictError):
                service.create_branch(repo_id=repo_id, name=branch, from_ref=default)

            # 2. Two new files and the delete of a missing path: one commit.
            before = {c.sha for c in service.list_commits(repo_id=repo_id, ref=branch)}
            commit = service.upsert_files(
                repo_id=repo_id,
                files=[
                    FileWrite(path=note_path, content=_NOTE),
                    FileWrite(path=data_path, content=_DATA),
                    FileWrite(path=f"{folder}/absent.txt", content="", delete=True),
                ],
                message=f"Landing scenario {run}",
                branch=branch,
            )
            after = service.list_commits(repo_id=repo_id, ref=branch)
            assert [c.sha for c in after if c.sha not in before] == [commit.sha]
            assert _branch_head(service, repo_id, branch) == commit.sha

            # 3. The files on the branch.
            assert (
                service.get_file(repo_id=repo_id, path=note_path, ref=branch).text
                == _NOTE
            )
            assert (
                service.get_file(repo_id=repo_id, path=data_path, ref=branch).text
                == _DATA
            )
            listed = service.list_contents(repo_id=repo_id, path=folder, ref=branch)
            assert {note_path, data_path} <= {entry.path for entry in listed}

            # 4. The diff from the default branch's head names the two files.
            diff = service.get_diff(repo_id=repo_id, base=base_sha, head=commit.sha)
            assert {f.path for f in diff.files} == {note_path, data_path}

            # 5 to 12, while the adapter has proposals.
            try:
                _proposal_steps(
                    service,
                    repo_id,
                    run,
                    branch,
                    other_target,
                    default,
                    base_sha,
                    commit,
                    note_path,
                    data_path,
                )
            except NotImplementedError as exc:
                proposals_skipped = str(exc) or type(exc).__name__

            # 13. Delete the branch; a second delete does not find it.
            service.delete_branch(repo_id=repo_id, name=branch)
            with pytest.raises(BranchNotFoundError):
                service.delete_branch(repo_id=repo_id, name=branch)

            # 14. Typed errors.
            owner = repo_id.rpartition("/")[0]
            with pytest.raises(RepoNotFoundError):
                service.list_branches(repo_id=f"{owner}/landing-missing-{run}")
            with pytest.raises(ValidationError):
                service.get_diff(repo_id=repo_id, base=base_sha, head="0" * 40)
            if proposals_skipped is None:
                with pytest.raises(ProposalNotFoundError):
                    service.get_proposal(repo_id=repo_id, number=999_999)
        finally:
            with contextlib.suppress(Exception):
                names = {b.name for b in service.list_branches(repo_id=repo_id)}
                for name in (branch, other_target):
                    if name in names:
                        service.delete_branch(repo_id=repo_id, name=name)
        if proposals_skipped is not None:
            pytest.skip(
                "branch and file steps (1 to 4, 13, 14) passed; proposal steps "
                f"(5 to 12) skipped: {proposals_skipped}"
            )

    def test_landing_repo_token(self, adapter, scratch_repo):
        """Step 15: mint a repository token, then revoke it (twice: a revoked
        token is no error). Skipped when the adapter has no repository tokens."""
        service = self.landing_service(adapter)
        try:
            token = service.mint_repo_token(
                repo_id=scratch_repo, permission="write", ttl_seconds=3600
            )
        except NotImplementedError as exc:
            pytest.skip(f"no repository tokens: {exc}")
        assert token.token
        assert token.username
        assert token.permission in ("read", "write")
        assert token.token not in repr(token)
        if token.expires_at is not None:
            end = datetime.fromisoformat(token.expires_at)
            assert end > datetime.now(UTC)
        service.revoke_repo_token(repo_id=scratch_repo, token=token.token)
        service.revoke_repo_token(repo_id=scratch_repo, token=token.token)


def _proposal_steps(
    service: SourceControlService,
    repo_id: str,
    run: str,
    branch: str,
    other_target: str,
    default: str,
    base_sha: str,
    commit: Commit,
    note_path: str,
    data_path: str,
) -> None:
    # 5. A proposal from the branch into the default branch, open, its head set.
    proposal = service.create_proposal(
        repo_id=repo_id,
        title=f"Landing scenario {run}",
        body="Opened by the source_control landing scenario.",
        source_branch=branch,
        target_branch=default,
    )
    number = proposal.number
    assert proposal.state == PROPOSAL_OPEN
    fetched = service.get_proposal(repo_id=repo_id, number=number)
    assert fetched.state == PROPOSAL_OPEN
    assert fetched.head_sha == commit.sha
    open_ones = {
        p.number: p for p in service.list_proposals(repo_id=repo_id, state="open")
    }
    assert number in open_ones
    assert open_ones[number].head_sha == commit.sha

    # 6. Its diff and its commits (newest last).
    proposal_diff = service.get_proposal_diff(repo_id=repo_id, number=number)
    assert {f.path for f in proposal_diff.files} == {note_path, data_path}
    commits = service.list_proposal_commits(repo_id=repo_id, number=number)
    assert commits and commits[-1].sha == commit.sha

    # 7. A comment, and a comment on a line of a new file.
    general = f"Landing scenario {run}: a comment."
    on_line = f"Landing scenario {run}: a comment on a line."
    service.add_comment(repo_id=repo_id, number=number, body=general)
    service.add_comment(
        repo_id=repo_id, number=number, body=on_line, path=note_path, line=1
    )
    comments = {
        c.body: c for c in service.list_comments(repo_id=repo_id, number=number)
    }
    assert general in comments and on_line in comments
    assert (comments[on_line].path, comments[on_line].line) == (note_path, 1)

    # 8. A review that comments (a bot cannot approve its own proposal).
    review = service.submit_review(
        repo_id=repo_id,
        number=number,
        event="comment",
        body=f"Landing scenario {run}: a review.",
    )
    assert review.state == REVIEW_COMMENT
    reviews = service.list_reviews(repo_id=repo_id, number=number)
    assert review.id in {r.id for r in reviews}

    # 9. Checks: a list, empty when the repository runs none.
    assert isinstance(service.list_checks(repo_id=repo_id, number=number), list)

    # 9b. Close and reopen; a new target only for a proposal open after the
    # call (the rule of every adapter: GitHub refuses the base of a closed
    # pull request); back to the default branch with a new title and body.
    # Each answer is the proposal as it is then.
    closed = service.update_proposal(repo_id=repo_id, number=number, state="closed")
    assert closed.state == PROPOSAL_CLOSED
    assert service.get_proposal(repo_id=repo_id, number=number).state == PROPOSAL_CLOSED
    service.create_branch(repo_id=repo_id, name=other_target, from_ref=default)
    with pytest.raises(ValidationError):
        service.update_proposal(
            repo_id=repo_id, number=number, target_branch=other_target
        )
    reopened = service.update_proposal(
        repo_id=repo_id, number=number, state="open", target_branch=other_target
    )
    assert (reopened.state, reopened.target_branch) == (PROPOSAL_OPEN, other_target)
    current = service.get_proposal(repo_id=repo_id, number=number)
    assert (current.state, current.target_branch) == (PROPOSAL_OPEN, other_target)
    for refused in (
        {"state": "closed", "target_branch": default},
        {"target_branch": f"landing/{run}-missing"},
        {"target_branch": branch},
    ):
        with pytest.raises(ValidationError):
            service.update_proposal(repo_id=repo_id, number=number, **refused)
    current = service.get_proposal(repo_id=repo_id, number=number)
    assert (current.state, current.target_branch) == (PROPOSAL_OPEN, other_target)
    back = service.update_proposal(
        repo_id=repo_id,
        number=number,
        target_branch=default,
        title=f"Landing scenario {run}, again",
        body="Moved back by the landing scenario.",
    )
    assert (back.state, back.target_branch, back.title, back.body) == (
        PROPOSAL_OPEN,
        default,
        f"Landing scenario {run}, again",
        "Moved back by the landing scenario.",
    )
    service.delete_branch(repo_id=repo_id, name=other_target)

    # 10. Wait while the forge computes ``mergeable``.
    deadline = time.monotonic() + MERGEABLE_WAIT_SECONDS
    current = service.get_proposal(repo_id=repo_id, number=number)
    while not current.mergeable and time.monotonic() < deadline:
        time.sleep(MERGEABLE_POLL_SECONDS)
        current = service.get_proposal(repo_id=repo_id, number=number)
    assert current.mergeable, f"not mergeable after {MERGEABLE_WAIT_SECONDS:.0f}s"

    # 11. A merge pinned to another commit merges nothing.
    with pytest.raises(ProposalHeadChangedError):
        service.merge(repo_id=repo_id, number=number, head_sha=base_sha)
    assert service.get_proposal(repo_id=repo_id, number=number).state == PROPOSAL_OPEN

    # 11b. A merge meant for another branch than the proposal's merges nothing.
    with pytest.raises(ProposalTargetChangedError):
        service.merge(
            repo_id=repo_id,
            number=number,
            head_sha=commit.sha,
            target_branch=f"landing/{run}-approved",
        )
    assert service.get_proposal(repo_id=repo_id, number=number).state == PROPOSAL_OPEN

    # 12. A merge pinned to the head and to its branch merges.
    result = service.merge(
        repo_id=repo_id, number=number, head_sha=commit.sha, target_branch=default
    )
    assert result.merged is True
    assert service.get_proposal(repo_id=repo_id, number=number).state == PROPOSAL_MERGED

    # 12b. A merged proposal does not change.
    with pytest.raises(ProposalMergedError):
        service.update_proposal(repo_id=repo_id, number=number, state="closed")
    with pytest.raises(ProposalMergedError):
        service.update_proposal(repo_id=repo_id, number=number, title="changed")
    assert service.get_proposal(repo_id=repo_id, number=number).state == PROPOSAL_MERGED


def _default_branch(service: SourceControlService, repo_id: str) -> str:
    for repo in service.list_repos(forge=ALL_FORGES):
        if full_repo_id(repo).lower() == repo_id.lower():
            assert repo.default_branch, f"{repo_id} has no default branch"
            return repo.default_branch
    raise AssertionError(f"list_repos does not list the scratch repository {repo_id}")


def _branch_head(service: SourceControlService, repo_id: str, name: str) -> str | None:
    for branch in service.list_branches(repo_id=repo_id):
        if branch.name == name:
            return branch.commit_sha
    return None


class GitTokenContract(ABC):
    """Mint and revoke of git tokens, for an adapter test class that gives an
    adapter (``git_token_adapter``) and one of its forge users (``forge_user``,
    a username) whose tokens it can see (``token_names``)."""

    @pytest.fixture
    @abstractmethod
    def git_token_adapter(self):
        raise NotImplementedError()

    @pytest.fixture
    @abstractmethod
    def forge_user(self, git_token_adapter) -> str:
        raise NotImplementedError()

    @abstractmethod
    def token_names(self, adapter, user: str) -> list[str]:
        raise NotImplementedError()

    def test_a_minted_token_has_a_name_and_a_value(self, git_token_adapter, forge_user):
        minted = git_token_adapter.mint_revocable_git_token(user_id=forge_user)
        assert minted.name and minted.token
        assert minted.token not in repr(minted)
        assert minted.name in self.token_names(git_token_adapter, forge_user)

    def test_revoke_removes_the_token_and_a_second_revoke_does_no_harm(
        self, git_token_adapter, forge_user
    ):
        kept = git_token_adapter.mint_revocable_git_token(user_id=forge_user)
        minted = git_token_adapter.mint_revocable_git_token(user_id=forge_user)
        git_token_adapter.revoke_git_token(user_id=forge_user, name=minted.name)
        git_token_adapter.revoke_git_token(user_id=forge_user, name=minted.name)
        names = self.token_names(git_token_adapter, forge_user)
        assert minted.name not in names
        assert kept.name in names

    def test_the_list_names_the_tokens_that_abi_minted(
        self, git_token_adapter, forge_user
    ):
        assert git_token_adapter.list_git_tokens(user_id=forge_user) == []
        minted = [
            git_token_adapter.mint_revocable_git_token(user_id=forge_user)
            for _ in range(3)
        ]
        names = git_token_adapter.list_git_tokens(user_id=forge_user)
        assert sorted(names) == sorted(m.name for m in minted)
        assert all(name.startswith(GIT_TOKEN_PREFIX) for name in names)
        assert not {m.token for m in minted} & set(names)
        git_token_adapter.revoke_git_token(user_id=forge_user, name=minted[0].name)
        names = git_token_adapter.list_git_tokens(user_id=forge_user)
        assert sorted(names) == sorted(m.name for m in minted[1:])


class CollaboratorContract(ABC):
    """Who may reach a repository, for an adapter test class that gives an adapter, a
    repository id and the username of a user of the forge (``shared``)."""

    @pytest.fixture
    @abstractmethod
    def shared(self) -> tuple[ISourceControlAdapter, str, str]:
        raise NotImplementedError()

    @staticmethod
    def _access(adapter, repo_id: str, username: str) -> str | None:
        held = {
            c.username: c.permission
            for c in adapter.list_collaborators(repo_id=repo_id)
        }
        assert set(held.values()) <= set(ACCESS_LEVELS)
        return held.get(username)

    def test_an_access_is_given_lowered_and_removed(self, shared):
        adapter, repo_id, username = shared
        assert self._access(adapter, repo_id, username) is None
        for access in ("write", "read"):
            adapter.add_collaborator(
                repo_id=repo_id, username=username, permission=access
            )
            assert self._access(adapter, repo_id, username) == access
        adapter.remove_collaborator(repo_id=repo_id, username=username)
        assert self._access(adapter, repo_id, username) is None

    def test_a_second_remove_does_no_harm(self, shared):
        adapter, repo_id, username = shared
        adapter.remove_collaborator(repo_id=repo_id, username=username)
        adapter.remove_collaborator(repo_id=repo_id, username=username)
        assert self._access(adapter, repo_id, username) is None

    def test_a_user_that_the_forge_does_not_have_has_no_access_to_remove(self, shared):
        adapter, repo_id, username = shared
        adapter.add_collaborator(repo_id=repo_id, username=username, permission="read")
        adapter.remove_collaborator(repo_id=repo_id, username="nobody")
        assert self._access(adapter, repo_id, username) == "read"

    def test_an_unknown_repository_is_an_error(self, shared):
        """Never an empty list: that would say that nobody has access."""
        adapter, repo_id, _ = shared
        with pytest.raises(RepoNotFoundError):
            adapter.list_collaborators(repo_id=f"{repo_id}-none")
        with pytest.raises(RepoNotFoundError):
            adapter.remove_collaborator(repo_id=f"{repo_id}-none", username="nobody")


class ConditionalWriteContract(ABC):
    """``upsert_files(expected_head=...)``: a commit only on the head the writer
    read. Two writers on the same head: one lands, the other gets
    ``HeadMovedError`` carrying the head the first one made."""

    @pytest.fixture
    @abstractmethod
    def writable(self) -> tuple[ISourceControlAdapter, str, str]:
        """An adapter, a repository id and a branch of it with a commit."""
        raise NotImplementedError()

    @staticmethod
    def _head(adapter: ISourceControlAdapter, repo_id: str, branch: str) -> str:
        found = [b for b in adapter.list_branches(repo_id=repo_id) if b.name == branch]
        assert found, branch
        return found[0].commit_sha

    @staticmethod
    def _read(adapter: ISourceControlAdapter, repo_id: str, branch: str) -> str | None:
        content = adapter.get_file(repo_id=repo_id, path="deck.json", ref=branch)
        return content.text

    def _write(self, adapter, repo_id, branch, text: str, base: str | None):
        return adapter.upsert_files(
            repo_id=repo_id,
            files=[FileWrite("deck.json", text)],
            message=f"write {text}",
            branch=branch,
            expected_head=base,
        )

    def test_a_write_on_the_head_lands(self, writable) -> None:
        adapter, repo_id, branch = writable
        base = self._head(adapter, repo_id, branch)

        commit = self._write(adapter, repo_id, branch, "first", base)

        assert self._head(adapter, repo_id, branch) == commit.sha != base
        assert self._read(adapter, repo_id, branch) == "first"

    def test_the_second_writer_on_the_same_head_is_refused(self, writable) -> None:
        adapter, repo_id, branch = writable
        base = self._head(adapter, repo_id, branch)
        first = self._write(adapter, repo_id, branch, "first", base)

        with pytest.raises(HeadMovedError) as refused:
            self._write(adapter, repo_id, branch, "second", base)

        assert refused.value.head == first.sha
        assert self._head(adapter, repo_id, branch) == first.sha
        assert self._read(adapter, repo_id, branch) == "first"

    def test_writers_racing_on_one_head_land_once(self, writable) -> None:
        adapter, repo_id, branch = writable
        base = self._head(adapter, repo_id, branch)
        start = threading.Barrier(4)
        landed: list[str] = []
        refused: list[str | None] = []

        def writer(n: int) -> None:
            start.wait()
            try:
                landed.append(self._write(adapter, repo_id, branch, f"w{n}", base).sha)
            except HeadMovedError as exc:
                refused.append(exc.head)

        threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert len(landed) == 1 and len(refused) == 3
        assert refused == [landed[0]] * 3
        assert self._head(adapter, repo_id, branch) == landed[0]

    def test_a_file_reads_back_as_it_was_at_a_commit(self, writable) -> None:
        adapter, repo_id, branch = writable
        empty = self._head(adapter, repo_id, branch)
        first = self._write(adapter, repo_id, branch, "first", empty).sha
        second = self._write(adapter, repo_id, branch, "second", first).sha

        assert self._read(adapter, repo_id, first) == "first"
        assert self._read(adapter, repo_id, second) == "second"
        with pytest.raises(RepoNotFoundError):
            self._read(adapter, repo_id, empty)

    def test_a_missing_branch_is_not_found(self, writable) -> None:
        adapter, repo_id, branch = writable
        base = self._head(adapter, repo_id, branch)
        with pytest.raises(BranchNotFoundError):
            self._write(adapter, repo_id, "no-such-branch", "x", base)
