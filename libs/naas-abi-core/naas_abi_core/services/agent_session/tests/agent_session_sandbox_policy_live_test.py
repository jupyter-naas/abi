"""Sandbox policies, access requests and OpenShell's records against a real
OpenShell gateway: an admin changes a rule, the running sandbox enforces it,
and the activity log shows it.

Skipped unless ``SANDBOX_POLICY_LIVE_TEST=1``. It needs Docker on this host
(the ``docker`` command, with host networking: the sandboxes' supervisors use
it) and the network to ``example.com``, ``example.org`` and ``example.net``.
One setting, by environment variable:

- ``OPENSHELL_LIVE_IMAGE``: the agent sandbox image, ``<name>@sha256:<digest>``.

The test makes everything it uses, each with the label
``abi.live=ospol-live`` and names that start with ``ospol-live-``:

- a short-lived OpenShell 0.1.10 gateway (the images by digest of
  ``naas_abi_sdk.node.gateway``), in a container on the host network, on a
  free loopback port: mTLS (its own PKI, from the image's
  ``generate-certs``), the Docker driver, ``OPENSHELL_TELEMETRY_ENABLED=false``
  and OCSF export over OTLP ``http/protobuf`` to the receiver below, with a
  bearer token made at run time (in a headers file, never printed);
- ABI's services in this process, wired as an engine wires them: IAM, the
  secret service, the activity log, ``coding_environment`` on the OpenShell
  adapter, and ``agent_session`` with the sandbox policy writer of that
  adapter, the access request watchers and the OCSF receiver, served on
  another free loopback port at ``/otlp/openshell/v1/logs`` (a small HTTP
  server with the checks of Nexus's layer: the token before the body, the
  body limit);
- one sandbox of an agent session, from the agent sandbox image (the session
  is written directly: no agent and no model key run; ``curl`` in the
  sandbox makes the connections).

What it checks (the done-when). After each change it waits until the
supervisor has loaded the sandbox's latest policy revision, then runs
``curl`` once: a connection before that would be judged by the old policy.

1. ``example.com`` is not allowed: the sandbox denies it. The draft gives an
   access request (an ``access_request`` event, an approver's item). The
   workspace admin approves it for this sandbox: it works.
2. The workspace admin allows ``example.org``: the running sandbox reaches it,
   with no restart. A provider's endpoint (``example.net``) still works after
   that ``UpdateConfig``. The sandbox's ``abi.policy-hash`` annotation is the
   composed hash; a write at an old ``resource_version`` that changes the
   policy is refused (``PolicyWriteConflict``), the same policy again is a
   no-op; the reconcile job repairs a policy that another write changed.
3. The organisation admin blocks ``example.org``: the running sandbox is
   denied again, and the request that follows is refused at once, with no
   prompt. The approved ``example.com`` stays.
4. The platform admin's activity data (every actor, as Platform settings ›
   Activity reads it) has each ``sandbox_policy.updated`` (by the admin who
   saved), ``sandbox_access.approved`` (by the approver),
   ``sandbox_access.refused`` (by the engine) and each denied connection (for
   the sandbox's owner), once each: one connection denial for each host, next
   to the DNS refusal of its name; no record twice, no allowed connection,
   and no "change outside ABI" for ABI's own gateway calls. The receiver
   refuses a request without the token (401).
5. The sandbox is deleted: in the next 15 s its supervisor's retries with its
   old token are not in the activity log.

At the end it deletes the sandbox, the gateway, its volume, the sandboxes'
containers and volumes that the gateway left, its folder, and each image it
pulled (none when they are on the host already), and checks that nothing with
its label is left. It prints what it checked, never a token.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import socket
import subprocess  # nosec B404 - docker, with fixed arguments
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self, TypeVar
from urllib import request as urlrequest
from urllib.error import HTTPError

import pytest

LIVE = os.environ.get("SANDBOX_POLICY_LIVE_TEST") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="SANDBOX_POLICY_LIVE_TEST is not 1")

PREFIX = "ospol-live-"
LABEL = "abi.live"
LABEL_VALUE = "ospol-live"
STATE_IN_CONTAINER = "/var/lib/ospol-live"
OTLP_PATH = "/otlp/openshell"
TOKEN_SECRET = "OPENSHELL_OTLP_TOKEN"
PROVIDER_SECRET = "OSPOL_LIVE_PROVIDER_KEY"
TLS_KEYS = {
    "OPENSHELL_CA_CERT": "ca.crt",
    "OPENSHELL_CLIENT_CERT": "client/tls.crt",
    "OPENSHELL_CLIENT_KEY": "client/tls.key",
}
ASKED = "example.com"  # denied, asked for, approved for the sandbox
ADDED = "example.org"  # allowed by the workspace, then blocked by the organization
PROVIDED = "example.net"  # the endpoint of a provider attached to the sandbox
PROVIDER_PROFILE = {
    "id": "ospol-live-provider",
    "display_name": "Sandbox policy live test",
    "category": "other",
    "credentials": [
        {
            "name": "api_key",
            "env_vars": ["OSPOL_LIVE_KEY"],
            "required": True,
            "auth_style": "header",
            "header_name": "x-api-key",
        }
    ],
    "endpoints": [
        {
            "host": PROVIDED,
            "port": 443,
            "protocol": "rest",
            "access": "read-only",
            "enforcement": "enforce",
        }
    ],
    "binaries": ["/usr/bin/curl"],
}
CURL = 'curl -s -o /dev/null -w "%{http_code}" --max-time 15 https://'
DENIED_EVENTS = ("sandbox.network.denied", "sandbox.http.denied")
WAIT_SECONDS = 90.0

T = TypeVar("T")


def _say(what: str) -> None:
    print(f"[live] {what}", flush=True)


def _docker(*args: str, check: bool = True) -> str:
    result = subprocess.run(  # nosec B603 B607 - docker, fixed arguments
        ["docker", *args], check=False, capture_output=True, text=True, timeout=600
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"docker {args[0]} failed: {(result.stderr or result.stdout).strip()[:400]}"
        )
    return result.stdout.strip()


def _image_on_host(image: str) -> bool:
    """By the exit code: ``docker image inspect`` prints ``[]`` for an image
    that is not there."""
    result = subprocess.run(  # nosec B603 B607 - docker, fixed arguments
        ["docker", "image", "inspect", image],
        check=False,
        capture_output=True,
        timeout=60,
    )
    return result.returncode == 0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait(check: Callable[[], T], what: str, timeout: float = WAIT_SECONDS) -> T:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what}")
        time.sleep(0.5)


# -- the gateway ----------------------------------------------------------------------


@dataclass
class Gateway:
    """A short-lived OpenShell gateway in Docker (see the module docstring)."""

    run_id: str
    folder: Path
    port: int
    otlp_port: int
    pulled: list[str] = field(default_factory=list)

    @property
    def container(self) -> str:
        return f"{PREFIX}{self.run_id}-gateway"

    @property
    def volume(self) -> str:
        return f"{PREFIX}{self.run_id}-state"

    @property
    def sandbox_label(self) -> str:
        return f"{PREFIX}{self.run_id}-sandbox"

    @property
    def tls(self) -> Path:
        return self.folder / "tls"

    @property
    def labels(self) -> list[str]:
        return [
            "--label",
            f"{LABEL}={LABEL_VALUE}",
            "--label",
            f"{LABEL}.run={self.run_id}",
        ]

    def images(self) -> tuple[str, str, str, str]:
        from naas_abi_sdk.node.gateway import (
            DEFAULT_SANDBOX_IMAGE,
            GATEWAY_IMAGE,
            SANDBOX_RUNTIME_IMAGE,
            SUPERVISOR_IMAGE,
        )

        return (
            GATEWAY_IMAGE,
            SUPERVISOR_IMAGE,
            SANDBOX_RUNTIME_IMAGE,
            DEFAULT_SANDBOX_IMAGE,
        )

    def ensure_images(self, agent_image: str) -> None:
        """Pull each image that is not on the host (``df -h /`` first), and
        keep its name: the end removes it. The images already there stay."""
        gateway, supervisor, runtime, _default = self.images()
        for image in (gateway, supervisor, runtime, agent_image):
            if _image_on_host(image):
                continue
            free = shutil.disk_usage("/").free
            _say(f"pull {image.split('@')[0]} ({free // 2**30} GiB free on /)")
            assert free > 10 * 2**30, "Less than 10 GiB free on /: not pulled"
            _docker("pull", image)
            self.pulled.append(image)

    def config_text(self) -> str:
        _gateway, supervisor, runtime, default = self.images()
        tls = self.tls
        return f"""[openshell]
