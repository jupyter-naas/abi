"""Sessions on enrolled machines, with the fake ACP agent on the real node
(``naas_abi_sdk.node.server.NodeServer`` and the fake OpenShell gateway) in
this process, and the service on its NATS primary (a real ``nats-server``).

A start on a machine, a turn, a cancel; a node lost during a turn (the turn
ends ``interrupted``), the node back, a resume with ``session/load`` in the same
sandbox; the direct-mode rule in its 8 cases (with the organisation's real
switch: its sandbox policy's ``direct_on_machines``), its event and its
audit; a direct session whose direct mode was turned off; the composed
network policy at the node and in the machine's sandbox; who may start on a machine,
in process and over NATS; ``MACHINE_OFFLINE``; the node's ``close_session``,
again when the node comes back; no secret to a node; and machines off. Needs
``nats-server`` on ``PATH`` and the ``openshell`` package (core's ``openshell``
extra).
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("openshell")

from naas_abi_sdk import app_frames

from naas_abi_core.engine.call_context import use_call_context
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportMachineAdapter import (
    AgentTransportMachineAdapter,
    AgentTransportRoutingAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    InvalidContentError,
    Profile,
    SessionState,
    StopReason,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    DirectModeOffError,
    Machine,
    MachineNotFoundError,
    MachineOfflineError,
    MachineRemovedError,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionStarted,
    AgentSessionStartedDirectly,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    PUBLIC_ADDRESSES,
    AllowedHost,
    HostPattern,
    SandboxPolicyDocument,
)
from naas_abi_core.services.agent_session.tests.abi_node import (
    FAKE_AGENT_ARGS,
    FAKE_AGENT_COMMAND,
    IMAGE,
    AbiNode,
)
from naas_abi_core.services.agent_session.tests.machine_support import (
    World,
    enrolled,
    for_user,
    machine_world,
)
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    build,
    events,
    of_kind,
    wait_for,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.iam.IAMPorts import (
    PrincipalRecord,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.iam.tests.iam_harness import (
    NEXUS,
    org,
    statement,
    workspace,
)

# The fake ACP agent as a process: what a node runs. A profile for machines
# names its sandbox image by digest (the node refuses another one).
AGENT = Profile(
    id="agent",
    command=FAKE_AGENT_COMMAND,
    args=FAKE_AGENT_ARGS,
    env={"AGENT_SETTING": "on"},
    mode="default",
    placement={"image": IMAGE},
    name="Fake agent",
)
# A profile with a secret slot: on a machine, its node's own credential of
# that variable (``abi-node credential add``), never the workspace's secret.
LEAKY = Profile(
    id="leaky",
    command=FAKE_AGENT_COMMAND,
    args=FAKE_AGENT_ARGS,
    placement={"image": IMAGE},
    name="A profile with a key",
    secrets=(("ANTHROPIC_API_KEY", "anthropic", "ORGANISATION_KEY"),),
)


class Rig:
    """The service with machines on, served over NATS; Alice's machine and
    its node; a registered workspace."""

    def __init__(
        self,
        tmp_path: Path,
        url: str,
        *,
        org_allows: bool = False,
        allow_direct: bool = False,
        node: bool = True,
    ) -> None:
        self.tmp_path, self.url = tmp_path, url
        self.machine_transport = AgentTransportMachineAdapter(
            check_seconds=0.05, status_seconds=0.2, call_timeout=5
        )
        transport = AgentTransportRoutingAdapter(
            AgentTransportInMemoryAdapter(state_root=str(tmp_path / "hosted")),
            self.machine_transport,
        )
        self.world: World = machine_world(
            tmp_path,
            transport=transport,
            profiles=(AGENT, LEAKY, FAKE),
            credentials=CredentialDeliveryInMemoryAdapter(),
        )
        self.service = self.world.service
        # The organisation's real switch: its sandbox policy document.
        self.set_org_switch(org_allows)
        iam, h = self.world.iam, self.world.h
        iam._register_catalog(NEXUS)
        self.ws = h.register("ws-1")
        for user in (self.world.alice, self.world.bob, self.world.admin):
            h.grant(
                user.id,
                statement(
                    "Allow",
                    ["agent_session:*"],
                    [
                        *anywhere(f"agent_session:session/{user.id}/*"),
                        *anywhere("agent_session:profile/*"),
                    ],
                ),
            )
        self.service.start_runner("engine-1")
        self.served = Served(self.service, url)
        self.machine: Machine = enrolled(self.world, self.world.alice).machine
        self.node: AbiNode | None = None
        if node:
            self.start_node(allow_direct)

    def set_org_switch(self, on: bool) -> None:
        """The organisation's ``direct_on_machines``, as its admin saves it."""
        self.put_policy(org("org-1"), direct_on_machines=on)

    def put_policy(self, container: str, **fields: Any) -> None:
        store = self.service.policy_ops.store
        current = store.get(container) or SandboxPolicyDocument(container=container)
        store.put(current.but(**fields))

    def start_node(self, allow_direct: bool = False) -> AbiNode:
        self.node = AbiNode(
            self.url,
            self.machine.subject_token,
            self.world.alice.id,
            self.tmp_path / "node",
            allow_direct=allow_direct,
        ).start()
        self.wait_online(allow_direct)
        return self.node

    def wait_online(self, direct_allowed: bool | None = None) -> None:
        machines = self.service.machines

        def ready() -> bool:
            stored = machines.store.get_machine(self.machine.id)
            return machines.online(self.machine.id) and (
                direct_allowed is None or stored.direct_allowed == direct_allowed
            )

        wait_for(ready, what="the machine online")

    def lose_node(self) -> None:
        """The node stops (no heartbeat, no answer), and the engine sees no
        heartbeat for 30 s."""
        assert self.node is not None
        self.node.lose()
        self.service.machines.forget_heartbeats()

    @contextmanager
    def as_(self, user: PrincipalRecord) -> Iterator[None]:
        """Nexus's ``api`` for ``user``, in the workspace."""
        with use_call_context(replace(for_user(user), container=self.ws)):
            yield

    def start(self, user: PrincipalRecord | None = None, **options: Any) -> Any:
        options.setdefault("profile_id", "agent")
        options.setdefault("machine_id", self.machine.id)
        with self.as_(user or self.world.alice):
            return self.service.start(workspace_id="ws-1", **options)

    def close(self) -> None:
        self.service.stop_runner()
        if self.node is not None:
            self.node.close()
        self.served.stop()


