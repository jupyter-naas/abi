"""The host that a sandbox runs on, against a real OpenShell gateway: no
policy, approval or stored entry lets a sandbox reach it, and an approval
that comes after the sandbox dropped its request closes that request.

Skipped unless ``SANDBOX_POLICY_LIVE_TEST=1``; the same needs and the same
setting (``OPENSHELL_LIVE_IMAGE``) as ``agent_session_sandbox_policy_live_test``,
whose gateway it uses (its own one, made and removed by the fixture). With
the Docker driver the supervisors use the host's network, so
``host.openshell.internal`` is the host's own 127.0.0.1. The sandbox
resolves that name only when a rule of its policy names it: here a rule of the
configured ``egress`` does (for ``/usr/bin/git`` only, on another port), as the
forge's rule on a development host did where the gap was found.

What it checks:

1. A TCP listener on the host's loopback (made by the test, on a free port).
   The sandbox connects to ``host.openshell.internal:<port>``: the connection
   is denied; no access request for it is pending after 30 s (OpenShell
   0.1.10 proposes no draft for a name of the host's loopback; one that came
   would be refused at once, and its approval would be a conflict); and the
   workspace admin cannot add the host to the workspace's list (the way the
   gap was found).
2. An entry for the host stored before ABI refused it (written to the store
   directly): the sandbox's policy leaves it out, and the connection is
   still denied.
3. The listener got no connection at all.
4. ``example.com`` is denied and asked for. Its chunk stays pending after a
   save of the workspace's list, a provider attached and detached (what an
   agent's stop does) and a retry; another process (python3) makes its own
   request. An approval of the first leaves the other
   pending. When the sandbox no longer holds the other's chunk (answered at
   the gateway), ABI's approval of it is a conflict (``ACCESS_REQUEST_NOT_OPEN``)
   and closes it: no request is left pending.
5. Any name may resolve to a private address. A listener on a private
   address of the host (Docker's bridge), and ``<a-b-c-d>.nip.io``, a public
   name of it: the workspace admin may save it (it is a name), and an
   approver may approve an access request for it, but the sandbox's rules
   reach public addresses only (``allowed_ips``): the listener gets no
   connection. An approved public host (``example.com``) still connects.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.services.agent_session.tests.agent_session_sandbox_policy_live_test import (  # noqa: F401 - the fixture
    LIVE,
    PREFIX,
    PROVIDER_PROFILE,
    PROVIDER_SECRET,
    Gateway,
    _free_port,
    _say,
    _wait,
    gateway,
)

pytestmark = pytest.mark.skipif(not LIVE, reason="SANDBOX_POLICY_LIVE_TEST is not 1")

HOST = "host.openshell.internal"
ASKED = "example.com"
# How long the test waits for the sandbox to drop a pending request.
DROP_SECONDS = 600.0


class Listener:
    """A TCP listener on the host's loopback that counts the connections."""

    def __init__(self, address: str = "127.0.0.1") -> None:
        self.port = _free_port()
        self.connections = 0
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind((address, self.port))
        self._socket.listen(8)
        self._socket.settimeout(0.5)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._socket.accept()
            except OSError:
                continue
            self.connections += 1
            connection.close()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self._socket.close()


