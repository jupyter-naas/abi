"""Agents in an OpenShell sandbox, with the fake gateway: the transport
contract, one sandbox for each session, the profile's secrets and the MCP key
as the sandbox's credentials, and the sweep of an engine that takes the lease."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from naas_abi_sdk.openshell.client import OpenShellError
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (
    McpSessionKeyInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
    MCP_KEY_ENV,
    SANDBOX_PURPOSE,
    AgentTransportOpenShellAdapter,
    CredentialDeliveryOpenShellAdapter,
    SandboxUnavailableError,
    SessionSandboxesOpenShellAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    PLACEMENT_ENVIRONMENT,
    PLACEMENT_WORKDIR,
    EventKind,
    FileTarget,
    InvalidContentError,
    LaunchSpec,
    Profile,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.git_identity import identity_in_iam
from naas_abi_core.services.agent_session.McpKeyPorts import mcp_resource
from naas_abi_core.services.agent_session.tests.agent_session_transport__generic_test import (
    GenericAgentTransportTest,
    Rpc,
)
from naas_abi_core.services.agent_session.tests.support import (
    build,
    catalog,
    of_kind,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    _adapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    ProvisionTimeoutError,
    SecretNotGivenError,
    WorkspaceNotFoundError,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.iam import action_log
from naas_abi_core.services.iam.IAMPorts import (
    KeyRefusedError,
    PermissionDeniedError,
    PrincipalRecord,
)
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.work.host.run_sandboxes import EngineRunSandboxes

FAKE_AGENT = (
    "-m",
    "naas_abi_core.services.agent_session.testing.fake_acp_agent",
    "--state-dir",
    "state",
)
KEY = "MODEL_API_KEY"
MCP_URL = "https://api.example.com/api/agent-sessions/mcp"


class _Services:
    """The engine's services, as ``set_services`` hands them to an adapter."""

    def __init__(self, coding_environment: Any) -> None:
        self._ce = coding_environment

    def coding_environment_available(self) -> bool:
        return self._ce is not None

    @property
    def coding_environment(self) -> Any:
        return self._ce


def _split(environment_id: str) -> tuple[str, str]:
    workspace, sandbox = environment_id.split(".")
    return workspace, sandbox


# -- the transport contract -----------------------------------------------------------


class TestOpenShellTransport(GenericAgentTransportTest):
    """The agent runs in a sandbox of the fake gateway (a local process whose
    folder is the sandbox's root). The sandboxes' folders are made in a folder
    of the test, the only one ``get_file`` reads: a file of the test's own
    ``tmp_path`` is outside it, as ``/etc`` is outside ``/sandbox``."""

    HAS_PROCESSES = True

    @pytest.fixture
    def transport(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> Iterator[AgentTransportOpenShellAdapter]:
        sandboxes = tmp_path / "sandboxes"
        sandboxes.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(sandboxes))
        with fake_gateway() as (address, state):
            self.ce = CodingEnvironmentService(_adapter(address))
            self.state = state
            self.environments: dict[str, str] = {}
            adapter = AgentTransportOpenShellAdapter()
            adapter.read_roots = (str(sandboxes),)
            adapter.wire_services(_Services(self.ce))
            yield adapter

    def _environment(self, owner: str, session_id: str) -> str:
        if session_id not in self.environments:
            self.environments[session_id] = self.ce.provision(
                template_id="agents", name=f"agent-{session_id}", user_id=owner
            ).id
        return self.environments[session_id]

    def spec(self, owner: str = "alice", session_id: str = "s1") -> LaunchSpec:
        return LaunchSpec(
            command=sys.executable,
            args=FAKE_AGENT,
            env={"AGENT_SETTING": "on"},
            owner=owner,
            session_id=session_id,
            placement={
                PLACEMENT_ENVIRONMENT: self._environment(owner, session_id),
                PLACEMENT_WORKDIR: "/sandbox",
            },
        )

    def state_dir(self, transport, owner, session_id):
        return Path(self.state.roots[_split(self.environments[session_id])]) / "state"

    def file_target(self, owner: str = "alice", session_id: str = "s1") -> FileTarget:
        return FileTarget(
            owner=owner,
            session_id=session_id,
            placement={PLACEMENT_ENVIRONMENT: self._environment(owner, session_id)},
        )

    def readable(self, transport, target, relative):
        # In the fake gateway, the agent sees the folder of its sandbox as it is.
        environment = self._environment(target.owner, target.session_id)
        local = Path(self.state.roots[_split(environment)]) / relative
        return str(local), local

    def local_path(self, path: str) -> Path:
        # The fake gateway's sandbox is a folder of the test: its root is the
        # sandbox's home. Each test of the contract uses its own session.
        assert path.startswith("/sandbox/")
        root = Path(self.state.roots[_split(next(iter(self.environments.values())))])
        return root / path.removeprefix("/sandbox/")


def test_the_transport_runs_the_command_with_the_launch_env_only(monkeypatch):
    monkeypatch.setenv("ENGINE_ONLY_SETTING", "of-the-engine")
    with fake_gateway() as (address, _state):
        ce = CodingEnvironmentService(_adapter(address))
        transport = AgentTransportOpenShellAdapter()
        transport.wire_services(_Services(ce))
        env = ce.provision(template_id="agents", name="agent-s1", user_id="alice").id

        async def run() -> dict:
            connection = await transport.open(
                LaunchSpec(
                    command=sys.executable,
                    args=FAKE_AGENT,
                    env={"AGENT_SETTING": "on"},
                    owner="alice",
                    session_id="s1",
                    placement={
                        PLACEMENT_ENVIRONMENT: env,
                        PLACEMENT_WORKDIR: "/sandbox/proj",
                    },
                    cwd="sub",
                )
            )
            try:
                assert connection.cwd == "/sandbox/proj/sub"
                rpc = Rpc(connection)
                session_id = await rpc.open_session()
                await rpc.prompt(session_id, "env")
                return json.loads(rpc.said()[-1])
            finally:
                await connection.close()

        said = asyncio.run(run())
        assert "AGENT_SETTING" in said["env"]
        # The sandbox's defaults, and nothing of the engine's environment.
        assert "TMPDIR" in said["env"] and "ENGINE_ONLY_SETTING" not in said["env"]


def test_the_transport_refuses_a_secret_value_a_missing_sandbox_and_a_cwd_outside():
    transport = AgentTransportOpenShellAdapter()

    async def run(spec: LaunchSpec) -> None:
        await transport.open(spec)

    base = LaunchSpec(
        command="agent",
        owner="alice",
        session_id="s1",
        placement={PLACEMENT_ENVIRONMENT: "w.e"},
    )
    with pytest.raises(ValueError, match="placeholders"):
        asyncio.run(run(LaunchSpec(**{**base.__dict__, "secret_env": {"K": "v"}})))
    with pytest.raises(SandboxUnavailableError):
        asyncio.run(run(LaunchSpec(command="agent", owner="alice", session_id="s1")))
    for outside in ("../other", "a/../../b", ".."):
        with pytest.raises(ValueError, match="leaves"):
            asyncio.run(run(LaunchSpec(**{**base.__dict__, "cwd": outside})))
    with pytest.raises(ValueError, match="relative"):
        asyncio.run(run(LaunchSpec(**{**base.__dict__, "cwd": "/opt/app"})))
    # A name that starts with two dots is a name: the cwd passes, and the open
    # fails only for want of coding_environment.
    for inside in ("..cache", "./src", ""):
        with pytest.raises(SandboxUnavailableError):
            asyncio.run(run(LaunchSpec(**{**base.__dict__, "cwd": inside})))


# -- sessions in sandboxes, through the service -------------------------------------------


@dataclass
class World:
    ce: CodingEnvironmentService
    h: IAMHarness
    state: FakeState
    memory: MemorySecrets
    value: str