@pytest.fixture
def rig(tmp_path):
    with nats_server() as url:
        rig = Rig(tmp_path, url)
        try:
            yield rig
        finally:
            rig.close()


def _first_status(rig: Rig, session_id: str) -> dict[str, Any]:
    return of_kind(rig.service, session_id, EventKind.STATUS)[0].data


# -- a session on a machine --------------------------------------------------------------


def test_a_session_on_a_machine_runs_a_turn_and_a_cancel(rig):
    alice = rig.world.alice
    session = rig.start(prompt="hello there")
    assert session.machine_id == rig.machine.id and session.direct is False
    first_turn = session_turn(rig, session.id)
    assert wait_turn_end(rig.service, session.id, first_turn).data["stop_reason"] == (
        "end_turn"
    )
    texts = [e.data["text"] for e in of_kind(rig.service, session.id, EventKind.TEXT)]
    assert texts == ["echo: hello there"]
    status = _first_status(rig, session.id)
    assert status["state"] == "starting" and status["machine_id"] == rig.machine.id
    assert status["direct"] is False and "jailed" in status["detail"]
    assert "direct_refused" not in status  # not asked
    opened = rig.node.opens[-1]
    assert opened.session_id == session.id and opened.owner == alice.id
    assert opened.direct is False and opened.network_policy == b""  # no egress

    with rig.as_(alice):
        turn = rig.service.prompt(session.id, "wait")
        wait_state(rig.service, session.id, "running")
        assert rig.service.cancel(session.id) is True
    assert wait_turn_end(rig.service, session.id, turn).data["stop_reason"] == (
        "cancelled"
    )
    wait_state(rig.service, session.id, "idle")
    # The session's own folder on the node: its sandbox.
    assert (rig.node.folder(session.id) / "state").is_dir()


def session_turn(rig: Rig, session_id: str) -> str:
    """The first turn's id, once it started."""
    events = wait_for(
        lambda: of_kind(rig.service, session_id, EventKind.TURN_START),
        what="the first turn",
    )
    return events[0].data["turn_id"]


