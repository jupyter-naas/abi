"""No coding workspace reaches another (finding Cn4), on a real Docker daemon.

Runs `coder-docker` (the guard, as the templates run it) next to three hub
containers labelled as the stack's Compose services (coder, forgejo, abi) on
the coding network, and makes workspaces through the guard with the calls
Terraform's Docker provider sends: create on the default bridge, disconnect
it, connect the coding network, start. Each workspace serves its exec
sidecar (8378) and a dev server (3000) on every interface.

- Through a guard that shares the coding network (the stack before), one
  workspace reaches another's dev server.
- Through the isolating guard, it reaches no other workspace, by name or by
  address, and still reaches coderd, Forgejo and the API, which still reaches
  every sidecar by its container name, and keeps its own default route.
- A workspace named after another's container is refused; a hub recreated
  rejoins; a removed workspace's network goes.
- With `terraform` on PATH, the workspace template's container block applies
  through the guard and plans no change afterwards.

Opt-in, since it pulls images and starts containers: ABI_DOCKER_GUARD_E2E=1.
"""

from __future__ import annotations

import http.client
import json
import os
import random
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

TEMPLATES = Path(__file__).resolve().parent / "templates"
GUARD = TEMPLATES / "coding/docker/docker-guard/guard.py"
COMPOSE = (TEMPLATES / "local/docker-compose.yml").read_text(encoding="utf-8")
GUARD_IMAGE = re.search(r"image: (python:3\S+)", COMPOSE).group(1)  # type: ignore[union-attr]
LABEL = "org.naas.abi.docker-guard"
HUB_PORTS = {"coder": 7080, "forgejo": 3000, "abi": 9879}

pytestmark = pytest.mark.skipif(
    os.environ.get("ABI_DOCKER_GUARD_E2E") != "1" or shutil.which("docker") is None,
    reason="opt-in: ABI_DOCKER_GUARD_E2E=1, with Docker",
)

# Answers every GET with its label and the port asked, on each port given.
SERVER = """
import http.server, sys, threading
text = sys.argv[1]
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = f"{text}:{self.server.server_address[1]}".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
servers = [http.server.ThreadingHTTPServer(("0.0.0.0", int(p)), Handler) for p in sys.argv[2:]]
for server in servers[1:]:
    threading.Thread(target=server.serve_forever, daemon=True).start()
servers[0].serve_forever()
"""

# GET http://<host>:<port>/ from inside a container: OK:<answer> or FAIL:<why>.
PROBE = """
import sys, urllib.request
try:
    with urllib.request.urlopen(f"http://{sys.argv[1]}:{sys.argv[2]}/", timeout=3) as r:
        print("OK:" + r.read().decode())
except Exception as error:
    print(f"FAIL:{type(error).__name__}:{error}")
"""


def _docker(*args: str, check: bool = True, timeout: int = 600) -> str:
    result = subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, check=False
    )
    if check and result.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)}: {result.stderr}")
    return result.stdout + result.stderr


class GuardClient:
    """A Docker API client of one guard, as coderd's provisioner is."""

    def __init__(self, port: int):
        self.port = port

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            payload = None if body is None else json.dumps(body).encode()
            headers = {"Content-Type": "application/json"} if payload else {}
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            data = response.read()
            try:
                return response.status, json.loads(data) if data else None
            except ValueError:
                return response.status, data.decode(errors="replace")
        finally:
            connection.close()

    def workspace(self, name: str, network: str, **top: Any) -> tuple[int, Any]:
        """Terraform's Docker provider's calls for the workspace template."""
        status, made = self.call(
            "POST",
            f"/v1.47/containers/create?name={name}",
            {
                # As the template: no hostname, Docker's is the short id.
                "Image": GUARD_IMAGE,
                "Cmd": ["python", "-c", SERVER, f"WS:{name}", "8378", "3000"],
                "HostConfig": {"NetworkMode": "bridge", "CapDrop": ["CAP_NET_RAW"]},
                **top,
            },
        )
        if status != 201:
            return status, made
        ident = made["Id"]
        for method, path, body in (
            ("POST", "/v1.47/networks/bridge/disconnect", {"Container": ident}),
            (
                "POST",
                f"/v1.47/networks/{network}/connect",
                {"Container": ident, "EndpointConfig": {"Aliases": []}},
            ),
            ("POST", f"/v1.47/containers/{ident}/start", None),
        ):
            status, answer = self.call(method, path, body)
            assert status in (200, 204), (path, status, answer)
        return 201, made


