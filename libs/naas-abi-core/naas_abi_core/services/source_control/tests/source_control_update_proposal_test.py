"""``SourceControlService.update_proposal``: what the service checks before it
asks the adapter. IAM is in ``source_control_authorization_test.py``; each
adapter's mapping in its own test."""

from __future__ import annotations

import pytest
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    PROPOSAL_OPEN,
    ProposalMergedError,
    RepoNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

REPO = "acme/proj"


class _Counting(InMemoryAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.updates = 0

    def update_proposal(self, **kwargs):
        self.updates += 1
        return super().update_proposal(**kwargs)


def _service() -> tuple[SourceControlService, _Counting]:
    adapter = _Counting()
    adapter.ensure_repo(owner="acme", name="proj")
    adapter.create_branch(repo_id=REPO, name="feature", from_ref="main")
    adapter.create_proposal(
        repo_id=REPO,
        title="t",
        body="b",
        source_branch="feature",
        target_branch="main",
    )
    return SourceControlService(adapter), adapter


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"state": "merged"},
        {"state": "reopened"},
        {"target_branch": "-x"},
        {"target_branch": "a..b"},
        {"state": "closed", "target_branch": "next"},
        {"title": ""},
        {"title": "   "},
    ],
    ids=repr,
)
def test_a_bad_update_is_refused_before_the_adapter(change):
    service, adapter = _service()
    with pytest.raises(ValidationError):
        service.update_proposal(repo_id=REPO, number=1, **change)
    assert adapter.updates == 0


def test_an_unknown_repository_id_is_not_found():
    service, adapter = _service()
    with pytest.raises(RepoNotFoundError):
        service.update_proposal(repo_id="not-an-id", number=1, state=PROPOSAL_CLOSED)
    assert adapter.updates == 0


def test_the_service_closes_reopens_and_retargets():
    service, adapter = _service()
    adapter.create_branch(repo_id=REPO, name="next", from_ref="main")
    assert (
        service.update_proposal(repo_id=REPO, number=1, state=PROPOSAL_CLOSED).state
        == PROPOSAL_CLOSED
    )
    reopened = service.update_proposal(
        repo_id=REPO, number=1, state=PROPOSAL_OPEN, target_branch="next", body=""
    )
    assert (reopened.state, reopened.target_branch, reopened.body) == (
        PROPOSAL_OPEN,
        "next",
        "",
    )


def test_a_merged_proposal_raises_the_typed_error():
    service, _ = _service()
    service.merge(repo_id=REPO, number=1)
    with pytest.raises(ProposalMergedError):
        service.update_proposal(repo_id=REPO, number=1, state=PROPOSAL_CLOSED)
