"""Agent sessions in an OpenShell sandbox in NATS mode.

The engine wires its services as ``Engine.load`` does with a ``nats:`` block:
``EngineNATSDependencies.build`` makes the dependency container, then each
owner gets it at ``set_services``. ``agent_session`` must get the engine's own
coding environment there, not its NATS client: the sandbox calls it needs
(a purpose at provision, ``open_process``, ``sandbox_policy_writer``) are in
process only. Then a session starts in its own sandbox, the sandbox policy
writer has a backend, and the engine hosts ``sandbox_policy_reconcile``.

The profile's key is a secret of this engine. The container reads secrets
through a NATS client of the engine's own endpoint, but ``Secret.use`` (the
key given to the sandbox) runs on the engine's own service: the session's
owner needs ``secret:Use`` on the key, never ``secret:Get``.

The container holds owners only here, but the secret service's NATS client,
which these tests never call: no broker is needed.
"""

from __future__ import annotations

import secrets
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway

from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.Engine_job_owners_test import bare_engine
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
    AgentTransportOpenShellAdapter,
    CredentialDeliveryOpenShellAdapter,
    SessionSandboxesOpenShellAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterCodingEnvironmentAdapter import (
    SandboxPolicyWriterCodingEnvironmentAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionJobs import (
    AGENT_SESSION_JOBS_OWNER,
    RECONCILE_JOB,
    AgentSessionJobs,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind, Profile
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.tests.support import (
    build,
    catalog,
    of_kind,
    wait_state,
)
from naas_abi_core.services.coding_environment.adapters.secondary.CodingEnvironmentSecondaryAdapterNATSClient import (
    CodingEnvironmentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.coding_environment.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    _adapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.secret.adaptors.secondary.SecretSecondaryAdapterNATSClient import (
    SecretSecondaryAdapterNATSClient,
)
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets

FAKE_AGENT = (
    "-m",
    "naas_abi_core.services.agent_session.testing.fake_acp_agent",
    "--state-dir",
    "state",
)
KEY = "ORG_MODEL_API_KEY"
# One secret slot (the organisation's model key) and no tool: no MCP key.
AGENT = Profile(
    id="sandboxed",
    command=sys.executable,
    args=FAKE_AGENT,
    name="Sandboxed",
    secrets=(("ANTHROPIC_API_KEY", "abi-claude-code", KEY),),
)
RECONCILE_SECONDS = 300


@dataclass
class Engine:
    iam: IAMService
    h: IAMHarness
    state: FakeState
    secret: Secret
    value: str
    ce: CodingEnvironmentService
    service: AgentSessionService
    writer: SandboxPolicyWriterCodingEnvironmentAdapter
    wiring: EngineNATSDependencies
    dependencies: IEngine.Services


def _agent_sessions(tmp_path: Path, writer: Any) -> AgentSessionService:
    service = build(
        tmp_path,
        settings=RunnerSettings(idle_check_seconds=0),
        transport=AgentTransportOpenShellAdapter(),
        credentials=CredentialDeliveryOpenShellAdapter(),
        profiles=catalog(AGENT),
        sandboxes=SessionSandboxesOpenShellAdapter(
            template="agents", name_prefix="agent-", ready_timeout_seconds=5
        ),
        sandbox_policy_writer=writer,
    )
    service.sandbox_policy_reconcile_seconds = RECONCILE_SECONDS
    return service


def _nats_wiring(owners: IEngine.Services) -> tuple[EngineNATSDependencies, Any]:
    """As ``Engine.load`` wires the owners with a ``nats:`` block."""
    wiring = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    dependencies = wiring.build(owners)
    owners.wire_services(dependencies)
    return wiring, dependencies


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    with fake_gateway() as (address, state):
        iam = contract_iam()
        iam._register_catalog(NEXUS)
        memory = MemorySecrets()
        # Made at run time: no token-like value in the source.
        value = "fake-model-key-" + secrets.token_hex(8)
        memory.values[KEY] = value
        secret = Secret([memory])
        ce = CodingEnvironmentService(_adapter(address))
        writer = SandboxPolicyWriterCodingEnvironmentAdapter()
        service = _agent_sessions(tmp_path, writer)
        wiring, dependencies = _nats_wiring(
            IEngine.Services(
                iam=iam, secret=secret, coding_environment=ce, agent_session=service
            )
        )
        try:
            yield Engine(
                iam,
                IAMHarness(iam),
                state,
                secret,
                value,
                ce,
                service,
                writer,
                wiring,
                dependencies,
            )
        finally:
            service.stop_runner()
            wiring.close()


def test_agent_session_gets_the_engines_own_sandboxes(engine: Engine):
    assert engine.dependencies.coding_environment is engine.ce
    assert engine.service.services.coding_environment is engine.ce
    sandboxes = engine.service.sandboxes
    assert isinstance(sandboxes, SessionSandboxesOpenShellAdapter)
    assert sandboxes.service is engine.ce


def _person(engine: Engine, name: str, *, use: bool):
    """A workspace admin's rights on sessions and sandboxes, and ``secret:Use``
    on the key when ``use``. Never ``secret:Get``."""
    person = engine.h.user(name)
    statements = [
        statement(
            "Allow",
            ["agent_session:*"],
            [
                *anywhere(f"agent_session:session/{person.id}/*"),
                *anywhere("agent_session:profile/*"),
            ],
        ),
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{person.id}/*"),
        ),
    ]
    if use:
        statements.append(
            statement("Allow", ["secret:Use"], [f"abi:secret:secret/{KEY}"])
        )
    engine.h.grant(person.id, *statements)
    return person


def _start(engine: Engine, person):
    engine.service.start_runner("engine-1")
    with engine.h.as_(actor="api", on_behalf_of=person):
        return engine.service.start(workspace_id="ws-1", profile_id="sandboxed")


def _model_keys(engine: Engine, workspace: str) -> list[dict[str, str]]:
    return [
        dict(p.credentials)
        for (ws, _name), p in engine.state.providers.items()
        if ws == workspace and p.type == "abi-claude-code"
    ]


def test_a_session_starts_in_its_own_sandbox_with_use_on_the_key(engine: Engine):
    alice = _person(engine, "alice", use=True)
    session = _start(engine, alice)
    wait_state(engine.service, session.id, "idle")
    stored = engine.service.store.get_session(session.id)
    assert stored.environment_id
    workspace, sandbox = stored.environment_id.split(".")
    assert (workspace, sandbox) in engine.state.sandboxes
    # The key went to this sandbox only, as the program slot's provider type.
    assert _model_keys(engine, workspace) == [{"ANTHROPIC_API_KEY": engine.value}]
    # No value in an event.
    events = [e.data for e in engine.service.store.read_events(session.id)]
    assert engine.value not in repr(events)


def test_without_use_on_the_key_the_start_is_refused(engine: Engine):
    bob = _person(engine, "bob", use=False)
    session = _start(engine, bob)
    wait_state(engine.service, session.id, "failed")
    error = of_kind(engine.service, session.id, EventKind.ERROR)[-1]
    assert error.data["code"] == "start_failed"
    assert not engine.state.sandboxes
    assert engine.value not in repr(error.data)


def test_the_container_gives_the_key_in_this_engine_and_nobody_needs_get(
    engine: Engine,
):
    """``use`` of the container runs on the engine's own service: no NATS call
    (no broker here), ``Use`` checked for the person. The person may not read
    the key."""
    container = engine.dependencies.secret
    assert isinstance(container.adapters[0], SecretSecondaryAdapterNATSClient)
    alice = _person(engine, "alice", use=True)
    bob = _person(engine, "bob", use=False)
    with engine.h.as_(actor="api", on_behalf_of=alice):
        assert container.use(KEY) == engine.value
    with engine.h.as_(alice), pytest.raises(PermissionDeniedError):
        engine.secret.get(KEY)
    with engine.h.as_(actor="api", on_behalf_of=bob):
        assert container.use(KEY) is None


def test_the_sandbox_policy_writer_has_a_backend(engine: Engine):
    assert engine.writer.wired
    assert engine.service.sandbox_policy_reconcile_interval() == RECONCILE_SECONDS


def test_the_engine_hosts_the_sandbox_policy_reconcile(engine: Engine):
    owners = bare_engine(object(), engine.service).job_owners()
    jobs = owners[AGENT_SESSION_JOBS_OWNER]
    assert isinstance(jobs, AgentSessionJobs)
    assert jobs.service is engine.service
    assert [job.name for job in jobs.jobs] == [RECONCILE_JOB]


def test_a_backend_with_no_sandboxes_keeps_the_nats_client(tmp_path: Path):
    """Coder, a local folder, a test double: no in-process sandbox calls, so the
    container keeps the NATS client, and the writer has no backend."""
    owner = CodingEnvironmentService(InMemoryAdapter())
    writer = SandboxPolicyWriterCodingEnvironmentAdapter()
    service = _agent_sessions(tmp_path, writer)
    wiring, dependencies = _nats_wiring(
        IEngine.Services(coding_environment=owner, agent_session=service)
    )
    try:
        assert dependencies.coding_environment is not owner
        assert isinstance(
            dependencies.coding_environment.adapter,
            CodingEnvironmentSecondaryAdapterNATSClient,
        )
        assert not writer.wired
        assert service.sandbox_policy_reconcile_interval() is None
        owners = bare_engine(object(), service).job_owners()
        assert AGENT_SESSION_JOBS_OWNER not in owners
    finally:
        wiring.close()
