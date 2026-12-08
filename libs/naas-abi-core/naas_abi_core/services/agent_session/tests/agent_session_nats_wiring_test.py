"""Agent sessions in an OpenShell sandbox in NATS mode.

The engine wires its services as ``Engine.load`` does with a ``nats:`` block:
``EngineNATSDependencies.build`` makes the dependency container, then each
owner gets it at ``set_services``. ``agent_session`` must get the engine's own
coding environment there, not its NATS client: the sandbox calls it needs
(a purpose at provision, ``open_process``, ``sandbox_policy_writer``) are in
process only. Then a session starts in its own sandbox, the sandbox policy
writer has a backend, and the engine hosts ``sandbox_policy_reconcile``.

The container holds owners only here (IAM, the coding environment, the agent
sessions), so no NATS client is made and no broker is needed.
"""

from __future__ import annotations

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
from naas_abi_core.services.agent_session.AgentSessionPorts import Profile
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.tests.support import (
    build,
    catalog,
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
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement

FAKE_AGENT = (
    "-m",
    "naas_abi_core.services.agent_session.testing.fake_acp_agent",
    "--state-dir",
    "state",
)
# No secret slot and no tool: the start grants nothing, so the container
# needs no secret service.
AGENT = Profile(
    id="sandboxed",
    command=sys.executable,
    args=FAKE_AGENT,
    name="Sandboxed",
)
RECONCILE_SECONDS = 300


@dataclass
class Engine:
    iam: IAMService
    h: IAMHarness
    state: FakeState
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
        ce = CodingEnvironmentService(_adapter(address))
        writer = SandboxPolicyWriterCodingEnvironmentAdapter()
        service = _agent_sessions(tmp_path, writer)
        wiring, dependencies = _nats_wiring(
            IEngine.Services(iam=iam, coding_environment=ce, agent_session=service)
        )
        try:
            yield Engine(
                iam, IAMHarness(iam), state, ce, service, writer, wiring, dependencies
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


def test_a_session_starts_in_its_own_sandbox(engine: Engine):
    alice = engine.h.user("alice")
    engine.h.grant(
        alice.id,
        statement(
            "Allow",
            ["agent_session:*"],
            [
                *anywhere(f"agent_session:session/{alice.id}/*"),
                *anywhere("agent_session:profile/*"),
            ],
        ),
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{alice.id}/*"),
        ),
    )
    engine.service.start_runner("engine-1")
    with engine.h.as_(actor="api", on_behalf_of=alice):
        session = engine.service.start(workspace_id="ws-1", profile_id="sandboxed")
    wait_state(engine.service, session.id, "idle")
    stored = engine.service.store.get_session(session.id)
    assert stored.environment_id
    workspace, sandbox = stored.environment_id.split(".")
    assert (workspace, sandbox) in engine.state.sandboxes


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
