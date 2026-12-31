"""The git credential of a sandbox whose owner left: the engine takes it away and the sandbox stays, and it lends one of
another person for one push. The forge can fail at each step: the next call finishes."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    GitTokenStaysError,
    InvalidRequestError,
    ProvisionFailedError,
    WorkspaceNotFoundError,
)
from naas_abi_core.services.coding_environment.tests.coding_environment_forges_test import (
    World as ForgesWorld,
)
from naas_abi_core.services.coding_environment.tests.coding_environment_forges_test import (
    _git_provider,
    _token,
)
from naas_abi_core.services.coding_environment.tests.coding_environment_forges_test import (
    world as forges_world,  # noqa: F401 - a fixture
)
from naas_abi_core.services.coding_environment.tests.coding_environment_sandbox_test import (
    World,
    _for,
    _owner,
    _provision,
    world,  # noqa: F401 - a fixture
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
)

REPO = "alice/proj"


def _with_forge_user(w: Any, person: Any, name: str) -> None:
    with _for(w, person):
        w.ce.services.source_control.ensure_user(
            email=f"{name}@example.com", username=name
        )


def _cloned(w: World, alice: Any) -> str:
    _with_forge_user(w, alice, "alice")
    return _provision(w, alice, repository=REPO)


def _providers(w: Any) -> list[Any]:
    return [
        p
        for p in w.state.providers.values()
        if p.metadata.labels.get("abi.kind") == "git"
    ]


def _lender(person: Any) -> CallContext:
    return CallContext(
        principal=service_account("engine"), on_behalf_of=user(person.id)
    )


def test_the_engine_takes_the_git_credential_away_and_the_sandbox_stays(world):  # noqa: F811
    alice = _owner(world, "alice")
    env = _cloned(world, alice)
    (provider,) = _providers(world)
    name = provider.metadata.annotations["abi.git-token"]
    with as_service_account("engine"):
        assert world.ce.git_credential_held(workspace_id=env)
        world.ce.revoke_git_credential(workspace_id=env)
        assert not world.ce.git_credential_held(workspace_id=env)
        world.ce.revoke_git_credential(workspace_id=env)  # safe to repeat
        assert world.ce.get_status(workspace_id=env).id == env
    assert _providers(world) == []
    assert name not in world.forge.git_token_names("alice")
    assert len(world.events.of("CredentialRevoked")) == 1


def test_a_revoke_that_fails_at_the_forge_leaves_the_sandbox_without_it_and_is_finished_later(
    world,  # noqa: F811
    monkeypatch,
):
    alice = _owner(world, "alice")
    env = _cloned(world, alice)
    revoke = world.forge.revoke_git_token
    monkeypatch.setattr(
        world.forge,
        "revoke_git_token",
        lambda **_kw: (_ for _ in ()).throw(ConnectionError("the forge is down")),
    )
    with as_service_account("engine"):
        with pytest.raises(GitTokenStaysError, match="the forge is down"):
            world.ce.revoke_git_credential(workspace_id=env)
        assert world.ce.git_credential_held(workspace_id=env)  # still to finish
    workspace, sandbox = env.split(".")
    assert not world.state.attached.get((workspace, sandbox))
    monkeypatch.setattr(world.forge, "revoke_git_token", revoke)
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        assert not world.ce.git_credential_held(workspace_id=env)
    assert world.forge.git_token_names("alice") == []


def test_a_person_takes_no_credential_of_another_and_lends_none(world):  # noqa: F811
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    env = _cloned(world, alice)
    _with_forge_user(world, bob, "bob")
    with _for(world, bob):
        with pytest.raises(WorkspaceNotFoundError):
            world.ce.revoke_git_credential(workspace_id=env)
        with pytest.raises(WorkspaceNotFoundError):
            world.ce.lend_git_credential(
                workspace_id=env, repository=REPO, lender=_lender(bob)
            )
    assert len(_providers(world)) == 1


def test_a_loan_is_a_token_of_the_lender_for_the_forges_own_address_and_ends(world):  # noqa: F811
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    env = _cloned(world, alice)
    _with_forge_user(world, bob, "bob")
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        world.ce.hold(workspace_id=env)
        loan = world.ce.lend_git_credential(
            workspace_id=env, repository=REPO, lender=_lender(bob)
        )
    assert loan.url.endswith(f"/{REPO}.git")
    (provider,) = _providers(world)
    assert provider.metadata.annotations["abi.git-principal"] == bob.id
    assert len(world.forge.git_token_names("bob")) == 1
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
    assert _providers(world) == [] and world.forge.git_token_names("bob") == []


def test_a_loan_that_the_sandbox_does_not_take_leaves_no_token(world, monkeypatch):  # noqa: F811
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    env = _cloned(world, alice)
    _with_forge_user(world, bob, "bob")
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        world.ce.hold(workspace_id=env)

    def refused(*_a, **_kw):
        raise RuntimeError("the gateway refused")

    monkeypatch.setattr(world.ce.adapter, "_attach", refused)
    with as_service_account("engine"), pytest.raises(RuntimeError):
        world.ce.lend_git_credential(
            workspace_id=env, repository=REPO, lender=_lender(bob)
        )
    assert _providers(world) == [] and world.forge.git_token_names("bob") == []


def test_a_loan_of_another_person_needs_a_hold(world):  # noqa: F811
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    env = _cloned(world, alice)
    _with_forge_user(world, bob, "bob")
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        with pytest.raises(InvalidRequestError, match="held"):
            world.ce.lend_git_credential(
                workspace_id=env, repository=REPO, lender=_lender(bob)
            )
    assert _providers(world) == [] and world.forge.git_token_names("bob") == []


def test_a_hold_whose_loan_was_not_taken_back_ends_with_the_revoke(world, monkeypatch):  # noqa: F811
    """The owner who comes back meanwhile never gets a sandbox with the lender's credential in it."""
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    env = _cloned(world, alice)
    _with_forge_user(world, bob, "bob")
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        world.ce.hold(workspace_id=env)
        world.ce.lend_git_credential(
            workspace_id=env, repository=REPO, lender=_lender(bob)
        )
        world.ce.release(workspace_id=env)  # its revoke had failed
    with pytest.raises(ProvisionFailedError, match="being saved"):
        _provision(world, alice, repository=REPO)
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
    assert _provision(world, alice, repository=REPO) == env
    (provider,) = _providers(world)
    assert provider.metadata.annotations["abi.git-principal"] == alice.id


