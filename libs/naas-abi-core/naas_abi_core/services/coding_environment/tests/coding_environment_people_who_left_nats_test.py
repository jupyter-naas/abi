"""The git token of a person who left, in an engine wired as the NATS mode wires it: `source_control` is reached over a
real broker, with the tokens that IAM issues. IAM issues none for a person who is suspended or deleted, so the engine
revokes as itself. Needs ``nats-server``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_credentials import issuer_source
from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
    _delete_ended,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    GitTokenStaysError,
    WorkspaceNotFoundError,
)
from naas_abi_core.services.coding_environment.tests.coding_environment_sandbox_test import (
    World,
    _for,
    _owner,
    _provision,
    world,  # noqa: F401 - a fixture
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import (
    PrimaryServer,
    nats_server,
)
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    SourceControlPrimaryAdapterNATS,
)


@dataclass
class Wired:
    world: World
    owner: Any  # `source_control` itself
    restart: Callable[[], None]

    @property
    def forge_service(self) -> Any:
        """`source_control` as the other services of the engine get it."""
        return self.world.ce.services.source_control

    def clone(self, name: str) -> tuple[Any, str]:
        """A person with a clone in a sandbox, that holds their git token."""
        person = _owner(self.world, name)
        with _for(self.world, person):
            self.forge_service.ensure_user(email=f"{name}@example.com", username=name)
        return person, _provision(self.world, person, repository=f"{name}/proj")


@pytest.fixture
def wired(world: World) -> Iterator[Wired]:  # noqa: F811
    iam = world.h.iam
    owners = IEngine.Services(
        iam=iam,
        secret=world.secret,
        source_control=world.ce.services.source_control,
        coding_environment=world.ce,
    )
    with nats_server() as url:
        server = PrimaryServer(
            url, SourceControlPrimaryAdapterNATS(owners.source_control, iam.verifier())
        )
        server.start()
        wirings: list[EngineNATSDependencies] = []

        def restart() -> None:
            """The engine keeps no token of a person from before."""
            wirings.append(
                EngineNATSDependencies(
                    NATSConfiguration(nats_url=url), issuer_source(iam, "engine")
                )
            )
            facades = wirings[-1].build(owners)
            world.ce.set_services(
                IEngine.Services(
                    iam=iam, secret=world.secret, source_control=facades.source_control
                )
            )

        restart()
        try:
            yield Wired(world, owners.source_control, restart)
        finally:
            for wiring in wirings:
                wiring.close()
            server.stop()


def _removed(w: World, person: Any) -> None:
    """No role any more, and still a person of the platform."""
    with as_service_account("engine"):
        for held in w.h.iam.list_attachments(principal_id=person.id):
            w.h.iam.detach_policy(held.policy_id, held.principal_id, held.scope)


LEAVES: dict[str, Callable[[World, Any], object]] = {
    "suspended": lambda w, person: w.h.admin("suspend_principal", person.id),
    "deleted": lambda w, person: w.h.admin("delete_principal", person.id),
    "removed": _removed,
}


@pytest.mark.parametrize("restarted", [True, False], ids=["restarted", "same engine"])
@pytest.mark.parametrize("how", LEAVES)
def test_the_token_of_a_person_who_left_is_gone_at_the_forge(
    wired: Wired, how: str, restarted: bool
) -> None:
    w = wired.world
    alice, env = wired.clone("alice")
    _bob, other = wired.clone("bob")
    assert len(w.forge.git_token_names("alice")) == 1
    LEAVES[how](w, alice)
    if restarted:
        wired.restart()
    with as_service_account("engine"):
        w.ce.revoke_git_credential(workspace_id=env)
        assert not w.ce.git_credential_held(workspace_id=env)
        assert w.ce.git_credential_held(workspace_id=other)
    assert w.forge.git_token_names("alice") == []
    assert len(w.forge.git_token_names("bob")) == 1


@pytest.mark.parametrize("how", LEAVES)
def test_the_token_goes_with_a_sandbox_that_the_engine_deletes(
    wired: Wired, how: str
) -> None:
    w = wired.world
    alice, env = wired.clone("alice")
    LEAVES[how](w, alice)
    wired.restart()
    # As the end of an agent session: for its owner, then as the engine alone.
    _delete_ended(w.ce, env, w.h.context(actor="engine", on_behalf_of=alice))
    with as_service_account("engine"), pytest.raises(WorkspaceNotFoundError):
        w.ce.get_status(workspace_id=env)
    assert w.forge.git_token_names("alice") == []


def test_a_token_that_stays_is_named_and_revoked_the_next_time(
    wired: Wired, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = wired.world
    alice, env = wired.clone("alice")
    (name,) = w.forge.git_token_names("alice")
    LEAVES["suspended"](w, alice)
    wired.restart()
    with monkeypatch.context() as down:

        def no_answer(**_kw: Any) -> bool:
            raise ConnectionError("the forge is down")

        down.setattr(w.forge, "revoke_git_token", no_answer)
        with as_service_account("engine"):
            for act in (w.ce.revoke_git_credential, w.ce.delete):
                with pytest.raises(GitTokenStaysError, match=name):
                    act(workspace_id=env)
            assert w.ce.git_credential_held(workspace_id=env)  # to try again
    assert w.forge.git_token_names("alice") == [name]
    with as_service_account("engine"):
        w.ce.revoke_git_credential(workspace_id=env)
        assert not w.ce.git_credential_held(workspace_id=env)
    assert w.forge.git_token_names("alice") == []


def test_nobody_but_the_engine_alone_revokes_the_token_of_another(wired: Wired) -> None:
    w = wired.world
    alice, _env = wired.clone("alice")
    bob, _other = wired.clone("bob")
    (name,) = w.forge.git_token_names("alice")
    (other,) = w.forge.git_token_names("bob")
    # Over the bus: a person cannot name another, and the engine cannot for a person.
    for person, holder, token in ((bob, alice, name), (alice, bob, other)):
        acts = w.h.as_(actor="engine", on_behalf_of=person)
        with acts, pytest.raises(PermissionDeniedError):
            wired.forge_service.revoke_git_token(name=token, holder=holder.id)
    # On the owner: the other accounts of the platform, and an account that holds each right.
    module = w.h.service_account("module/acme/people")
    w.h.grant(module.id, statement("Allow", ["*"], ["*"]))
    for context in (
        w.h.as_(actor="api"),
        w.h.as_(actor="work"),
        w.h.as_(module),
        w.h.as_(module, on_behalf_of=alice),
    ):
        with context, pytest.raises(PermissionDeniedError):
            wired.owner.revoke_git_token(name=name, holder=alice.id)
    # The engine names a token of the holder only: never one of another account.
    with as_service_account("engine"):
        wired.forge_service.revoke_git_token(name=name, holder=bob.id)
    assert w.forge.git_token_names("alice") == [name]
    assert len(w.forge.git_token_names("bob")) == 1