version = 2

[openshell.gateway]
name = "{PREFIX}{self.run_id}"
bind_address = "127.0.0.1:{self.port}"
log_level = "info"
compute_driver = "docker"
guest_tls_ca = "{tls}/ca.crt"

[openshell.gateway.tls]
cert_path = "{tls}/server/tls.crt"
key_path = "{tls}/server/tls.key"
client_ca_path = "{tls}/ca.crt"

[openshell.gateway.gateway_jwt]
signing_key_path = "{tls}/jwt/signing.pem"
public_key_path = "{tls}/jwt/public.pem"
kid_path = "{tls}/jwt/kid"
gateway_id = "{PREFIX}{self.run_id}"

[openshell.gateway.mtls_auth]
enabled = true

[openshell.gateway.otlp]
service_name = "{PREFIX}gateway"

# The collector in the OCSF table only: one in [openshell.gateway.otlp]
# would export traces to it too.
[openshell.gateway.otlp.ocsf]
enabled = true
endpoint = "http://127.0.0.1:{self.otlp_port}{OTLP_PATH}"
protocol = "http/protobuf"
headers_file = "{self.folder}/otlp/headers"

[openshell.drivers.docker]
default_image = "{default}"
sandbox_runtime_image = "{runtime}"
supervisor_image = "{supervisor}"
image_pull_policy = "if_not_present"
sandbox_label = "{self.sandbox_label}"
app_armor_profile = "Unconfined"
"""

    def start(self, token: str) -> None:
        gateway = self.images()[0]
        self.folder.mkdir(mode=0o700, parents=True)
        _docker(
            "run",
            "--rm",
            *self.labels,
            "-u",
            f"{os.getuid()}:{os.getgid()}",
            "-e",
            f"HOME={self.folder}",
            "-v",
            f"{self.folder}:{self.folder}",
            gateway,
            "generate-certs",
            "--output-dir",
            str(self.tls),
            "--server-san",
            "127.0.0.1",
            "--server-san",
            "localhost",
            "--server-san",
            "host.openshell.internal",
        )
        (self.folder / "otlp").mkdir(mode=0o700)
        headers = self.folder / "otlp" / "headers"
        headers.touch(mode=0o600)
        headers.write_text(f"authorization=Bearer {token}\n")
        config = self.folder / "gateway.toml"
        config.write_text(self.config_text())
        config.chmod(0o600)
        _docker("volume", "create", *self.labels, self.volume)
        _docker(
            "run",
            "-d",
            "--name",
            self.container,
            *self.labels,
            "--network",
            "host",
            "-u",
            "0:0",
            "-v",
            "/var/run/docker.sock:/var/run/docker.sock",
            "-v",
            f"{self.folder}:{self.folder}:ro",
            "-v",
            f"{self.volume}:{STATE_IN_CONTAINER}",
            "-e",
            f"HOME={STATE_IN_CONTAINER}",
            "-e",
            f"XDG_STATE_HOME={STATE_IN_CONTAINER}/state",
            "-e",
            "OPENSHELL_TELEMETRY_ENABLED=false",
            gateway,
            "--config",
            str(config),
        )

    def telemetry_off(self) -> bool:
        env = _docker("inspect", "-f", "{{json .Config.Env}}", self.container)
        return "OPENSHELL_TELEMETRY_ENABLED=false" in env

    def namespace_filter(self) -> str:
        return f"label=openshell.ai/sandbox-namespace={self.sandbox_label}"

    def left(self) -> dict[str, list[str]]:
        """What this run made that is still on the host."""
        run = f"label={LABEL}.run={self.run_id}"
        return {
            "containers": _docker("ps", "-aq", "--filter", run, check=False).split()
            + _docker(
                "ps", "-aq", "--filter", self.namespace_filter(), check=False
            ).split(),
            "volumes": _docker(
                "volume", "ls", "-q", "--filter", run, check=False
            ).split()
            + _docker(
                "volume", "ls", "-q", "--filter", self.namespace_filter(), check=False
            ).split(),
            "images": [image for image in self.pulled if _image_on_host(image)],
            "folder": [str(self.folder)] if self.folder.exists() else [],
        }

    def remove(self) -> None:
        """Everything of this run, and nothing else."""
        sandboxes = _docker(
            "ps", "-aq", "--filter", self.namespace_filter(), check=False
        ).split()
        _docker("rm", "-f", self.container, check=False)
        if sandboxes:
            _docker("rm", "-f", *sandboxes, check=False)
        volumes = _docker(
            "volume", "ls", "-q", "--filter", self.namespace_filter(), check=False
        ).split()
        _docker("volume", "rm", "-f", *volumes, self.volume, check=False)
        for image in self.pulled:
            _docker("rmi", image, check=False)
        shutil.rmtree(self.folder, ignore_errors=True)


# -- the receiver, served -------------------------------------------------------------


class Receiver:
    """``POST <path>/v1/logs`` on a loopback port, with the checks of Nexus's
    layer (``agent_sessions__primary_adapter__OTLP``): the token before the
    body, the body limit; then ``SandboxAuditReceiver.receive``. It counts the
    answers by status."""

    def __init__(self, port: int, receiver_of: Callable[[], Any]) -> None:
        self.answers: dict[int, int] = {}
        lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return  # no request lines in the test's output

            def _send(self, status: int, body: bytes, content_type: str) -> None:
                with lock:
                    outer.answers[status] = outer.answers.get(status, 0) + 1
                self.send_response(status)
                self.send_header("content-type", content_type)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
                    too_large,
                    unauthorized,
                )

                receiver = receiver_of()
                if receiver is None or self.path != receiver.logs_path:
                    self._send(404, b"", "text/plain")
                    return
                authorization = self.headers.get("authorization")
                if not receiver.authorized(authorization):
                    answer = unauthorized()
                    self._send(answer.status, answer.body, answer.content_type)
                    return
                size = int(self.headers.get("content-length") or 0)
                if size > receiver.max_body_bytes:
                    answer = too_large()
                    self._send(answer.status, answer.body, answer.content_type)
                    return
                raw_body = self.rfile.read(size)
                answer = receiver.receive(
                    authorization=authorization,
                    content_type=self.headers.get("content-type"),
                    content_encoding=self.headers.get("content-encoding"),
                    body=raw_body,
                )
                self._send(answer.status, answer.body, answer.content_type)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, name=f"{PREFIX}receiver", daemon=True
        )

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def gateway(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Gateway, str]]:
    """The gateway, started, and its bearer token (made here, never printed)."""
    run_id = secrets.token_hex(3)
    base = tmp_path_factory.mktemp(f"{PREFIX}{run_id}")
    found = Gateway(
        run_id=run_id,
        folder=base / "gateway",
        port=_free_port(),
        otlp_port=_free_port(),
    )
    token = secrets.token_urlsafe(32)
    try:
        found.ensure_images(os.environ["OPENSHELL_LIVE_IMAGE"])
        found.start(token)
        _say(
            f"gateway {found.container} on 127.0.0.1:{found.port} (host network), "
            f"OCSF to 127.0.0.1:{found.otlp_port}{OTLP_PATH}; "
            f"telemetry off: {found.telemetry_off()}"
        )
        yield found, token
    finally:
        found.remove()
        shutil.rmtree(base, ignore_errors=True)
        left = found.left()
        _say(
            "removed: "
            + ", ".join(f"{len(v)} {k} left" for k, v in left.items())
            + f"; images pulled by this run: {len(found.pulled)}"
        )
        assert not any(left.values()), left


# -- the scenario ---------------------------------------------------------------------


def _activity(log: Any, platform_admin: Any, h: Any) -> list[Any]:
    """Every event of every actor, as the platform admin reads them (Platform
    settings › Activity: the actors, then each actor's events)."""
    with h.as_(platform_admin):
        return [event for actor in log.list_actors() for event in log.query(actor)]


def test_live_an_admin_changes_a_rule_the_sandbox_enforces_it_the_log_shows_it(
    gateway: tuple[Gateway, str], tmp_path: Path
) -> None:
    from naas_abi_sdk.openshell import profile_message
    from naas_abi_sdk.openshell import stubs as _openshell

    from naas_abi_core.engine.call_context import (
        CallContext,
        as_service_account,
        service_account,
        use_call_context,
    )
    from naas_abi_core.services.activity_log.ActivityLogService import (
        ActivityLogService,
    )
    from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteAdapter import (
        ActivityLogSqliteAdapter,
    )
    from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
        APPROVED,
        PENDING,
        REFUSED,
    )
    from naas_abi_core.services.agent_session.access_requests.AccessRequestService import (
        APPROVED_EVENT,
        REFUSED_EVENT,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestInboxAdapters import (
        AccessRequestInboxRecordingAdapter,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterCodingEnvironmentAdapter import (
        SandboxPolicyWriterCodingEnvironmentAdapter,
    )
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        EventKind,
        Session,
        SessionState,
    )
    from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
        SandboxAuditSettings,
    )
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        AllowedHost,
        HostPattern,
        PolicyWriteConflict,
        SandboxPolicyDocument,
    )
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
        UPDATED_EVENT,
    )
    from naas_abi_core.services.agent_session.tests.support import build, of_kind
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        ANNOTATION_POLICY_HASH,
        OpenShellAdapter,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        WorkspaceNotFoundError,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
        CodingEnvironmentService,
    )
    from naas_abi_core.services.iam.names import anywhere
    from naas_abi_core.services.iam.roles import ADMIN, MEMBER, PLATFORM_ADMIN
    from naas_abi_core.services.iam.tests.authorization_contract import (
        contract_iam,
        wire,
    )
    from naas_abi_core.services.iam.tests.iam_harness import (
        NEXUS,
        IAMHarness,
        below,
        org,
        statement,
    )
    from naas_abi_core.services.secret.Secret import Secret
    from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets

    gw, token = gateway

    # -- ABI's services, as an engine wires them ------------------------------------
    iam = contract_iam()
    h = IAMHarness(iam)
    iam._register_catalog(NEXUS)
    ws = h.register("ws-live", "org-live")
    organisation = org("org-live")
    secret_values = MemorySecrets()
    for key, path in TLS_KEYS.items():
        secret_values.values[key] = (gw.tls / path).read_text()
    secret_values.values[TOKEN_SECRET] = token
    secret_values.values[PROVIDER_SECRET] = secrets.token_urlsafe(24)
    secret = wire(Secret([secret_values]), iam)
    log = wire(ActivityLogService(ActivityLogSqliteAdapter(str(tmp_path / "log"))), iam)
    adapter = OpenShellAdapter(
        gateway=f"127.0.0.1:{gw.port}",
        ca_cert_secret="OPENSHELL_CA_CERT",
        client_cert_secret="OPENSHELL_CLIENT_CERT",
        client_key_secret="OPENSHELL_CLIENT_KEY",
        server_name="127.0.0.1",
        templates=[{"id": "agents", "image": os.environ["OPENSHELL_LIVE_IMAGE"]}],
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
            sandbox_audit=SandboxAuditSettings(
                path=OTLP_PATH,
                token_secret=TOKEN_SECRET,
                sandbox_refresh_seconds=1.0,
            ),
        ),
        iam,
        activity_log=log,
        coding_environment=ce,
        secret=secret,
    )
    writer = service.policy_ops.writer
    assert writer.wired, "the OpenShell writer is not wired"
    # The stale-token failures that the receiver drops as a deleted sandbox's
    # retries (step 5 shows that it got some, and kept none).
    audit = service.sandbox_audit
    assert audit is not None, "the OCSF receiver is not configured"
    dropped_retries: list[str] = []
    stale_retry = audit.directory.stale_retry

    def counted_retry(uid: str = "") -> bool:
        taken = stale_retry(uid)
        if taken:
            dropped_retries.append(uid)
        return taken

    audit.directory.stale_retry = counted_retry  # type: ignore[method-assign]

    # -- people ------------------------------------------------------------------------
    owner = h.user("ospol-owner")  # the session's owner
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
    ws_admin = h.user("ospol-ws-admin")
    h.attach(ADMIN, ws_admin.id, scope=ws)
    org_admin = h.user("ospol-org-admin")
    h.attach(ADMIN, org_admin.id, scope=below("org-live"))
    platform_admin = h.user("ospol-platform-admin")
    h.attach(PLATFORM_ADMIN, platform_admin.id)

    def call(who: Any, container: str) -> Any:
        """A call of Nexus (``api``) for ``who``, in ``container``."""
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

    def curl(env_id: str, host: str) -> str:
        with call(owner, ws):
            return asyncio.run(_run(env_id, CURL + host)).decode().strip()

    def settle(env_id: str, what: str) -> int:
        """Wait until the supervisor has loaded the sandbox's latest policy
        revision (the gateway applies a write a few seconds after it
        answers): a connection before that would be judged by the old
        policy, and a denial would make a request of its own. The version."""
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

    with Receiver(gw.otlp_port, lambda: service.sandbox_audit) as served:
        # The gateway answers once it is up.
        def up() -> bool:
            try:
                adapter.client.workspaces(f"{LABEL}=none")
            except Exception:  # noqa: BLE001 - not up yet
                return False
            return True

        _wait(up, "the gateway", timeout=120)
        unauthorized = urlrequest.Request(
            f"http://127.0.0.1:{gw.otlp_port}{OTLP_PATH}/v1/logs",
            data=b"",
            method="POST",
            headers={"content-type": "application/x-protobuf"},
        )
        with pytest.raises(HTTPError) as refused:
            urlrequest.urlopen(unauthorized, timeout=10)  # nosec B310 - loopback
        assert refused.value.code == 401
        _say("receiver: a request without the token is refused 401")

        service.start_runner(f"{PREFIX}{gw.run_id}")
        env_id = None
        try:
            # -- the session's sandbox ----------------------------------------------
            with call(owner, ws):
                status = ce.provision(
                    template_id="agents",
                    name=f"{PREFIX}{gw.run_id}",
                    purpose="agent-session",
                )
            env_id = status.id
            session_id = f"{PREFIX}session-{gw.run_id}"
            with call(owner, ws):
                service._guard.place_new(
                    "session", [owner.id, session_id], action="StartSession"
                )
            now = datetime.now(UTC)
            service.store.create_session(
                Session(
                    id=session_id,
                    owner=owner.id,
                    workspace_id="ws-live",
                    profile_id="fake",
                    state=SessionState.IDLE,
                    created_at=now,
                    updated_at=now,
                    last_activity_at=now,
                    container=ws,
                    environment_id=env_id,
                )
            )
            live = writer.sandbox(env_id)
            assert live is not None and live.backend_id
            _say(
                f"sandbox {env_id} {status.phase} for session {session_id}; "
                f"policy hash {live.policy_hash[:12]}, resource_version {live.resource_version}"
            )

            # -- a provider attached (its endpoint comes from OpenShell) ------------
            pb, spb = _openshell()[1], _openshell()[4]
            workspace_name = env_id.split(".")[0]
            adapter._rpc(
                "ImportProviderProfiles",
                pb.ImportProviderProfilesRequest(
                    workspace_scope=adapter._selector(workspace_name),
                    profiles=[
                        pb.ProviderProfileImportItem(
                            profile=profile_message(pb, spb, PROVIDER_PROFILE),
                            source="live",
                        )
                    ],
                ),
            )
            with call(owner, ws):
                grant = ce.grant_secret(
                    workspace_id=env_id,
                    key=PROVIDER_SECRET,
                    profile=PROVIDER_PROFILE["id"],
                )
            provided_before = _wait(
                lambda: (code := curl(env_id, PROVIDED)) == "200" and code,
                f"the provider's endpoint {PROVIDED}",
                timeout=30,
            )
            _say(f"provider {grant.provider} attached: {PROVIDED} {provided_before}")

            # -- 1. denied, asked for, approved for this sandbox --------------------
            settle(env_id, "the start")
            denied = curl(env_id, ASKED)
            assert denied != "200", denied
            _say(f"{ASKED}: {denied} (denied)")

            def pending_request() -> Any:
                with call(ws_admin, ws):
                    page = service.list_access_requests(state=PENDING)
                return next((r for r in page.items if r.host == ASKED), None)

            asked = _wait(pending_request, f"an access request for {ASKED}")
            requests_shown = of_kind(service, session_id, EventKind.ACCESS_REQUEST)
            assert [e.data["request_id"] for e in requests_shown] == [asked.id]
            assert ("open", asked.id) in inbox.history
            _say(
                f"access request {asked.id}: {asked.host}:{asked.port} by {asked.binary}, "
                f"an access_request event in the session, an approver's item open"
            )
            # The real chunk's proposed rule: one endpoint, one port, one
            # binary, no addresses (ApproveDraftChunk adds the whole rule, and
            # the floor checks one of each).
            workspace_name, sandbox_name = adapter.parse_environment(env_id)
            (chunk,) = [
                c
                for c in adapter.client.draft_chunks(
                    workspace_name, sandbox_name, "pending"
                )
                if c.id == asked.chunk_id
            ]
            rule = chunk.proposed_rule
            (endpoint,) = rule.endpoints
            (binary,) = rule.binaries
            ports = {p for p in endpoint.ports if p} | ({endpoint.port} - {0})
            assert len(ports) == 1 and not endpoint.allowed_ips, rule
            (draft,) = [d for d in writer.drafts(env_id) if d.id == asked.chunk_id]
            assert draft.too_wide == ""
            _say(
                f"its chunk's proposed rule {rule.name}: one endpoint "
                f"{endpoint.host}:{ports.pop()}, one binary {binary.path}, no "
                f"allowed_ips"
            )
            with call(ws_admin, ws):
                answered = service.answer_access(session_id, asked.id, approve=True)
            assert answered.state == APPROVED and answered.scope == "sandbox"
            version = settle(env_id, "the approval")
            approved = curl(env_id, ASKED)
            assert approved == "200", approved
            assert ("close", asked.id) in inbox.history
            assert of_kind(service, session_id, EventKind.ACCESS_ANSWER)
            _say(
                f"approved for this sandbox by the workspace admin: policy revision "
                f"{version} loaded; {ASKED} {approved}"
            )

            # -- 2. the workspace admin adds a host ---------------------------------
            before = writer.sandbox(env_id)
            assert before is not None
            # Not allowed before (read in the effective policy: a denied
            # connection now would make a request of its own).
            with call(ws_admin, ws):
                effective = service.effective_sandbox_policy()
            assert ADDED not in {r.host for r in effective.policy.rules}
            with call(ws_admin, ws):
                saved = service.update_sandbox_policy(
                    SandboxPolicyDocument(
                        container=ws,
                        allowed=(AllowedHost(ADDED, binaries=("/usr/bin/curl",)),),
                    ),
                    if_version=0,
                )
            assert (saved.updated, saved.failed) == (1, 0), saved
            after = writer.sandbox(env_id)
            assert after is not None
            version = settle(env_id, "the workspace's save")
            added = curl(env_id, ADDED)
            assert added == "200", added
            still_asked = curl(env_id, ASKED)
            provided_after = curl(env_id, PROVIDED)
            assert still_asked == "200" and provided_after == "200"
            _say(
                f"workspace allows {ADDED}: sandboxes updated {saved.updated}, failed "
                f"{saved.failed}; revision {version} loaded; {ADDED} {added} with no restart; the grant {ASKED} "
                f"{still_asked}; the provider's {PROVIDED} {provided_after}"
            )
            # The annotation and the compare-and-set, as the fake gateway has them.
            composed = service.policy_ops.compose_for(
                after.placement, service.access_ops.grants(after)
            )
            raw = adapter.client.sandbox(*adapter.parse_environment(env_id))
            assert raw is not None
            annotation = raw.metadata.annotations.get(ANNOTATION_POLICY_HASH, "")
            assert after.policy_hash == annotation == composed.hash
            _say(
                f"resource_version {before.resource_version} -> {after.resource_version}; "
                f"abi.policy-hash {annotation[:12]} = the composed hash (with the grant)"
            )
            # A write at the old resource_version that would change the
            # policy (without the grant) is refused; the same policy again
            # changes nothing, and OpenShell takes it at any version. The
            # supervisor's reports move resource_version too (no write of
            # ABI's): a conflict is not always another writer.
            with pytest.raises(PolicyWriteConflict):
                writer.write(before, service.policy_ops.compose_for(after.placement))
            writer.write(before, composed)
            unchanged = writer.sandbox(env_id)
            assert unchanged is not None
            assert unchanged.policy_hash == composed.hash
            assert curl(env_id, ASKED) == "200"
            _say(
                f"at the old resource_version {before.resource_version}: a change is "
                "refused (PolicyWriteConflict, ABORTED), the same policy is a no-op; "
                f"resource_version now {unchanged.resource_version} (the supervisor's "
                "reports move it too); the grant still works"
            )
            with as_service_account("engine"):
                steady = service.reconcile_sandbox_policies()
            assert steady.get("repaired") == 0, steady
            # Another write (not ABI's composition) changes the policy: the
            # reconcile job reads the annotation and writes it again.
            current = writer.sandbox(env_id)
            assert current is not None
            adapter.client.update_policy(
                *adapter.parse_environment(env_id),
                adapter.policy(),
                expected_resource_version=current.resource_version,
                annotations={ANNOTATION_POLICY_HASH: "not-the-composed-hash"},
            )
            changed = writer.sandbox(env_id)
            assert changed is not None
            assert changed.policy_hash == "not-the-composed-hash"
            with as_service_account("engine"):
                repaired = service.reconcile_sandbox_policies()
            assert repaired.get("repaired") == 1, repaired
            fixed = writer.sandbox(env_id)
            assert fixed is not None and fixed.policy_hash == composed.hash
            settle(env_id, "the reconcile")
            again = curl(env_id, ADDED)
            assert again == "200", again
            _say(
                f"reconcile: {steady} at first; after another write {repaired}, "
                f"{ADDED} {again} again"
            )

            # -- 3. the organisation admin blocks that host -------------------------
            with call(org_admin, organisation):
                blocked = service.update_sandbox_policy(
                    SandboxPolicyDocument(
                        container=organisation, blocked=(HostPattern(ADDED),)
                    ),
                    if_version=0,
                )
            assert (blocked.updated, blocked.failed) == (1, 0), blocked
            version = settle(env_id, "the organisation's block")
            denied_again = curl(env_id, ADDED)
            assert denied_again != "200", denied_again

            def refused_request() -> Any:
                with call(ws_admin, ws):
                    page = service.list_access_requests(state=REFUSED)
                return next((r for r in page.items if r.host == ADDED), None)

            refusal = _wait(refused_request, f"the refusal of {ADDED}")
            shown = [
                e.data.get("host")
                for e in of_kind(service, session_id, EventKind.ACCESS_REQUEST)
            ]
            assert shown == [ASKED], shown
            assert ("open", refusal.id) not in inbox.history
            kept = curl(env_id, ASKED)
            assert kept == "200"
            _say(
                f"organisation blocks {ADDED}: sandboxes updated {blocked.updated}; "
                f"revision {version} loaded; {ADDED} {denied_again}; its request {refusal.state} at once "
                f"({refusal.reason}), no event, no item; {ASKED} {kept}"
            )

            # -- 4. the platform admin's activity data ------------------------------
            def recorded() -> list[Any] | None:
                events = _activity(log, platform_admin, h)
                asked_denials = [
                    e
                    for e in events
                    if e.event_type in DENIED_EVENTS
                    and e.attributes.get("host") == ASKED
                ]
                added_denials = [
                    e
                    for e in events
                    if e.event_type in DENIED_EVENTS
                    and e.attributes.get("host") == ADDED
                ]
                return events if asked_denials and added_denials else None

            events = _wait(recorded, "the denials in the activity log")
            time.sleep(5)  # a late batch, or a batch sent again, would show now
            events = _activity(log, platform_admin, h)

            def of(event_type: str) -> list[Any]:
                return [e for e in events if e.event_type == event_type]

            updates = {
                (e.actor_id, e.attributes.get("container")) for e in of(UPDATED_EVENT)
            }
            assert len(of(UPDATED_EVENT)) == 2
            assert updates == {(ws_admin.id, ws), (org_admin.id, organisation)}, updates
            (approval,) = of(APPROVED_EVENT)
            assert approval.actor_id == ws_admin.id
            assert approval.attributes.get("host") == ASKED
            assert approval.attributes.get("scope") == "sandbox"
            (refused_entry,) = of(REFUSED_EVENT)
            assert refused_entry.actor_id == "engine"
            assert refused_entry.attributes.get("host") == ADDED
            denials = [e for e in events if e.event_type in DENIED_EVENTS]
            uids = [e.attributes.get("ocsf_uid") for e in denials]
            assert len(uids) == len(set(uids)), "one OCSF record recorded twice"
            assert all(e.actor_id == owner.id for e in denials), [
                e.actor_id for e in denials
            ]
            assert all(e.attributes.get("sandbox") == env_id for e in denials)
            # One denied curl is two decisions: the policy DNS refuses the
            # name (no port), then the connection is denied (port, binary).
            # The connection is recorded once; no record twice.
            connections = {
                host: [
                    e
                    for e in denials
                    if e.attributes.get("host") == host
                    and e.attributes.get("port") == 443
                    and e.attributes.get("binary") == "/usr/bin/curl"
                ]
                for host in (ASKED, ADDED)
            }
            assert {h: len(found) for h, found in connections.items()} == {
                ASKED: 1,
                ADDED: 1,
            }, connections
            assert all(e.attributes.get("host") in (ASKED, ADDED) for e in denials), [
                e.attributes for e in denials
            ]
            assert len(denials) <= 4, [e.attributes for e in denials]
            # No allowed connection: each network or HTTP record is a denial.
            assert all(
                e.event_type in DENIED_EVENTS
                for e in events
                if e.attributes.get("ocsf_class") in (4001, 4002)
            )
            # ABI's own gateway calls are not "changes outside ABI".
            outside = of("sandbox.gateway.change_outside_abi")
            assert outside == [], [e.attributes for e in outside]
            types: dict[str, int] = {}
            for event in events:
                types[event.event_type] = types.get(event.event_type, 0) + 1
            _say(f"activity log, as the platform admin: {dict(sorted(types.items()))}")
            _say(
                f"sandbox_policy.updated by the workspace admin (workspace) and the "
                f"organisation admin (organisation); sandbox_access.approved by the "
                f"workspace admin, scope sandbox; sandbox_access.refused by engine; "
                f"denied connections for the owner: {ASKED} 1, {ADDED} 1 (with "
                f"their DNS refusals: {len(denials)} records, {len(set(uids))} "
                f"distinct metadata.uid); gateway changes outside ABI: {len(outside)}"
            )
            _say(f"receiver answers by status: {dict(sorted(served.answers.items()))}")
        finally:
            if env_id is not None:
                with call(owner, ws):
                    ce.delete(workspace_id=env_id)
            service.stop_runner()

        # -- the sandbox is gone; its supervisor's last retries are not recorded ---
        assert env_id is not None
        with call(owner, ws), pytest.raises(WorkspaceNotFoundError):
            ce.get_status(workspace_id=env_id)
        time.sleep(15)
        failures = [
            e
            for e in _activity(log, platform_admin, h)
            if e.event_type == "sandbox.authentication.failed"
        ]
        assert failures == [], [e.attributes for e in failures]
        # The receiver got the retries, and dropped each one (not: none came).
        assert dropped_retries, "no stale-token failure came after the delete"
        _say(
            f"sandbox deleted; the receiver dropped {len(dropped_retries)} stale-token "
            f"failures of its supervisor; no sandbox.authentication.failed in the 15 s "
            f"after"
        )
    adapter.close()