def _in_a_turn(rig: Rig) -> tuple[Any, str]:
    """A session whose agent works on its first turn. Its state says
    ``running`` before the prompt goes to the agent, and a node lost between
    the two gives an agent exit: what the agent says shows that it has the
    prompt."""
    session = rig.start(prompt="text hold")
    turn = session_turn(rig, session.id)
    wait_for(
        lambda: of_kind(rig.service, session.id, EventKind.TEXT),
        what="the agent at work",
    )
    wait_state(rig.service, session.id, "running")
    return session, turn


def test_a_lost_node_interrupts_the_turn_and_the_session_resumes_there(rig):
    alice = rig.world.alice
    session, turn = _in_a_turn(rig)
    folder = rig.node.folder(session.id)

    rig.lose_node()
    end = wait_turn_end(rig.service, session.id, turn, timeout=30)
    assert end.data["stop_reason"] == StopReason.INTERRUPTED.value
    wait_state(rig.service, session.id, "stopped")
    stopped = rig.service.store.get_session(session.id)
    assert stopped.machine_id == rig.machine.id and stopped.runner is None
    assert not [
        e
        for e in of_kind(rig.service, session.id, EventKind.ERROR)
        if e.data.get("code") == "agent_exit"
    ]  # a lost node is not an agent exit
    statuses = of_kind(rig.service, session.id, EventKind.STATUS)
    assert statuses[-1].data == {"state": "stopped", "detail": "machine offline"}

    # While the machine is offline, the agent does not start again.
    with rig.as_(alice), pytest.raises(MachineOfflineError):
        rig.service.resume(session.id)
    with rig.as_(alice), pytest.raises(MachineOfflineError):
        rig.service.prompt(session.id, "anyone?")

    # The node comes back: the same sandbox, the session loaded again.
    rig.node.come_back()
    rig.wait_online()
    with rig.as_(alice):
        assert rig.service.resume(session.id) == SessionState.STARTING
    wait_state(rig.service, session.id, "idle")
    with rig.as_(alice):
        again = rig.service.prompt(session.id, "back again")
    assert wait_turn_end(rig.service, session.id, again).data["stop_reason"] == (
        "end_turn"
    )
    opens = [o for o in rig.node.opens if o.session_id == session.id]
    assert len(opens) == 2
    assert rig.node.folder(session.id) == folder
    texts = [e.data["text"] for e in of_kind(rig.service, session.id, EventKind.TEXT)]
    assert texts[-1] == "echo: back again"
    seqs = [e.seq for e in events(rig.service, session.id)]
    assert seqs == list(range(1, len(seqs) + 1))  # session/load added no duplicate


def _interrupted_by_a_lost_node(rig: Rig, session_id: str, turn: str) -> None:
    end = wait_turn_end(rig.service, session_id, turn, timeout=30)
    assert end.data["stop_reason"] == StopReason.INTERRUPTED.value
    wait_state(rig.service, session_id, "stopped")
    assert not [
        e
        for e in of_kind(rig.service, session_id, EventKind.ERROR)
        if e.data.get("code") == "agent_exit"
    ]  # a lost node is not an agent exit
    statuses = of_kind(rig.service, session_id, EventKind.STATUS)
    assert statuses[-1].data == {"state": "stopped", "detail": "machine offline"}


def test_a_node_that_stops_interrupts_the_turn_at_once(rig):
    """``abi-node down`` during a turn: the node stops its processes and
    their outputs close with 1001. The turn ends ``interrupted`` (machine
    offline) at once, while the node's last heartbeat is still fresh: within
    5 s, and with the machine still online at the turn's end (not from the
    stale heartbeat, 30 s later)."""
    session, turn = _in_a_turn(rig)

    assert rig.node is not None
    stopped_at = time.monotonic()
    rig.node.lose()  # its last heartbeat stays fresh
    assert rig.service.machines.online(rig.machine.id)
    end = wait_turn_end(rig.service, session.id, turn, timeout=5)
    assert time.monotonic() - stopped_at < 5
    assert end.data["stop_reason"] == StopReason.INTERRUPTED.value
    # The close 1001 ended it, not the stale heartbeat.
    assert rig.service.machines.online(rig.machine.id)
    _interrupted_by_a_lost_node(rig, session.id, turn)


