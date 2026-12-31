# mypy: disable-error-code="arg-type,misc"
from __future__ import annotations

import pytest
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    BranchChange,
    CommentAdded,
    FilesCommitted,
    GitTokenMinted,
    GitTokenRevoked,
    ProposalMergeBlocked,
    ProposalMerged,
    ProposalOpened,
    ProposalUpdated,
    RepoChange,
    RepoTokenMinted,
    RepoTokenRevoked,
    ReviewSubmitted,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_OPEN,
    REVIEW_APPROVED,
    Branch,
    BranchNotFoundError,
    Check,
    Collaborator,
    Comment,
    Commit,
    Diff,
    FileWrite,
    ISourceControlAdapter,
    MergeBlockedError,
    MergeResult,
    Proposal,
    ProposalHeadChangedError,
    Repo,
    RepoNotFoundError,
    RepoToken,
    Review,
    ValidationError,
    WorkflowRun,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)


class _FakeEventService:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


class _FakeServices:
    def __init__(self, events=None) -> None:
        self._events = events

    def iam_available(self) -> bool:
        return False

    def events_available(self) -> bool:
        return self._events is not None

    @property
    def events(self):
        assert self._events is not None
        return self._events


class _BlockedMergeAdapter(ISourceControlAdapter):
    """Adapter whose merge always raises MergeBlockedError."""

    def ensure_user(self, **kwargs) -> str:
        return "user-x"

    def find_user(self, **kwargs) -> str | None:
        return None

    def create_repo(self, **kwargs) -> Repo:
        return self.ensure_repo(**kwargs)

    def ensure_repo(self, **kwargs) -> Repo:
        return Repo(
            id="repo-1",
            name="proj",
            owner="alice",
            default_branch="main",
            clone_url="",
            html_url="",
        )

    def list_repos(self, **kwargs) -> list[Repo]:
        return []

    def remove_collaborator(self, **kwargs) -> None:
        pass

    def list_collaborators(self, **kwargs) -> list:
        return []

    def list_forge_users(self) -> list:
        return []

    def list_git_tokens(self, **kwargs) -> list[str]:
        return []

    def delete_repo(self, **kwargs) -> None:
        return None

    def list_contents(self, **kwargs) -> list:
        return []

    def get_file(self, **kwargs):
        raise RuntimeError("boom")

    def upsert_file(self, **kwargs):
        raise RuntimeError("boom")

    def upsert_files(self, **kwargs):
        raise RuntimeError("boom")

    def list_commits(self, **kwargs) -> list:
        return []

    def add_collaborator(self, **kwargs) -> None:
        return None

    def list_branches(self, **kwargs) -> list[Branch]:
        return []

    def create_branch(self, **kwargs) -> Branch:
        return Branch(name="feature", commit_sha="sha")

    def delete_branch(self, **kwargs) -> None:
        return None

    def get_diff(self, **kwargs) -> Diff:
        return Diff()

    def create_proposal(self, **kwargs) -> Proposal:
        return Proposal(
            id="pr-1",
            number=1,
            title="t",
            body="b",
            state=PROPOSAL_OPEN,
            source_branch="feature",
            target_branch="main",
            author="alice",
            mergeable=True,
            approvals=0,
            html_url="",
        )

    def list_proposals(self, **kwargs) -> list[Proposal]:
        return []

    def get_proposal(self, **kwargs) -> Proposal:
        return self.create_proposal()

    def update_proposal(self, **kwargs) -> Proposal:
        return self.create_proposal()

    def get_proposal_diff(self, **kwargs) -> Diff:
        return Diff()

    def list_proposal_commits(self, **kwargs) -> list[Commit]:
        return []

    def list_comments(self, **kwargs) -> list[Comment]:
        return []

    def list_reviews(self, **kwargs) -> list[Review]:
        return []

    def add_comment(self, **kwargs) -> Comment:
        return Comment(id="c-1", path=None, line=None, body="b", author="alice")

    def submit_review(self, **kwargs) -> Review:
        return Review(id="r-1", state=REVIEW_APPROVED, body="", author="alice")

    def list_checks(self, **kwargs) -> list[Check]:
        return []

    def list_workflow_runs(self, **kwargs) -> list[WorkflowRun]:
        return []

    def set_branch_protection(self, **kwargs) -> None:
        return None

    def merge(self, **kwargs) -> MergeResult:
        raise MergeBlockedError("merge blocked: 0/1 required approvals")

    def mint_git_token(self, **kwargs) -> str:
        return "git-token"

    def mint_revocable_git_token(self, **kwargs):
        raise NotImplementedError

    def revoke_git_token(self, **kwargs) -> None:
        raise NotImplementedError

    def mint_repo_token(self, **kwargs) -> RepoToken:
        raise NotImplementedError("no repository tokens")

    def revoke_repo_token(self, **kwargs) -> None:
        raise NotImplementedError("no repository tokens")


