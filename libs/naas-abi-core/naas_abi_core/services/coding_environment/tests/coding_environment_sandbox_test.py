"""Sandboxes through the service, with IAM: ``Exec``, ``GrantSecret`` with
``secret:Use``, and the git token of a clone, minted and revoked."""

from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.coding_environment.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    _adapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    AccessDeniedError,
    CodingEnvironmentError,
    InvalidRequestError,
    NotAloneError,
    ProvisionFailedError,
    ProvisionTimeoutError,
    WorkspaceNameConflictError,
    WorkspaceNotFoundError,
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

KEY = "MODEL_API_KEY"
VALUE = "sk-model-key-that-must-stay-hidden"


class Events:
    def __init__(self) -> None:
        self.published: list = []
        self.threads: dict[str, int] = {}
        # Set to make each emit wait (a slow event store); None: at once.
        self.hold: threading.Event | None = None

    def emit(self, event) -> None:
        self.threads[type(event).__name__] = threading.get_ident()
        if self.hold is not None:
            self.hold.wait(10)
        self.published.append(event)

    def of(self, name: str) -> list:
        return [e for e in self.published if type(e).__name__ == name]


@dataclass
class World:
    ce: CodingEnvironmentService
    secret: Secret
    forge: ForgeInMemory
    h: IAMHarness
    state: FakeState
    events: Events


@pytest.fixture
def world() -> Iterator[World]:
    with fake_gateway() as (address, state):
        iam = contract_iam()
        iam._register_catalog(NEXUS)
        memory = MemorySecrets()
        memory.values[KEY] = VALUE
        secret = wire(Secret([memory]), iam)
        forge = ForgeInMemory()
        source_control = wire(SourceControlService(forge), iam)
        events = Events()
        ce = wire(
            CodingEnvironmentService(_adapter(address)),
            iam,
            secret=secret,
            source_control=source_control,
            events=events,
        )
        yield World(ce, secret, forge, IAMHarness(iam), state, events)


def _owner(world: World, name: str, *secret_actions: str):
    """A user who holds their own environments, and ``secret_actions`` on KEY."""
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
                [f"abi:secret:secret/{KEY}"],
            ),
        )
    return user


def _for(world: World, user):
    return world.h.as_(actor="api", on_behalf_of=user)


def _provision(world: World, user, **kw) -> str:
    with _for(world, user):
        world.ce.ensure_user(email=f"{user.id}@example.com", username="u")
        return world.ce.provision(template_id="agents", name="dev", **kw).id


async def _output(process) -> bytes:
    out = b""
    while (item := await process.read()) is not None:
        out += item.data
    return out


# -- Exec ------------------------------------------------------------------------------


def test_exec_needs_write_on_the_environment(world):
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    reader = world.h.user("reader")
    env = _provision(world, alice)
    world.h.grant(
        reader.id,
        statement(
            "Allow",
            ["coding_environment:GetStatus"],
            anywhere(f"coding_environment:environment/{alice.id}/*"),
        ),
    )

    async def run(user) -> bytes:
        with _for(world, user):
            process = await world.ce.open_process(workspace_id=env, argv=["echo", "hi"])
        return await _output(process)

    assert asyncio.run(run(alice)) == b"hi\n"
    with pytest.raises(WorkspaceNotFoundError):
        asyncio.run(run(bob))  # another owner's environment is not even seen
    with _for(world, reader):
        assert world.ce.get_status(workspace_id=env).id == env
    with pytest.raises(PermissionDeniedError):
        asyncio.run(run(reader))  # read is not exec