def test_a_killed_node_interrupts_the_turn_when_its_heartbeat_is_stale(
    rig, monkeypatch
):
    """The node's process is killed during a turn: its output stream breaks
    (nobody answers the pulls) before the machine is offline (no heartbeat
    for 30 s). The end of the output waits for that: the turn ends
    ``interrupted`` (machine offline), not with an agent exit."""
    # The output's pulls: a held pull answered empty after 0.3 s, one with
    # no answer sent again after 1 s, no subscriber for 0.5 s: the stream
    # breaks within about 2 s (about 25 s in a deployment, close to 30 s).
    monkeypatch.setattr(app_frames, "KEEPALIVE_SECONDS", 0.3)
    monkeypatch.setattr(app_frames, "PULL_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(app_frames, "NO_RESPONDERS_SECONDS", 0.5)
    session, turn = _in_a_turn(rig)

    assert rig.node is not None
    rig.node.crash()
    # This waits more than the break, the old status wait (5 s) and the
    # runner's own wait (2 s).
    time.sleep(10)
    assert rig.service.store.get_session(session.id).state == SessionState.RUNNING
    rig.service.machines.forget_heartbeats()  # 30 s later: offline
    _interrupted_by_a_lost_node(rig, session.id, turn)


def test_a_prompt_on_a_stopped_session_starts_it_again_on_its_machine(rig):
    alice = rig.world.alice
    session = rig.start()
    wait_state(rig.service, session.id, "idle")
    rig.lose_node()
    wait_state(rig.service, session.id, "stopped", timeout=30)
    rig.node.come_back()
    rig.wait_online()
    with rig.as_(alice):
        turn = rig.service.prompt(session.id, "after the stop")
    assert wait_turn_end(rig.service, session.id, turn).data["stop_reason"] == (
        "end_turn"
    )
    assert len([o for o in rig.node.opens if o.session_id == session.id]) == 2


# -- direct mode -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "org_allows,node_allows,asked",
    list(itertools.product([False, True], repeat=3)),
)
def test_direct_mode_needs_the_organisation_the_node_and_the_call(
    tmp_path, org_allows, node_allows, asked
):
    with nats_server() as url:
        rig = Rig(tmp_path, url, org_allows=org_allows, allow_direct=node_allows)
        try:
            session = rig.start(direct=asked)
            wait_state(rig.service, session.id, "idle")
            direct = org_allows and node_allows and asked
            assert session.direct is direct
            assert rig.service.store.get_session(session.id).direct is direct
            assert rig.node.opens[-1].direct is direct
            status = _first_status(rig, session.id)
            assert status["direct"] is direct
            missing = []
            if asked and not org_allows:
                missing.append("organisation")
            if asked and not node_allows:
                missing.append("machine")
            assert status.get("direct_refused", []) == missing
            if missing:
                assert "runs jailed" in status["detail"]
                if "organisation" in missing:
                    assert "organisation does not allow" in status["detail"]
                if "machine" in missing:
                    assert "--allow-direct" in status["detail"]
            audit = rig.world.events.of(AgentSessionStartedDirectly)
            assert len(audit) == (1 if direct else 0)
            if direct:
                assert audit[0].session_id == session.id
                assert audit[0].machine_id == rig.machine.id
                assert audit[0].user == rig.world.alice.id
                assert "directly as the user" in status["detail"]
            assert len(rig.world.events.of(AgentSessionStarted)) == 1
        finally:
            rig.close()


def _stopped_direct_session(rig: Rig) -> Any:
    session = rig.start(direct=True)
    assert session.direct is True
    wait_state(rig.service, session.id, "idle")
    # As the person on their machine: their own git settings name them.
    assert rig.node is not None
    opened = rig.node.opens[-1]
    assert not [name for name in opened.env if name.startswith("GIT_")]
    rig.lose_node()
    wait_state(rig.service, session.id, "stopped", timeout=30)
    return session