def _wired_service(adapter, events=None) -> SourceControlService:
    svc = SourceControlService(adapter)
    svc.set_services(_FakeServices(events))
    return svc


def _open_proposal(svc: SourceControlService, repo_id: str) -> Proposal:
    return svc.create_proposal(
        repo_id=repo_id,
        title="Add feature",
        body="body",
        source_branch="feature",
        target_branch="main",
    )


def _seed_repo(adapter: InMemoryAdapter) -> str:
    repo = adapter.ensure_repo(owner="alice", name="proj")
    return f"{repo.owner}/{repo.name}"


def test_no_events_when_services_not_wired() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    svc = SourceControlService(adapter)
    proposal = _open_proposal(svc, repo_id)
    assert proposal.state == PROPOSAL_OPEN


def test_no_events_when_events_unavailable() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    svc = _wired_service(adapter, events=None)
    proposal = _open_proposal(svc, repo_id)
    assert proposal.state == PROPOSAL_OPEN


def test_create_proposal_emits_proposal_opened() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    proposal = _open_proposal(svc, repo_id)

    opened = [e for e in events.published if isinstance(e, ProposalOpened)]
    assert len(opened) == 1
    evt = opened[0]
    assert evt.repo_id == repo_id
    assert evt.number == proposal.number
    assert evt.title == "Add feature"
    assert evt.source_branch == "feature"
    assert evt.target_branch == "main"


def test_submit_review_emits_review_submitted() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    _open_proposal(svc, repo_id)

    svc.submit_review(repo_id=repo_id, number=1, event="APPROVED", body="lgtm")

    submitted = [e for e in events.published if isinstance(e, ReviewSubmitted)]
    assert len(submitted) == 1
    assert submitted[0].state == REVIEW_APPROVED
    assert submitted[0].number == 1


def test_successful_merge_emits_proposal_merged() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    _open_proposal(svc, repo_id)

    result = svc.merge(repo_id=repo_id, number=1)
    assert result.merged is True

    merged = [e for e in events.published if isinstance(e, ProposalMerged)]
    assert len(merged) == 1
    assert merged[0].number == 1
    assert merged[0].sha == result.sha


def test_blocked_merge_emits_blocked_and_reraises() -> None:
    events = _FakeEventService()
    svc = _wired_service(_BlockedMergeAdapter(), events)

    with pytest.raises(MergeBlockedError):
        svc.merge(repo_id="alice/proj", number=1)

    blocked = [e for e in events.published if isinstance(e, ProposalMergeBlocked)]
    assert len(blocked) == 1
    assert blocked[0].number == 1
    assert "blocked" in (blocked[0].reason or "")
    assert not any(isinstance(e, ProposalMerged) for e in events.published)


def test_full_review_then_merge_flow() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    svc.set_branch_protection(
        repo_id=repo_id, branch="main", required_approvals=1, required_checks=[]
    )
    _open_proposal(svc, repo_id)

    with pytest.raises(MergeBlockedError):
        svc.merge(repo_id=repo_id, number=1)

    svc.submit_review(repo_id=repo_id, number=1, event="APPROVED")
    svc.merge(repo_id=repo_id, number=1)

    assert any(isinstance(e, ProposalOpened) for e in events.published)
    assert any(isinstance(e, ReviewSubmitted) for e in events.published)
    assert any(isinstance(e, ProposalMergeBlocked) for e in events.published)
    assert any(isinstance(e, ProposalMerged) for e in events.published)