def _start_guard(name: str, network: str, coding: str, isolate: str | None) -> int:
    env = [
        "-e", f"DOCKER_GUARD_NAME={name}",
        "-e", f"DOCKER_GUARD_NETWORKS={coding}",
        "-e", "DOCKER_GUARD_RESERVED_NAMES=coder,forgejo,abi",
    ]  # fmt: skip
    if isolate:
        env += [
            "-e", f"DOCKER_GUARD_WORKSPACE_SUBNETS={isolate}",
            "-e", "DOCKER_GUARD_HUBS=coder,forgejo,abi",
            "-e", "DOCKER_GUARD_RECONCILE_SECONDS=2",
        ]  # fmt: skip
    _docker(
        "run", "-d", "--name", name, "--network", network, "-p", "127.0.0.1::2375",
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
        "-v", "/var/run/docker.sock:/var/run/docker.sock",
        "-v", f"{GUARD}:/guard.py:ro",
        *env, GUARD_IMAGE, "python", "/guard.py",
    )  # fmt: skip
    port = int(
        _docker("port", name, "2375/tcp").strip().splitlines()[0].rsplit(":", 1)[1]
    )
    client = GuardClient(port)
    for _ in range(50):
        try:
            if client.call("GET", "/_ping")[0] == 200:
                return port
        except OSError:
            pass
        time.sleep(0.2)
    raise AssertionError(_docker("logs", name, check=False))


def _start_hub(project: str, service: str, coding: str) -> str:
    name = f"{project}-{service}-1"
    _docker(
        "run", "-d", "--name", name, "--network", coding, "--network-alias", service,
        "--label", f"com.docker.compose.project={project}",
        "--label", f"com.docker.compose.service={service}",
        GUARD_IMAGE, "python", "-c", SERVER, f"HUB:{service}", str(HUB_PORTS[service]),
    )  # fmt: skip
    return name


def _get(container: str, host: str, port: int) -> str:
    output = _docker("exec", container, "python", "-c", PROBE, host, str(port))
    return output.strip().splitlines()[-1]


def _ip(container: str) -> str:
    networks = json.loads(
        _docker("inspect", container, "--format", "{{json .NetworkSettings.Networks}}")
    )
    (settings,) = networks.values()
    return settings["IPAddress"]


def _networks(container: str) -> set[str]:
    return set(
        json.loads(
            _docker(
                "inspect", container, "--format", "{{json .NetworkSettings.Networks}}"
            )
        )
    )


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    name = f"abi-iso-e2e-{uuid.uuid4().hex[:8]}"
    coding, guard_net = f"{name}_coding", f"{name}-guard"
    # A pool of its own for the run, away from the stacks on this host.
    pool = f"10.254.{random.randrange(256)}.0/24"
    _docker("pull", "-q", GUARD_IMAGE)
    _docker("network", "create", coding)
    _docker("network", "create", guard_net)
    hubs = {service: _start_hub(name, service, coding) for service in HUB_PORTS}
    isolating = GuardClient(_start_guard(f"{name}-coder", guard_net, coding, pool))
    shared = GuardClient(_start_guard(f"{name}-shared", guard_net, coding, None))
    try:
        yield {
            "name": name,
            "coding": coding,
            "pool": pool,
            "hubs": hubs,
            "isolating": isolating,
            "shared": shared,
        }
    finally:
        for guard_name in (f"{name}-coder", f"{name}-shared"):
            leftovers = _docker(
                "ps", "-aq", "--filter", f"label={LABEL}={guard_name}", check=False
            ).split()
            if leftovers:
                _docker("rm", "-f", *leftovers, check=False)
        _docker("rm", "-f", f"{name}-coder", f"{name}-shared", check=False)
        _docker("rm", "-f", *hubs.values(), f"{name}-abi-1", check=False)
        own = _docker(
            "network",
            "ls",
            "-q",
            "--filter",
            f"label={LABEL}={name}-coder",
            check=False,
        ).split()
        _docker("network", "rm", *own, coding, guard_net, check=False)


@pytest.fixture(scope="module")
def workspaces(stack: dict[str, Any]) -> dict[str, str]:
    made = {}
    for who in ("alice", "bob"):
        container = f"{stack['name']}-{who}-ws1"
        status, answer = stack["isolating"].workspace(container, stack["coding"])
        assert status == 201, answer
        made[who] = container
    for who in ("carol", "dave"):
        container = f"{stack['name']}-{who}-shared"
        status, answer = stack["shared"].workspace(container, stack["coding"])
        assert status == 201, answer
        made[who] = container
    time.sleep(2)
    return made