@pytest.mark.parametrize("turned_off", ["organisation", "machine"])
def test_a_direct_session_does_not_start_again_once_direct_mode_is_off(
    tmp_path, turned_off
):
    with nats_server() as url:
        rig = Rig(tmp_path, url, org_allows=True, allow_direct=True)
        try:
            session = _stopped_direct_session(rig)
            if turned_off == "organisation":
                rig.set_org_switch(False)
            else:
                rig.node.allow_direct = False  # abi-node up without --allow-direct
            rig.node.come_back()
            rig.wait_online(direct_allowed=turned_off != "machine")
            client = rig.served.client("api")
            with rig.as_(rig.world.alice):
                with pytest.raises(DirectModeOffError, match="start a new session"):
                    rig.service.prompt(session.id, "as the user again?")
                with pytest.raises(DirectModeOffError):
                    rig.service.resume(session.id)
                with pytest.raises(DirectModeOffError):
                    client.prompt(session.id, "over NATS")
            assert (
                rig.service.store.get_session(session.id).state == SessionState.STOPPED
            )
            opens = [o for o in rig.node.opens if o.session_id == session.id]
            assert len(opens) == 1  # no new process: not jailed, not direct
            assert len(rig.world.events.of(AgentSessionStartedDirectly)) == 1
        finally:
            rig.close()


def test_each_new_direct_process_is_audited(tmp_path):
    with nats_server() as url:
        rig = Rig(tmp_path, url, org_allows=True, allow_direct=True)
        try:
            session = _stopped_direct_session(rig)
            rig.node.come_back()
            rig.wait_online(direct_allowed=True)
            with rig.as_(rig.world.alice):
                turn = rig.service.prompt(session.id, "after the stop")
            assert wait_turn_end(rig.service, session.id, turn).data["stop_reason"] == (
                "end_turn"
            )
            opens = [o for o in rig.node.opens if o.session_id == session.id]
            assert [o.direct for o in opens] == [True, True]
            audit = rig.world.events.of(AgentSessionStartedDirectly)
            assert [a.session_id for a in audit] == [session.id, session.id]
            # A prompt to the live agent starts no process: no audit.
            with rig.as_(rig.world.alice):
                again = rig.service.prompt(session.id, "still live")
            wait_turn_end(rig.service, session.id, again)
            assert len(rig.world.events.of(AgentSessionStartedDirectly)) == 2
        finally:
            rig.close()


def test_direct_mode_needs_a_machine(rig):
    with pytest.raises(InvalidContentError):
        rig.start(machine_id=None, profile_id="fake", direct=True)


# -- who starts on a machine -------------------------------------------------------------


def test_only_the_owner_starts_on_a_machine_in_process(rig):
    for user in (rig.world.bob, rig.world.admin):
        with pytest.raises(MachineNotFoundError):
            rig.start(user)
        with pytest.raises(MachineNotFoundError):
            rig.start(user, machine_id="no-such-machine")
    assert rig.node.opens == []
    with rig.as_(rig.world.bob):
        assert rig.service.list().items == []


def test_only_the_owner_starts_on_a_machine_over_nats(rig):
    client = rig.served.client("api")
    for user in (rig.world.bob, rig.world.admin):
        with rig.as_(user), pytest.raises(MachineNotFoundError):
            client.start(
                workspace_id="ws-1", profile_id="agent", machine_id=rig.machine.id
            )
    assert rig.node.opens == []
    # A workspace the caller cannot see: its NOT_FOUND, not the machine's.
    elsewhere = replace(for_user(rig.world.alice), container=workspace("ws-9"))
    with use_call_context(elsewhere), pytest.raises(ResourceNotFoundError) as refused:
        client.start(workspace_id="ws-9", profile_id="agent", machine_id=rig.machine.id)
    assert not isinstance(refused.value, MachineNotFoundError)
    with rig.as_(rig.world.alice):
        session = client.start(
            workspace_id="ws-1", profile_id="agent", machine_id=rig.machine.id
        )
        assert session.machine_id == rig.machine.id and session.direct is False
        wait_state(rig.service, session.id, "idle")
        assert client.get(session.id).machine_id == rig.machine.id


def test_an_offline_or_removed_machine_is_refused(rig):
    client = rig.served.client("api")
    rig.lose_node()
    with pytest.raises(MachineOfflineError):
        rig.start()
    with rig.as_(rig.world.alice), pytest.raises(MachineOfflineError):
        client.start(workspace_id="ws-1", profile_id="agent", machine_id=rig.machine.id)
    with rig.as_(rig.world.alice):
        rig.service.machines.remove(rig.machine.id)
    with pytest.raises(MachineRemovedError):
        rig.start()