def test_a_loan_that_a_stopped_engine_left_keeps_the_owner_out(world):  # noqa: F811
    """The hold is in memory only: the sandbox itself says whose token it has."""
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    env = _cloned(world, alice)
    _with_forge_user(world, bob, "bob")
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        world.ce.hold(workspace_id=env)
        world.ce.lend_git_credential(
            workspace_id=env, repository=REPO, lender=_lender(bob)
        )
    world.ce._uses.clear()  # a new engine
    with pytest.raises(ProvisionFailedError, match="being saved"):
        _provision(world, alice, repository=REPO)
    with _for(world, alice), pytest.raises(ProvisionFailedError, match="being saved"):
        asyncio.run(world.ce.open_process(workspace_id=env, argv=["true"]))
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
    assert _provision(world, alice, repository=REPO) == env
    assert world.forge.git_token_names("bob") == []


def test_a_hold_whose_credential_cannot_be_read_goes_on(world, monkeypatch):  # noqa: F811
    env = _cloned(world, _owner(world, "alice"))

    def down(**_kw):
        raise ConnectionError("the gateway is down")

    with as_service_account("engine"):
        world.ce.hold(workspace_id=env)
        with monkeypatch.context() as patch:
            patch.setattr(world.ce.adapter, "git_grant", down)
            world.ce.release(workspace_id=env)
        assert world.ce._uses[env].held
        world.ce.revoke_git_credential(workspace_id=env)
    assert env not in world.ce._uses


def test_an_owner_who_takes_the_sandbox_again_gives_their_git_credential_again(world):  # noqa: F811
    alice = _owner(world, "alice")
    env = _cloned(world, alice)
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
    assert _provision(world, alice) == env  # with no repository: nothing is given
    assert _providers(world) == []
    assert _provision(world, alice, repository=REPO) == env
    assert len(_providers(world)) == 1
    assert len(world.forge.git_token_names("alice")) == 1
    assert _provision(world, alice, repository=REPO) == env
    assert len(world.forge.git_token_names("alice")) == 1  # it holds one already


def test_the_engines_delete_revokes_the_token_of_an_owner_who_left(world):  # noqa: F811
    alice = _owner(world, "alice")
    env = _cloned(world, alice)
    with as_service_account("engine"):
        world.ce.delete(workspace_id=env)
    assert world.forge.git_token_names("alice") == [] and _providers(world) == []


def test_a_token_for_one_repository_is_revoked_when_its_owner_may_no_longer(
    forges_world,  # noqa: F811
):
    from naas_abi_core.services.coding_environment.tests import (
        coding_environment_forges_test as forges,
    )

    w: ForgesWorld = forges_world
    alice = forges._owner(w, "alice")
    env = forges._provision(w, alice, repository="github:acme/app")
    token = _token(w, env)
    assert _git_provider(w, env)
    revoke = w.sc.revoke_repo_token

    def as_the_engine_only(*, repo_id: str, token: str) -> None:
        from naas_abi_core.engine.call_context import current_call_context

        if current_call_context().on_behalf_of is not None:
            raise PermissionDeniedError("MintRepoToken refused")
        revoke(repo_id=repo_id, token=token)

    w.sc.revoke_repo_token = as_the_engine_only  # type: ignore[method-assign]
    with use_call_context(CallContext(principal=service_account("engine"))):
        w.ce.revoke_git_credential(workspace_id=env)
    assert not w.sc.active("github:acme/app", token)