# -- repository, branch, file, comment and token events (#1868) -----------------


def test_ensure_repo_emits_repo_change() -> None:
    events = _FakeEventService()
    svc = _wired_service(InMemoryAdapter(), events)

    svc.ensure_repo(owner="alice", name="proj")

    (change,) = [e for e in events.published if isinstance(e, RepoChange)]
    assert (change.operation, change.repo_id) == ("ensure_repo", "alice/proj")


def test_create_repo_emits_repo_change() -> None:
    events = _FakeEventService()
    svc = _wired_service(InMemoryAdapter(), events)

    svc.create_repo(owner="alice", name="fresh")

    (change,) = [e for e in events.published if isinstance(e, RepoChange)]
    assert (change.operation, change.repo_id) == ("create_repo", "alice/fresh")


def test_delete_repo_emits_repo_change() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    svc.delete_repo(repo_id=repo_id)

    (change,) = [e for e in events.published if isinstance(e, RepoChange)]
    assert (change.operation, change.repo_id) == ("delete_repo", repo_id)


def test_add_collaborator_emits_repo_change_with_the_grant() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    svc.add_collaborator(repo_id=repo_id, username="bob", permission="admin")

    (change,) = [e for e in events.published if isinstance(e, RepoChange)]
    assert change.operation == "add_collaborator"
    assert (change.collaborator, change.permission) == ("bob", "admin")


def test_remove_collaborator_emits_repo_change() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    svc.add_collaborator(repo_id=repo_id, username="bob")
    events.published.clear()

    svc.remove_collaborator(repo_id=repo_id, username="bob")

    (change,) = [e for e in events.published if isinstance(e, RepoChange)]
    assert (change.operation, change.collaborator) == ("remove_collaborator", "bob")
    assert adapter.list_collaborators(repo_id=repo_id) == []


def test_the_removal_of_a_team_member_is_refused_and_changes_nothing() -> None:
    """The team can open repositories that the caller may not touch."""

    class WithTeam(InMemoryAdapter):
        def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
            return [Collaborator("Bob", "write", ("devs",))]

        def remove_collaborator(self, *, repo_id: str, username: str) -> None:
            raise AssertionError("not reached")

    adapter = WithTeam()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    events.published.clear()
    with pytest.raises(ValidationError, match="devs"):
        svc.remove_collaborator(repo_id=repo_id, username="bob")
    assert events.published == []


def test_set_branch_protection_emits_repo_change_with_the_branch() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    svc.set_branch_protection(
        repo_id=repo_id, branch="main", required_approvals=2, required_checks=["ci"]
    )

    (change,) = [e for e in events.published if isinstance(e, RepoChange)]
    assert (change.operation, change.branch) == ("set_branch_protection", "main")
    assert (change.required_approvals, change.service_only) == (2, False)


def test_create_and_delete_branch_emit_branch_change() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    svc.create_branch(repo_id=repo_id, name="feature", from_ref="main")
    svc.delete_branch(repo_id=repo_id, name="feature")

    changes = [e for e in events.published if isinstance(e, BranchChange)]
    assert [(c.operation, c.repo_id, c.branch) for c in changes] == [
        ("create_branch", repo_id, "feature"),
        ("delete_branch", repo_id, "feature"),
    ]


def test_upsert_file_emits_files_committed_without_the_content() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    commit = svc.upsert_file(
        repo_id=repo_id,
        path="README.md",
        content="secret-content",
        message="docs",
        branch="main",
    )

    (committed,) = [e for e in events.published if isinstance(e, FilesCommitted)]
    assert (committed.repo_id, committed.branch) == (repo_id, "main")
    assert (committed.file_count, committed.sha) == (1, commit.sha)
    assert "secret-content" not in committed.model_dump_json()


def test_upsert_files_counts_the_paths_written() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    svc.upsert_files(
        repo_id=repo_id,
        files=[FileWrite("a.txt", "a"), FileWrite("b.txt", "b"), FileWrite("", "")],
        message="two",
        branch="main",
    )

    (committed,) = [e for e in events.published if isinstance(e, FilesCommitted)]
    assert committed.file_count == 2


