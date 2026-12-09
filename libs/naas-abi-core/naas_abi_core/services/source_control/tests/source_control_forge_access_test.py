"""Forge access follows IAM, and the forge records who did what.

* C4: a git token is short-lived and reaches only the repositories IAM lets
  its user write: minting one drops the collaborations IAM no longer allows,
  and ``reconcile_forge_user`` drops them (and every token) when access ends.
* C5: proposals, comments, reviews and merges are made as the call's forge
  user, never as the forge's administrator; an author never approves their own
  proposal, nor merges it without the approvals of others when the target
  branch needs some.
"""

from __future__ import annotations

import pytest
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    REVIEW_APPROVED,
    AccessDeniedError,
    MergeBlockedError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

REPO = "acme/proj"
REPO_RESOURCES = [
    "abi:source_control:repo/acme%2Fproj",
    "abi:source_control:branch/acme%2Fproj/*",
    "abi:source_control:proposal/acme%2Fproj/*",
]


def _service() -> tuple[SourceControlService, IAMHarness, InMemoryAdapter]:
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    adapter = InMemoryAdapter()
    sc = wire(SourceControlService(adapter), iam)
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="proj")
        sc.create_branch(repo_id=REPO, name="feature", from_ref="main")
    return sc, IAMHarness(iam), adapter


def _writer(sc: SourceControlService, h: IAMHarness, name: str):
    """A user IAM lets write the repository, with a forge user of their own
    who is a collaborator of it (Nexus grants that once IAM allowed it)."""
    record = h.user(name)
    policy = h.grant(
        record.id, statement("Allow", ["source_control:*"], REPO_RESOURCES)
    )
    with h.as_(actor="api", on_behalf_of=record):
        sc.ensure_user(email=f"{name}@example.com", username=name)
    with as_service_account("api"):
        sc.add_collaborator(repo_id=REPO, username=name)
    return record, policy


# -- C4: forge access follows IAM ----------------------------------------------------


def test_a_token_reaches_the_repository_while_iam_lets_its_user_write_it():
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    with h.as_(actor="api", on_behalf_of=alice):
        token = sc.mint_git_token()
    assert adapter.token_reaches(token, REPO)


def test_once_iam_no_longer_lets_a_user_write_minting_drops_the_collaboration():
    sc, h, adapter = _service()
    alice, policy = _writer(sc, h, "alice")
    h.admin("detach_policy", policy.id, alice.id)
    with h.as_(actor="api", on_behalf_of=alice):
        token = sc.mint_git_token()
    assert "alice" not in adapter.collaborators(REPO)
    assert not adapter.token_reaches(token, REPO)


def test_reconciling_a_user_who_lost_access_ends_every_token_they_hold():
    sc, h, adapter = _service()
    alice, policy = _writer(sc, h, "alice")
    with h.as_(actor="api", on_behalf_of=alice):
        token = sc.mint_git_token()
    h.admin("detach_policy", policy.id, alice.id)
    with h.as_(actor="api", on_behalf_of=alice):
        assert sc.reconcile_forge_user() == [REPO]
    assert not adapter.token_reaches(token, REPO)
    assert "alice" not in adapter.collaborators(REPO)


def test_reconciling_a_user_who_keeps_access_changes_nothing():
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    with h.as_(actor="api", on_behalf_of=alice):
        token = sc.mint_git_token()
        assert sc.reconcile_forge_user() == []
    assert adapter.token_reaches(token, REPO)


def test_reconciling_a_user_with_no_forge_account_is_a_no_op():
    sc, h, _ = _service()
    carol = h.user("carol")
    with h.as_(actor="api", on_behalf_of=carol):
        assert sc.reconcile_forge_user() == []


def test_the_tokens_of_one_label_are_revoked_alone():
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    with h.as_(actor="api", on_behalf_of=alice):
        environment = sc.mint_git_token(label="env-1")
        laptop = sc.mint_git_token(label="laptop")
        sc.revoke_git_tokens(label="env-1")
    assert not adapter.token_reaches(environment, REPO)
    assert adapter.token_reaches(laptop, REPO)