def test_git_in_the_sandbox_names_the_person_given_whatever_it_held(world):
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    env = _provision(world, alice)
    home = Path(world.state.roots[tuple(env.split("."))])  # type: ignore[index]
    name = '--unset Zoë "O\'Neil" $(touch ran); touch ran'

    def held(key: str) -> str:
        return subprocess.run(
            ["git", "config", "--file", str(home / ".gitconfig"), "--get-all", key],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout

    with _for(world, alice):
        for given in ("abiadmin", name):
            assert world.ce.set_git_identity(
                workspace_id=env, name=given, email="zoe@example.com"
            )
            assert held("user.name") == f"{given}\n"
        assert held("user.email") == "zoe@example.com\n"
        for bad in ("", " ", "Zoë\n[core]"):
            with pytest.raises(InvalidRequestError):
                world.ce.set_git_identity(workspace_id=env, name=bad, email="z@e.com")
        # git refuses a file that is no configuration: said, not raised.
        (home / ".gitconfig").write_text("[broken\n")
        assert not world.ce.set_git_identity(
            workspace_id=env, name="Zoë", email="z@e.com"
        )
    assert not (home / "ran").exists()
    with _for(world, bob), pytest.raises(WorkspaceNotFoundError):
        world.ce.set_git_identity(workspace_id=env, name="Bob", email="b@e.com")


def test_a_service_with_no_sandbox_adapter_runs_no_process():
    ce = CodingEnvironmentService(InMemoryAdapter())
    with pytest.raises(NotImplementedError):
        asyncio.run(ce.open_process(workspace_id="x", argv=["true"]))
    with pytest.raises(NotImplementedError):
        ce.grant_secret(workspace_id="x", key=KEY, profile="abi-claude-code")


# -- GrantSecret and secret:Use ---------------------------------------------------------


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    yield lines
    logger.remove(sink)


def test_a_user_with_use_and_without_get_grants_the_secret_but_cannot_read_it(
    world, log_lines
):
    alice = _owner(world, "alice", "Use")
    env = _provision(world, alice)
    with _for(world, alice):
        grant = world.ce.grant_secret(
            workspace_id=env, key=KEY, profile="abi-claude-code"
        )
        with pytest.raises(PermissionDeniedError):
            world.secret.get(KEY)
    assert VALUE not in repr(grant)
    workspace = env.split(".")[0]
    provider = world.state.providers[(workspace, grant.provider)]
    assert dict(provider.credentials) == {"ANTHROPIC_API_KEY": VALUE}

    async def placeholder() -> bytes:
        with _for(world, alice):
            process = await world.ce.open_process(
                workspace_id=env, argv=["sh", "-c", 'printf %s "$ANTHROPIC_API_KEY"']
            )
        return await _output(process)

    seen = asyncio.run(placeholder()).decode()
    assert seen.startswith("openshell:resolve:env:") and VALUE not in seen
    assert not any(VALUE in line for line in log_lines)


def test_a_user_without_use_is_refused(world):
    alice = _owner(world, "alice", "Get")
    bob = _owner(world, "bob")
    env_a, env_b = _provision(world, alice), _provision(world, bob)
    with _for(world, alice), pytest.raises(PermissionDeniedError) as refused:
        world.ce.grant_secret(workspace_id=env_a, key=KEY, profile="abi-claude-code")
    assert VALUE not in str(refused.value)
    with _for(world, bob), pytest.raises(AccessDeniedError):
        world.ce.grant_secret(workspace_id=env_b, key=KEY, profile="abi-claude-code")
    assert world.state.providers == {}


def test_an_actor_that_is_not_a_first_party_service_gets_nothing(world):
    alice = _owner(world, "alice", "Use", "Get")
    env = _provision(world, alice)
    account = world.h.service_account("ci-nightly")
    world.h.grant(
        account.id,
        statement("Allow", ["coding_environment:*", "secret:*"], ["*"]),
    )
    # The user calling directly, and an account acting for the user.
    for context in (
        world.h.as_(alice),
        world.h.as_(actor="ci-nightly", on_behalf_of=alice),
    ):
        with context, pytest.raises(AccessDeniedError) as refused:
            world.ce.grant_secret(workspace_id=env, key=KEY, profile="abi-claude-code")
        assert VALUE not in str(refused.value)
    assert world.state.providers == {}


def test_grant_needs_write_on_the_environment(world):
    alice = _owner(world, "alice", "Use")
    reader = world.h.user("reader")
    world.h.grant(
        reader.id,
        statement(
            "Allow",
            ["coding_environment:GetStatus", "secret:Use"],
            [*anywhere(f"coding_environment:environment/{alice.id}/*"), "*"],
        ),
    )
    env = _provision(world, alice)
    with _for(world, reader), pytest.raises(PermissionDeniedError):
        world.ce.grant_secret(workspace_id=env, key=KEY, profile="abi-claude-code")


# -- the git token of a clone ----------------------------------------------------------


def _forge_user(world: World, user) -> None:
    with _for(world, user):
        world.ce.services.source_control.ensure_user(
            email=f"{user.id}@example.com", username="alice"
        )


def test_a_clone_uses_a_minted_token_that_delete_revokes(world):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    env = _provision(world, alice, repository="acme/proj")
    (token,) = world.forge.git_token_names("alice")
    assert world.ce.adapter.git_token_names(workspace_id=env) == [token]  # type: ignore[attr-defined]
    (clone,) = world.state.clones
    assert clone[-2:] == ["/sandbox/proj", ""]
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert world.forge.git_token_names("alice") == []
    assert world.state.sandboxes == {} and world.state.providers == {}
    with _for(world, alice), pytest.raises(WorkspaceNotFoundError):
        world.ce.delete(workspace_id=env)  # gone: nothing to delete twice


def test_a_failed_provision_revokes_its_token(world):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    world.state.clone_exit_code = 128
    with pytest.raises(ProvisionFailedError):
        _provision(world, alice, repository="acme/proj")
    assert world.forge.git_token_names("alice") == []
    assert world.state.sandboxes == {} and world.state.providers == {}


def test_a_sandbox_is_made_in_the_workspace_of_the_call(world):
    alice = _owner(world, "alice")
    container = world.h.register("ws-1")
    with (
        _for(world, alice) as context,
        use_call_context(replace(context, container=container)),
    ):
        world.ce.ensure_user(email="alice@example.com", username="alice")
        env = world.ce.provision(template_id="agents", name="dev").id
    workspace = world.state.workspaces[env.split(".")[0]]
    assert dict(workspace.metadata.labels)["abi.workspace"] == "ws-1"
    assert dict(workspace.metadata.labels)["abi.org"] == "org-1"


def test_without_a_forge_user_a_clone_is_refused_clearly_and_nothing_is_made(world):
    alice = _owner(world, "alice")
    with pytest.raises(InvalidRequestError, match="forge user"):
        _provision(world, alice, repository="acme/proj")
    assert world.state.sandboxes == {} and world.state.providers == {}


def test_a_restart_finds_the_owner_and_revokes_its_token(world):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    env = _provision(world, alice, repository="acme/proj")
    # Another process: no cache of the owner.
    again = wire(
        CodingEnvironmentService(world.ce.adapter),
        world.h.iam,
        secret=world.secret,
        source_control=world.ce.services.source_control,
    )
    with _for(world, alice):
        again.delete(workspace_id=env)
    assert world.forge.git_token_names("alice") == []
    assert world.state.sandboxes == {}


def test_an_administrator_delete_keeps_the_owners_token_and_names_it(world, log_lines):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    env = _provision(world, alice, repository="acme/proj")
    (token,) = world.forge.git_token_names("alice")
    admin = world.h.user("admin")
    world.h.grant(admin.id, statement("Allow", ["coding_environment:*"], ["*"]))
    with _for(world, admin):
        world.ce.delete(workspace_id=env)
    assert world.state.sandboxes == {}
    assert world.forge.git_token_names("alice") == [token]
    assert any(token in line and "stay" in line for line in log_lines)


def test_the_service_names_the_tokens_of_every_sandbox(world):
    """What the engine asks before it revokes a token as unused: nobody's grants, and
    each owner's sandboxes."""
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    _forge_user(world, alice)
    env = _provision(world, alice, repository="acme/app")
    _provision(world, bob)  # it clones nothing
    (token,) = world.forge.git_token_names("alice")
    assert world.ce.held_git_tokens() == {token}
    with _for(world, alice):
        world.ce.delete(workspace_id=env)
    assert world.ce.held_git_tokens() == set()


def test_a_facade_does_not_say_that_no_token_is_in_use():
    """Only the owner knows: an empty answer would let the engine revoke them all."""
    with pytest.raises(CodingEnvironmentError):
        CodingEnvironmentService(InMemoryAdapter()).held_git_tokens()


def test_a_second_provision_adopts_only_in_its_own_workspace(world):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    ws_1, ws_2 = world.h.register("ws-1"), world.h.register("ws-2")

    def provision_in(container, **kw):
        with (
            _for(world, alice) as context,
            use_call_context(replace(context, container=container)),
        ):
            world.ce.ensure_user(email="alice@example.com", username="alice")
            return world.ce.provision(template_id="agents", name="dev", **kw).id

    first = provision_in(ws_1, repository="acme/proj")
    other = provision_in(ws_2)
    assert other != first
    tokens = world.forge.git_token_names("alice")
    # The same place and name: the same sandbox, no new clone, no new token.
    assert provision_in(ws_1, repository="acme/other") == first
    assert len(world.state.clones) == 1
    assert world.forge.git_token_names("alice") == tokens


def test_a_clone_takes_the_branch_given_to_provision(world):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    _provision(world, alice, repository="acme/proj", branch="feat/one")
    (clone,) = world.state.clones
    assert clone[-2:] == ["/sandbox/proj", "feat/one"]


@pytest.mark.parametrize(
    ("repository", "branch"),
    [
        ("acme/proj", "-x"),
        ("acme/proj", "a b"),
        ("acme/proj", "x..y"),
        ("acme/proj", "HEAD"),
        ("acme/proj", "refs/heads/main"),
        (None, "main"),
    ],
)
def test_a_bad_branch_or_a_branch_without_a_repository_is_refused(
    world, repository, branch
):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    with pytest.raises(InvalidRequestError):
        _provision(world, alice, repository=repository, branch=branch)
    assert world.state.sandboxes == {}
    assert world.forge.git_token_names("alice") == []  # nothing minted


@pytest.mark.parametrize("repository", ["-o/x", "acme/-x", "acme", "a/b/c", "acme/.x"])
def test_a_bad_repository_is_refused(world, repository):
    alice = _owner(world, "alice")
    _forge_user(world, alice)
    with pytest.raises(InvalidRequestError):
        _provision(world, alice, repository=repository)
    assert world.state.sandboxes == {}


# -- the caller's own credential (an agent session's MCP key) ---------------------------

MCP_VALUE = "mcp-session-key-that-must-stay-hidden"


def _engine_for(world: World, user):
    return world.h.as_(actor="engine", on_behalf_of=user)


def test_the_owner_gives_its_own_credential_changes_it_and_takes_it_back(
    world, log_lines
):
    alice = _owner(world, "alice")
    env = _provision(world, alice)
    world.ce.use_mcp_endpoint("https://api.example.com/api/agent-sessions/mcp")
    with _engine_for(world, alice):
        grant = world.ce.grant_credential(
            workspace_id=env,
            profile="abi-mcp",
            env_var="ABI_MCP_KEY",
            value=MCP_VALUE,
            label="agent_session/s1",
        )
        placeholder = world.ce.credential_placeholder(
            workspace_id=env, env_var="ABI_MCP_KEY"
        )
        world.ce.rotate_credential(
            workspace_id=env, provider=grant.provider, value="a-new-session-key"
        )
        assert (
            world.ce.credential_placeholder(workspace_id=env, env_var="ABI_MCP_KEY")
            == placeholder
        )
    assert (
        placeholder.startswith("openshell:resolve:env:")
        and MCP_VALUE not in placeholder
    )
    workspace, sandbox = env.split(".")
    provider = world.state.providers[(workspace, grant.provider)]
    assert dict(provider.credentials) == {"ABI_MCP_KEY": "a-new-session-key"}
    with _engine_for(world, alice):
        world.ce.revoke_credential(workspace_id=env, provider=grant.provider)
    assert (workspace, grant.provider) not in world.state.providers
    assert world.state.attached[(workspace, sandbox)] == []
    assert not any(
        MCP_VALUE in line or "a-new-session-key" in line for line in log_lines
    )


def test_a_credential_needs_write_on_the_environment(world):
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    reader = world.h.user("reader")
    world.h.grant(
        reader.id,
        statement(
            "Allow",
            ["coding_environment:GetStatus"],
            anywhere(f"coding_environment:environment/{alice.id}/*"),
        ),
    )
    env = _provision(world, alice)
    with _engine_for(world, alice):
        grant = world.ce.grant_credential(
            workspace_id=env,
            profile="abi-claude-code",
            env_var="ANTHROPIC_API_KEY",
            value=MCP_VALUE,
            label="test",
        )
    for user, refusal in (
        (reader, PermissionDeniedError),
        (bob, WorkspaceNotFoundError),
    ):
        with _engine_for(world, user):
            with pytest.raises(refusal):
                world.ce.grant_credential(
                    workspace_id=env,
                    profile="abi-claude-code",
                    env_var="ANTHROPIC_API_KEY",
                    value="x",
                    label="test",
                )
            with pytest.raises(refusal):
                world.ce.rotate_credential(
                    workspace_id=env, provider=grant.provider, value="x"
                )
            with pytest.raises(refusal):
                world.ce.revoke_credential(workspace_id=env, provider=grant.provider)
            with pytest.raises(refusal):
                world.ce.credential_placeholder(
                    workspace_id=env, env_var="ANTHROPIC_API_KEY"
                )
    workspace, _ = env.split(".")
    provider = world.state.providers[(workspace, grant.provider)]
    assert dict(provider.credentials) == {"ANTHROPIC_API_KEY": MCP_VALUE}


def test_the_grants_of_a_sandbox_are_read_from_it_with_write_on_the_environment(
    world,
):
    alice, bob = _owner(world, "alice", "Use"), _owner(world, "bob")
    env = _provision(world, alice)
    other = _provision(world, bob)
    world.ce.use_mcp_endpoint("https://api.example.com/api/agent-sessions/mcp")
    with _engine_for(world, alice):
        secret = world.ce.grant_secret(
            workspace_id=env, key=KEY, profile="abi-claude-code"
        )
        mcp = world.ce.grant_credential(
            workspace_id=env,
            profile="abi-mcp",
            env_var="ABI_MCP_KEY",
            value=MCP_VALUE,
            label="agent_session/s1",
        )
        grants = world.ce.credential_grants(workspace_id=env)
    assert sorted((g.provider, g.profile, g.env_vars) for g in grants) == sorted(
        [
            (secret.provider, "abi-claude-code", ("ANTHROPIC_API_KEY",)),
            (mcp.provider, "abi-mcp", ("ABI_MCP_KEY",)),
        ]
    )
    assert all(g.workspace_id == env for g in grants)
    with _engine_for(world, bob):
        assert world.ce.credential_grants(workspace_id=other) == []
        with pytest.raises(WorkspaceNotFoundError):
            world.ce.credential_grants(workspace_id=env)
    with _engine_for(world, alice):
        for grant in grants:
            world.ce.revoke_credential(workspace_id=env, provider=grant.provider)
        assert world.ce.credential_grants(workspace_id=env) == []


def test_a_purpose_marks_the_sandbox_and_is_adopted_only_by_the_same_purpose(world):
    alice = _owner(world, "alice")
    with _for(world, alice):
        world.ce.ensure_user(email="alice@example.com", username="u")
        marked = world.ce.provision(
            template_id="agents", name="agent-s1", purpose="agent-session"
        )
        assert marked.purpose == "agent-session"
        # The same purpose adopts it; none, or another, does not.
        assert (
            world.ce.provision(
                template_id="agents", name="agent-s1", purpose="agent-session"
            ).id
            == marked.id
        )
        with pytest.raises(WorkspaceNameConflictError):
            world.ce.provision(template_id="agents", name="agent-s1")
        plain = world.ce.provision(template_id="agents", name="agent-demo")
        assert plain.purpose == ""
        with pytest.raises(WorkspaceNameConflictError):
            world.ce.provision(
                template_id="agents", name="agent-demo", purpose="agent-session"
            )
        with pytest.raises(InvalidRequestError):
            world.ce.provision(template_id="agents", name="x", purpose="Not Valid")
        listed = {e.name: e.purpose for e in world.ce.list_environments()}
    assert listed == {"agent-s1": "agent-session", "agent-demo": ""}


def test_a_service_with_no_sandbox_adapter_holds_no_credential():
    ce = CodingEnvironmentService(InMemoryAdapter())
    with pytest.raises(NotImplementedError):
        ce.grant_credential(
            workspace_id="x", profile="abi-mcp", env_var="K", value="v", label="l"
        )
    with pytest.raises(NotImplementedError):
        ce.use_mcp_endpoint("https://api.example.com/mcp")


def test_the_event_of_a_process_is_written_off_the_event_loop(world):
    """A slow event store never stops the loop: the open returns its process
    while the emit waits, in a worker thread."""
    alice = _owner(world, "alice", "Use")
    env = _provision(world, alice)
    world.events.hold = threading.Event()

    async def run() -> tuple[int, bytes]:
        with _for(world, alice):
            process = await world.ce.open_process(
                workspace_id=env, argv=["/bin/echo", "x"], tty=False
            )
        # The emit still waits, and the loop runs the process's stream.
        output = await _output(process)
        assert world.events.of("SandboxProcessOpened") == []
        world.events.hold.set()
        return threading.get_ident(), output

    loop_thread, output = asyncio.run(run())
    assert output.strip() == b"x"
    (opened,) = world.events.of("SandboxProcessOpened")
    assert opened.program == "echo"
    assert world.events.threads["SandboxProcessOpened"] != loop_thread


def test_a_process_and_each_credential_are_recorded_never_a_value_or_an_argument(
    world,
):
    alice = _owner(world, "alice", "Use")
    env = _provision(world, alice)
    hidden_argument = "an-argument-the-record-must-not-hold"

    async def run() -> bytes:
        with _for(world, alice):
            process = await world.ce.open_process(
                workspace_id=env, argv=["/bin/echo", hidden_argument], tty=False
            )
        return await _output(process)

    asyncio.run(run())
    world.ce.use_mcp_endpoint("https://api.example.com/api/agent-sessions/mcp")
    with _for(world, alice):
        secret_grant = world.ce.grant_secret(
            workspace_id=env, key=KEY, profile="abi-claude-code"
        )
    with _engine_for(world, alice):
        own = world.ce.grant_credential(
            workspace_id=env,
            profile="abi-mcp",
            env_var="ABI_MCP_KEY",
            value=MCP_VALUE,
            label="agent_session/s1",
        )
        world.ce.rotate_credential(
            workspace_id=env, provider=own.provider, value="a-new-session-key"
        )
        world.ce.revoke_credential(workspace_id=env, provider=own.provider)
        # Done again: nothing was there, nothing is recorded.
        world.ce.revoke_credential(workspace_id=env, provider=own.provider)

    (opened,) = world.events.of("SandboxProcessOpened")
    assert (opened.workspace_id, opened.program, opened.argument_count) == (
        env,
        "echo",
        1,
    )
    assert opened.tty is False
    granted = world.events.of("CredentialGranted")
    assert [(g.kind, g.source, g.provider) for g in granted] == [
        ("secret", KEY, secret_grant.provider),
        ("credential", "agent_session/s1", own.provider),
    ]
    (rotated,) = world.events.of("CredentialRotated")
    (revoked,) = world.events.of("CredentialRevoked")
    assert (rotated.provider, revoked.provider) == (own.provider, own.provider)
    for event in world.events.published:
        recorded = event.model_dump_json()
        for hidden in (VALUE, MCP_VALUE, "a-new-session-key", hidden_argument):
            assert hidden not in recorded


# -- borrow and give_back ---------------------------------------------------------------


def _phase(world: World, env: str) -> str:
    with as_service_account("engine"):
        return world.ce.get_status(workspace_id=env).phase


def _stopped(world: World, alice) -> str:
    env = _provision(world, alice)
    with as_service_account("engine"):
        world.ce.stop(workspace_id=env)
    assert _phase(world, env) == "stopped"
    return env


def test_a_borrowed_sandbox_stops_with_the_last_borrower(world):
    env = _stopped(world, _owner(world, "alice"))
    with as_service_account("engine"):
        world.ce.borrow(workspace_id=env)
        world.ce.borrow(workspace_id=env)
        world.ce.give_back(workspace_id=env, idle=lambda: True)
        assert _phase(world, env) == "running"
        world.ce.give_back(workspace_id=env, idle=lambda: True)
    assert _phase(world, env) == "stopped" and world.ce._uses == {}


def test_a_borrowed_sandbox_that_ran_before_goes_on(world):
    env = _provision(world, _owner(world, "alice"))
    with as_service_account("engine"):
        world.ce.borrow(workspace_id=env)
        world.ce.give_back(workspace_id=env, idle=lambda: True)
    assert _phase(world, env) == "running" and world.ce._uses == {}


@pytest.mark.parametrize("taken", ["provision", "start", "in use"])
def test_a_borrowed_sandbox_its_owner_took_meanwhile_stays_up(world, taken):
    alice = _owner(world, "alice")
    env = _stopped(world, alice)
    with as_service_account("engine"):
        world.ce.borrow(workspace_id=env)
    if taken == "provision":
        assert _provision(world, alice) == env
    elif taken == "start":
        # The gateway says that it runs already; it is its owner's from now on.
        with _for(world, alice), pytest.raises(InvalidRequestError):
            world.ce.start(workspace_id=env)
    with as_service_account("engine"):
        world.ce.give_back(workspace_id=env, idle=lambda: taken != "in use")
    assert _phase(world, env) == "running"


def test_an_agent_that_comes_during_the_stop_starts_the_sandbox_again(
    world, monkeypatch
):
    alice = _owner(world, "alice")
    env = _stopped(world, alice)
    stop, coming = world.ce._adapter.stop, threading.Event()
    came: list[str] = []

    def take() -> None:
        coming.set()
        came.append(_provision(world, alice))

    agent = threading.Thread(target=take)

    def slow(**arguments):
        agent.start()
        assert coming.wait(5)
        time.sleep(0.2)  # it is at the lock by now
        assert not came
        return stop(**arguments)

    with as_service_account("engine"):
        world.ce.borrow(workspace_id=env)
        monkeypatch.setattr(world.ce._adapter, "stop", slow)
        world.ce.give_back(workspace_id=env, idle=lambda: True)
    agent.join(10)
    assert came == [env] and _phase(world, env) == "running"


def test_only_who_may_start_a_sandbox_borrows_it(world):
    env = _stopped(world, _owner(world, "alice"))
    with _for(world, _owner(world, "bob")), pytest.raises(WorkspaceNotFoundError):
        world.ce.borrow(workspace_id=env)
    assert _phase(world, env) == "stopped"


# -- hold and release ------------------------------------------------------------------


def test_a_hold_starts_the_sandbox_again_and_keeps_its_owner_out(world):
    alice = _owner(world, "alice")
    env = _provision(world, alice)
    world.state.calls.clear()
    with as_service_account("engine"):
        world.ce.hold(workspace_id=env)
        assert [
            c for c in world.state.calls if c in ("StopSandbox", "StartSandbox")
        ] == ["StopSandbox", "StartSandbox"]
        assert _phase(world, env) == "running"
        with pytest.raises(ProvisionFailedError):
            world.ce.hold(workspace_id=env)
    with pytest.raises(ProvisionFailedError, match="being saved"):
        _provision(world, alice)
    with _for(world, alice):
        with pytest.raises(ProvisionFailedError, match="being saved"):
            world.ce.start(workspace_id=env)
        with pytest.raises(ProvisionFailedError, match="being saved"):
            asyncio.run(world.ce.open_process(workspace_id=env, argv=["true"]))
    with as_service_account("engine"):
        world.ce.release(workspace_id=env)
        world.ce.release(workspace_id=env)  # safe to repeat
    assert _provision(world, alice) == env and world.ce._uses == {}


def test_a_sandbox_whose_start_can_run_a_file_of_its_owner_is_never_held(world):
    """One made before the adapter chose the main process: the gateway starts a login shell there."""
    env = _provision(world, _owner(world, "alice"))
    ((_key, sandbox),) = world.state.sandboxes.items()
    assert list(sandbox.spec.command) == ["/bin/sh", "-c", "exec sleep infinity"]
    del sandbox.spec.command[:]
    world.state.calls.clear()
    with as_service_account("engine"), pytest.raises(NotAloneError):
        world.ce.hold(workspace_id=env)
    assert "StopSandbox" not in world.state.calls and world.ce._uses == {}


@pytest.mark.parametrize("fails", ["stop", "start", "never stops"])
def test_a_sandbox_that_did_not_start_again_is_not_held(world, monkeypatch, fails):
    env = _provision(world, _owner(world, "alice"))

    def down(**_kw):
        raise ConnectionError("the gateway is down")

    times = iter(range(0, 10_000, 100))
    with as_service_account("engine"):
        if fails == "never stops":
            running = world.ce.get_status(workspace_id=env)
            monkeypatch.setattr(world.ce._adapter, "stop", lambda **_kw: running)
        else:
            monkeypatch.setattr(world.ce._adapter, fails, down)
        with pytest.raises((ConnectionError, ProvisionTimeoutError)):
            world.ce.hold(
                workspace_id=env,
                sleep=lambda _s: None,
                monotonic=lambda: float(next(times)),
            )
    assert world.ce._uses == {}


def test_a_borrowed_sandbox_that_is_held_still_stops_with_its_borrower(world):
    env = _stopped(world, _owner(world, "alice"))
    with as_service_account("engine"):
        world.ce.borrow(workspace_id=env)
        world.ce.hold(workspace_id=env)
        world.ce.release(workspace_id=env)
        assert _phase(world, env) == "running"
        world.ce.give_back(workspace_id=env, idle=lambda: True)
    assert _phase(world, env) == "stopped" and world.ce._uses == {}