def test_a_failed_commit_emits_nothing() -> None:
    events = _FakeEventService()
    svc = _wired_service(_BlockedMergeAdapter(), events)

    with pytest.raises(RuntimeError):
        svc.upsert_file(
            repo_id="alice/proj", path="a.txt", content="a", message="m", branch="main"
        )

    assert not any(isinstance(e, FilesCommitted) for e in events.published)


def test_add_comment_emits_comment_added_without_the_body() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    _open_proposal(svc, repo_id)

    comment = svc.add_comment(repo_id=repo_id, number=1, body="private remark")

    (added,) = [e for e in events.published if isinstance(e, CommentAdded)]
    assert (added.repo_id, added.number, added.comment_id) == (
        repo_id,
        1,
        comment.id,
    )
    assert "private remark" not in added.model_dump_json()


def test_mint_git_token_emits_git_token_minted_never_the_token() -> None:
    events = _FakeEventService()
    svc = _wired_service(_BlockedMergeAdapter(), events)

    token = svc.mint_git_token(user_id="alice")

    (minted,) = [e for e in events.published if isinstance(e, GitTokenMinted)]
    assert minted.username == "alice"
    assert token not in minted.model_dump_json()
    assert token not in minted.rdf().serialize(format="turtle")


def test_a_refused_change_emits_nothing() -> None:
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.iam.IAMPorts import (
        PermissionDeniedError,
        ResourceNotFoundError,
    )
    from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
    from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness

    iam = contract_iam()
    iam._register_catalog(NEXUS)
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = SourceControlService(adapter)
    svc.set_services(IEngine.Services(iam=iam, events=events))  # type: ignore[arg-type]
    h = IAMHarness(iam)
    h.service_account("nobody")

    with h.as_(actor="nobody"):
        for call in (
            lambda: svc.delete_repo(repo_id=repo_id),
            lambda: svc.create_branch(repo_id=repo_id, name="x", from_ref="main"),
            lambda: svc.upsert_file(
                repo_id=repo_id, path="a", content="a", message="m", branch="main"
            ),
            lambda: svc.mint_git_token(),
        ):
            with pytest.raises(
                (
                    BranchNotFoundError,
                    PermissionDeniedError,
                    RepoNotFoundError,
                    ResourceNotFoundError,
                )
            ):
                call()

    assert events.published == []


def test_merge_on_a_moved_head_emits_blocked_and_reraises() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    _open_proposal(svc, repo_id)
    head = svc.get_proposal(repo_id=repo_id, number=1).head_sha
    assert head is not None

    with pytest.raises(ProposalHeadChangedError):
        svc.merge(repo_id=repo_id, number=1, head_sha="f" * 40)

    blocked = [e for e in events.published if isinstance(e, ProposalMergeBlocked)]
    assert len(blocked) == 1
    assert blocked[0].number == 1
    assert "f" * 40 in (blocked[0].reason or "")
    assert not any(isinstance(e, ProposalMerged) for e in events.published)
    assert svc.get_proposal(repo_id=repo_id, number=1).state == PROPOSAL_OPEN

    result = svc.merge(repo_id=repo_id, number=1, head_sha=head)
    assert result.merged is True
    assert any(isinstance(e, ProposalMerged) for e in events.published)


@pytest.mark.parametrize(
    "head_sha",
    ["", "main", "not-a-commit", "-x", "abc1234", "a" * 39, "a" * 41, "g" * 40],
)
def test_merge_refuses_a_head_sha_that_is_no_full_commit_id(head_sha) -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    svc = _wired_service(adapter, _FakeEventService())
    _open_proposal(svc, repo_id)
    with pytest.raises(ValidationError):
        svc.merge(repo_id=repo_id, number=1, head_sha=head_sha)