def test_one_cannot_reconcile_or_revoke_for_someone_else():
    """Both act for the call's principal only: a request names no user."""
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    bob, _ = _writer(sc, h, "bob")
    with h.as_(actor="api", on_behalf_of=alice):
        token = sc.mint_git_token()
    with h.as_(actor="api", on_behalf_of=bob):
        sc.revoke_git_tokens()
    assert adapter.token_reaches(token, REPO)


# -- C5: the forge records the real author and reviewer ----------------------------------


def _proposal(sc: SourceControlService, h: IAMHarness, author) -> int:
    with h.as_(actor="api", on_behalf_of=author):
        proposal = sc.create_proposal(
            repo_id=REPO,
            title="Feature",
            body="",
            source_branch="feature",
            target_branch="main",
        )
    return proposal.number


def test_a_proposal_and_its_review_are_recorded_under_their_forge_users():
    sc, h, _ = _service()
    alice, _ = _writer(sc, h, "alice")
    bob, _ = _writer(sc, h, "bob")
    number = _proposal(sc, h, alice)
    with h.as_(actor="api", on_behalf_of=alice):
        assert sc.get_proposal(repo_id=REPO, number=number).author == "alice"
        comment = sc.add_comment(repo_id=REPO, number=number, body="note")
    assert comment.author == "alice"
    with h.as_(actor="api", on_behalf_of=bob):
        review = sc.submit_review(repo_id=REPO, number=number, event="approve")
    assert review.author == "bob"


def test_an_author_cannot_approve_their_own_proposal():
    sc, h, _ = _service()
    alice, _ = _writer(sc, h, "alice")
    number = _proposal(sc, h, alice)
    with h.as_(actor="api", on_behalf_of=alice), pytest.raises(AccessDeniedError):
        sc.submit_review(repo_id=REPO, number=number, event="approve")
    with h.as_(actor="api", on_behalf_of=alice):
        # Commenting on one's own proposal stays open.
        sc.submit_review(repo_id=REPO, number=number, event="comment", body="ok")


def test_an_author_cannot_merge_without_the_approvals_of_others():
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    bob, _ = _writer(sc, h, "bob")
    with as_service_account("engine"):
        sc.set_branch_protection(
            repo_id=REPO, branch="main", required_approvals=1, required_checks=[]
        )
    number = _proposal(sc, h, alice)
    # An approval the forge holds under the author's own name (one made as the
    # forge administrator before, or by a forge that lets authors approve).
    adapter.submit_review(
        repo_id=REPO, number=number, event=REVIEW_APPROVED, actor="alice"
    )
    with h.as_(actor="api", on_behalf_of=alice), pytest.raises(MergeBlockedError):
        sc.merge(repo_id=REPO, number=number)
    with h.as_(actor="api", on_behalf_of=bob):
        sc.submit_review(repo_id=REPO, number=number, event="approve")
    with h.as_(actor="api", on_behalf_of=alice):
        assert sc.merge(repo_id=REPO, number=number).merged


def test_without_required_approvals_an_author_merges_their_own_proposal():
    sc, h, _ = _service()
    alice, _ = _writer(sc, h, "alice")
    number = _proposal(sc, h, alice)
    with h.as_(actor="api", on_behalf_of=alice):
        assert sc.merge(repo_id=REPO, number=number).merged


# -- round 2: access that ends without a mint, narrowed calls, collaborators ----------


def test_ending_a_persons_forge_access_drops_every_collaboration_and_token():
    """For a deactivated or deleted account: no IAM check of theirs is asked
    (they may no longer be asked for), everything goes."""
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    with h.as_(actor="api", on_behalf_of=alice):
        token = sc.mint_git_token()
    with as_service_account("api"):
        assert sc.end_forge_access(principal_id=alice.id) == [REPO]
    assert not adapter.token_reaches(token, REPO)
    assert "alice" not in adapter.collaborators(REPO)


