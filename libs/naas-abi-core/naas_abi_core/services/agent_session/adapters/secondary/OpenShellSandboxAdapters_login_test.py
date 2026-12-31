"""A session on its owner's own login, in an OpenShell sandbox, with the fake
gateway: the sandbox holds the login's provider and no organisation key; the
provider goes at the close and at the login's removal; ``grant_login`` gives a
login only to a sandbox of its owner. The tokens are made at run time."""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from naas_abi_sdk.openshell.fake_gateway import fake_gateway

from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
    LoginStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
    LoginUsageReaderStaticAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
    AgentTransportOpenShellAdapter,
    CredentialDeliveryOpenShellAdapter,
    SessionSandboxesOpenShellAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters_test import (
    AGENT,
    KEY,
    LOST_RIGHTS,
    REVOKE_FAILED,
    MemorySecrets,
    World,
    _adapter,
    _EngineServices,
    _grants,
    _owner,
    _said,
    _split,
    caplog_lines,  # noqa: F401 - a fixture
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import SessionState
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
    ORGANISATION,
)
from naas_abi_core.services.agent_session.ProfilePorts import LoginSource, SecretSlot
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.login_support import fake_token
from naas_abi_core.services.agent_session.tests.support import (
    build,
    program_of,
    spec_of,
    wait_for,
    wait_state,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    AccessDeniedError,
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

KEY_PROVIDER = "abi-claude-code"
LOGIN_PROVIDER = "abi-claude-code-subscription"
LOGIN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"


def _catalog() -> ProfileCatalog:
    slot = SecretSlot(
        name="model_key",
        env="ANTHROPIC_API_KEY",
        provider=KEY_PROVIDER,
        logins=(LoginSource(CLAUDE_CODE_TOKEN, LOGIN_ENV, LOGIN_PROVIDER),),
    )
    return ProfileCatalog(
        programs=[program_of(AGENT, secrets=(slot,))],
        builtins=[(AGENT.id, spec_of(AGENT, secrets={"model_key": KEY}))],
    )


@pytest.fixture
def world() -> Iterator[World]:
    """``OpenShellSandboxAdapters_test``'s world: the fake gateway, a real IAM,
    the coding environment service and the organisation's key."""
    with fake_gateway() as (address, state):
        iam = contract_iam()
        iam._register_catalog(NEXUS)
        memory = MemorySecrets()
        value = "fake-model-key-" + secrets.token_hex(8)  # made at run time
        memory.values[KEY] = value
        secret = wire(Secret([memory]), iam)
        ce = wire(CodingEnvironmentService(_adapter(address)), iam, secret=secret)
        yield World(ce, IAMHarness(iam), state, memory, value)


@dataclass
class Running:
    service: Any
    clock: FakeClock


@pytest.fixture
def running(world: World, tmp_path: Path) -> Iterator[Running]:
    clock = FakeClock()
    service = build(
        tmp_path,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=0),
        transport=AgentTransportOpenShellAdapter(),
        profiles=_catalog(),
        credentials=CredentialDeliveryOpenShellAdapter(),
        sandboxes=SessionSandboxesOpenShellAdapter(
            template="agents", name_prefix="agent-", ready_timeout_seconds=5
        ),
        clock=clock,
        login_store=LoginStoreInMemoryAdapter(),
        login_sealer=LoginSealerAesGcmAdapter(SealingKeyInMemory()),
        login_usage=LoginUsageReaderStaticAdapter(clock=clock.now),
    )
    service.set_services(cast(Any, _EngineServices(world.ce)))
    service.start_runner("engine-1")
    yield Running(service, clock)
    service.stop_runner()


def _add(world: World, running: Running, user, token: str, name: str = "Mine"):
    with world.h.as_(actor="api", on_behalf_of=user):
        return running.service.logins.add_login(
            CLAUDE_CODE_TOKEN, name, token, acknowledged=ACKNOWLEDGEMENT_VERSION
        )


def _start(world: World, running: Running, user, **kw):
    with world.h.as_(actor="api", on_behalf_of=user):
        return running.service.start(workspace_id="ws-1", profile_id=AGENT.id, **kw)


def _providers(world: World, environment_id: str, kind: str) -> list[dict[str, str]]:
    workspace, _sandbox = _split(environment_id)
    return [
        dict(p.credentials)
        for (ws, _name), p in world.state.providers.items()
        if ws == workspace and p.type == kind
    ]


