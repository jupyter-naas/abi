from __future__ import annotations

import pytest
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
    REVIEW_APPROVED,
    AccessDeniedError,
    BranchNameConflictError,
    FileWrite,
    ForgeUser,
    MergeBlockedError,
    ProposalMergedError,
    ProposalNotFoundError,
    RepoExistsError,
    RepoNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    CollaboratorContract,
    ConditionalWriteContract,
    GenericSourceControlSecondaryAdapterTest,
    GitTokenContract,
)


class TestInMemoryAdapter(
    GenericSourceControlSecondaryAdapterTest, ConditionalWriteContract
):
    @pytest.fixture
    def adapter_class(self):
        return InMemoryAdapter

    @pytest.fixture
    def adapter(self):
        return InMemoryAdapter()

    @pytest.fixture
    def scratch_repo(self, adapter):
        repo = adapter.ensure_repo(owner="landing", name="scratch")
        return f"{repo.owner}/{repo.name}"

    @pytest.fixture
    def writable(self):
        adapter = InMemoryAdapter()
        return adapter, _repo(adapter), "main"


class TestInMemoryCollaborators(CollaboratorContract):
    @pytest.fixture
    def shared(self):
        adapter = InMemoryAdapter()
        adapter.ensure_repo(owner="acme", name="app")
        return adapter, "acme/app", "alice"


def test_the_forge_users_are_those_bound_to_a_principal() -> None:
    adapter = InMemoryAdapter()
    adapter.ensure_user(external_id="p-1", email="a@example.com", username="alice")
    adapter.ensure_repo(owner="acme", name="app")
    adapter.add_collaborator(repo_id="acme/app", username="by-hand")
    assert adapter.list_forge_users() == [
        ForgeUser("alice", external_id="p-1", id="user-1")
    ]


class TestInMemoryGitTokens(GitTokenContract):
    @pytest.fixture
    def git_token_adapter(self):
        return InMemoryAdapter()

    @pytest.fixture
    def forge_user(self, git_token_adapter) -> str:
        git_token_adapter.ensure_user(
            external_id="alice-id", email="alice@example.com", username="alice"
        )
        return "alice"

    def token_names(self, adapter, user: str) -> list[str]:
        return adapter.git_token_names(user)


def _repo(adapter: InMemoryAdapter) -> str:
    repo = adapter.ensure_repo(owner="alice", name="proj")
    return f"{repo.owner}/{repo.name}"


def test_ensure_user_is_idempotent() -> None:
    adapter = InMemoryAdapter()
    a = adapter.ensure_user(external_id="x", email="a@b.c", username="alice")
    b = adapter.ensure_user(external_id="x", email="a@b.c", username="alice")
    assert a == b


@pytest.mark.parametrize("name", ["proj", "PROJ", "Proj"])
def test_create_repo_never_returns_an_existing_repository(name) -> None:
    adapter = InMemoryAdapter()
    created = adapter.create_repo(owner="alice", name="proj")
    assert (created.owner, created.name) == ("alice", "proj")
    with pytest.raises(RepoExistsError):
        adapter.create_repo(owner="alice", name=name)


def test_ensure_repo_is_idempotent() -> None:
    adapter = InMemoryAdapter()
    first = adapter.ensure_repo(owner="alice", name="proj")
    second = adapter.ensure_repo(owner="alice", name="proj")
    assert first.id == second.id
    assert first.default_branch == "main"


def test_unknown_repo_raises() -> None:
    adapter = InMemoryAdapter()
    with pytest.raises(RepoNotFoundError):
        adapter.list_branches(repo_id="nope/nope")


def test_create_branch_and_conflict() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    branch = adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")
    assert branch.name == "feature"
    assert {b.name for b in adapter.list_branches(repo_id=repo_id)} == {
        "main",
        "feature",
    }
    with pytest.raises(BranchNameConflictError):
        adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")