def test_on_one_shared_network_a_workspace_reaches_another(
    workspaces: dict[str, str],
) -> None:
    """The finding, as the stack was: Carol reaches Dave's dev server."""
    dave = workspaces["dave"]
    assert _get(workspaces["carol"], dave, 3000) == f"OK:WS:{dave}:3000"


def test_an_isolated_workspace_reaches_no_other_workspace(
    stack: dict[str, Any], workspaces: dict[str, str]
) -> None:
    alice, bob = workspaces["alice"], workspaces["bob"]
    assert _networks(alice) == {f"{stack['name']}-coder-ws-{_id(alice)[:12]}"}
    for target in (bob, _ip(bob), workspaces["dave"], _ip(workspaces["dave"])):
        for port in (3000, 8378):
            _assert_unreachable(_get(alice, target, port))
    # Nor does a workspace on the shared network reach an isolated one.
    _assert_unreachable(_get(workspaces["carol"], _ip(alice), 3000))


def _assert_unreachable(answer: str) -> None:
    """No name, or no packet through: a refused connection would mean the
    workspace reached the other's address."""
    assert answer.startswith("FAIL:"), answer
    assert "refused" not in answer.lower(), answer
    assert re.search(r"timed out|Try again|does not resolve|not known", answer), answer


def test_each_workspace_still_reaches_the_hubs(workspaces: dict[str, str]) -> None:
    for who in ("alice", "bob"):
        for service, port in HUB_PORTS.items():
            answer = _get(workspaces[who], service, port)
            assert answer == f"OK:HUB:{service}:{port}", (who, service, answer)


def test_the_api_reaches_every_sidecar_by_its_container_name(
    stack: dict[str, Any], workspaces: dict[str, str]
) -> None:
    abi = stack["hubs"]["abi"]
    for who in ("alice", "bob"):
        container = workspaces[who]
        assert _get(abi, container, 8378) == f"OK:WS:{container}:8378"


def test_the_hubs_keep_their_own_default_route(stack: dict[str, Any]) -> None:
    gateway = json.loads(
        _docker(
            "network", "inspect", stack["coding"], "--format", "{{json .IPAM.Config}}"
        )
    )[0]["Gateway"]
    for hub in stack["hubs"].values():
        routes = _docker("exec", hub, "ip", "route")
        assert re.search(
            rf"^default via {re.escape(gateway)} ", routes, re.MULTILINE
        ), routes


def test_a_create_with_two_names_is_refused(
    stack: dict[str, Any], workspaces: dict[str, str]
) -> None:
    """Review round 1: Docker names the container after the first `name`; a
    guard that checked another let a hostname naming Bob's container through."""
    first = f"{stack['name']}-alice-first"
    status, answer = stack["isolating"].call(
        "POST",
        f"/v1.47/containers/create?name={first}&name={workspaces['bob']}",
        {"Image": GUARD_IMAGE, "Hostname": workspaces["bob"]},
    )
    assert status == 403 and "one name" in answer["message"]
    assert not _docker("ps", "-aq", "--filter", f"name={first}", check=False).strip()


def test_a_workspace_named_after_another_is_refused(
    stack: dict[str, Any], workspaces: dict[str, str]
) -> None:
    """#913's security review: a hostname naming Bob's container would make
    the API's call to Bob's sidecar, with Bob's secret, reach this one."""
    status, answer = stack["isolating"].call(
        "POST",
        f"/v1.47/containers/create?name={stack['name']}-alice-x",
        {"Image": GUARD_IMAGE, "Hostname": workspaces["bob"]},
    )
    assert status == 403 and "container name" in answer["message"]
    assert not _docker(
        "ps", "-aq", "--filter", f"name={stack['name']}-alice-x", check=False
    ).strip()


def test_the_loop_moves_older_workspaces_unless_they_answer_for_another(
    stack: dict[str, Any], workspaces: dict[str, str]
) -> None:
    """Review round 1: workspaces made before the upgrade sit on `coding`. The
    loop moves each to its own network, but not one whose hostname (the old
    template's: its workspace name) names another container: the API, on
    every workspace network, would resolve Bob's sidecar to it."""
    made = {}
    for who, hostname in (("frank", None), ("grace", workspaces["bob"])):
        container = f"{stack['name']}-{who}-old"
        _docker(
            "run", "-d", "--name", container, "--network", stack["coding"],
            "--label", f"{LABEL}={stack['name']}-coder",
            *(["--hostname", hostname] if hostname else []),
            GUARD_IMAGE, "python", "-c", SERVER, f"WS:{container}", "8378",
        )  # fmt: skip
        made[who] = container
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and stack["coding"] in _networks(made["frank"]):
        time.sleep(1)
    time.sleep(3)
    (own,) = _networks(made["frank"])
    assert own == f"{stack['name']}-coder-ws-{_id(made['frank'])[:12]}"
    assert _networks(made["grace"]) == {stack["coding"]}
    logs = _docker("logs", f"{stack['name']}-coder")
    assert f"{made['grace']}" in logs and "answers for" in logs
    _docker("rm", "-f", *made.values())


