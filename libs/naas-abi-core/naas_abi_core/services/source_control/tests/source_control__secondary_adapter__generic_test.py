from abc import ABC, abstractmethod

import pytest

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
    "mint_revocable_git_token",
    "revoke_git_token",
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