def test_machines_off_refuses_a_start_on_a_machine(tmp_path):
    service = build(tmp_path)
    service.start_runner("engine-1")
    try:
        with pytest.raises(InvalidContentError, match="enrolled machines"):
            service.start(workspace_id="ws-1", profile_id="fake", machine_id="m-1")
    finally:
        service.stop_runner()


# -- the node's sandbox goes with the session --------------------------------------------------


def test_close_removes_the_sandbox_on_the_node(rig):
    alice = rig.world.alice
    session = rig.start()
    wait_state(rig.service, session.id, "idle")
    with rig.as_(alice):
        rig.service.close(session.id)
    wait_for(
        lambda: session.id in rig.node.closed_sessions, what="close_session on the node"
    )
    assert not rig.node.has_sandbox(session.id)


def test_a_session_closed_while_its_node_is_away_is_closed_there_when_it_is_back(
    rig,
):
    alice = rig.world.alice
    session = rig.start()
    wait_state(rig.service, session.id, "idle")
    rig.lose_node()
    wait_state(rig.service, session.id, "stopped", timeout=30)
    with rig.as_(alice):
        assert rig.service.close(session.id).state == SessionState.CLOSED
    assert rig.node.has_sandbox(session.id)  # the node is away
    rig.node.come_back()  # its heartbeat names the session
    wait_for(
        lambda: session.id in rig.node.closed_sessions,
        what="close_session when the node is back",
    )
    assert not rig.node.has_sandbox(session.id)


def test_a_heartbeat_closes_no_live_or_stopped_session(rig):
    session = rig.start()
    wait_state(rig.service, session.id, "idle")
    rig.lose_node()
    wait_state(rig.service, session.id, "stopped", timeout=30)
    rig.node.come_back()
    rig.wait_online()
    other = rig.start()
    wait_state(rig.service, other.id, "idle")
    wait_for(lambda: len(rig.node.open_sessions()) == 2, what="two sandboxes")
    rig.service._node_checks.clear()  # the next heartbeat checks again
    wait_for(lambda: rig.machine.id in rig.service._node_checks, what="a check")
    assert rig.node.closed_sessions == []


# -- no secret to a machine ----------------------------------------------------------------


def test_no_key_and_no_secret_go_to_the_node(rig):
    session = rig.start()
    wait_state(rig.service, session.id, "idle")
    opened = rig.node.opens[-1]
    # The profile's, its model, and whom its commits name: no more.
    assert dict(opened.env) == {
        "AGENT_SETTING": "on",
        "FAKE_MODEL": "fake-own-model",
        "GIT_AUTHOR_NAME": "alice",
        "GIT_AUTHOR_EMAIL": "alice@example.com",
        "GIT_COMMITTER_NAME": "alice",
        "GIT_COMMITTER_EMAIL": "alice@example.com",
    }
    assert list(opened.credentials) == []
    assert b"abi_sk_" not in opened.SerializeToString()

    # A filled slot names the node's credential: without it, the node refuses.
    leaky = rig.start(profile_id="leaky")
    wait_state(rig.service, leaky.id, "failed")
    errors = of_kind(rig.service, leaky.id, EventKind.ERROR)
    assert errors[-1].data["code"] == "start_failed"
    assert "ANTHROPIC_API_KEY" in errors[-1].data["message"]
    rig.node.add_credential("ANTHROPIC_API_KEY", "abi-claude-code")
    keyed = rig.start(profile_id="leaky")
    wait_state(rig.service, keyed.id, "idle")
    opened = rig.node.opens[-1]
    assert opened.session_id == keyed.id
    assert list(opened.credentials) == ["ANTHROPIC_API_KEY"]
    assert "ANTHROPIC_API_KEY" not in dict(opened.env)
    # Nothing is delivered from the workspace's secrets.
    assert rig.service.runner.credentials.launched == []


# -- the network policy of a machine's sandbox ---------------------------------------------


