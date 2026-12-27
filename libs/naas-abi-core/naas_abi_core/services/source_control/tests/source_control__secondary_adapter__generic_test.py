import threading
from abc import ABC, abstractmethod

import pytest
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNotFoundError,
    FileWrite,
    HeadMovedError,
    ISourceControlAdapter,
    RepoNotFoundError,
)

REQUIRED_METHODS = (
    "ensure_user",
    "ensure_repo",
    "create_repo",
    "list_repos",
    "delete_repo",
    "add_collaborator",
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
)


class GenericSourceControlSecondaryAdapterTest(ABC):
    @pytest.fixture
    @abstractmethod
    def adapter_class(self):
        raise NotImplementedError()

    def test_adapter_has_required_methods(self, adapter_class):
        for method in REQUIRED_METHODS:
            assert callable(getattr(adapter_class, method, None)), (
                f"adapter is missing required method: {method}"
            )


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
