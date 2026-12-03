"""The OpenShell adapter against a real gateway on Kubernetes.

Skipped unless ``OPENSHELL_K8S_LIVE_TEST=1``. It needs the gateway of
``.deploy/kubernetes/openshell`` (OIDC on, the engine an mTLS operator),
reached over direct TLS, and ``kubectl`` with a context of its cluster.
``.deploy/kubernetes/openshell/live/k3d_live_test.sh`` makes such a cluster
and runs this test. Settings, by environment variable:

- ``OPENSHELL_LIVE_GATEWAY``: ``host:port`` of the gateway;
  ``OPENSHELL_LIVE_SERVER_NAME``: the name to check in its certificate, when
  the address is not in it (optional);
- ``OPENSHELL_LIVE_DOTENV``: the dotenv file of the secret service. It holds
  ``OPENSHELL_CA_CERT``, ``OPENSHELL_CLIENT_CERT`` and ``OPENSHELL_CLIENT_KEY``
  (the operator certificate, read by name only) and the test value
  ``ABI_LIVE_TEST_SECRET``, which the test grants to the sandbox;
- ``OPENSHELL_LIVE_IMAGE``: ``<name>@sha256:<digest>``, with ``curl`` and
  ``python3``;
- ``OPENSHELL_LIVE_RUNTIME_CLASS``: the runtime class that the sandbox pod must
  have (the chart's ``server.defaultRuntimeClassName``);
- ``OPENSHELL_LIVE_GATEWAY_NAMESPACE``: the gateway's namespace;
- ``OPENSHELL_LIVE_NODE_EXEC`` (optional): a command that runs a shell on the
  sandbox's node as root, such as ``docker exec -i <k3d node>``. With it, the
  leak checks read the sandbox from the node (every process and file); without
  it, through ``kubectl exec`` as the sandbox's user.

The test prints what it checked, never a value.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess  # nosec B404 - kubectl and the node shell, for the checks
import time
from typing import Any

import pytest

LIVE = os.environ.get("OPENSHELL_K8S_LIVE_TEST") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="OPENSHELL_K8S_LIVE_TEST is not 1")

TEST_SECRET = "ABI_LIVE_TEST_SECRET"
ECHO_PROFILE = {
    "id": "abi-live-test-key",
    "display_name": "A test key (live test)",
    "category": "other",
    "credentials": [
        {
            "name": "api_key",
            "env_vars": ["ABI_LIVE_KEY"],
            "required": True,
            "auth_style": "header",
            "header_name": "x-api-key",
        }
    ],
    "endpoints": [
        {
            "host": "example.com",
            "port": 443,
            "protocol": "rest",
            "access": "read-only",
            "enforcement": "enforce",
        }
    ],
    "binaries": ["/usr/bin/curl"],
}
SANDBOX_POLICIES = {
    "openshell-sandbox-ssh",
    "openshell-sandbox-workloads",
    "openshell-sandbox-supervisors",
}


def _say(what: str) -> None:
    print(f"[k8s-live] {what}", flush=True)


def _kubectl(*args: str) -> Any:
    out = subprocess.run(  # nosec B603 B607 - fixed kubectl arguments
        ["kubectl", *args, "-o", "json"], capture_output=True, check=True
    ).stdout
    return json.loads(out)


def _telemetry(pod: dict[str, Any]) -> list[str]:
    return [
        str(env.get("value"))
        for container in pod["spec"]["containers"]
        for env in container.get("env") or ()
        if env.get("name") == "OPENSHELL_TELEMETRY_ENABLED"
    ]


def _node_scan(namespace: str, pod: str, value: bytes) -> tuple[int, list[str]]:
    """Processes of the node whose environment holds ``value``, and files of
    the sandbox's container (where a process can write, and /etc) that hold
    it. The value goes on standard input, never in an argument."""
    node = shlex.split(os.environ["OPENSHELL_LIVE_NODE_EXEC"])
    script = f"""set -e