def test_repo_token_events_never_hold_the_token() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    events = _FakeEventService()
    svc = _wired_service(adapter, events)

    token = svc.mint_repo_token(repo_id=repo_id, permission="read", ttl_seconds=600)
    assert adapter.repo_token_active(repo_id=repo_id, token=token.token)
    svc.revoke_repo_token(repo_id=repo_id, token=token.token)
    assert not adapter.repo_token_active(repo_id=repo_id, token=token.token)

    minted = [e for e in events.published if isinstance(e, RepoTokenMinted)]
    revoked = [e for e in events.published if isinstance(e, RepoTokenRevoked)]
    assert len(minted) == 1 and len(revoked) == 1
    assert (minted[0].repo_id, minted[0].permission) == (repo_id, "read")
    assert minted[0].expires_at == token.expires_at
    assert revoked[0].repo_id == repo_id
    for event in (*minted, *revoked):
        assert token.token not in repr(event)
        assert token.token not in event.model_dump_json()


def test_merge_gives_the_adapter_head_sha_in_lowercase() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")
    svc = _wired_service(adapter, _FakeEventService())
    _open_proposal(svc, repo_id)
    head = svc.get_proposal(repo_id=repo_id, number=1).head_sha
    assert head is not None
    result = svc.merge(repo_id=repo_id, number=1, head_sha=head.upper())
    assert result.merged is True


def test_a_second_merge_is_blocked_and_moves_nothing() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")
    adapter.upsert_file(
        repo_id=repo_id, path="a.txt", content="a", message="a", branch="feature"
    )
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    _open_proposal(svc, repo_id)
    svc.merge(repo_id=repo_id, number=1)
    adapter.upsert_file(
        repo_id=repo_id, path="b.txt", content="b", message="b", branch="main"
    )
    main = {b.name: b.commit_sha for b in adapter.list_branches(repo_id=repo_id)}
    with pytest.raises(MergeBlockedError, match="merged"):
        svc.merge(repo_id=repo_id, number=1)
    after = {b.name: b.commit_sha for b in adapter.list_branches(repo_id=repo_id)}
    assert after == main
    assert any(isinstance(e, ProposalMergeBlocked) for e in events.published)


def test_an_update_of_a_proposal_says_what_changed_never_the_body() -> None:
    adapter = InMemoryAdapter()
    repo_id = _seed_repo(adapter)
    adapter.create_branch(repo_id=repo_id, name="feature", from_ref="main")
    adapter.create_branch(repo_id=repo_id, name="next", from_ref="main")
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    _open_proposal(svc, repo_id)
    secret_like_body = "a long body the record must not hold"

    svc.update_proposal(
        repo_id=repo_id,
        number=1,
        target_branch="next",
        title="Better title",
        body=secret_like_body,
    )
    svc.update_proposal(repo_id=repo_id, number=1, state="closed")

    first, second = [e for e in events.published if isinstance(e, ProposalUpdated)]
    assert (first.repo_id, first.number) == (repo_id, 1)
    assert (first.target_branch, first.title, first.state) == (
        "next",
        "Better title",
        None,
    )
    assert first.changed == "target_branch,title,body"
    assert secret_like_body not in first.model_dump_json()
    assert (second.state, second.changed) == ("closed", "state")


def test_a_revoked_git_token_is_recorded_by_its_name() -> None:
    adapter = InMemoryAdapter()
    events = _FakeEventService()
    svc = _wired_service(adapter, events)
    minted = adapter.mint_revocable_git_token(user_id="alice")

    svc.revoke_git_token(name=minted.name, user_id="alice")
    # Gone already: nothing is revoked, nothing is recorded.
    svc.revoke_git_token(name=minted.name, user_id="alice")

    (revoked,) = [e for e in events.published if isinstance(e, GitTokenRevoked)]
    assert (revoked.username, revoked.token_name) == ("alice", minted.name)
    assert minted.token not in revoked.model_dump_json()


def test_a_revocable_git_token_is_recorded_never_the_token() -> None:
    events = _FakeEventService()
    svc = _wired_service(InMemoryAdapter(), events)

    minted = svc.mint_revocable_git_token(user_id="alice")

    (made,) = [e for e in events.published if isinstance(e, GitTokenMinted)]
    assert made.username == "alice"
    assert minted.token not in made.model_dump_json()
