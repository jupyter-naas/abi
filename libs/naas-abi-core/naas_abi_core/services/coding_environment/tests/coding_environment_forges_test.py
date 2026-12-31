"""The git credential of a sandbox on each kind of forge, through the service
with IAM: a bare id gets a token of the owner's forge user, a full id a token
for its one repository (renewed before its end, revoked with the sandbox), and
a forge that mints no repository token its bot token, by a secret grant. No
token goes to a log, a launch spec or a repr.

``source_control`` is a fake with the forge routing of full ids: a bare id
goes to the real service of the default forge, ``<forge>:<owner>/<name>`` to
that forge's in-memory adapter with ``<owner>/<name>``."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    user,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
    FORGE_GIT_PROFILE_PREFIX,
    GIT_TOKEN_ENV,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    _adapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    GIT_BOT_TOKEN,
    GIT_REPO_TOKEN,
    AccessDeniedError,
    InvalidRequestError,
    ProvisionFailedError,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter as ForgeInMemory,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway

BOT_KEY = "GITLAB_BOT_TOKEN"
# Made at run time: no token-shaped string in the source.
BOT_VALUE = "glpat-" + "b0t" * 8


class ForgeRouting:
    """``source_control`` with named forges, as its forge routing serves them."""

    def __init__(self, default: SourceControlService) -> None:
        self._default = default
        self.forges = {"github": ForgeInMemory(), "gitlab": ForgeInMemory()}
        self.no_repo_tokens: set[str] = set()  # forges that mint none
        self.refuse_mint = False  # the caller lost MintRepoToken
        self.minted: list[str] = []
        self.revoked: list[str] = []
        self.on_mint: Callable[[], None] | None = None  # runs before each mint

    def __getattr__(self, name: str) -> Any:
        return getattr(self._default, name)

    def _route(self, repo_id: str) -> tuple[str, ForgeInMemory, str]:
        forge, _, local = repo_id.partition(":")
        return forge, self.forges[forge], local

    def mint_repo_token(self, *, repo_id: str, permission: str, ttl_seconds: int):
        forge, adapter, local = self._route(repo_id)
        if forge in self.no_repo_tokens:
            raise NotImplementedError(f"{forge} mints no repository token")
        if self.refuse_mint:
            raise PermissionDeniedError("MintRepoToken refused")
        if self.on_mint is not None:
            self.on_mint()
        self.minted.append(repo_id)
        return adapter.mint_repo_token(
            repo_id=local, permission=permission, ttl_seconds=ttl_seconds
        )

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        _forge, adapter, local = self._route(repo_id)
        self.revoked.append(repo_id)
        adapter.revoke_repo_token(repo_id=local, token=token)

    def active(self, repo_id: str, token: str) -> bool:
        _forge, adapter, local = self._route(repo_id)
        return adapter.repo_token_active(repo_id=local, token=token)


@dataclass
class World:
    ce: CodingEnvironmentService
    sc: ForgeRouting
    forge: ForgeInMemory
    secret: Secret
    h: IAMHarness
    state: FakeState
    lines: list[str] = field(default_factory=list)


FORGES = {
    "github": {"git_url": "https://github.test"},
    "gitlab": {"git_url": "https://gitlab.test", "token_secret": BOT_KEY},
}


@pytest.fixture
def world() -> Iterator[World]:
    with fake_gateway() as (address, state):
        iam = contract_iam()
        iam._register_catalog(NEXUS)
        memory = MemorySecrets()
        memory.values[BOT_KEY] = BOT_VALUE + "\n"  # a value can end with a line break
        secret = wire(Secret([memory]), iam)
        forge = ForgeInMemory()
        sc = ForgeRouting(wire(SourceControlService(forge), iam))
        for adapter in sc.forges.values():
            adapter.ensure_repo(owner="acme", name="app")
        sc.forges["gitlab"].ensure_repo(owner="group/sub", name="app")
        ce = wire(
            CodingEnvironmentService(_adapter(address, forges=FORGES)),
            iam,
            secret=secret,
            source_control=sc,
        )
        lines: list[str] = []
        sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
        try:
            yield World(ce, sc, forge, secret, IAMHarness(iam), state, lines)
        finally:
            logger.remove(sink)


def _owner(world: World, name: str, *secret_actions: str):
    user = world.h.user(name)
    world.h.grant(
        user.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{user.id}/*"),
        ),
    )
    if secret_actions:
        world.h.grant(
            user.id,
            statement(
                "Allow",
                [f"secret:{a}" for a in secret_actions],
                [f"abi:secret:secret/{BOT_KEY}"],
            ),
        )
    return user


def _for(world: World, user):
    return world.h.as_(actor="api", on_behalf_of=user)


def _provision(world: World, user, name: str = "dev", **kw) -> str:
    with _for(world, user):
        world.ce.ensure_user(email=f"{user.id}@example.com", username="u")
        return world.ce.provision(template_id="agents", name=name, **kw).id


def _git_provider(world: World, env: str) -> Any:
    workspace = env.split(".")[0]
    (provider,) = [p for (w, _n), p in world.state.providers.items() if w == workspace]
    return provider


def _token(world: World, env: str) -> str:
    return dict(_git_provider(world, env).credentials)[GIT_TOKEN_ENV]


def _no_value_in_logs(world: World, *values: str) -> None:
    assert not any(value in line for line in world.lines for value in values)


# -- each kind of forge ------------------------------------------------------------


def test_a_full_id_gets_a_token_for_its_repository_and_delete_revokes_it(world):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app", branch="t/1")
    token = _token(world, env)
    assert world.sc.minted == ["github:acme/app"]
    assert world.sc.active("github:acme/app", token)
    provider = _git_provider(world, env)
    assert provider.type == f"{FORGE_GIT_PROFILE_PREFIX}github"
    assert provider.metadata.annotations["abi.git-kind"] == GIT_REPO_TOKEN
    assert world.forge.git_token_names("u") == []  # no user token on the default forge
    (clone,) = world.state.clones
    assert clone[6:9] == ["https://github.test/acme/app.git", "/sandbox/app", "t/1"]
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert not world.sc.active("github:acme/app", token)
    assert world.state.sandboxes == {} and world.state.providers == {}
    _no_value_in_logs(world, token)


def test_a_bare_id_gets_a_token_of_the_owners_forge_user(world):
    alice = _owner(world, "alice")
    with _for(world, alice):
        world.sc.ensure_user(email="alice@example.com", username="alice")
    env = _provision(world, alice, repository="acme/proj")
    (name,) = world.forge.git_token_names("alice")
    assert world.ce.adapter.git_token_names(workspace_id=env) == [name]  # type: ignore[attr-defined]
    assert world.sc.minted == []  # no repository token
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert world.forge.git_token_names("alice") == []


def test_a_subgroup_repository_gets_its_token_and_its_clone(world):
    alice = _owner(world, "alice")
    _provision(world, alice, repository="gitlab:group/sub/app")
    assert world.sc.minted == ["gitlab:group/sub/app"]
    (clone,) = world.state.clones
    assert clone[6:8] == ["https://gitlab.test/group/sub/app.git", "/sandbox/app"]


def test_a_failed_clone_revokes_the_repository_token(world):
    alice = _owner(world, "alice")
    world.state.clone_exit_code = 128
    with pytest.raises(ProvisionFailedError):
        _provision(world, alice, repository="github:acme/app")
    assert world.sc.minted == world.sc.revoked == ["github:acme/app"]
    assert world.state.sandboxes == {} and world.state.providers == {}


def test_a_forge_the_backend_does_not_reach_mints_nothing(world):
    alice = _owner(world, "alice")
    with pytest.raises(InvalidRequestError, match="no forge gitea"):
        _provision(world, alice, repository="gitea:acme/app")
    assert world.sc.minted == [] and world.state.sandboxes == {}


# -- a forge that mints no repository token -------------------------------------------


def test_a_forge_with_no_repository_token_gives_its_bot_token_by_a_secret_grant(world):
    alice = _owner(world, "alice", "Use")
    world.sc.no_repo_tokens.add("gitlab")
    env = _provision(world, alice, repository="gitlab:acme/app")
    provider = _git_provider(world, env)
    # The value without its line break; the sandbox sees a placeholder.
    assert dict(provider.credentials) == {GIT_TOKEN_ENV: BOT_VALUE}
    assert dict(provider.metadata.annotations) == {
        "abi.git-kind": GIT_BOT_TOKEN,
        "abi.git-principal": alice.id,
        "abi.secret": BOT_KEY,
    }
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert world.sc.revoked == []  # the forge's bot token is never revoked
    _no_value_in_logs(world, BOT_VALUE)


def test_without_secret_use_the_bot_token_is_refused_and_nothing_is_made(world):
    alice = _owner(world, "alice", "Get")
    world.sc.no_repo_tokens.add("gitlab")
    with pytest.raises((PermissionDeniedError, AccessDeniedError)) as refused:
        _provision(world, alice, repository="gitlab:acme/app")
    assert BOT_VALUE not in str(refused.value)
    assert world.state.sandboxes == {} and world.state.providers == {}


def test_a_forge_with_no_repository_token_and_no_token_secret_is_refused(world):
    alice = _owner(world, "alice", "Use")
    world.sc.no_repo_tokens.add("github")
    with pytest.raises(InvalidRequestError, match="no token secret"):
        _provision(world, alice, repository="github:acme/app")
    assert world.state.sandboxes == {}


# -- renewal -------------------------------------------------------------------------


@pytest.fixture
def always_due(monkeypatch):
    """Every repository token is due: it ends in less than a day."""
    import importlib
    from datetime import timedelta

    module = importlib.import_module(CodingEnvironmentService.__module__)
    monkeypatch.setattr(module, "REPO_TOKEN_RENEW_BEFORE", timedelta(days=1))


def test_a_due_token_is_renewed_as_its_owner_and_the_old_one_revoked(world, always_due):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    old = _token(world, env)
    # The engine's checks: no call context of their own.
    assert world.ce.renew_git_credentials() == [env]
    new = _token(world, env)
    assert new != old
    assert world.sc.active("github:acme/app", new)
    assert not world.sc.active("github:acme/app", old)
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert not world.sc.active("github:acme/app", new)
    _no_value_in_logs(world, old, new)


def test_a_token_that_is_not_due_is_not_renewed(world):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    old = _token(world, env)
    assert world.ce.renew_git_credentials() == []
    assert _token(world, env) == old


def test_a_refused_renewal_leaves_the_token_to_its_end_and_is_not_tried_again(
    world, always_due
):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    old = _token(world, env)
    world.sc.refuse_mint = True
    assert world.ce.renew_git_credentials() == []
    assert _token(world, env) == old and world.sc.active("github:acme/app", old)
    warned = [line for line in world.lines if "was not renewed" in line]
    assert len(warned) == 1 and "(PermissionDeniedError)" in warned[0]
    world.sc.refuse_mint = False  # even once the right is back: the owner asks again
    assert world.ce.renew_git_credentials() == []
    assert world.sc.minted == ["github:acme/app"]  # the provision's only
    assert len([line for line in world.lines if "was not renewed" in line]) == 1
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert not world.sc.active("github:acme/app", old)  # still revoked with the sandbox


def test_a_token_past_its_end_is_forgotten(world, always_due):
    import dataclasses
    from datetime import UTC, datetime, timedelta

    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    tokens = world.ce._repo_tokens
    tokens[env] = dataclasses.replace(
        tokens[env], expires_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    assert world.ce.renew_git_credentials() == []
    assert env not in tokens and world.sc.minted == ["github:acme/app"]


def _held_mint(world: World) -> tuple[threading.Event, threading.Event]:
    """The next mint waits: `minting` is set once it started, and it goes on once `go` is set."""
    minting, go = threading.Event(), threading.Event()

    def hold() -> None:
        world.sc.on_mint = None
        minting.set()
        assert go.wait(10)

    world.sc.on_mint = hold
    return minting, go


def test_a_delete_during_a_renewal_revokes_the_new_token(world, always_due):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    old = _token(world, env)
    minting, go = _held_mint(world)
    renewal = threading.Thread(target=world.ce.renew_git_credentials)
    renewal.start()
    assert minting.wait(10)

    def delete() -> None:
        with _for(world, alice):
            world.ce.delete(workspace_id=env)

    deleting = threading.Thread(target=delete)
    deleting.start()
    time.sleep(0.2)  # the delete waits for the renewal's lock
    assert deleting.is_alive()
    go.set()
    renewal.join(10)
    deleting.join(10)
    assert not renewal.is_alive() and not deleting.is_alive()
    assert world.sc.minted == ["github:acme/app", "github:acme/app"]
    assert env not in world.ce._repo_tokens
    assert (
        world.sc.revoked.count("github:acme/app") == 2
    )  # the old token and the new one
    assert not world.sc.active("github:acme/app", old)


def test_two_renewals_at_once_mint_one_token(world, always_due):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    old = _token(world, env)
    minting, go = _held_mint(world)
    results: list[list[str]] = []
    first = threading.Thread(
        target=lambda: results.append(world.ce.renew_git_credentials())
    )
    first.start()
    assert minting.wait(10)
    second = threading.Thread(
        target=lambda: results.append(world.ce.renew_git_credentials())
    )
    second.start()
    time.sleep(0.2)  # it read the same token as due, and waits for the lock
    go.set()
    first.join(10)
    second.join(10)
    assert sorted(results) == [[], [env]]
    assert world.sc.minted == ["github:acme/app", "github:acme/app"]  # one renewal
    new = _token(world, env)
    assert new != old and world.sc.active("github:acme/app", new)
    assert not world.sc.active("github:acme/app", old)
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert not world.sc.active("github:acme/app", new)


def test_after_a_restart_a_sandbox_taken_again_gets_a_new_token(world):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    old = _token(world, env)
    # Another process: it holds no token of the sandbox.
    again = wire(
        CodingEnvironmentService(world.ce.adapter),
        world.h.iam,
        secret=world.secret,
        source_control=world.sc,
    )
    with _for(world, alice):
        assert again.provision(template_id="agents", name="dev").id == env
    new = _token(world, env)
    assert new != old and world.sc.active("github:acme/app", new)
    assert len(world.state.clones) == 1  # the same clone
    with _for(world, alice):
        again.delete(workspace_id=env)
    assert not world.sc.active("github:acme/app", new)


def test_an_administrators_delete_revokes_the_repository_token(world):
    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    token = _token(world, env)
    admin = world.h.user("admin")
    world.h.grant(admin.id, statement("Allow", ["coding_environment:*"], ["*"]))
    with _for(world, admin):
        world.ce.delete(workspace_id=env)
    assert not world.sc.active("github:acme/app", token)


# -- no token shown --------------------------------------------------------------------


def test_no_token_in_a_repr_or_a_launch_spec(world):
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        GitCredential,
        SandboxRequest,
    )

    alice = _owner(world, "alice")
    env = _provision(world, alice, repository="github:acme/app")
    token = _token(world, env)
    git = GitCredential(name="", username="x", token=token, kind=GIT_REPO_TOKEN)
    request = SandboxRequest(
        owner="o", organization="", workspace="", template_id="t", name="n", git=git
    )
    held = world.ce._repo_tokens[env]
    for shown in (repr(git), repr(request), repr(held), str(held)):
        assert token not in shown
    (clone,) = world.state.clones
    assert token not in " ".join(clone)
    _no_value_in_logs(world, token)


@pytest.mark.parametrize("repository", ["github:acme/app", "gitlab:acme/app"])
def test_a_loan_on_a_named_forge_keeps_the_owner_out_of_a_new_engine(world, repository):
    """The token of a named forge has no name and no user: the sandbox says whom it was made for all the same."""
    alice, bob = _owner(world, "alice", "Use"), _owner(world, "bob", "Use")
    env = _provision(world, alice, repository=repository)
    lender = CallContext(principal=service_account("engine"), on_behalf_of=user(bob.id))
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        world.ce.hold(workspace_id=env)
        world.ce.lend_git_credential(
            workspace_id=env, repository=repository, lender=lender
        )
    world.ce._uses.clear()  # a new engine
    with _for(world, alice), pytest.raises(ProvisionFailedError, match="being saved"):
        asyncio.run(world.ce.open_process(workspace_id=env, argv=["true"]))
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
    assert _provision(world, alice, repository=repository) == env
    with _for(world, alice):
        asyncio.run(world.ce.open_process(workspace_id=env, argv=["true"]))