def test_a_session_on_a_login_holds_its_provider_and_no_key(world, running):
    alice = _owner(world)
    token = fake_token("s")
    login = _add(world, running, alice, token)
    session = _start(world, running, alice, credential=login.id)
    wait_state(running.service, session.id, "idle")
    stored = running.service.store.get_session(session.id)
    assert stored.credential == login.id
    environment = stored.environment_id
    assert _providers(world, environment, LOGIN_PROVIDER) == [{LOGIN_ENV: token}]
    assert _providers(world, environment, KEY_PROVIDER) == []
    with world.h.as_(actor="api", on_behalf_of=alice):
        said = _said(running.service, session.id, "env")
    assert LOGIN_ENV in said["env"]
    assert "ANTHROPIC_API_KEY" not in said["env"]
    texts = json.dumps([e.data for e in running.service.store.read_events(session.id)])
    assert (token in texts) is False
    # The close deletes the login's provider.
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.close(session.id)
    assert _providers(world, environment, LOGIN_PROVIDER) == []


def test_a_resume_on_a_login_takes_the_key_away_first(world, running):
    alice = _owner(world)
    login = _add(world, running, alice, fake_token("t"))
    session = _start(world, running, alice, credential=ORGANISATION)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    assert _providers(world, environment, KEY_PROVIDER) == [
        {"ANTHROPIC_API_KEY": world.value}
    ]
    running.clock.advance(1)
    running.service.runner.check_idle()
    wait_state(running.service, session.id, "stopped")
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.resume(session.id, credential=login.id)
    wait_state(running.service, session.id, "idle")
    assert _providers(world, environment, KEY_PROVIDER) == []
    assert len(_providers(world, environment, LOGIN_PROVIDER)) == 1


@pytest.mark.parametrize(
    ("then", "grant_fails"),
    [
        ("another login", False),
        ("the same login, replaced", False),
        ("the same login, replaced", True),
    ],
)
def test_a_login_grant_a_failed_revoke_left_goes_before_the_next_login(
    world, running, monkeypatch, then, grant_fails
):
    """A stopped sandbox that still holds a login's grant (its revoke failed)
    gets only the new login's grant at the resume: never two providers for
    one variable. The old grant goes first, so the old token is not in the
    sandbox even when the new grant fails."""
    alice = _owner(world)
    first = fake_token("a")
    login = _add(world, running, alice, first)
    session = _start(world, running, alice, credential=login.id)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    monkeypatch.setattr(running.service.credentials, "revoke", lambda session: None)
    if then == "another login":
        running.clock.advance(1)
        running.service.runner.check_idle()
        wait_state(running.service, session.id, "stopped")
        new = fake_token("b")
        chosen = _add(world, running, alice, new, name="Second").id
    else:
        new = fake_token("c")
        with world.h.as_(actor="api", on_behalf_of=alice):
            running.service.logins.replace_token(login.id, new)
        wait_state(running.service, session.id, "stopped")
        chosen = login.id
    # The failed revoke left the first token in the sandbox.
    assert _providers(world, environment, LOGIN_PROVIDER) == [{LOGIN_ENV: first}]
    if grant_fails:

        def failing(**kwargs: Any):
            raise RuntimeError("the gateway said no")

        monkeypatch.setattr(world.ce._adapter, "grant_credential", failing)
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.resume(session.id, credential=chosen)
    if grant_fails:
        wait_for(
            lambda: any(
                e.data.get("code") == "resume_failed"
                for e in running.service.store.read_events(session.id)
            ),
            what="the resume's error",
        )
        assert _providers(world, environment, LOGIN_PROVIDER) == []
    else:
        wait_state(running.service, session.id, "idle")
        assert _providers(world, environment, LOGIN_PROVIDER) == [{LOGIN_ENV: new}]
    assert _providers(world, environment, KEY_PROVIDER) == []


@pytest.mark.parametrize(("lost", "refusal"), LOST_RIGHTS)
def test_the_login_of_an_owner_who_lost_the_right_leaves_the_sandbox_at_the_stop(
    world,
    running,
    caplog_lines,  # noqa: F811 - the fixture
    lost,
    refusal,
):
    alice = _owner(world)
    token = fake_token("l")
    login = _add(world, running, alice, token)
    session = _start(world, running, alice, credential=login.id)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    assert _providers(world, environment, LOGIN_PROVIDER) == [{LOGIN_ENV: token}]
    world.h.grant(alice.id, statement("Deny", lost, ["*"]))
    with world.h.as_(actor="engine", on_behalf_of=alice), pytest.raises(refusal):
        world.ce.credential_grants(workspace_id=environment)
    running.clock.advance(1)
    running.service.runner.check_idle()
    wait_state(running.service, session.id, "stopped")
    assert _split(environment) in world.state.sandboxes
    assert _grants(world, environment) == []
    assert not any(REVOKE_FAILED in line for line in caplog_lines)
    assert any(token in line for line in caplog_lines) is False