@pytest.fixture
def world() -> Iterator[World]:
    with fake_gateway() as (address, state):
        iam = contract_iam()
        iam._register_catalog(NEXUS)
        memory = MemorySecrets()
        # Made at run time: no token-like value in the source.
        value = "fake-model-key-" + secrets.token_hex(8)
        memory.values[KEY] = value
        secret = wire(Secret([memory]), iam)
        ce = wire(CodingEnvironmentService(_adapter(address)), iam, secret=secret)
        yield World(ce, IAMHarness(iam), state, memory, value)


def _owner(world: World, name: str = "alice"):
    user = world.h.user(name)
    world.h.grant(
        user.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{user.id}/*"),
        ),
        statement("Allow", ["secret:Use"], [f"abi:secret:secret/{KEY}"]),
    )
    return user


AGENT = Profile(
    id="sandboxed",
    command=sys.executable,
    args=FAKE_AGENT,
    name="Sandboxed",
    secrets=(("ANTHROPIC_API_KEY", "abi-claude-code", KEY),),
    tools=("list_agents",),
)
HOUR = 3600.0


class _Keys(McpSessionKeyInMemoryAdapter):
    """Session keys in memory, with each value minted (the test's own)."""

    def __init__(self) -> None:
        super().__init__()
        self.values: list[str] = []

    def mint(self, session, **kwargs):
        key = super().mint(session, **kwargs)
        self.values.append(key.value)
        return key


@dataclass
class Running:
    service: Any
    sandboxes: SessionSandboxesOpenShellAdapter
    credentials: CredentialDeliveryOpenShellAdapter
    keys: list[str]
    mcp_keys: _Keys
    clock: FakeClock


@pytest.fixture
def running(world: World, tmp_path: Path) -> Iterator[Running]:
    sandboxes = SessionSandboxesOpenShellAdapter(
        template="agents", name_prefix="agent-", ready_timeout_seconds=5
    )
    credentials = CredentialDeliveryOpenShellAdapter()
    mcp_keys, clock = _Keys(), FakeClock()
    service = build(
        tmp_path,
        # Idle at once: the test stops the agents when it calls the check.
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=0),
        transport=AgentTransportOpenShellAdapter(),
        profiles=catalog(AGENT),
        credentials=credentials,
        sandboxes=sandboxes,
        mcp_url=MCP_URL,
        mcp_keys=mcp_keys,
        clock=clock,
    )
    service.set_services(cast(Any, _EngineServices(world.ce)))
    service.start_runner("engine-1")
    yield Running(service, sandboxes, credentials, mcp_keys.values, mcp_keys, clock)
    service.stop_runner()


class _EngineServices(_Services):
    def secret_available(self) -> bool:
        return False

    def events_available(self) -> bool:
        return False

    def notification_available(self) -> bool:
        return False

    def __getattr__(self, name: str) -> Any:
        if name.endswith("_available"):
            return lambda: False
        raise AttributeError(name)


def _start(world: World, running: Running, user, **kw):
    with world.h.as_(actor="api", on_behalf_of=user):
        return running.service.start(workspace_id="ws-1", profile_id="sandboxed", **kw)


def _said(service, session_id: str, word: str) -> dict:
    turn = service.prompt(session_id, word)
    wait_turn_end(service, session_id, turn)
    texts = [e.data["text"] for e in of_kind(service, session_id, EventKind.TEXT)]
    return json.loads(texts[-1])


def test_a_session_runs_in_its_own_sandbox_with_placeholders_only(
    world, running, caplog_lines
):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    stored = running.service.store.get_session(session.id)
    assert stored.environment_id
    workspace, sandbox = _split(stored.environment_id)
    assert (workspace, sandbox) in world.state.sandboxes
    # The model key: a grant of the program slot's provider type.
    grants = [
        p
        for (ws, _name), p in world.state.providers.items()
        if ws == workspace and p.type == "abi-claude-code"
    ]
    assert [dict(g.credentials) for g in grants] == [{"ANTHROPIC_API_KEY": world.value}]
    # The MCP key: its own provider, attached to this sandbox only.
    mcp = [
        p
        for (ws, _name), p in world.state.providers.items()
        if ws == workspace and p.type == "abi-mcp"
    ]
    assert [dict(p.credentials) for p in mcp] == [{MCP_KEY_ENV: running.keys[-1]}]
    assert {p.metadata.name for p in grants + mcp} <= set(
        world.state.attached[(workspace, sandbox)]
    )
    # The agent sees names, and the header holds the placeholder.
    said = _said(running.service, session.id, "env")
    assert {"ANTHROPIC_API_KEY", MCP_KEY_ENV} <= set(said["env"])
    servers = _said(running.service, session.id, "mcp")["mcp"]
    assert [s["name"] for s in servers] == ["abi"] and servers[0]["url"] == MCP_URL
    header = servers[0]["headers"]["Authorization"]
    assert header.startswith("Bearer openshell:resolve:env:")
    assert running.keys[-1] not in header
    # No value in a log line or an event.
    texts = json.dumps([e.data for e in running.service.store.read_events(session.id)])
    for value in (world.value, *running.keys):
        assert value not in texts
        assert not any(value in line for line in caplog_lines)


def test_git_in_the_sandbox_names_the_owner_from_iam_at_each_start(world, running):
    """In the agent's environment, and in the sandbox's configuration for a
    process that does not get it; again after a resume, whatever the agent
    wrote there."""
    service = running.service
    service.runner.git_identity = lambda person: identity_in_iam(world.h.iam, person)
    alice = _owner(world)
    with as_service_account("engine"):
        world.h.iam.ensure_user(
            alice.issuer,
            alice.subject,
            display_name="Alice O'Neil",
            email="alice@example.com",
        )
    session = _start(world, running, alice)
    wait_state(service, session.id, "idle")
    root = world.state.roots[
        _split(service.store.get_session(session.id).environment_id)
    ]

    def git(*argv: str) -> str:
        return subprocess.run(
            ["git", *argv],
            cwd=root,
            env={"PATH": os.environ["PATH"], "HOME": root, "GIT_CONFIG_NOSYSTEM": "1"},
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def committed() -> str:
        git("commit", "-q", "--allow-empty", "-m", "work")
        return git("log", "-1", "--format=%an|%ae|%cn|%ce").strip()

    names = {
        f"GIT_{who}_{what}"
        for who in ("AUTHOR", "COMMITTER")
        for what in ("NAME", "EMAIL")
    }
    alices = "Alice O'Neil|alice@example.com|Alice O'Neil|alice@example.com"
    git("init", "-q")
    assert committed() == alices
    with world.h.as_(actor="api", on_behalf_of=alice):
        assert names <= set(_said(service, session.id, "env")["env"])
        git("config", "--global", "user.name", "abiadmin")
        service.stop(session.id)
        assert names <= set(_said(service, session.id, "env")["env"])
    assert committed() == alices


def test_a_new_key_reaches_the_sandbox_under_the_same_placeholder(world, running):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    stored = running.service.store.get_session(session.id)
    with world.h.as_(actor="engine", on_behalf_of=alice):
        before = world.ce.credential_placeholder(
            workspace_id=stored.environment_id, env_var=MCP_KEY_ENV
        )
    new_key = "fake-mcp-key-" + secrets.token_hex(8)
    assert running.credentials.rotate(stored, new_key) is True
    workspace, _ = _split(stored.environment_id)
    mcp = [
        p
        for (ws, _n), p in world.state.providers.items()
        if ws == workspace and p.type == "abi-mcp"
    ]
    assert [dict(p.credentials) for p in mcp] == [{MCP_KEY_ENV: new_key}]
    with world.h.as_(actor="engine", on_behalf_of=alice):
        assert (
            world.ce.credential_placeholder(
                workspace_id=stored.environment_id, env_var=MCP_KEY_ENV
            )
            == before
        )


def _mcp_values(world: World, environment_id: str) -> list[dict[str, str]]:
    workspace, _ = _split(environment_id)
    return [
        dict(p.credentials)
        for (ws, _n), p in world.state.providers.items()
        if ws == workspace and p.type == "abi-mcp"
    ]


def test_the_runner_rotates_the_key_in_the_sandbox_and_ends_the_old_one_after_its_grace(
    world, running
):
    """``rotates_live``: the new key goes to the sandbox's MCP provider under
    the live agent; the old key works for the grace (the agent sends the new
    value at its next request), then it is revoked."""
    assert running.credentials.rotates_live is True
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    runner, keys = running.service.runner, running.mcp_keys
    first = running.service.store.get_session(session.id)
    assert _mcp_values(world, first.environment_id) == [{MCP_KEY_ENV: keys.values[-1]}]
    placeholder = _mcp_placeholder(running, session.id)
    world.state.late_updates = True  # the sandbox applies it some seconds later
    running.clock.advance(4 * HOUR + 1)
    assert runner.renew_keys() == [session.id]
    # The agent's own placeholder: the old key (in its grace), then the new one.
    where = _split(first.environment_id)
    assert world.state.resolve(*where, placeholder) == keys.values[0]
    world.state.apply_updates()
    assert world.state.resolve(*where, placeholder) == keys.values[1]
    renewed = running.service.store.get_session(session.id)
    assert renewed.mcp_key.previous.key_id == first.mcp_key.key_id
    assert _mcp_values(world, renewed.environment_id) == [
        {MCP_KEY_ENV: keys.values[-1]}
    ]
    starts = [
        e
        for e in of_kind(running.service, session.id, EventKind.STATUS)
        if e.data["state"] == "starting"
    ]
    assert len(starts) == 1  # the same agent: no restart
    with world.h.as_(actor="api", on_behalf_of=alice):
        for each in (first, renewed):  # both during the grace
            ref = each.mcp_key.ref
            assert running.service.mcp_session(mcp_resource(session.id, ref))
    running.clock.advance(runner.settings.mcp_key_grace_seconds)
    assert runner.renew_keys() == []  # ends the grace
    assert not keys.is_active(first.mcp_key.key_id)
    assert keys.is_active(renewed.mcp_key.key_id)
    assert running.service.store.get_session(session.id).mcp_key.previous is None


def test_a_sandbox_with_no_mcp_grant_backs_off_and_mints_no_key_at_each_check(
    world, running
):
    """``rotate`` is false when the sandbox holds no MCP grant: the agent keeps
    its key, the new one is revoked, and the next try waits (60 s, then twice
    as long), not each idle check."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    runner, keys = running.service.runner, running.mcp_keys
    first = running.service.store.get_session(session.id)
    workspace, _ = _split(first.environment_id)
    for name in [
        n
        for (ws, n), p in world.state.providers.items()
        if ws == workspace and p.type == "abi-mcp"
    ]:
        del world.state.providers[(workspace, name)]
    running.clock.advance(4 * HOUR + 1)
    assert runner.renew_keys() == []
    assert len(keys.minted) == 2 and keys.revoked == [keys.minted[1]]
    assert running.service.store.get_session(session.id).mcp_key == first.mcp_key
    for _ in range(3):  # idle checks before the backoff ends: no mint
        running.clock.advance(15)
        assert runner.renew_keys() == []
    assert len(keys.minted) == 2
    running.clock.advance(15)  # 60 s after the failure: one more try
    assert runner.renew_keys() == []
    assert len(keys.minted) == 3
    running.clock.advance(60)  # now 120 s: no try yet
    assert runner.renew_keys() == []
    assert len(keys.minted) == 3
    assert running.service.store.get_session(session.id).state == SessionState.IDLE


def test_the_sandbox_stays_while_stopped_and_goes_at_the_close(world, running):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    workspace, sandbox = _split(environment)
    running.service.runner._call(running.service.runner._stop_idle())
    wait_state(running.service, session.id, "stopped")
    assert (workspace, sandbox) in world.state.sandboxes
    # The agent's credentials end with it; the sandbox stays.
    assert not [p for (ws, _n), p in world.state.providers.items() if ws == workspace]
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.resume(session.id)
    wait_state(running.service, session.id, "idle")
    assert running.service.store.get_session(session.id).environment_id == environment
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)
    assert (workspace, sandbox) not in world.state.sandboxes
    assert not [p for (ws, _n), p in world.state.providers.items() if ws == workspace]


def test_the_close_deletes_the_sandbox_of_an_owner_who_lost_the_right(world, running):
    """A person who left may no longer delete their environments (their sandbox is not found to them): the close of
    their session still removes its sandbox, as the engine's own."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    workspace, sandbox = _split(environment)
    world.h.grant(alice.id, statement("Deny", ["coding_environment:*"], ["*"]))
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)
    assert (workspace, sandbox) not in world.state.sandboxes
    # The agent's credentials go with it.
    assert not [p for (ws, _n), p in world.state.providers.items() if ws == workspace]


def test_the_sweep_deletes_the_sandbox_of_an_owner_who_lost_the_right(world, running):
    """A sandbox whose delete did not happen at the close goes at the sweep, also when its owner left."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    workspace, sandbox = _split(environment)
    world.h.grant(alice.id, statement("Deny", ["coding_environment:*"], ["*"]))
    sandboxes = running.service.runner.sandboxes
    with as_service_account("engine"):
        assert sandboxes.sweep(lambda _session_id: False) == [session.id]
    assert (workspace, sandbox) not in world.state.sandboxes


def _mcp_placeholder(running: Running, session_id: str) -> str:
    """The placeholder in the MCP header that the live agent got."""
    server = _said(running.service, session_id, "mcp")["mcp"][0]
    return server["headers"]["Authorization"].removeprefix("Bearer ")


def _mcp_call(world: World, running: Running, user, session_id: str) -> str | None:
    """What a call of the live agent to ABI's MCP route carries now: the
    sandbox's proxy resolves the agent's placeholder, and the route takes the
    key. The key, or None when the route refuses it (401)."""
    stored = running.service.store.get_session(session_id)
    value = world.state.resolve(
        *_split(stored.environment_id), _mcp_placeholder(running, session_id)
    )
    if value not in running.mcp_keys.active:
        return None
    _session_id, ref = running.mcp_keys.active[value]
    with world.h.as_(actor="api", on_behalf_of=user):
        running.service.mcp_session(mcp_resource(session_id, ref))
    return value


def _stop_idle(running: Running, session_id: str) -> None:
    running.clock.advance(1)
    running.service.runner.check_idle()
    wait_state(running.service, session_id, "stopped")


def _resume(world: World, running: Running, user, session_id: str) -> None:
    with world.h.as_(actor="api", on_behalf_of=user):
        running.service.resume(session_id)


def _grant_vars(world: World, environment_id: str) -> list[str]:
    """The variable of each grant of the sandbox, one entry for each grant."""
    return sorted(
        var for p in _grants(world, environment_id) for var in dict(p.credentials)
    )


def _no_answer(world: World, monkeypatch) -> None:
    """The gateway answers no call, until ``monkeypatch.undo``."""

    def rpc(method: str, *_args: Any, **_kwargs: Any) -> Any:
        raise OpenShellError(f"{method}: {world.value}", code="UNAVAILABLE")

    adapter = cast(Any, world.ce._adapter)
    monkeypatch.setattr(adapter._client, "rpc", rpc)


REVOKE_FAILED = "credential revocation failed"
# How a person who lost the right is refused: the sandbox that they see
# (``PermissionDeniedError``), and one that they do not see any more
# (``WorkspaceNotFoundError``).
LOST_RIGHTS = [
    pytest.param(
        ["coding_environment:GrantSecret"], PermissionDeniedError, id="denied"
    ),
    pytest.param(["coding_environment:*"], WorkspaceNotFoundError, id="not seen"),
]


@pytest.mark.parametrize(("lost", "refusal"), LOST_RIGHTS)
def test_an_owner_who_lost_the_right_leaves_no_grant_and_gets_the_tools_back(
    world, running, caplog_lines, lost, refusal
):
    """The idle stop of an agent whose owner lost the right takes its grants
    as the engine. With the right back, the first MCP call has the current key."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    world.state.late_updates = True
    for _ in range(2):
        denied = world.h.grant(alice.id, statement("Deny", lost, ["*"]))
        with world.h.as_(actor="engine", on_behalf_of=alice), pytest.raises(refusal):
            world.ce.credential_grants(workspace_id=environment)
        _stop_idle(running, session.id)
        assert _grants(world, environment) == []
        world.h.admin("detach_policy", denied.id, alice.id)
        _resume(world, running, alice, session.id)
        wait_state(running.service, session.id, "idle")
        assert _mcp_call(world, running, alice, session.id) == running.keys[-1]
    assert not any(REVOKE_FAILED in line for line in caplog_lines)


def _suspend(world: World, alice: PrincipalRecord, monkeypatch) -> None:
    world.h.admin("suspend_principal", alice.id)


def _delete(world: World, alice: PrincipalRecord, monkeypatch) -> None:
    world.h.admin("delete_principal", alice.id)


def _refused_key(world: World, alice: PrincipalRecord, monkeypatch) -> None:
    """The IAM of another process gives no key for a person who is not active."""
    world.h.admin("suspend_principal", alice.id)
    for name in ("require", "authorize"):
        real = getattr(world.h.iam, name)

        def asked(*args: Any, _real: Any = real, **kwargs: Any) -> Any:
            person = current_call_context().on_behalf_of
            if person is not None and person.id == alice.id:
                raise KeyRefusedError()
            return _real(*args, **kwargs)

        monkeypatch.setattr(world.h.iam, name, asked)


@pytest.fixture
def denied() -> Iterator[Callable[[], list[tuple[str, str]]]]:
    """IAM's action log is on: the refusals that it recorded."""
    events: list[Any] = []
    log = action_log.configure(action_log.ActionLogPolicy(), events.extend)
    assert log is not None

    def seen() -> list[tuple[str, str]]:
        log.flush()
        return [
            (e.action_name, e.actor_id)
            for e in events
            if type(e).__name__ == "ActionDenied"
        ]

    try:
        yield seen
    finally:
        action_log.close()


@pytest.mark.parametrize("gone", [_suspend, _delete, _refused_key])
def test_the_agent_of_a_person_who_was_removed_leaves_no_grant_and_no_refusal(
    world, running, caplog_lines, monkeypatch, denied, gone
):
    """The engine takes the grants for itself: it asks first whether the person
    may, so no refusal of a person who asked for nothing is logged."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    gone(world, alice, monkeypatch)
    _stop_idle(running, session.id)
    assert _grants(world, environment) == []
    assert not any(REVOKE_FAILED in line for line in caplog_lines)
    assert [row for row in denied() if row[0].startswith("coding_environment:")] == []


@pytest.mark.parametrize("providers", ["gone", "left"])
def test_a_sandbox_that_is_gone_is_no_failed_revocation(
    world, running, caplog_lines, monkeypatch, providers
):
    """It is deleted before its agent's credentials are taken away, with its
    providers, or before them: none stays at the gateway."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    stored = running.service.store.get_session(session.id)
    workspace, sandbox = _split(environment)
    del world.state.sandboxes[(workspace, sandbox)]
    if providers == "gone":
        for grant in _grants(world, environment):
            del world.state.providers[(workspace, grant.metadata.name)]

    def detach(*_args: Any) -> None:
        raise OpenShellError("sandbox not found", "NOT_FOUND")

    monkeypatch.setattr(cast(Any, world.ce._adapter)._client, "detach", detach)
    running.credentials.revoke(stored)
    assert _grants(world, environment) == []
    _stop_idle(running, session.id)
    assert not any(REVOKE_FAILED in line for line in caplog_lines)


@pytest.mark.parametrize("gone_first", [True, False])
def test_a_sandbox_that_goes_meanwhile_hides_no_failed_revocation(gone_first):
    """One grant really fails, and the sandbox is gone before the next one: the failure is raised."""

    class Service:
        def credential_grants(self, *, workspace_id: str) -> list[Any]:
            return [SimpleNamespace(provider=p) for p in ("a", "b")]

        def revoke_credential(self, *, workspace_id: str, provider: str) -> None:
            if (provider == "a") is gone_first:
                raise WorkspaceNotFoundError("gone")
            raise RuntimeError("the gateway failed")

    with as_service_account("engine"), pytest.raises(RuntimeError):
        CredentialDeliveryOpenShellAdapter._take_all(Service(), "w.s")


def test_after_a_failed_revoke_the_first_mcp_call_has_the_current_key(
    world, running, caplog_lines, monkeypatch
):
    """The gateway does not answer at the stop: the stop ends, with a warning.
    The next start takes the grants that stayed, then gives new ones. It never
    changes the old MCP key in place: the sandbox would apply it too late."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    before = {p.metadata.name for p in _grants(world, environment)}
    world.state.late_updates = True
    _no_answer(world, monkeypatch)
    _stop_idle(running, session.id)
    monkeypatch.undo()
    assert {p.metadata.name for p in _grants(world, environment)} == before
    _resume(world, running, alice, session.id)
    wait_state(running.service, session.id, "idle")
    assert _mcp_call(world, running, alice, session.id) == running.keys[-1]
    assert _grant_vars(world, environment) == [MCP_KEY_ENV, "ANTHROPIC_API_KEY"]
    assert before.isdisjoint(p.metadata.name for p in _grants(world, environment))
    [warning] = [line for line in caplog_lines if REVOKE_FAILED in line]
    assert (
        session.id in warning
        and "until a later check, the next start or the close" in warning
    )
    events = json.dumps([e.data for e in running.service.store.read_events(session.id)])
    for value in (world.value, *running.keys):
        assert value not in events
        assert not any(value in line for line in caplog_lines)


def test_after_a_failed_revoke_the_close_takes_the_sandbox_and_its_grants(
    world, running, monkeypatch
):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    _no_answer(world, monkeypatch)
    _stop_idle(running, session.id)
    monkeypatch.undo()
    assert _grants(world, environment)
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)
    assert _split(environment) not in world.state.sandboxes
    assert _grants(world, environment) == []


def _one_stays(world: World, monkeypatch) -> list[str]:
    """The revoke of the model key's grant fails; the providers tried."""
    tried: list[str] = []
    adapter = cast(Any, world.ce._adapter)
    revoke = adapter.revoke_credential

    def revoke_credential(*, workspace_id: str, provider: str) -> bool:
        tried.append(provider)
        held = world.state.providers[(_split(workspace_id)[0], provider)]
        if held.type == "abi-claude-code":
            raise RuntimeError("no answer")
        return revoke(workspace_id=workspace_id, provider=provider)

    monkeypatch.setattr(adapter, "revoke_credential", revoke_credential)
    return tried


def test_a_grant_that_stays_does_not_keep_the_others_and_stops_the_next_start(
    world, running, caplog_lines, monkeypatch
):
    """A stop tries each grant. While one cannot be removed, the agent does
    not start: it never runs with an old credential."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    tried = _one_stays(world, monkeypatch)
    _stop_idle(running, session.id)
    assert len(tried) == 2
    assert _grant_vars(world, environment) == ["ANTHROPIC_API_KEY"]
    assert any(f"{REVOKE_FAILED} (RuntimeError)" in line for line in caplog_lines)
    _resume(world, running, alice, session.id)
    assert _until(
        lambda: any(
            e.data.get("code") == "resume_failed"
            for e in of_kind(running.service, session.id, EventKind.ERROR)
        )
    )
    wait_state(running.service, session.id, "stopped")
    assert _grant_vars(world, environment) == ["ANTHROPIC_API_KEY"]
    monkeypatch.undo()
    _resume(world, running, alice, session.id)
    wait_state(running.service, session.id, "idle")
    assert _mcp_call(world, running, alice, session.id) == running.keys[-1]


@pytest.mark.parametrize("left", [(), (("OPENAI_API_KEY", "abi-codex", KEY),)])
def test_a_secret_that_left_the_profile_is_not_in_the_sandbox_after_a_launch(
    world, running, monkeypatch, left
):
    """The grants of an earlier start go, also when the profile has no secret
    and no login now."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    stored = running.service.store.get_session(session.id)
    _no_answer(world, monkeypatch)
    _stop_idle(running, session.id)
    monkeypatch.undo()
    assert "ANTHROPIC_API_KEY" in _grant_vars(world, stored.environment_id)
    running.credentials.launch(stored, replace(AGENT, secrets=left))
    assert _grant_vars(world, stored.environment_id) == [env for env, _p, _k in left]


def _checks(running, count: int = 1) -> None:
    runner = running.service.runner

    async def check() -> None:
        with as_service_account("engine"):
            for _ in range(count):
                await runner._sweep_again()
                await runner._revoke_again()

    runner._call(check())


def test_a_delete_that_failed_is_tried_again_at_the_checks_with_no_new_lease(
    world, running, monkeypatch
):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    place = _split(running.service.store.get_session(session.id).environment_id)
    delete = world.ce.delete
    tries: list[str] = []

    def down(*, workspace_id: str) -> None:
        tries.append(workspace_id)
        raise ConnectionError("the gateway is down")

    monkeypatch.setattr(world.ce, "delete", down)
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)
    assert place in world.state.sandboxes
    _checks(running)  # still down: it waits for one more check, then for two
    assert len(tries) == 2
    _checks(running, 2)
    assert len(tries) == 3
    monkeypatch.setattr(world.ce, "delete", delete)
    _checks(running, 2)
    assert place in world.state.sandboxes
    _checks(running)
    assert place not in world.state.sandboxes
    monkeypatch.setattr(world.ce, "list_all_environments", down)
    _checks(running, 40)  # none is left: nothing is read again


def test_credentials_that_stayed_are_taken_away_at_the_checks(
    world, running, monkeypatch
):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    revoke = world.ce.revoke_credential

    def down(**_kw) -> None:
        raise ConnectionError("the gateway is down")

    monkeypatch.setattr(world.ce, "revoke_credential", down)
    running.service.runner._call(running.service.runner._stop_idle())
    wait_state(running.service, session.id, "stopped")
    assert _grants(world, environment) != []
    _checks(running)
    assert _grants(world, environment) != []
    monkeypatch.setattr(world.ce, "revoke_credential", revoke)
    # Its owner left meanwhile: the engine takes them away on its own.
    world.h.grant(alice.id, statement("Deny", ["coding_environment:*"], ["*"]))
    _checks(running)
    assert _grants(world, environment) == []
    assert running.service.runner._unrevoked == {}


def test_an_agent_that_resumes_during_a_late_revoke_keeps_its_new_credentials(
    world, running, monkeypatch
):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    held = len(_grants(world, environment))
    revoke, down = world.ce.revoke_credential, True

    def late(**kw) -> None:
        if down:
            raise ConnectionError("the gateway is down")
        with world.h.as_(actor="api", on_behalf_of=alice):
            running.service.resume(session.id)
        time.sleep(0.3)  # the agent that starts waits for its sandbox by now
        monkeypatch.setattr(world.ce, "revoke_credential", revoke)
        revoke(**kw)

    monkeypatch.setattr(world.ce, "revoke_credential", late)
    running.service.runner._call(running.service.runner._stop_idle())
    wait_state(running.service, session.id, "stopped")
    down = False
    _checks(running)
    wait_state(running.service, session.id, "idle")
    assert len(_grants(world, environment)) == held > 0


def test_an_agent_that_resumes_during_a_look_keeps_its_sandbox(world, running):
    """The work service looks into the stopped sandbox (`EngineRunSandboxes`), and its person resumes the agent."""
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    running.service.runner._call(running.service.runner._stop_idle())
    wait_state(running.service, session.id, "stopped")
    environment = running.service.store.get_session(session.id).environment_id
    sessions = SimpleNamespace(get=running.service.store.get_session)
    boxes = EngineRunSandboxes(sessions, lambda: world.ce, None, None, None)

    def phase() -> str:
        with world.h.as_(actor="engine"):
            return world.ce.get_status(workspace_id=environment).phase

    def resume() -> None:
        with world.h.as_(actor="api", on_behalf_of=alice):
            running.service.resume(session.id)
        wait_state(running.service, session.id, "idle")

    async def look(during) -> None:
        async with boxes._awake(sessions.get(session.id)) as awake:
            assert awake and phase() == "running"
            await asyncio.to_thread(during)

    with world.h.as_(actor="engine"):
        world.ce.stop(workspace_id=environment)
    asyncio.run(look(lambda: None))
    assert phase() == "stopped"
    asyncio.run(look(resume))
    assert phase() == "running"


def test_a_failed_start_deletes_its_sandbox(world, running):
    alice = _owner(world)
    world.memory.values.pop(KEY)  # the grant fails: no secret to give
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "failed")
    environment = running.service.store.get_session(session.id).environment_id
    assert environment
    assert _split(environment) not in world.state.sandboxes
    error = of_kind(running.service, session.id, EventKind.ERROR)[-1]
    assert error.data["code"] == "start_failed"


def test_an_owner_who_lost_the_right_gets_no_sandbox(world, running):
    bob = world.h.user("bob")  # no right on environments
    session = _start(world, running, bob)
    wait_state(running.service, session.id, "failed")
    assert not world.state.sandboxes


def _grants(world: World, environment_id: str) -> list:
    workspace, sandbox = _split(environment_id)
    return [
        p
        for (ws, _n), p in world.state.providers.items()
        if ws == workspace and p.metadata.labels.get("abi.sandbox") == sandbox
    ]


def test_the_engine_that_takes_the_lease_deletes_the_sandboxes_of_closed_and_gone_sessions(
    world, running
):
    alice = _owner(world)
    kept = _start(world, running, alice)
    wait_state(running.service, kept.id, "idle")
    with world.h.as_(actor="engine", on_behalf_of=alice):
        # The marked sandbox of a session that is gone.
        gone = world.ce.provision(
            template_id="agents", name="agent-gone0", purpose=SANDBOX_PURPOSE
        ).id
        # A person's own environments: one with the prefix, one without.
        demo = world.ce.provision(template_id="agents", name="agent-demo").id
        other = world.ce.provision(template_id="agents", name="dev").id
    with world.h.as_(actor="engine"):
        deleted = running.sandboxes.sweep(running.service.runner._sandbox_kept)
    assert deleted == ["gone0"]
    assert _split(gone) not in world.state.sandboxes
    assert _split(demo) in world.state.sandboxes
    assert _split(other) in world.state.sandboxes
    kept_env = running.service.store.get_session(kept.id).environment_id
    assert _split(kept_env) in world.state.sandboxes


def test_a_start_whose_sandbox_is_not_ready_in_time_deletes_it(
    world, running, monkeypatch
):
    alice = _owner(world)
    provision = world.ce.provision

    def not_ready_yet(**kw):
        return replace(provision(**kw), agent_ready=False)

    def too_late(**kw):
        raise ProvisionTimeoutError("The sandbox was not ready in time")

    monkeypatch.setattr(world.ce, "provision", not_ready_yet)
    monkeypatch.setattr(world.ce, "wait_until_ready", too_late)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "failed")
    # ensure did not return: no id recorded, the sandbox found by its name.
    assert not running.service.store.get_session(session.id).environment_id
    assert not world.state.sandboxes


def _held(world: World, monkeypatch, method: str):
    """Holds ``world.ce.<method>`` until ``release``: ``entered`` when it
    waits, ``done`` when it returned."""
    entered, release, done = threading.Event(), threading.Event(), threading.Event()
    real = getattr(world.ce, method)

    def held(**kw):
        entered.set()
        release.wait(30)
        if method == "provision":
            status = real(**kw)
            done.set()
            return replace(status, agent_ready=False)  # then the ready wait
        try:
            return real(**kw)
        finally:
            done.set()

    monkeypatch.setattr(world.ce, method, held)
    return entered, release, done


def _until(check, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return check()


def test_a_close_while_the_sandbox_waits_to_be_ready_deletes_it(
    world, running, monkeypatch
):
    alice = _owner(world)
    entered, release, done = _held(world, monkeypatch, "wait_until_ready")
    monkeypatch.setattr(
        world.ce,
        "provision",
        lambda _real=world.ce.provision, **kw: replace(_real(**kw), agent_ready=False),
    )
    session = _start(world, running, alice)
    assert entered.wait(10)
    assert world.state.sandboxes  # made, not ready yet
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)
    assert not world.state.sandboxes  # by its name: no id recorded yet
    release.set()
    assert done.wait(10)
    time.sleep(0.2)  # the late check finds the session closed
    assert not world.state.sandboxes
    assert running.service.store.get_session(session.id).state == SessionState.CLOSED


def test_a_close_while_the_sandbox_is_made_deletes_it_once_made(
    world, running, monkeypatch
):
    alice = _owner(world)
    entered, release, done = _held(world, monkeypatch, "provision")
    session = _start(world, running, alice)
    assert entered.wait(10)
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)
    assert not world.state.sandboxes  # not made yet
    release.set()
    assert done.wait(10)
    assert _until(lambda: not world.state.sandboxes)
    assert running.service.store.get_session(session.id).state == SessionState.CLOSED


def test_the_engine_that_takes_the_lease_revokes_the_grants_of_a_crashed_one(
    world, running
):
    alice = _owner(world)
    session = _start(world, running, alice)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    assert {p.type for p in _grants(world, environment)} == {
        "abi-claude-code",
        "abi-mcp",
    }
    # A crash: the engine stops with nothing interrupted and nothing revoked.
    runner = running.service.runner

    async def crashed(detail: str) -> None:
        return None

    runner._interrupt_all = crashed
    try:
        running.service.stop_runner()
    finally:
        del runner._interrupt_all
    assert running.service.store.get_session(session.id).runner == "engine-1"
    assert _grants(world, environment)
    # The next engine takes the lease: the session is stopped, its sandbox
    # stays, and it holds no grant.
    running.service.start_runner("engine-2")
    wait_state(running.service, session.id, "stopped")
    assert _split(environment) in world.state.sandboxes
    assert _grants(world, environment) == []


def test_a_sweep_the_engine_may_not_list_deletes_nothing_and_says_so(
    world, running, monkeypatch
):
    alice = _owner(world)
    with world.h.as_(actor="engine", on_behalf_of=alice):
        gone = world.ce.provision(
            template_id="agents", name="agent-gone0", purpose=SANDBOX_PURPOSE
        ).id

    def refused() -> list:
        raise PermissionDeniedError("coding_environment:ListAllEnvironments", "*")

    monkeypatch.setattr(world.ce, "list_all_environments", refused)
    with world.h.as_(actor="engine"), pytest.raises(PermissionDeniedError):
        running.sandboxes.sweep(lambda _id: False)
    assert _split(gone) in world.state.sandboxes


# -- start with a repository and a branch -------------------------------------------------


def test_start_checks_the_repository_and_the_branch(world, running):
    alice = _owner(world)
    for kw in (
        {"repository": "no-slash"},
        {"repository": "a/b", "branch": "-x"},
        {"repository": "a/b", "branch": "a..b"},
        {"repository": "a/b", "branch": "HEAD"},
        {"repository": "a/b", "branch": "refs/heads/main"},
        {"branch": "main"},
        {"repository": "Git-Hub:a/b"},
        {"repository": "a/b/c"},  # a nested owner needs a named forge
        {"repository": "a/b", "cut_from": ["main"]},  # no branch
        {"repository": "a/b", "branch": "t", "cut_from": ["-x"]},
        {"repository": "a/b", "branch": "t", "cut_from": ["a", "b", "c", "d", "e"]},
    ):
        with pytest.raises(InvalidContentError):
            _start(world, running, alice, **kw)


def test_a_start_gives_the_full_id_its_branch_and_where_it_is_cut_from(
    world, running, monkeypatch
):
    alice = _owner(world)
    asked: list[dict] = []
    real = world.ce.provision

    def provision(**kw):
        asked.append(dict(kw))
        # No forge in this test: the sandbox is made with no clone.
        return real(**{**kw, "repository": None, "branch": None, "cut_from": ()})

    monkeypatch.setattr(world.ce, "provision", provision)
    session = _start(
        world,
        running,
        alice,
        repository="gitlab:group/sub/app",
        branch="t/44",
        cut_from=["family/7", "main"],
    )
    assert _until(lambda: bool(asked))
    (kw,) = asked
    assert kw["repository"] == "gitlab:group/sub/app"
    assert (kw["branch"], kw["cut_from"]) == ("t/44", ("family/7", "main"))
    stored = running.service.store.get_session(session.id)
    assert stored.cut_from == ("family/7", "main")
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)


def test_a_session_keeps_the_creation_time_of_its_sandbox(world, running):
    """What tells later whether a sandbox is still the one of the session or another one, made after it was lost."""
    alice = _owner(world)
    session = _start(world, running, alice)
    store = running.service.store
    assert _until(lambda: store.get_session(session.id).state is SessionState.IDLE)

    name = running.sandboxes.name_of(session.id)
    with world.h.as_(actor="api", on_behalf_of=alice):
        [sandbox] = [w for w in world.ce.list_environments() if w.name == name]
    assert sandbox.created_at is not None
    assert store.get_session(session.id).sandbox_created_at == sandbox.created_at
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)


def test_the_runner_s_checks_renew_the_sandboxes_git_credentials(
    world, running, monkeypatch
):
    renewed: list[str] = []
    monkeypatch.setattr(
        world.ce, "renew_git_credentials", lambda: renewed.append("x") or ["x"]
    )
    # The periodic check calls what this call runs now.
    assert running.service.runner.renew_git_credentials() == ["x"]
    assert renewed == ["x"]

    def broken() -> list[str]:
        raise RuntimeError("down")

    monkeypatch.setattr(world.ce, "renew_git_credentials", broken)
    assert running.sandboxes.renew_credentials() == []  # never raises


def test_a_repository_needs_sandboxes(tmp_path):
    service = build(tmp_path)
    service.start_runner("engine-1")
    try:
        with pytest.raises(InvalidContentError, match="no sandbox"):
            service.start(workspace_id="ws-1", profile_id="fake", repository="a/b")
    finally:
        service.stop_runner()


def test_the_sandbox_name_and_the_workdir(world):
    sandboxes = SessionSandboxesOpenShellAdapter(template="agents", name_prefix="t-")
    assert sandboxes.name_of("abc") == "t-abc"
    assert sandboxes.session_of("t-abc") == "abc"
    assert sandboxes.session_of("x-abc") is None
    session = _session(repository="org/proj")
    assert sandboxes.workdir(session) == "/sandbox/proj"
    assert sandboxes.workdir(_session(repository="gitlab:g/sub/app")) == "/sandbox/app"
    assert sandboxes.workdir(_session()) == "/sandbox"


def _session(**kw):
    from datetime import UTC, datetime

    from naas_abi_core.services.agent_session.AgentSessionPorts import Session

    now = datetime.now(UTC)
    return Session(
        id="s1",
        owner="alice",
        workspace_id="ws-1",
        profile_id="p",
        state=SessionState.STARTING,
        created_at=now,
        updated_at=now,
        last_activity_at=now,
        **kw,
    )


@pytest.fixture
def caplog_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    handler = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    yield lines
    logger.remove(handler)


# -- a person's files: fixed scripts, bytes on stdin only ------------------------------


class _RecordedProcess:
    """A sandbox process that records its stdin and ends with ``code``."""

    def __init__(self, code: int) -> None:
        self.code = code
        self.writes: list[bytes] = []
        self.stdin_closed = False
        self.killed = False
        self._items: list[Any] = []

    async def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))

    async def close_stdin(self) -> None:
        from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
            ProcessOutput,
        )

        self.stdin_closed = True
        self._items = [
            ProcessOutput("stderr", data=b"cat: oops"),
            ProcessOutput("exit", exit_code=self.code),
        ]

    async def read(self) -> Any:
        return self._items.pop(0) if self._items else None

    async def kill(self) -> None:
        self.killed = True


class _RecordingService:
    """``coding_environment`` with ``open_process`` only: each call's argv, env
    and working folder, and its process (exit codes in order, 0 after)."""

    def __init__(self, *codes: int) -> None:
        self.codes = list(codes)
        self.calls: list[dict[str, Any]] = []

    async def open_process(self, *, workspace_id, argv, env, workdir):
        process = _RecordedProcess(self.codes.pop(0) if self.codes else 0)
        self.calls.append(
            {
                "workspace": workspace_id,
                "argv": list(argv),
                "env": dict(env),
                "workdir": workdir,
                "process": process,
            }
        )
        return process


def _file_transport(
    *codes: int,
) -> tuple[AgentTransportOpenShellAdapter, _RecordingService]:
    service = _RecordingService(*codes)
    transport = AgentTransportOpenShellAdapter()
    transport.wire_services(_Services(service))
    return transport, service


_FILE_TARGET = FileTarget(
    owner="alice", session_id="s1", placement={PLACEMENT_ENVIRONMENT: "w.e"}
)


async def _chunks(*pieces: bytes):
    for piece in pieces:
        yield piece


def test_a_file_goes_on_stdin_of_fixed_scripts_with_its_paths_as_arguments():
    from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
        FILE_COMMIT_SCRIPT,
        FILE_WRITE_SCRIPT,
    )

    transport, service = _file_transport()
    data = secrets.token_bytes(1300 * 1024)
    name = "report-2026.pdf"
    path = asyncio.run(
        transport.put_file(
            _FILE_TARGET,
            name=name,
            chunks=_chunks(data[: 1200 * 1024], data[1200 * 1024 :]),
        )
    )
    assert path.startswith("/sandbox/.pastes/s1/") and path.endswith("/" + name)
    folder = path.removeprefix("/sandbox/").rsplit("/", 1)[0]
    write, commit = service.calls
    part = write["argv"][5]
    assert write["argv"] == ["sh", "-c", FILE_WRITE_SCRIPT, "sh", folder, part]
    assert part.startswith(".part-")
    assert commit["argv"] == [
        "sh",
        "-c",
        FILE_COMMIT_SCRIPT,
        "sh",
        folder,
        part,
        name,
        str(len(data)),
    ]
    # The scripts are fixed texts: no name and no byte of the file in them, in
    # an argument or in the environment.
    for call in service.calls:
        assert call["env"] == {} and call["workdir"] == "/sandbox"
        assert call["workspace"] == "w.e"
        assert not any(
            data[:32].hex() in arg or "report" in arg for arg in call["argv"][:3]
        )
    assert name not in FILE_WRITE_SCRIPT + FILE_COMMIT_SCRIPT
    process = write["process"]
    assert b"".join(process.writes) == data
    assert all(len(piece) <= 512 * 1024 for piece in process.writes)
    assert process.stdin_closed and process.killed


@pytest.mark.parametrize("failing", ["write", "commit"])
def test_a_script_that_fails_is_a_write_error_and_its_folder_goes(failing):
    from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
        FILE_REMOVE_SCRIPT,
    )
    from naas_abi_core.services.agent_session.AgentSessionPorts import FileWriteError

    codes = (1,) if failing == "write" else (0, 1)
    transport, service = _file_transport(*codes)
    with pytest.raises(FileWriteError) as refused:
        asyncio.run(
            transport.put_file(
                _FILE_TARGET, name="secret-plan.txt", chunks=_chunks(b"top secret")
            )
        )
    message = str(refused.value)
    assert "secret" not in message and "oops" not in message
    assert "exit 1" in message
    cleanup = service.calls[-1]["argv"]
    assert cleanup[:4] == ["sh", "-c", FILE_REMOVE_SCRIPT, "sh"]
    assert cleanup[4] == service.calls[0]["argv"][4]  # the file's own folder only


def test_remove_files_removes_the_paste_folder_of_the_session_only():
    from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
        FILE_REMOVE_SCRIPT,
    )

    transport, service = _file_transport()
    asyncio.run(transport.remove_files(FileTarget(owner="alice", session_id="s1")))
    assert service.calls == []  # no sandbox recorded: no file
    asyncio.run(transport.remove_files(_FILE_TARGET))
    assert service.calls[0]["argv"] == [
        "sh",
        "-c",
        FILE_REMOVE_SCRIPT,
        "sh",
        ".pastes/s1",
    ]
    assert transport.paste_folder(_FILE_TARGET) == "/sandbox/.pastes/s1"


class _StdinFails(_RecordedProcess):
    async def close_stdin(self) -> None:
        raise ConnectionError("gateway 10.0.0.7 reset the stream")


class _StdinFailingService(_RecordingService):
    """The ``n``-th process (from 0) fails when its stdin closes."""

    def __init__(self, failing: int) -> None:
        super().__init__()
        self.failing = failing

    async def open_process(self, *, workspace_id, argv, env, workdir):
        process = (
            _StdinFails if len(self.calls) == self.failing else _RecordedProcess
        )(0)
        self.calls.append({"argv": list(argv), "process": process})
        return process


@pytest.mark.parametrize("failing", [0, 1], ids=["write", "commit"])
def test_a_stream_that_breaks_at_the_end_of_stdin_is_a_write_error_by_its_type(failing):
    from naas_abi_core.services.agent_session.AgentSessionPorts import FileWriteError

    service = _StdinFailingService(failing)
    transport = AgentTransportOpenShellAdapter()
    transport.wire_services(_Services(service))
    with pytest.raises(FileWriteError) as refused:
        asyncio.run(
            transport.put_file(_FILE_TARGET, name="a.txt", chunks=_chunks(b"a"))
        )
    message = str(refused.value)
    assert "ConnectionError" in message and "10.0.0.7" not in message
    assert service.calls[-1]["process"].killed


# -- a file that ABI reads: a fixed script, the path as an argument ---------------------


class _ReadProcess(_RecordedProcess):
    """A read script's process: its stdout pieces, then its exit (or none)."""

    def __init__(self, stdout: list[bytes], code: int | None = 0) -> None:
        super().__init__(code or 0)
        from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
            ProcessOutput,
        )

        self._items = [ProcessOutput("stderr", data=b"realpath: secret-dir")]
        self._items += [ProcessOutput("stdout", data=piece) for piece in stdout]
        if code is not None:
            self._items.append(ProcessOutput("exit", exit_code=code))

    async def close_stdin(self) -> None:
        self.stdin_closed = True


class _ReadService(_RecordingService):
    def __init__(self, process: Any) -> None:
        super().__init__()
        self.process = process

    async def open_process(self, *, workspace_id, argv, env, workdir):
        if isinstance(self.process, Exception):
            raise self.process
        self.calls.append(
            {"workspace": workspace_id, "argv": list(argv), "env": dict(env)}
        )
        self.calls[-1]["workdir"] = workdir
        return self.process


def _read(process: Any, path: str = "/sandbox/work/a.txt", max_bytes: int = 100):
    service = _ReadService(process)
    transport = AgentTransportOpenShellAdapter()
    transport.wire_services(_Services(service))

    async def run() -> tuple[str, int, bytes]:
        async with transport.get_file(_FILE_TARGET, path, max_bytes=max_bytes) as file:
            return file.name, file.size, b"".join([c async for c in file.chunks])

    return asyncio.run(run()), service


def test_a_file_is_read_by_a_fixed_script_with_its_path_and_the_roots_as_arguments():
    from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
        FILE_READ_SCRIPT,
    )

    process = _ReadProcess([b"1", b"1\nhello", b" world"])
    got, service = _read(process)
    assert got == ("a.txt", 11, b"hello world")
    (call,) = service.calls
    assert call["argv"] == [
        "sh",
        "-c",
        FILE_READ_SCRIPT,
        "sh",
        "/sandbox/work/a.txt",
        "100",
        "/sandbox",
        "/tmp",  # nosec B108 - a root in the sandbox, as an argument
    ]
    assert call["env"] == {} and call["workdir"] == "/sandbox"
    assert process.stdin_closed and process.killed


def test_a_path_outside_sandbox_and_tmp_is_refused_before_any_script():
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        InvalidContentError,
    )

    service = _ReadService(_ReadProcess([]))
    transport = AgentTransportOpenShellAdapter()
    transport.wire_services(_Services(service))

    async def get(path: str) -> None:
        async with transport.get_file(_FILE_TARGET, path, max_bytes=10):
            pass

    for path in ("/etc/passwd", "/sandboxes/a.txt", "/tmp", "/sandbox", "a.txt"):  # nosec B108
        with pytest.raises(InvalidContentError) as refused:
            asyncio.run(get(path))
        if path not in ("/tmp", "/sandbox"):  # nosec B108 - the message names the roots
            assert path not in str(refused.value)
    assert service.calls == []
    with pytest.raises(InvalidContentError, match="under /sandbox and /tmp"):
        _read(_ReadProcess([]), "/etc/passwd")


@pytest.mark.parametrize(
    ("code", "error"),
    [
        (70, "InvalidContentError"),
        (71, "InvalidContentError"),
        (72, "InvalidContentError"),
        (73, "FileTooBigError"),
        (127, "FileReadError"),
    ],
)
def test_the_script_s_refusals_by_exit_code(code, error):
    from naas_abi_core.services.agent_session import AgentSessionPorts

    with pytest.raises(getattr(AgentSessionPorts, error)) as refused:
        _read(_ReadProcess([], code))
    assert "secret" not in str(refused.value)


@pytest.mark.parametrize(
    ("stdout", "code"),
    [
        ([b"11\nhello"], 0),  # cut before its size
        ([b"5\nhello and more"], 0),  # more than its size
        ([b"5\nhello"], 1),  # all its bytes, then a failure
        ([b"5\nhello"], None),  # a stream lost with no exit
        ([b"five\nhello"], 0),  # no size
        ([b"1" * 40], 0),  # no line break in the size's room
        ([b"500\n"], 0),  # a size over the most bytes
    ],
)
def test_a_read_that_does_not_give_the_whole_file_is_a_read_error(stdout, code):
    from naas_abi_core.services.agent_session.AgentSessionPorts import FileReadError

    with pytest.raises(FileReadError):
        _read(_ReadProcess(stdout, code))


def test_a_script_that_does_not_start_is_a_read_error_by_its_type():
    from naas_abi_core.services.agent_session.AgentSessionPorts import FileReadError

    with pytest.raises(FileReadError) as refused:
        _read(ConnectionError("gateway 10.0.0.7 refused"))
    message = str(refused.value)
    assert "ConnectionError" in message and "10.0.0.7" not in message


def test_the_read_script_follows_its_rules_in_a_shell(tmp_path):
    """The script itself, in a local ``sh``, with two folders of the test as
    its roots: the checks that the fake gateway runs as well."""
    import subprocess

    from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
        FILE_READ_SCRIPT,
    )

    home, temp, other = (tmp_path / n for n in ("home", "temp", "other"))
    for folder in (home, temp, other):
        folder.mkdir()
    (home / "a.txt").write_bytes(b"hello")
    (temp / "b.bin").write_bytes(b"\x00\x01")
    (other / "c.txt").write_bytes(b"not here")
    (home / "in").symlink_to(home / "a.txt")
    (home / "out").symlink_to(other / "c.txt")
    (home / "loop").symlink_to(home / "loop")

    def run(path: str, max_bytes: int = 10) -> tuple[int, bytes]:
        done = subprocess.run(
            ["sh", "-c", FILE_READ_SCRIPT, "sh", path, str(max_bytes)]
            + [str(home), str(temp)],
            capture_output=True,
            check=False,
            timeout=30,
        )
        return done.returncode, done.stdout

    assert run(f"{home}/a.txt") == (0, b"5\nhello")
    assert run(f"{temp}/b.bin") == (0, b"2\n\x00\x01")
    assert run(f"{home}/in") == (0, b"5\nhello")
    assert run(f"{home}/a.txt", 5) == (0, b"5\nhello")
    assert run(f"{home}/a.txt", 4) == (73, b"")
    assert run(f"{other}/c.txt") == (70, b"")
    assert run(f"{home}/out") == (70, b"")
    assert run(str(home)) == (70, b"")
    assert run(f"{home}/") == (70, b"")
    assert run(f"{home}/missing") == (71, b"")
    assert run(f"{home}/loop") == (71, b"")
    (home / "folder").mkdir()
    assert run(f"{home}/folder") == (72, b"")
    os.mkfifo(home / "fifo")
    assert run(f"{home}/fifo") == (72, b"")


# -- no secret to an enrolled machine ---------------------------------------------------


class _GrantRecorder:
    """``coding_environment`` that records every credential call."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            return []

        return record


def test_no_secret_grant_and_no_key_for_a_session_on_a_machine():
    from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
        CredentialDeliveryInMemoryAdapter,
        CredentialDeliveryLocalAdapter,
    )
    from naas_abi_core.services.agent_session.AgentSessionPorts import Profile
    from naas_abi_core.services.agent_session.ProfilePorts import SecretToMachineError

    service = _GrantRecorder()
    credentials = CredentialDeliveryOpenShellAdapter()
    credentials.wire_services(_Services(service))
    profile = Profile(
        id="p",
        command="agent",
        secrets=(("ANTHROPIC_API_KEY", "abi-claude-code", "ORGANISATION_KEY"),),
    )
    # A session on a machine, even one with a sandbox id recorded on it.
    session = _session(machine_id="m-1", environment_id="w.e")
    for call in (
        lambda c: c.launch(session, profile),
        lambda c: c.mcp_headers(session, "abi_sk_session-key"),
        lambda c: c.rotate(session, "abi_sk_session-key"),
    ):
        with pytest.raises(SecretToMachineError, match="enrolled machine"):
            call(credentials)
        for other in (
            CredentialDeliveryInMemoryAdapter(),
            CredentialDeliveryLocalAdapter(single_user_development=True),
        ):
            with pytest.raises(SecretToMachineError):
                call(other)
    assert service.calls == []  # no grant_secret, no grant_credential, nothing
    # A session on ABI gets its grant.
    hosted = _session(environment_id="w.e")
    assert credentials.launch(hosted, profile) == {}
    assert service.calls == ["credential_grants", "grant_secret"]


def test_a_secret_that_cannot_be_granted_is_named_as_not_available():
    from naas_abi_core.services.agent_session.AgentSessionPorts import Profile
    from naas_abi_core.services.agent_session.ProfilePorts import (
        SecretNotAvailableError,
    )

    class Refusing(_GrantRecorder):
        def grant_secret(self, **options: Any) -> Any:
            raise SecretNotGivenError(f"Secret {options['key']} is not available")

    credentials = CredentialDeliveryOpenShellAdapter()
    credentials.wire_services(_Services(Refusing()))
    profile = Profile(
        id="p", command="agent", secrets=(("MODEL_KEY", "a-type", "ORGANISATION_KEY"),)
    )
    with pytest.raises(SecretNotAvailableError, match="ORGANISATION_KEY") as refused:
        credentials.launch(_session(environment_id="w.e"), profile)
    assert refused.value.key == "ORGANISATION_KEY"