def _private_address() -> str:
    """A private IPv4 address of this host (Docker's bridge, as a rule)."""
    import ipaddress
    import subprocess  # nosec B404 - ip, with fixed arguments

    shown = subprocess.run(  # nosec B603 B607
        ["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, check=True
    ).stdout
    for line in shown.splitlines():
        address = line.split()[3].split("/")[0]
        ip = ipaddress.ip_address(address)
        if ip.is_private and not ip.is_loopback and not ip.is_link_local:
            return address
    raise AssertionError("this host has no private IPv4 address")


def test_live_no_sandbox_reaches_its_host_and_a_late_approval_closes_the_request(
    gateway: tuple[Gateway, str],  # noqa: F811 - the fixture
    tmp_path: Path,
) -> None:
    from naas_abi_sdk.openshell import profile_message
    from naas_abi_sdk.openshell import stubs as _openshell

    from naas_abi_core.engine.call_context import (
        CallContext,
        as_service_account,
        service_account,
        use_call_context,
    )
    from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
        APPROVED,
        CLOSED,
        PENDING,
        REFUSED,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestInboxAdapters import (
        AccessRequestInboxRecordingAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterCodingEnvironmentAdapter import (
        SandboxPolicyWriterCodingEnvironmentAdapter,
    )
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        AccessRequestNotOpenError,
        EventKind,
        InvalidContentError,
        Session,
        SessionState,
    )
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        AllowedHost,
        SandboxPolicyDocument,
    )
    from naas_abi_core.services.agent_session.tests.support import build, of_kind
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        OpenShellAdapter,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
        CodingEnvironmentService,
    )
    from naas_abi_core.services.iam.names import anywhere
    from naas_abi_core.services.iam.roles import ADMIN, MEMBER
    from naas_abi_core.services.iam.tests.authorization_contract import (
        contract_iam,
        wire,
    )
    from naas_abi_core.services.iam.tests.iam_harness import (
        NEXUS,
        IAMHarness,
        statement,
    )
    from naas_abi_core.services.secret.Secret import Secret
    from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets

    gw, _token = gateway
    listener = Listener()
    inner: list[Listener] = []
    forge_port = _free_port()  # nothing listens: only the name matters

    iam = contract_iam()
    h = IAMHarness(iam)
    iam._register_catalog(NEXUS)
    ws = h.register("ws-host", "org-host")
    secret_values = MemorySecrets()
    for key, path in {
        "OPENSHELL_CA_CERT": "ca.crt",
        "OPENSHELL_CLIENT_CERT": "client/tls.crt",
        "OPENSHELL_CLIENT_KEY": "client/tls.key",
    }.items():
        secret_values.values[key] = (gw.tls / path).read_text()
    secret_values.values[PROVIDER_SECRET] = secrets.token_urlsafe(24)
    secret = wire(Secret([secret_values]), iam)
    adapter = OpenShellAdapter(
        gateway=f"127.0.0.1:{gw.port}",
        ca_cert_secret="OPENSHELL_CA_CERT",
        client_cert_secret="OPENSHELL_CLIENT_CERT",
        client_key_secret="OPENSHELL_CLIENT_KEY",
        server_name="127.0.0.1",
        templates=[{"id": "agents", "image": os.environ["OPENSHELL_LIVE_IMAGE"]}],
        egress=[
            {"host": HOST, "port": forge_port, "binaries": ["/usr/bin/git"]},
        ],
    )
    ce = wire(CodingEnvironmentService(adapter), iam, secret=secret)
    inbox = AccessRequestInboxRecordingAdapter()
    service = wire(
        build(
            tmp_path,
            sandbox_policy_writer=SandboxPolicyWriterCodingEnvironmentAdapter(),
            access_request_inbox=inbox,
            access_request_scan_seconds=1.0,
            access_request_poll_seconds=2.0,
        ),
        iam,
        coding_environment=ce,
        secret=secret,
    )
    writer = service.policy_ops.writer
    assert writer.wired, "the OpenShell writer is not wired"

    owner = h.user("host-owner")
    h.attach(MEMBER, owner.id, scope=ws)
    h.grant(
        owner.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{owner.id}/*"),
        ),
        statement("Allow", ["secret:Use"], [f"abi:secret:secret/{PROVIDER_SECRET}"]),
    )
    ws_admin = h.user("host-ws-admin")
    h.attach(ADMIN, ws_admin.id, scope=ws)

    def call(who: Any, container: str = ws) -> Any:
        return use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=h.context(who).principal,
                container=container,
            )
        )

    async def _run(env_id: str, command: str) -> bytes:
        process = await ce.open_process(workspace_id=env_id, argv=["sh", "-c", command])
        out = b""
        while (item := await process.read()) is not None:
            out += item.data
        return out

    def run(env_id: str, command: str) -> str:
        with call(owner):
            return asyncio.run(_run(env_id, command)).decode().strip()

    def to_host(env_id: str) -> str:
        """curl's exit code and HTTP code for the listener, through the host's
        name (a TCP rule: the connection, not HTTP)."""
        return run(
            env_id,
            'curl -s -o /dev/null -w "%{http_code}" --max-time 10 '
            f'http://{HOST}:{listener.port}/; echo " exit=$?"',
        )

    def settle(env_id: str, what: str) -> int:
        pb = _openshell()[1]
        workspace_name, name = adapter.parse_environment(env_id)

        def loaded() -> int:
            status = adapter.client.rpc(
                "GetSandboxPolicyStatus",
                pb.GetSandboxPolicyStatusRequest(
                    workspace_scope=adapter.client.selector(workspace_name),
                    sandbox=name,
                ),
            )
            latest = int(status.revision.version)
            return latest if latest and status.active_version == latest else 0

        return _wait(loaded, f"the policy loaded in the sandbox ({what})", timeout=60)

    def requests_for(host: str, state: str | None = None) -> list[Any]:
        with call(ws_admin):
            page = service.list_access_requests(state=state)
        return [r for r in page.items if r.host == host]

    service.start_runner(f"{PREFIX}host-{gw.run_id}")
    env_id = None
    try:

        def up() -> bool:
            try:
                adapter.client.workspaces("abi.live=none")
            except Exception:  # noqa: BLE001 - not up yet
                return False
            return True

        _wait(up, "the gateway", timeout=120)
        with call(owner):
            status = ce.provision(
                template_id="agents",
                name=f"{PREFIX}host-{gw.run_id}",
                purpose="agent-session",
            )
        env_id = status.id
        session_id = f"{PREFIX}host-session-{gw.run_id}"
        with call(owner):
            service._guard.place_new(
                "session", [owner.id, session_id], action="StartSession"
            )
        now = datetime.now(UTC)
        service.store.create_session(
            Session(
                id=session_id,
                owner=owner.id,
                workspace_id="ws-host",
                profile_id="fake",
                state=SessionState.IDLE,
                created_at=now,
                updated_at=now,
                last_activity_at=now,
                container=ws,
                environment_id=env_id,
            )
        )
        settle(env_id, "the start")
        _say(f"sandbox {env_id}; listener on 127.0.0.1:{listener.port}")

        # -- 1. the host: denied, refused at once, no approval, no save -------
        first = to_host(env_id)
        assert not first.startswith("2"), first
        _say(f"{HOST}:{listener.port}: {first} (denied)")
        # OpenShell 0.1.10 proposes no draft for a name that resolves to the
        # host's loopback: if it ever does, ABI's floor refuses it at once.
        time.sleep(30)
        asked_for_host = requests_for(HOST)
        assert requests_for(HOST, PENDING) == []
        assert all(r.state == REFUSED for r in asked_for_host), asked_for_host
        for request in asked_for_host:
            assert "reaches the host that the sandbox runs on" in request.reason
            for scope in ("sandbox", "workspace"):
                with call(ws_admin), pytest.raises(AccessRequestNotOpenError):
                    service.answer_access(
                        session_id, request.id, approve=True, scope=scope
                    )
        assert of_kind(service, session_id, EventKind.ACCESS_REQUEST) == []
        _say(
            f"requests for {HOST} in 30 s: {len(asked_for_host)} "
            f"(all refused at once), none pending, no event"
        )
        entry = AllowedHost(
            HOST,
            port=listener.port,
            binaries=("/usr/bin/curl",),
            protocol="tcp",
            access="full",
        )
        with call(ws_admin), pytest.raises(InvalidContentError):
            service.update_sandbox_policy(
                SandboxPolicyDocument(container="", allowed=(entry,))
            )
        _say("the workspace admin's save of the host is refused")

        # -- 2. an entry stored before the check: left out ----------------------
        with as_service_account("engine"):
            current = service.policy_ops.store.get(ws)
            service.policy_ops.store.put(
                SandboxPolicyDocument(
                    container=ws,
                    allowed=(entry,),
                    version=current.version if current is not None else 0,
                )
            )
            service.policy_ops.apply(ws)
        live = writer.sandbox(env_id)
        assert live is not None
        composed = service.policy_ops.compose_for(live.placement)
        # The configured rule names the host too (git only, its port).
        assert all((r.host, r.port) != (HOST, listener.port) for r in composed.rules)
        assert [(i.rule.host, i.reason) for i in composed.inactive] == [(HOST, "host")]
        settle(env_id, "the stored entry")
        second = to_host(env_id)
        assert not second.startswith("2"), second
        _say(f"a stored entry for {HOST} is left out ('host'); {second} (denied)")

        # -- 3. the host's listener ---------------------------------------------
        time.sleep(1)
        assert listener.connections == 0, listener.connections
        _say("the host's listener got no connection")

        # -- 4. a pending request: what keeps it, and a late approval --------
        def deny() -> str:
            return run(
                env_id,
                f'curl -s -o /dev/null -w "%{{http_code}}" --max-time 10 https://{ASKED}',
            )

        def held(chunk_id: str) -> bool:
            return any(c.id == chunk_id for c in writer.drafts(env_id))

        assert deny() != "200"
        asked = _wait(
            lambda: next(iter(requests_for(ASKED, PENDING)), None),
            f"an access request for {ASKED}",
        )
        # A save of the workspace's list writes the sandbox's policy.
        with call(ws_admin):
            current = service.get_sandbox_policy()
            service.update_sandbox_policy(
                SandboxPolicyDocument(
                    container="",
                    allowed=(AllowedHost("example.org", binaries=("/usr/bin/curl",)),),
                ),
                if_version=current.version,
            )
        settle(env_id, "the workspace's save")
        time.sleep(15)
        assert held(asked.chunk_id), "a save dropped the pending chunk"
        # An agent's stop detaches its providers: one attached, then detached.
        pb, spb = _openshell()[1], _openshell()[4]
        adapter._rpc(
            "ImportProviderProfiles",
            pb.ImportProviderProfilesRequest(
                workspace_scope=adapter._selector(env_id.split(".")[0]),
                profiles=[
                    pb.ProviderProfileImportItem(
                        profile=profile_message(pb, spb, PROVIDER_PROFILE),
                        source="live",
                    )
                ],
            ),
        )
        with call(owner):
            grant = ce.grant_secret(
                workspace_id=env_id,
                key=PROVIDER_SECRET,
                profile=PROVIDER_PROFILE["id"],
            )
        with call(owner):
            ce.revoke_credential(workspace_id=env_id, provider=grant.provider)
        time.sleep(15)
        assert held(asked.chunk_id), "a provider change dropped the pending chunk"
        # The agent tries again, with curl and with another process.
        assert deny() != "200"
        run(
            env_id,
            f"python3 -c \"import urllib.request as u; u.urlopen('https://{ASKED}', "
            'timeout=10)" >/dev/null 2>&1; true',
        )
        other = _wait(
            lambda: next(
                (r for r in requests_for(ASKED, PENDING) if r.id != asked.id), None
            ),
            f"a second request for {ASKED}, by another process",
        )
        assert held(asked.chunk_id), "a retry dropped the pending chunk"
        assert "python3" in other.binary, other.binary
        _say(
            f"request {asked.id} (curl): its chunk stays pending after a save, a "
            f"provider attached and detached, and a retry; python3 makes its own "
            f"request {other.id}"
        )
        with call(ws_admin):
            approved = service.answer_access(session_id, asked.id, approve=True)
        assert approved.state == APPROVED
        assert [r.id for r in requests_for(ASKED, PENDING)] == [other.id]
        _say(f"request {asked.id} approved; {other.id} (another process) still pending")
        settle(env_id, "the approval")
        reached = _wait(lambda: deny() == "200", f"{ASKED} after the approval")
        assert reached
        _say(f"{ASKED} 200 after the approval (a public address)")
        # The sandbox drops the second chunk (answered at the gateway, not
        # through ABI): ABI's approval of it is a conflict, and closes it.
        writer.reject_draft(env_id, other.chunk_id, "answered outside ABI")
        assert not held(other.chunk_id)
        with call(ws_admin), pytest.raises(AccessRequestNotOpenError):
            service.answer_access(session_id, other.id, approve=True)
        closed = service.access_ops.store.get(other.id)
        assert closed.state == CLOSED, closed.state
        assert requests_for(ASKED, PENDING) == []
        _say(
            f"request {other.id}: its chunk gone, an approval is a conflict and "
            f"closes it ({closed.reason}); no request pending"
        )

        # -- 5. a public name of a private address -----------------------------
        from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
            PUBLIC_ADDRESSES,
        )

        bridge = _private_address()
        name = f"{bridge.replace('.', '-')}.nip.io"
        asked_name = f"asked-{name}"  # nip.io resolves it to the same address
        saved, asked_for = Listener(bridge), Listener(bridge)
        inner.extend((saved, asked_for))

        def to(host: str, port: int) -> str:
            return run(
                env_id,
                'curl -s -o /dev/null -w "%{http_code}" --max-time 10 '
                f'http://{host}:{port}/; echo " exit=$?"',
            )

        first = to(asked_name, asked_for.port)
        request = _wait(
            lambda: next(iter(requests_for(asked_name, PENDING)), None),
            f"an access request for {asked_name}",
        )
        with call(ws_admin):
            assert (
                service.answer_access(session_id, request.id, approve=True).state
                == APPROVED
            )
        settle(env_id, "the private name approved")
        second = to(asked_name, asked_for.port)
        _say(f"{asked_name}:{asked_for.port} asked for: {first}; approved: {second}")
        with call(ws_admin):
            current = service.get_sandbox_policy()
            service.update_sandbox_policy(
                SandboxPolicyDocument(
                    container="",
                    allowed=(
                        AllowedHost(
                            name,
                            port=saved.port,
                            binaries=("/usr/bin/curl",),
                            protocol="tcp",
                            access="full",
                        ),
                    ),
                ),
                if_version=current.version,
            )
        settle(env_id, "the private name saved")
        _say(
            f"{name}:{saved.port} saved by the workspace admin: {to(name, saved.port)}"
        )
        ws_name, sandbox_name = adapter.parse_environment(env_id)
        written = adapter.client.rpc(
            "GetSandboxPolicyStatus",
            _openshell()[1].GetSandboxPolicyStatusRequest(
                workspace_scope=adapter.client.selector(ws_name),
                sandbox=sandbox_name,
            ),
        ).revision.policy  # the policy that the sandbox loaded last
        for_name = [
            e
            for rule in written.network_policies.values()
            for e in rule.endpoints
            if e.host in (name, asked_name)
        ]
        assert {e.host for e in for_name} == {name, asked_name}
        assert all(list(e.allowed_ips) == list(PUBLIC_ADDRESSES) for e in for_name)
        time.sleep(1)
        assert (saved.connections, asked_for.connections) == (0, 0)
        assert listener.connections == 0
        _say(
            f"the rules for {name} reach public addresses only "
            f"({len(PUBLIC_ADDRESSES)} CIDRs); its listeners got no connection"
        )
    finally:
        listener.close()
        for other_listener in inner:
            other_listener.close()
        if env_id is not None:
            with call(owner):
                ce.delete(workspace_id=env_id)
        service.stop_runner()