def test_a_removed_login_deletes_its_provider_and_stops_the_session(world, running):
    alice = _owner(world)
    login = _add(world, running, alice, fake_token("u"))
    session = _start(world, running, alice, credential=login.id)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    with world.h.as_(actor="api", on_behalf_of=alice):
        running.service.logins.remove_login(login.id)
    wait_for(
        lambda: (
            running.service.store.get_session(session.id).state == SessionState.STOPPED
        ),
        what="stopped",
    )
    assert _providers(world, environment, LOGIN_PROVIDER) == []


def test_grant_login_gives_a_login_only_to_a_sandbox_of_its_owner(world, running):
    alice, bob = _owner(world), _owner(world, "bob")
    session = _start(world, running, alice, credential=ORGANISATION)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    value = fake_token("w")

    class Token:
        def reveal(self) -> str:
            return value

    with (
        world.h.as_(actor="api", on_behalf_of=alice),
        pytest.raises(AccessDeniedError) as refused,
    ):
        world.ce.grant_login(
            workspace_id=environment,
            login_owner=bob.id,
            profile=LOGIN_PROVIDER,
            env_var=LOGIN_ENV,
            token=Token(),
            label="login/bobs",
        )
    assert (value in str(refused.value)) is False
    assert _providers(world, environment, LOGIN_PROVIDER) == []
    # Bob cannot give his login to Alice's sandbox either: he does not see it.
    with (
        world.h.as_(actor="api", on_behalf_of=bob),
        pytest.raises((WorkspaceNotFoundError, PermissionDeniedError)) as denied,
    ):
        world.ce.grant_login(
            workspace_id=environment,
            login_owner=bob.id,
            profile=LOGIN_PROVIDER,
            env_var=LOGIN_ENV,
            token=Token(),
            label="login/bobs",
        )
    assert (value in str(denied.value)) is False
    assert _providers(world, environment, LOGIN_PROVIDER) == []
    # Its owner's: granted, and the value is not returned.
    with world.h.as_(actor="api", on_behalf_of=alice):
        grant = world.ce.grant_login(
            workspace_id=environment,
            login_owner=alice.id,
            profile=LOGIN_PROVIDER,
            env_var=LOGIN_ENV,
            token=Token(),
            label="login/alices",
        )
    assert (value in repr(grant)) is False
    assert _providers(world, environment, LOGIN_PROVIDER) == [{LOGIN_ENV: value}]


def test_an_error_of_a_login_grant_never_holds_the_value(world, running, monkeypatch):
    alice = _owner(world)
    session = _start(world, running, alice, credential=ORGANISATION)
    wait_state(running.service, session.id, "idle")
    environment = running.service.store.get_session(session.id).environment_id
    value = fake_token("e")

    other = "sk-ant-" + "other-" + "1" * 8  # made at run time

    def failing(**kwargs: Any):
        raise RuntimeError(f"gateway said no to {kwargs['value']} and {other}")

    monkeypatch.setattr(world.ce._adapter, "grant_credential", failing)

    class Token:
        def reveal(self) -> str:
            return value

    with (
        world.h.as_(actor="api", on_behalf_of=alice),
        pytest.raises(Exception) as failed,
    ):
        world.ce.grant_login(
            workspace_id=environment,
            login_owner=alice.id,
            profile=LOGIN_PROVIDER,
            env_var=LOGIN_ENV,
            token=Token(),
            label="login/alices",
        )
    text = str(failed.value)
    assert (value in text) is False
    assert ("sk-ant-" in text) is False
    # Not chained: the original error (with the value) is not shown with it.
    assert failed.value.__suppress_context__ is True


def test_a_launch_records_only_a_key_its_owner_may_use_before_it_grants_it(
    world, running
):
    """The sandbox's delivery checks ``secret:Use`` for the session's owner
    before the launch records a key: a key its owner may use is recorded (the
    secret scan of the work checks it); one they may not use is never recorded,
    and its start is refused with nothing granted."""
    alice = _owner(world)
    session = _start(world, running, alice, credential=ORGANISATION)
    wait_state(running.service, session.id, "idle")
    stored = running.service.store.get_session(session.id)
    assert stored.keys_given == (KEY,)

    bob = world.h.user("bob")  # may make sandboxes, may not use the key
    world.h.grant(
        bob.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{bob.id}/*"),
        ),
    )
    granted = dict(world.state.providers)  # alice's grant
    refused = _start(world, running, bob, credential=ORGANISATION)
    wait_state(running.service, refused.id, "failed")
    assert running.service.store.get_session(refused.id).keys_given == ()
    assert world.state.providers == granted  # nothing granted for bob