v=$(cat)
id=$(crictl ps -q --name agent --label io.kubernetes.pod.namespace={namespace} --label io.kubernetes.pod.name={pod})
pid=$(crictl inspect -o go-template --template '{{{{.info.pid}}}}' "$id")
n=0
for f in /proc/[0-9]*/environ; do
  if tr '\\0' '\\n' < "$f" 2>/dev/null | grep -qF -- "$v"; then n=$((n+1)); fi
done
echo "environ $n"
cd "/proc/$pid/root"
for d in sandbox tmp var/tmp etc home root run; do
  [ -d "$d" ] && grep -rlF -- "$v" "$d" 2>/dev/null | sed 's/^/file /' || true
done
"""
    out = subprocess.run(  # nosec B603 - fixed command, the value on stdin
        [*node, "sh", "-c", script], input=value, capture_output=True, check=True
    ).stdout.decode()
    environs = int(out.split("environ ", 1)[1].split()[0])
    files = [line[5:] for line in out.splitlines() if line.startswith("file ")]
    return environs, files


def _pod_scan(namespace: str, pod: str, value: bytes) -> tuple[int, list[str]]:
    """The same checks through ``kubectl exec``, as the sandbox's user."""
    script = r"""v=$(cat); n=0
for f in /proc/[0-9]*/environ; do
  if tr '\0' '\n' < "$f" 2>/dev/null | grep -qF -- "$v"; then n=$((n+1)); fi
done
echo "environ $n"
for d in /sandbox /tmp /var/tmp /etc /home /root /run; do
  [ -d "$d" ] && grep -rlF -- "$v" "$d" 2>/dev/null | sed 's/^/file /'
done
true
"""
    out = subprocess.run(  # nosec B603 B607 - fixed command, the value on stdin
        [
            "kubectl",
            "exec",
            "-i",
            "-n",
            namespace,
            pod,
            "-c",
            "agent",
            "--",
            "sh",
            "-c",
            script,
        ],
        input=value,
        capture_output=True,
        check=True,
    ).stdout.decode()
    environs = int(out.split("environ ", 1)[1].split()[0])
    files = [line[5:] for line in out.splitlines() if line.startswith("file ")]
    return environs, files


async def _run(
    ce: Any, env_id: str, argv: list[str], **kw: Any
) -> tuple[bytes, int | None]:
    process = await ce.open_process(workspace_id=env_id, argv=argv, **kw)
    out = b""
    while (item := await process.read()) is not None:
        out += item.data
    return out, process.exit_code