def test_the_composed_network_policy_reaches_the_node_and_its_sandbox(rig):
    import json

    rig.put_policy(org("org-1"), blocked=(HostPattern("*.bad.example"),))
    rig.put_policy(
        rig.ws,
        allowed=(
            AllowedHost("docs.example.com", binaries=("/usr/bin/curl",)),
            AllowedHost("x.bad.example"),  # the floor blocks it
        ),
    )
    session = rig.start()
    wait_state(rig.service, session.id, "idle")
    opened = rig.node.opens[-1]
    data = json.loads(opened.network_policy)
    assert [e["host"] for e in data["allowed"]] == ["docs.example.com"]
    assert data["blocked"] == ["*.bad.example"]
    # In the machine's sandbox: the rule, for its binary, public addresses only.
    from naas_abi_sdk.node.jailed import sandbox_name

    sandbox = rig.node.fake.sandboxes[
        (rig.node.jailed.workspace, sandbox_name(session.id))
    ]
    rules = sandbox.spec.policy.network_policies
    endpoints = [e for rule in rules.values() for e in rule.endpoints]
    assert [e.host for e in endpoints] == ["docs.example.com"]
    assert list(endpoints[0].allowed_ips) == list(PUBLIC_ADDRESSES)
    assert [b.path for rule in rules.values() for b in rule.binaries] == [
        "/usr/bin/curl"
    ]


def test_a_block_on_one_port_keeps_a_rule_on_another_port_on_the_machine(rig):
    """The machine's sandbox gets the composer's rules: a block of github.com
    on :443 keeps an allowed github.com on :22 (git over ssh), as on the
    platform."""
    import json

    from naas_abi_sdk.node.jailed import sandbox_name

    rig.put_policy(org("org-1"), blocked=(HostPattern("github.com", port=443),))
    rig.put_policy(
        rig.ws,
        allowed=(
            AllowedHost(
                "github.com",
                port=22,
                protocol="tcp",
                access="full",
                binaries=("/usr/bin/ssh",),
            ),
        ),
    )
    session = rig.start()
    wait_state(rig.service, session.id, "idle")
    data = json.loads(rig.node.opens[-1].network_policy)
    assert [(e["host"], e["port"]) for e in data["allowed"]] == [("github.com", 22)]
    assert data["blocked"] == ["github.com"]  # for machine-local credentials
    sandbox = rig.node.fake.sandboxes[
        (rig.node.jailed.workspace, sandbox_name(session.id))
    ]
    rules = sandbox.spec.policy.network_policies
    endpoints = [e for rule in rules.values() for e in rule.endpoints]
    assert [(e.host, e.port) for e in endpoints] == [("github.com", 22)]


def test_a_policy_larger_than_a_node_takes_fails_the_start_before_the_open(rig):
    from naas_abi_core.services.agent_session.adapters.secondary.MachinePolicyAdapters import (
        NODE_MAX_POLICY_BYTES,
        MachineNetworkPolicySandboxPolicyAdapter,
    )
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        ComposedSandboxPolicy,
        PolicyRule,
    )

    long_path = "/opt/" + "tools/" * 60 + "bin"
    rules = tuple(
        PolicyRule(
            name=f"r{i}",
            host=f"h{i}.example.com",
            port=443,
            binaries=tuple(f"{long_path}/b{j}" for j in range(4)),
        )
        for i in range(250)
    )

    class Large:
        def machine_policy(self, placement):
            return ComposedSandboxPolicy(rules=rules), ()

    rig.machine_transport.network_policy = MachineNetworkPolicySandboxPolicyAdapter(
        Large()
    )
    opens = len(rig.node.opens)
    session = rig.start()
    wait_state(rig.service, session.id, "failed")
    errors = of_kind(rig.service, session.id, EventKind.ERROR)
    assert errors[-1].data["code"] == "start_failed"
    assert f"at most {NODE_MAX_POLICY_BYTES} bytes" in errors[-1].data["message"]
    assert len(rig.node.opens) == opens  # nothing went to the node


def test_a_direct_session_gets_no_network_policy(tmp_path):
    with nats_server() as url:
        rig = Rig(tmp_path, url, org_allows=True, allow_direct=True)
        try:
            rig.put_policy(rig.ws, allowed=(AllowedHost("docs.example.com"),))
            session = rig.start(direct=True)
            wait_state(rig.service, session.id, "idle")
            assert rig.node.opens[-1].direct is True
            assert rig.node.opens[-1].network_policy == b""  # no sandbox
        finally:
            rig.close()
