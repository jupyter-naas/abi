"""A repository token never shows in a repr, a str or an error."""

from __future__ import annotations

import pytest
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    RepoNotFoundError,
    RepoToken,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

FAKE = "fake-repo-token-value"


def test_the_repr_of_a_repo_token_hides_the_token():
    token = RepoToken(
        token=FAKE,
        username="x-access-token",
        expires_at="2026-12-01T13:00:00Z",
        permission="write",
    )
    for text in (repr(token), str(token), f"{token}", repr([token])):
        assert FAKE not in text
        assert "x-access-token" in text
    assert token.token == FAKE


def test_an_in_memory_token_is_for_its_repository_only():
    adapter = InMemoryAdapter()
    adapter.ensure_repo(owner="acme", name="a")
    adapter.ensure_repo(owner="acme", name="b")
    service = SourceControlService(adapter)
    token = service.mint_repo_token(repo_id="acme/a", ttl_seconds=60)
    assert token.token not in repr(token)
    assert adapter.repo_token_active(repo_id="acme/a", token=token.token)
    assert not adapter.repo_token_active(repo_id="acme/b", token=token.token)
    # Revoking it on another repository revokes nothing, and is no error.
    service.revoke_repo_token(repo_id="acme/b", token=token.token)
    assert adapter.repo_token_active(repo_id="acme/a", token=token.token)
    service.revoke_repo_token(repo_id="acme/a", token=token.token)
    service.revoke_repo_token(repo_id="acme/a", token=token.token)
    assert not adapter.repo_token_active(repo_id="acme/a", token=token.token)


def test_a_repo_token_for_an_unknown_repository_is_not_found():
    service = SourceControlService(InMemoryAdapter())
    with pytest.raises(RepoNotFoundError):
        service.mint_repo_token(repo_id="acme/missing")
    with pytest.raises(RepoNotFoundError) as caught:
        service.revoke_repo_token(repo_id="acme/missing", token=FAKE)
    assert FAKE not in str(caught.value)