def test_live_kubernetes_sandbox() -> None:
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
        OpenShellAdapter,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        WorkspaceNotFoundError,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
        CodingEnvironmentService,
    )
    from naas_abi_core.services.iam.names import anywhere
    from naas_abi_core.services.iam.tests.authorization_contract import (
        contract_iam,
        wire,
    )
    from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
    from naas_abi_core.services.secret.adaptors.secondary.dotenv_secret_secondaryadaptor import (
        DotenvSecretSecondaryAdaptor,
    )
    from naas_abi_core.services.secret.Secret import Secret
    from naas_abi_sdk.openshell import profile_message
    from naas_abi_sdk.openshell import stubs as _openshell

    env = os.environ
    image = env["OPENSHELL_LIVE_IMAGE"]
    runtime_class = env["OPENSHELL_LIVE_RUNTIME_CLASS"]
    scan = _node_scan if env.get("OPENSHELL_LIVE_NODE_EXEC") else _pod_scan

    # -- services, as an engine wires them: the TLS material by name ---------------
    iam = contract_iam()
    h = IAMHarness(iam)
    store = DotenvSecretSecondaryAdaptor(
        path=env["OPENSHELL_LIVE_DOTENV"], read_only=True
    )
    secret = wire(Secret([store]), iam)
    adapter = OpenShellAdapter(
        gateway=env["OPENSHELL_LIVE_GATEWAY"],
        ca_cert_secret="OPENSHELL_CA_CERT",
        client_cert_secret="OPENSHELL_CLIENT_CERT",
        client_key_secret="OPENSHELL_CLIENT_KEY",
        server_name=env.get("OPENSHELL_LIVE_SERVER_NAME") or None,
        templates=[{"id": "agents", "image": image}],
        egress=[
            {
                "host": "example.com",
                "binaries": ["/usr/bin/curl"],
                "access": "read-only",
            }
        ],
        ready_timeout_seconds=300.0,
    )
    ce = wire(CodingEnvironmentService(adapter), iam, secret=secret)

    alice = h.user("alice-k8s-live")
    h.grant(
        alice.id,
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{alice.id}/*"),
        ),
        statement("Allow", ["secret:Use"], [f"abi:secret:secret/{TEST_SECRET}"]),
    )
    as_alice = h.context(actor="api", on_behalf_of=alice)
    suffix = str(int(time.time()))[-6:]

    me = adapter._own_identity()
    _say(
        f"engine identity: subject {me.subject}, provider {me.identity_provider}, "
        f"roles {list(me.roles)}, operator {adapter._is_operator()}"
    )
    assert adapter._is_operator()

    env_id = None
    try:
        # -- provision: digest-pinned image, in the workspace's namespace ------------
        with use_call_context(as_alice):
            ce.ensure_user(email="alice@example.com", username="alice")
            status = ce.provision(template_id="agents", name=f"k8s-{suffix}")
        env_id = status.id
        workspace, _sandbox = env_id.split(".")
        _say(f"sandbox {env_id} {status.phase} from {image.split('@')[1][:19]}...")
        members = adapter._rpc(
            "ListWorkspaceMembers",
            _openshell()[1].ListWorkspaceMembersRequest(
                workspace_scope=adapter._selector(workspace)
            ),
        ).members
        assert [m.principal_subject for m in members] == []
        _say("workspace members: none (the operator needs no membership)")

        # -- the Kubernetes objects --------------------------------------------------
        (namespace,) = [
            n["metadata"]["name"]
            for n in _kubectl(
                "get", "namespaces", "-l", f"openshell.ai/sandbox-workspace={workspace}"
            )["items"]
        ]
        pods = _kubectl("get", "pods", "-n", namespace)["items"]
        (workload,) = [
            p
            for p in pods
            if p["metadata"]["labels"].get("openshell.ai/boundary-role") == "workload"
        ]
        supervisors = [
            p
            for p in pods
            if p["metadata"]["labels"].get("openshell.ai/boundary-role") == "supervisor"
        ]
        policies = {
            p["metadata"]["name"]
            for p in _kubectl("get", "networkpolicies", "-n", namespace)["items"]
        }
        gateway_pods = _kubectl(
            "get",
            "pods",
            "-n",
            env["OPENSHELL_LIVE_GATEWAY_NAMESPACE"],
            "-l",
            "app.kubernetes.io/name=openshell",
        )["items"]
        assert workload["spec"].get("runtimeClassName") == runtime_class
        assert workload["spec"]["containers"][0]["image"] == image
        assert SANDBOX_POLICIES <= policies, policies
        assert supervisors and all(_telemetry(p) == ["false"] for p in supervisors)
        assert gateway_pods and all(_telemetry(p) == ["false"] for p in gateway_pods)
        _say(
            f"pod {workload['metadata']['name']} in namespace {namespace} "
            f"(OpenShell workspace {workspace}), runtimeClassName {runtime_class}"
        )
        _say(f"NetworkPolicies in {namespace}: {', '.join(sorted(policies))}")
        _say(
            "OPENSHELL_TELEMETRY_ENABLED: gateway "
            f"{[_telemetry(p) for p in gateway_pods]}, supervisor {[_telemetry(p) for p in supervisors]}"
        )

        # -- processes -----------------------------------------------------------------
        async def processes() -> tuple[bytes, int | None, int | None]:
            cat = await ce.open_process(workspace_id=env_id, argv=["cat"])
            await cat.write(b"ping\n")
            await cat.close_stdin()
            echoed = b""
            while (item := await cat.read()) is not None:
                echoed += item.data
            _out, code = await _run(ce, env_id, ["sh", "-c", "exit 3"])
            return echoed, cat.exit_code, code

        with use_call_context(as_alice):
            echoed, cat_code, three = asyncio.run(processes())
        assert echoed == b"ping\n" and cat_code == 0 and three == 3
        _say("processes: stdin 'ping' echoed on stdout, exit 0; 'exit 3' gives 3")

        # -- egress ---------------------------------------------------------------------
        curl = 'curl -s -o /dev/null -w "%{http_code}" --max-time 15 '
        with use_call_context(as_alice):
            allowed, _ = asyncio.run(
                _run(ce, env_id, ["sh", "-c", curl + "https://example.com"])
            )
            denied, _ = asyncio.run(
                _run(ce, env_id, ["sh", "-c", curl + "https://github.com"])
            )
            _wrong, wrong_code = asyncio.run(
                _run(
                    ce,
                    env_id,
                    [
                        "python3",
                        "-c",
                        "import urllib.request as u; u.urlopen('https://example.com', timeout=10)",
                    ],
                )
            )
        assert allowed == b"200" and denied != b"200" and wrong_code != 0
        _say(
            f"egress: example.com {allowed.decode()}, github.com {denied.decode() or 'refused'}, "
            f"python3 to example.com exit {wrong_code}"
        )

        # -- a granted secret: the sandbox sees a placeholder -----------------------------
        pb, spb = _openshell()[1], _openshell()[4]
        adapter._rpc(
            "ImportProviderProfiles",
            pb.ImportProviderProfilesRequest(
                workspace_scope=adapter._selector(workspace),
                profiles=[
                    pb.ProviderProfileImportItem(
                        profile=profile_message(pb, spb, ECHO_PROFILE), source="live"
                    )
                ],
            ),
        )
        with use_call_context(as_alice):
            grant = ce.grant_secret(
                workspace_id=env_id, key=TEST_SECRET, profile="abi-live-test-key"
            )
            seen, _ = asyncio.run(
                _run(ce, env_id, ["sh", "-c", 'printf %s "$ABI_LIVE_KEY" | cut -c1-22'])
            )
        seen = seen.strip()
        # The scan finds what is there: PATH= in environments, bookworm in /etc.
        pod_name = workload["metadata"]["name"]
        found_environs, _ = scan(namespace, pod_name, b"PATH=")
        _, found_files = scan(namespace, pod_name, b"bookworm")
        assert found_environs > 0 and any(f.startswith("etc/") for f in found_files)
        value = store.get(TEST_SECRET)
        assert value
        environs, files = scan(namespace, pod_name, value.encode())
        del value
        assert seen == b"openshell:resolve:env:" and environs == 0 and files == []
        _say(
            f"grant {grant.provider}: the sandbox sees {seen.decode()}...; "
            f"the value is in {environs} process environments and {len(files)} files "
            f"({'read from the node as root' if scan is _node_scan else 'read as the sandbox user'}; "
            f"the same scan finds PATH= in {found_environs} environments and bookworm in {len(found_files)} files)"
        )
    finally:
        if env_id is not None:
            with use_call_context(as_alice):
                ce.delete(workspace_id=env_id)

    # -- delete: no sandbox, no pod, no provider ---------------------------------------
    assert env_id is not None
    with use_call_context(as_alice), pytest.raises(WorkspaceNotFoundError):
        ce.get_status(workspace_id=env_id)
    left = adapter._providers(*env_id.split("."))
    deadline = time.monotonic() + 120
    while True:
        pods = _kubectl("get", "pods", "-n", namespace)["items"]
        claims = _kubectl("get", "sandboxes.agents.x-k8s.io", "-n", namespace)["items"]
        if (not pods and not claims) or time.monotonic() > deadline:
            break
        time.sleep(2)
    assert left == [] and pods == [] and claims == []
    _say(
        f"delete: sandbox gone, providers left {len(left)}, pods left {len(pods)}, Sandbox objects left {len(claims)}"
    )
    adapter.delete(workspace_id=env_id)
    _say("second delete: no error")
