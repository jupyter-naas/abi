"""Enrolled machines over NATS: the authorization contract of a machine's read
and removal, and the enrolment, visibility and heartbeats through the
primary and its client. Needs ``nats-server`` on ``PATH``."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import ClassVar

import nats
import pytest
from naas_abi_proto.node import contract
from naas_abi_proto.node.v1 import node_pb2

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.primary.agent_session__primary_adapter__NATS import (
    AgentSessionPrimaryAdapterNATS,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    EnrolRefusedError,
    Machine,
    MachineNotFoundError,
    MachineState,
)
from naas_abi_core.services.agent_session.tests.machine_support import (
    FACTS,
    as_user,
    machine_world,
)
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import build, wait_for
from naas_abi_core.services.iam.IAMPorts import KeyRefusedError, PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    AuthorizationContract,
    nats_server,
    wire,
)

T0 = datetime(2026, 12, 2, tzinfo=UTC)


class MachineContract(AuthorizationContract):
    NOT_FOUND: ClassVar[tuple[type[BaseException], ...]] = (MachineNotFoundError,)

    @pytest.fixture
    def owner(self, contract_iam, tmp_path):
        return wire(build(tmp_path), contract_iam)

    def primary(self, owner):
        return AgentSessionPrimaryAdapterNATS(owner, JWT_SECRET)

    def facade(self, nats_url, identity):
        return AgentSessionSecondaryAdapterNATSClient(
            nats_url, TEST_TOKENS.source(identity)
        )

    def close_facade(self, facade):
        facade.close_connection()

    def prepare(self, owner):
        """An active machine of ``engine``, written directly (no enrolment)."""
        self.machine = owner.machines.store.create_machine(
            Machine(
                id="m-1",
                owner="engine",
                name="Build box",
                account_id="sa_unknown",
                account_name="machine/build-box-abc123",
                subject_token="TOKEN1",
                os="linux",
                arch="x86_64",
                node_version="1.0.0",
                created_at=T0,
            )
        ).id

    def resource(self, owner):
        return f"abi:agent_session:machine/engine/{self.machine}"


class TestGetMachine(MachineContract):
    ACTION = "agent_session:GetMachine"

    def call(self, service):
        return service.machines.get(self.machine)


class TestRemoveMachine(MachineContract):
    ACTION = "agent_session:RemoveMachine"

    def call(self, service):
        return service.machines.remove(self.machine)


# -- the operations over NATS -------------------------------------------------------


@pytest.fixture
def remote(tmp_path):
    with nats_server() as url:
        world = machine_world(tmp_path)
        served = Served(world.service, url)
        try:
            yield world, served, url
        finally:
            served.stop()


def _enrol_over_nats(world, served):
    client = served.client("api")
    with as_user(world.alice):
        code = client.machines.create_enrol_code()
    with as_service_account("api"):
        return client, client.machines.enrol(code.code, **FACTS)


def test_a_code_and_an_enrolment_over_nats(remote):
    world, served, _ = remote
    client, enrolment = _enrol_over_nats(world, served)
    machine = enrolment.machine
    assert enrolment.key.startswith("abi_sk_")
    assert machine.owner == world.alice.id
    assert machine.subject_prefix == contract.prefix(machine.subject_token)
    principal, _ = world.iam.authenticate_key(enrolment.key)
    assert principal.id == machine.account_id
    assert principal.owner_id == world.alice.id
    with as_user(world.alice):
        assert client.machines.get(machine.id).account_name == machine.account_name
        assert [m.id for m in client.machines.list().items] == [machine.id]


def test_a_refused_code_over_nats_gets_the_same_answer(remote):
    world, served, _ = remote
    client, _ = _enrol_over_nats(world, served)
    with as_user(world.alice):
        used = client.machines.create_enrol_code().code
    with as_service_account("api"):
        client.machines.enrol(used, **FACTS)
        answers = []
        for code in (used, "ACDE-ACDE", "garbage"):
            with pytest.raises(EnrolRefusedError) as refused:
                client.machines.enrol(code, **FACTS)
            answers.append(str(refused.value))
    assert answers == [EnrolRefusedError.MESSAGE] * 3


def test_a_module_cannot_enrol_over_nats(remote):
    world, served, _ = remote
    world.h.service_account("module/default/people")
    module = served.client("module/default/people")
    api = served.client("api")
    with as_user(world.alice):
        code = api.machines.create_enrol_code().code
    with (
        as_service_account("module/default/people"),
        pytest.raises((PermissionDeniedError, MachineNotFoundError)),
    ):
        module.machines.enrol(code, **FACTS)


def test_another_user_gets_not_found_over_nats_and_the_admin_lists_all(remote):
    world, served, _ = remote
    client, enrolment = _enrol_over_nats(world, served)
    machine = enrolment.machine
    with as_user(world.bob):
        with pytest.raises(MachineNotFoundError):
            client.machines.get(machine.id)
        with pytest.raises(MachineNotFoundError):
            client.machines.remove(machine.id)
        assert client.machines.list().items == []
        assert client.machines.list_all().items == []
    with as_user(world.admin):
        assert [m.id for m in client.machines.list_all().items] == [machine.id]
    with as_user(world.alice):
        removed = client.machines.remove(machine.id)
    assert removed.state == MachineState.REMOVED
    with pytest.raises(KeyRefusedError):
        world.iam.authenticate_key(enrolment.key)


def test_a_heartbeat_on_the_nodes_subtree_makes_its_machine_online(remote):
    world, served, url = remote
    client, enrolment = _enrol_over_nats(world, served)
    machine = enrolment.machine
    heartbeat = node_pb2.Heartbeat(
        facts=node_pb2.NodeFacts(
            os="darwin",
            arch="arm64",
            node_version="1.2.0",
            direct_allowed=True,
            gateway_ready=True,
        )
    )
    heartbeat.at.GetCurrentTime()

    async def beat() -> None:
        nc = await nats.connect(url)
        try:
            await nc.publish(
                contract.subject(machine.subject_token, contract.HEARTBEAT),
                heartbeat.SerializeToString(),
            )
            await nc.publish(
                contract.subject("UNKNOWN", contract.HEARTBEAT), b"\x00garbage"
            )
            await nc.flush()
        finally:
            await nc.close()

    asyncio.run(beat())

    def seen():
        with as_user(world.alice):
            got = client.machines.get(machine.id)
        return got if got.online else None

    online = wait_for(seen, what="the heartbeat")
    assert (online.os, online.arch, online.node_version) == ("darwin", "arm64", "1.2.0")
    assert online.direct_allowed is True and online.last_seen_at is not None