def test_a_recreated_hub_rejoins_every_workspace(
    stack: dict[str, Any], workspaces: dict[str, str]
) -> None:
    """`docker compose up` recreates the API: the guard's loop joins the new
    container to each workspace's network within seconds."""
    _docker("rm", "-f", stack["hubs"]["abi"])
    stack["hubs"]["abi"] = _start_hub(stack["name"], "abi", stack["coding"])
    deadline = time.monotonic() + 30
    answer = ""
    while time.monotonic() < deadline:
        answer = _get(workspaces["alice"], "abi", 9879)
        if answer.startswith("OK:"):
            break
        time.sleep(1)
    assert answer == "OK:HUB:abi:9879"
    bob = workspaces["bob"]
    assert _get(stack["hubs"]["abi"], bob, 8378) == f"OK:WS:{bob}:8378"


def test_removing_a_workspace_removes_its_network(
    stack: dict[str, Any], workspaces: dict[str, str]
) -> None:
    bob = workspaces["bob"]
    (own,) = _networks(bob)
    status, _ = stack["isolating"].call(
        "DELETE", f"/v1.47/containers/{bob}?force=1&v=1"
    )
    assert status == 204
    assert not _docker("network", "ls", "-q", "--filter", f"name=^{own}$").strip()


TERRAFORM = """
terraform {
  required_providers {
    docker = { source = "kreuzwerker/docker" }
  }
}

provider "docker" {
  host = "tcp://127.0.0.1:%(port)d"
}

locals {
  container_name = "%(name)s"
}

resource "docker_image" "main" {
  name         = "%(image)s"
  keep_locally = true
}

resource "docker_container" "workspace" {
  image    = docker_image.main.name
  name     = local.container_name
  command  = ["python", "-c", %(server)s, "WS:%(name)s", "8378", "3000"]
  capabilities {
    drop = ["CAP_NET_RAW"]
  }
  networks_advanced {
    name = "%(network)s"
  }
}
"""


def _id(container: str) -> str:
    return _docker("inspect", container, "--format", "{{.Id}}").strip()


@pytest.mark.skipif(shutil.which("terraform") is None, reason="needs terraform")
def test_the_template_applies_through_the_guard_and_plans_no_change(
    stack: dict[str, Any], workspaces: dict[str, str], tmp_path: Path
) -> None:
    """Terraform's Docker provider does not read networks_advanced back: the
    move to the workspace's own network plans no change, and the workspace
    is isolated as one made by hand."""
    # 71 characters, as coder-<32-character owner>-<32-character workspace>:
    # longer than a hostname may be (64), which the template sets no more.
    name = f"{stack['name']}-erin-"
    name += "w" * (71 - len(name))
    (tmp_path / "main.tf").write_text(
        TERRAFORM
        % {
            "port": stack["isolating"].port,
            "name": name,
            "image": GUARD_IMAGE,
            "server": json.dumps(SERVER),
            "network": stack["coding"],
        },
        encoding="utf-8",
    )

    def terraform(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["terraform", *args, "-no-color"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )

    init = terraform("init", "-input=false")
    assert init.returncode == 0, init.stdout + init.stderr
    try:
        apply = terraform("apply", "-auto-approve", "-input=false")
        assert apply.returncode == 0, apply.stdout + apply.stderr
        own = f"{stack['name']}-coder-ws-{_id(name)[:12]}"
        assert _networks(name) == {own}
        plan = terraform("plan", "-detailed-exitcode", "-input=false")
        assert plan.returncode == 0, plan.stdout + plan.stderr
        time.sleep(2)
        assert _get(name, "forgejo", 3000) == "OK:HUB:forgejo:3000"
        _assert_unreachable(_get(name, workspaces["alice"], 3000))
        # A name of 71 characters is no DNS label (63 at most): the API reaches
        # such a workspace by its short id here. The naming scheme is #917's.
        short = _id(name)[:12]
        assert _get(stack["hubs"]["abi"], short, 8378) == f"OK:WS:{name}:8378"
    finally:
        destroy = terraform("destroy", "-auto-approve", "-input=false")
    assert destroy.returncode == 0, destroy.stdout + destroy.stderr
    assert not _docker("network", "ls", "-q", "--filter", f"name=^{own}$").strip()