def test_proposal_lifecycle() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")

    proposal = adapter.create_proposal(
        repo_id=repo_id,
        title="Add feature",
        body="body",
        source_branch="feature",
        target_branch="main",
    )
    assert proposal.number == 1
    assert proposal.state == PROPOSAL_OPEN

    fetched = adapter.get_proposal(repo_id=repo_id, number=1)
    assert fetched.title == "Add feature"

    assert len(adapter.list_proposals(repo_id=repo_id)) == 1
    assert adapter.list_checks(repo_id=repo_id, number=1) == []

    with pytest.raises(ProposalNotFoundError):
        adapter.get_proposal(repo_id=repo_id, number=999)


def test_comments_round_trip() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_proposal(
        repo_id=repo_id,
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    adapter.add_comment(repo_id=repo_id, number=1, body="looks good")
    adapter.add_comment(repo_id=repo_id, number=1, body="nit", path="main.py", line=10)
    comments = adapter.list_comments(repo_id=repo_id, number=1)
    assert len(comments) == 2
    assert comments[1].path == "main.py"
    assert comments[1].line == 10


def test_merge_blocked_then_approved_then_merged() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.set_branch_protection(
        repo_id=repo_id, branch="main", required_approvals=1, required_checks=[]
    )
    adapter.create_proposal(
        repo_id=repo_id,
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )

    # No approvals yet -> blocked.
    with pytest.raises(MergeBlockedError):
        adapter.merge(repo_id=repo_id, number=1)

    review = adapter.submit_review(
        repo_id=repo_id, number=1, event="APPROVED", body="lgtm"
    )
    assert review.state == REVIEW_APPROVED
    assert adapter.get_proposal(repo_id=repo_id, number=1).approvals == 1

    result = adapter.merge(repo_id=repo_id, number=1)
    assert result.merged is True
    assert result.sha is not None
    assert adapter.get_proposal(repo_id=repo_id, number=1).state == PROPOSAL_MERGED


def test_list_reviews_returns_submitted_reviews() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_proposal(
        repo_id=repo_id,
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    assert adapter.list_reviews(repo_id=repo_id, number=1) == []
    adapter.submit_review(repo_id=repo_id, number=1, event="APPROVED", body="lgtm")
    reviews = adapter.list_reviews(repo_id=repo_id, number=1)
    assert len(reviews) == 1
    assert reviews[0].state == REVIEW_APPROVED
    assert reviews[0].body == "lgtm"


def test_list_proposal_commits_returns_list() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_proposal(
        repo_id=repo_id,
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    assert adapter.list_proposal_commits(repo_id=repo_id, number=1) == []
    with pytest.raises(ProposalNotFoundError):
        adapter.list_proposal_commits(repo_id=repo_id, number=999)


def test_merge_without_protection_succeeds() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_proposal(
        repo_id=repo_id,
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    result = adapter.merge(repo_id=repo_id, number=1)
    assert result.merged is True


def test_mint_git_token_returns_token() -> None:
    adapter = InMemoryAdapter()
    user_id = adapter.ensure_user(external_id="x", email="a@b.c", username="alice")
    token = adapter.mint_git_token(user_id=user_id)
    assert token.startswith("git-token-")


def test_upsert_files_is_one_commit() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="slides/ws/demo", from_ref="main")
    before = adapter.list_commits(repo_id=repo_id, ref="slides/ws/demo", limit=20)
    commit = adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(path="slides/ws/demo/deck.html", content="<html></html>\n"),
            FileWrite(path="slides/ws/demo/assets/hero.png", content=b"\x89PNG"),
        ),
        message="Seed slides",
        branch="slides/ws/demo",
    )
    after = adapter.list_commits(repo_id=repo_id, ref="slides/ws/demo", limit=20)
    assert commit.message == "Seed slides"
    assert len(after) == len(before) + 1
    assert (
        adapter.get_file(repo_id=repo_id, path="slides/ws/demo/deck.html").text
        == "<html></html>\n"
    )
    assert (
        adapter.get_file(repo_id=repo_id, path="slides/ws/demo/assets/hero.png").data
        == b"\x89PNG"
    )


def test_upsert_files_deletes_in_the_same_commit() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="apps/ws/demo", from_ref="main")
    adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(path="apps/ws/demo/old.js", content="x"),
            FileWrite(path="apps/ws/demo/index.html", content="<p>1</p>"),
        ),
        message="Seed",
        branch="apps/ws/demo",
    )
    adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(path="apps/ws/demo/old.js", content="", delete=True),
            FileWrite(path="apps/ws/demo/gone.js", content="", delete=True),
            FileWrite(path="apps/ws/demo/index.html", content="<p>2</p>"),
        ),
        message="Rename",
        branch="apps/ws/demo",
    )
    with pytest.raises(RepoNotFoundError):
        adapter.get_file(repo_id=repo_id, path="apps/ws/demo/old.js")
    assert (
        adapter.get_file(repo_id=repo_id, path="apps/ws/demo/index.html").text
        == "<p>2</p>"
    )