def test_a_user_cannot_end_another_users_forge_access():
    from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError

    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    bob, _ = _writer(sc, h, "bob")
    with h.as_(actor="api", on_behalf_of=alice):
        token = sc.mint_git_token()
    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(ResourceNotFoundError):
        sc.end_forge_access(principal_id=alice.id)
    assert adapter.token_reaches(token, REPO)


def test_the_sweep_is_the_platforms_alone():
    from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError

    sc, h, _ = _service()
    alice, _ = _writer(sc, h, "alice")
    with as_service_account("api"):
        assert sc.sweep_git_tokens() == 0
    with h.as_(actor="api", on_behalf_of=alice), pytest.raises(ResourceNotFoundError):
        sc.sweep_git_tokens()


def test_a_narrowed_call_keeps_the_collaborations_iam_gives_the_person():
    """A key narrowed to one repository mints a token: the person's other
    collaborations are theirs still, whatever the key may reach."""
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="other")
        sc.add_collaborator(repo_id="acme/other", username="alice")
    h.grant(
        alice.id,
        statement("Allow", ["source_control:*"], ["abi:source_control:repo/acme%2Fother"]),
    )
    narrowed = (
        {
            "effect": "Allow",
            "actions": ["*"],
            "resources": [*REPO_RESOURCES, "abi:source_control:forge_user/*"],
        },
    )
    with h.as_(actor="api", on_behalf_of=alice, scope=narrowed):
        sc.mint_git_token()
    assert "alice" in adapter.collaborators("acme/other")
    assert "alice" in adapter.collaborators(REPO)


def test_the_forge_refuses_a_proposal_of_a_user_who_is_no_collaborator():
    """As the user, the forge sees what the user sees: a private repository is
    not found for someone it was never shared with."""
    from naas_abi_core.services.source_control.SourceControlPorts import (
        RepoNotFoundError,
    )

    sc, h, _ = _service()
    carol = h.user("carol")
    h.grant(carol.id, statement("Allow", ["source_control:*"], REPO_RESOURCES))
    with h.as_(actor="api", on_behalf_of=carol):
        sc.ensure_user(email="carol@example.com", username="carol")
        with pytest.raises(RepoNotFoundError):
            sc.create_proposal(
                repo_id=REPO,
                title="t",
                body="",
                source_branch="feature",
                target_branch="main",
            )



def test_approvals_of_others_count_each_reviewers_latest_review_once():
    """Two approvals by one reviewer are one; an approval its reviewer then
    replaced (changes requested) is none."""
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    _writer(sc, h, "bob")
    _writer(sc, h, "carol")
    with as_service_account("engine"):
        sc.set_branch_protection(
            repo_id=REPO, branch="main", required_approvals=2, required_checks=[]
        )
    number = _proposal(sc, h, alice)
    for actor, event in (
        ("bob", REVIEW_APPROVED),
        ("bob", REVIEW_APPROVED),
        ("carol", REVIEW_APPROVED),
        ("carol", "request_changes"),
    ):
        adapter.submit_review(repo_id=REPO, number=number, event=event, actor=actor)
    # Three approvals as the forge counts them; one of others, latest each.
    with h.as_(actor="api", on_behalf_of=alice), pytest.raises(MergeBlockedError):
        sc.merge(repo_id=REPO, number=number)


def test_a_comment_after_an_approval_keeps_the_approval():
    """A comment (an inline one is a COMMENT review) changes no verdict: the
    reviewer's approval still counts, as the forge shows it."""
    sc, h, adapter = _service()
    alice, _ = _writer(sc, h, "alice")
    bob, _ = _writer(sc, h, "bob")
    with as_service_account("engine"):
        sc.set_branch_protection(
            repo_id=REPO, branch="main", required_approvals=1, required_checks=[]
        )
    number = _proposal(sc, h, alice)
    with h.as_(actor="api", on_behalf_of=bob):
        sc.submit_review(repo_id=REPO, number=number, event="approve")
        sc.submit_review(repo_id=REPO, number=number, event="comment", body="nit")
    with h.as_(actor="api", on_behalf_of=alice):
        assert sc.merge(repo_id=REPO, number=number).merged