def test_delete_repo_removes_it_and_a_missing_repo_raises() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.ensure_repo(owner="alice", name="other")

    adapter.delete_repo(repo_id=repo_id)

    assert [f"{r.owner}/{r.name}" for r in adapter.list_repos()] == ["alice/other"]
    with pytest.raises(RepoNotFoundError):
        adapter.delete_repo(repo_id=repo_id)


def test_get_diff_with_an_unknown_commit_is_invalid() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    head = adapter.list_branches(repo_id=repo_id)[0].commit_sha
    with pytest.raises(ValidationError):
        adapter.get_diff(repo_id=repo_id, base=head, head="0" * 40)


def test_a_merged_proposal_merges_no_more() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")
    adapter.create_proposal(
        repo_id=repo_id,
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    adapter.merge(repo_id=repo_id, number=1)
    with pytest.raises(MergeBlockedError):
        adapter.merge(repo_id=repo_id, number=1)


def _open_proposal(adapter: InMemoryAdapter, source: str = "feature") -> str:
    repo_id = _repo(adapter)
    adapter.create_branch(repo_id=repo_id, name=source, from_ref="main")
    adapter.create_proposal(
        repo_id=repo_id,
        title="Add feature",
        body="body",
        source_branch=source,
        target_branch="main",
    )
    return repo_id


def test_update_proposal_closes_reopens_and_retargets() -> None:
    adapter = InMemoryAdapter()
    repo_id = _open_proposal(adapter)
    head = adapter.get_proposal(repo_id=repo_id, number=1).head_sha
    closed = adapter.update_proposal(repo_id=repo_id, number=1, state=PROPOSAL_CLOSED)
    assert closed.state == PROPOSAL_CLOSED
    # A closed proposal keeps its head, as on a forge.
    assert closed.head_sha == head
    assert adapter.list_proposals(repo_id=repo_id, state=PROPOSAL_CLOSED)[0].number == 1
    assert adapter.update_proposal(
        repo_id=repo_id, number=1, state=PROPOSAL_OPEN
    ).state == (PROPOSAL_OPEN)
    adapter.create_branch(repo_id=repo_id, name="next", from_ref="main")
    moved = adapter.update_proposal(
        repo_id=repo_id, number=1, target_branch="next", title="New", body=""
    )
    assert (moved.target_branch, moved.title, moved.body) == ("next", "New", "")
    # A field left None does not change.
    again = adapter.update_proposal(repo_id=repo_id, number=1, state=PROPOSAL_OPEN)
    assert (again.target_branch, again.title) == ("next", "New")


def test_update_proposal_refuses_a_missing_target_and_a_second_open_proposal() -> None:
    adapter = InMemoryAdapter()
    repo_id = _open_proposal(adapter)
    with pytest.raises(ValidationError):
        adapter.update_proposal(repo_id=repo_id, number=1, target_branch="missing")
    adapter.update_proposal(repo_id=repo_id, number=1, state=PROPOSAL_CLOSED)
    adapter.create_proposal(
        repo_id=repo_id,
        title="Again",
        body="",
        source_branch="feature",
        target_branch="main",
    )
    # Two open proposals from feature into main: the reopen is refused.
    with pytest.raises(ValidationError):
        adapter.update_proposal(repo_id=repo_id, number=1, state=PROPOSAL_OPEN)
    assert adapter.get_proposal(repo_id=repo_id, number=1).state == PROPOSAL_CLOSED


def test_a_closed_proposal_whose_source_is_gone_does_not_reopen() -> None:
    adapter = InMemoryAdapter()
    repo_id = _open_proposal(adapter)
    adapter.update_proposal(repo_id=repo_id, number=1, state=PROPOSAL_CLOSED)
    adapter.delete_branch(repo_id=repo_id, name="feature")
    with pytest.raises(ValidationError):
        adapter.update_proposal(repo_id=repo_id, number=1, state=PROPOSAL_OPEN)


def test_a_merged_proposal_does_not_change() -> None:
    adapter = InMemoryAdapter()
    repo_id = _open_proposal(adapter)
    adapter.merge(repo_id=repo_id, number=1)
    for change in (
        {"state": PROPOSAL_CLOSED},
        {"state": PROPOSAL_OPEN},
        {"title": "changed"},
        {"target_branch": "main"},
    ):
        with pytest.raises(ProposalMergedError):
            adapter.update_proposal(repo_id=repo_id, number=1, **change)
    proposal = adapter.get_proposal(repo_id=repo_id, number=1)
    assert (proposal.state, proposal.title) == (PROPOSAL_MERGED, "Add feature")
    with pytest.raises(ProposalNotFoundError):
        adapter.update_proposal(repo_id=repo_id, number=999, state=PROPOSAL_CLOSED)


@pytest.mark.parametrize(
    ("closed", "change"),
    [
        (False, {"state": PROPOSAL_CLOSED, "target_branch": "next"}),
        (True, {"target_branch": "next"}),
        (False, {"target_branch": "feature"}),
    ],
    ids=["close-and-retarget", "retarget-closed", "own-source"],
)
def test_the_target_changes_only_on_an_open_proposal(closed, change) -> None:
    adapter = InMemoryAdapter()
    repo_id = _open_proposal(adapter)
    adapter.create_branch(repo_id=repo_id, name="next", from_ref="main")
    if closed:
        adapter.update_proposal(repo_id=repo_id, number=1, state=PROPOSAL_CLOSED)
    before = adapter.get_proposal(repo_id=repo_id, number=1)
    with pytest.raises(ValidationError):
        adapter.update_proposal(repo_id=repo_id, number=1, **change)
    assert adapter.get_proposal(repo_id=repo_id, number=1) == before
    # A reopen with a new target is allowed.
    if closed:
        moved = adapter.update_proposal(
            repo_id=repo_id, number=1, state=PROPOSAL_OPEN, target_branch="next"
        )
        assert (moved.state, moved.target_branch) == (PROPOSAL_OPEN, "next")


def test_set_branch_protection_again_keeps_what_it_does_not_name() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)

    def rule() -> dict:
        return adapter._repo(repo_id)["protection"]["main"]

    adapter.set_branch_protection(
        repo_id=repo_id, branch="main", required_approvals=2, required_checks=["ci"]
    )
    adapter.set_branch_protection(repo_id=repo_id, branch="main", service_only=True)
    kept = {"required_approvals": 2, "required_checks": ["ci"], "service_only": True}
    assert rule() == kept
    adapter.set_branch_protection(repo_id=repo_id, branch="main", required_approvals=0)
    assert rule() == {**kept, "required_approvals": 0}


def test_only_the_own_account_merges_into_a_branch_of_the_service_only() -> None:
    adapter = InMemoryAdapter()
    repo_id = _repo(adapter)
    owner = repo_id.split("/")[0]
    adapter.create_branch(repo_id=repo_id, name="work", from_ref="main")
    opened = adapter.create_proposal(
        repo_id=repo_id,
        title="Work",
        body="",
        source_branch="work",
        target_branch="main",
        as_user=owner,
    )
    adapter.set_branch_protection(repo_id=repo_id, branch="main", service_only=True)
    with pytest.raises(AccessDeniedError):
        adapter.merge(repo_id=repo_id, number=opened.number, as_user=owner)
    assert adapter.merge(repo_id=repo_id, number=opened.number).merged
