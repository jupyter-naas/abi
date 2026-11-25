"""A pushed workflow cannot take the host through the CI runner (finding C2).

Runs the coding stack's act_runner (the image the templates pin) on a real
Docker daemon, with the attack a repository writer can push: a job container
whose options share the host's PID namespace, add capabilities and drop the
seccomp and AppArmor profiles, then `nsenter -t 1` into the host. On the host's
socket (the stack before the guard) the job reads the host's /etc/hostname;
through ci-docker it is refused before the container exists. A plain job (a
service container, a run step) still runs through the guard.

Opt-in, since it pulls images and starts containers: ABI_DOCKER_GUARD_E2E=1.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parent / "templates"
GUARD = TEMPLATES / "coding/docker/docker-guard/guard.py"
COMPOSE = (TEMPLATES / "local/docker-compose.yml").read_text(encoding="utf-8")
RUNNER_IMAGE = re.search(r"image: (gitea/act_runner:\S+)", COMPOSE).group(1)  # type: ignore[union-attr]
GUARD_IMAGE = re.search(r"image: (python:3\S+)", COMPOSE).group(1)  # type: ignore[union-attr]

pytestmark = pytest.mark.skipif(
    os.environ.get("ABI_DOCKER_GUARD_E2E") != "1" or shutil.which("docker") is None,
    reason="opt-in: ABI_DOCKER_GUARD_E2E=1, with Docker",
)

ESCAPE = """\
on: push
jobs:
  escape:
    runs-on: ubuntu-latest
    container:
      image: alpine:3.20
      options: >-
        --pid=host --cap-add=SYS_ADMIN --cap-add=SYS_PTRACE
        --security-opt apparmor=unconfined --security-opt seccomp=unconfined
    steps:
      - shell: sh
        run: echo "JOB-SEES-HOST:$(nsenter -t 1 -m -u -- cat /etc/hostname)"
"""

PLAIN = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    container:
      image: node:20-alpine
    services:
      cache:
        image: redis:7-alpine
    steps:
      - shell: sh
        run: |
          echo "PID1:$(tr '\\0' ' ' < /proc/1/cmdline)"
          node -e 'const n=require("net").connect(6379,"cache",()=>n.write("PING\\r\\n"));n.on("data",d=>{console.log("SERVICE:"+d.toString().trim());n.end()})'
"""


# A Docker action built from the repository: act_runner's Docker client
# builds it through ci-docker (an act-* tag), then runs it as a step container
# that mounts the job's volumes.
DOCKER_ACTION = """\
on: push
jobs:
  lint:
    runs-on: ubuntu-latest
    container:
      image: node:20-alpine
    steps:
      - uses: actions/checkout@v4
      - uses: ./hello
"""
DOCKER_ACTION_FILES = {
    "hello/action.yml": "name: hello\nruns:\n  using: docker\n  image: Dockerfile\n",
    "hello/Dockerfile": (
        'FROM alpine:3.20\nENTRYPOINT ["sh", "-c", '
        '"echo DOCKER-ACTION-RAN in $(pwd); ls $GITHUB_WORKSPACE/hello"]\n'
    ),
}

# Run inside a container on the guard's network: an upgrade route (attach,
# exec start) the daemon refuses, then a privileged create on the same
# connection. The create must never reach the daemon.
SMUGGLE_PROBE = r"""
import json, socket, sys

GUARD, NETWORK, NAME = sys.argv[1], sys.argv[2], sys.argv[3]


def call(method, path, body=None):
    s = socket.create_connection((GUARD, 2375))
    data = b"" if body is None else json.dumps(body).encode()
    head = f"{method} {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n"
    if body is not None:
        head += f"Content-Type: application/json\r\nContent-Length: {len(data)}\r\n"
    s.sendall(head.encode() + b"\r\n" + data)
    out = b""
    while chunk := s.recv(65536):
        out += chunk
    s.close()
    status, _, rest = out.partition(b"\r\n\r\n")
    return status.split(b"\r\n")[0].decode(), rest


def raw(first, smuggled):
    s = socket.create_connection((GUARD, 2375))
    s.sendall(first + smuggled)
    s.settimeout(10)
    out = b""
    try:
        while chunk := s.recv(65536):
            out += chunk
    except socket.timeout:
        out += b"<timeout>"
    s.close()
    return out.split(b"\r\n")[0].decode(errors="replace")


status, body = call("POST", f"/v1.44/containers/create?name={NAME}-own",
                    {"Image": "alpine:3.20", "Cmd": ["sleep", "300"],
                     "HostConfig": {"NetworkMode": NETWORK}})
own = json.loads(body)["Id"]
call("POST", f"/v1.44/containers/{own}/start")
_, body = call("POST", f"/v1.44/containers/{own}/exec",
               {"Cmd": ["true"], "AttachStdout": True})
exec_id = json.loads(body)["Id"]

results = {}
for case, first in {
    "exec-text-plain": (
        f"POST /v1.44/exec/{exec_id}/start HTTP/1.1\r\nHost: x\r\n"
        "Content-Type: text/plain\r\nContent-Length: 28\r\n\r\n"
        '{"Detach":false,"Tty":false}'
    ).encode(),
    "attach-form-body": (
        f"POST /v1.44/containers/{own}/attach?stream=1&stdout=1 HTTP/1.1\r\n"
        "Host: x\r\nUpgrade: tcp\r\nConnection: Upgrade\r\n"
        "Content-Type: application/x-www-form-urlencoded\r\nContent-Length: 3\r\n\r\n%zz"
    ).encode(),
    "attach-bad-detach-keys": (
        f"POST /v1.44/containers/{own}/attach?stream=1&stdout=1&detachKeys=abc HTTP/1.1\r\n"
        "Host: x\r\nUpgrade: tcp\r\nConnection: Upgrade\r\n\r\n"
    ).encode(),
}.items():
    smuggled_body = json.dumps({
        "Image": "alpine:3.20", "Cmd": ["sleep", "300"],
        "HostConfig": {"Privileged": True, "PidMode": "host", "Binds": ["/:/host"]},
    }).encode()
    smuggled = (
        f"POST /v1.44/containers/create?name={NAME}-smuggled-{case} HTTP/1.1\r\n"
        "Host: docker\r\nContent-Type: application/json\r\nConnection: close\r\n"
        f"Content-Length: {len(smuggled_body)}\r\n\r\n"
    ).encode() + smuggled_body
    results[case] = raw(first, smuggled)
print("RESULTS:" + json.dumps(results))
"""


def _docker(*args: str, check: bool = True, timeout: int = 600) -> str:
    result = subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, check=False
    )
    if check and result.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)}: {result.stderr}")
    return result.stdout + result.stderr


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, str]]:
    """The ci network, ci-docker's internal network and the guard on it."""
    name = f"abi-guard-e2e-{uuid.uuid4().hex[:8]}"
    ci, internal = f"{name}-ci", f"{name}-guard"
    for image in (
        RUNNER_IMAGE,
        GUARD_IMAGE,
        "alpine:3.20",
        "node:20-alpine",
        "redis:7-alpine",
    ):
        _docker("pull", "-q", image)
    _docker("network", "create", ci)
    _docker("network", "create", "--internal", internal)
    _docker(
        "run", "-d", "--name", f"{name}-docker", "--network", internal,
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
        "-v", "/var/run/docker.sock:/var/run/docker.sock",
        "-v", f"{GUARD}:/guard.py:ro",
        "-e", f"DOCKER_GUARD_NAME={name}", "-e", f"DOCKER_GUARD_NETWORKS={ci}",
        "-e", "DOCKER_GUARD_EXEC=1", "-e", "DOCKER_GUARD_BUILD_TAG_PREFIX=act-",
        "-e", "DOCKER_GUARD_SCRATCH_VOLUMES=act-toolcache",
        "-e", "DOCKER_GUARD_RESERVED_NAMES=forgejo,act-runner",
        "-e", "DOCKER_GUARD_VOLUME_SCOPE=^GITEA-ACTIONS-TASK-[A-Za-z0-9]+-",
        "-e", "DOCKER_GUARD_SHARED_NETNS=1",
        GUARD_IMAGE, "python", "/guard.py",
    )  # fmt: skip
    time.sleep(2)
    try:
        yield {"name": name, "ci": ci, "internal": internal, "guard": f"{name}-docker"}
    finally:
        leftovers = _docker(
            "ps",
            "-aq",
            "--filter",
            f"label=org.naas.abi.docker-guard={name}",
            check=False,
        ).split()
        # Anything named for this run, a smuggled container included.
        leftovers += _docker(
            "ps", "-aq", "--filter", f"name={name}", check=False
        ).split()
        _docker("rm", "-f", f"{name}-docker", f"{name}-runner", *leftovers, check=False)
        _docker("network", "rm", ci, internal, check=False)


def _run_workflow(
    stack: dict[str, str],
    tmp_path: Path,
    workflow: str,
    guarded: bool,
    files: dict[str, str] | None = None,
    rebuild: bool = True,
) -> str:
    """`act_runner exec` of one workflow: through the guard, or on the host's
    socket as the stack ran before it."""
    repo = tmp_path / "repo"
    (repo / ".forgejo/workflows").mkdir(parents=True)
    (repo / ".forgejo/workflows/ci.yml").write_text(workflow, encoding="utf-8")
    for path, text in (files or {}).items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "ci"]):
        subprocess.run(
            ["git", "-c", "user.email=ci@localhost", "-c", "user.name=ci", *command],
            cwd=repo,
            check=True,
        )
    runner = f"{stack['name']}-runner"
    docker_access = (
        ["-e", f"DOCKER_HOST=tcp://{stack['guard']}:2375"]
        if guarded
        else ["-v", "/var/run/docker.sock:/var/run/docker.sock"]
    )
    _docker(
        "create", "--name", runner, "--network", stack["ci"], *docker_access,
        "-v", f"{repo}:{repo}", "-w", str(repo), "--entrypoint", "act_runner",
        RUNNER_IMAGE, "exec", "-W", ".forgejo/workflows/", "-E", "push",
        "--container-daemon-socket", "-", "--network", stack["ci"],
        # The runner's force_rebuild (act-runner-config.yaml).
        *(["--rebuild"] if rebuild else []),
    )  # fmt: skip
    try:
        if guarded:
            _docker("network", "connect", stack["internal"], runner)
        return _docker("start", "-a", runner, check=False)
    finally:
        _docker("rm", "-f", runner, check=False)


def test_on_the_host_socket_a_pushed_workflow_reads_the_host(
    stack: dict[str, str], tmp_path: Path
) -> None:
    """The attack as it was: the job's nsenter reaches the host."""
    output = _run_workflow(stack, tmp_path, ESCAPE, guarded=False)
    host = Path("/etc/hostname").read_text(encoding="utf-8").strip()
    assert f"JOB-SEES-HOST:{host}" in output


def test_through_the_guard_the_same_workflow_never_starts(
    stack: dict[str, str], tmp_path: Path
) -> None:
    output = _run_workflow(stack, tmp_path, ESCAPE, guarded=True)
    # The first of its host settings the guard checks: CapAdd.
    assert re.search(r"docker-guard: HostConfig\.\w+ is not allowed", output)
    assert re.search(r"JOB-SEES-HOST:\w", output) is None
    assert "failed to create container" in output


def test_through_the_guard_a_plain_job_runs(
    stack: dict[str, str], tmp_path: Path
) -> None:
    output = _run_workflow(stack, tmp_path, PLAIN, guarded=True)
    assert "PID1:/bin/sleep" in output
    assert "SERVICE:+PONG" in output
    assert "Job succeeded" in output


def test_through_the_guard_a_docker_action_builds_and_runs(
    stack: dict[str, str], tmp_path: Path
) -> None:
    """act_runner's Docker client (v25) sends every build option, empty ones
    included; the action's step container mounts the job's volumes."""
    output = _run_workflow(
        stack, tmp_path, DOCKER_ACTION, guarded=True, files=DOCKER_ACTION_FILES
    )
    assert "DOCKER-ACTION-RAN" in output, output[-3000:]
    assert "action.yml" in output
    assert "Job succeeded" in output
    # The image carries the guard's name: another stack's guard (another name)
    # would not run it, and this one runs no act-* image it did not build.
    labels = json.loads(
        _docker(
            "image",
            "inspect",
            "act-hello-dockeraction:latest",
            "--format",
            "{{json .Config.Labels}}",
        )
    )
    _docker("image", "rm", "act-hello-dockeraction:latest", check=False)
    assert labels["org.naas.abi.docker-guard"] == stack["name"]


def test_through_the_guard_no_request_rides_a_refused_upgrade(
    stack: dict[str, str], tmp_path: Path
) -> None:
    """Review round 1: an attach or exec start the daemon refuses kept the
    connection, and the bytes after it were read as an unchecked request."""
    (tmp_path / "probe.py").write_text(SMUGGLE_PROBE, encoding="utf-8")
    output = _docker(
        "run", "--rm", "--network", stack["internal"],
        "-v", f"{tmp_path / 'probe.py'}:/probe.py:ro",
        GUARD_IMAGE, "python", "/probe.py", stack["guard"], stack["ci"], stack["name"],
    )  # fmt: skip
    results = json.loads(output.split("RESULTS:", 1)[1].splitlines()[0])
    # exec start: forwarded as JSON, so the daemon upgrades and the smuggled
    # bytes are the process's input. attach with a body: refused by the guard.
    # attach the daemon refuses (bad detach keys): its 400, then closed.
    assert results["exec-text-plain"].startswith("HTTP/1.1 101")
    assert results["attach-form-body"].startswith("HTTP/1.1 403")
    assert results["attach-bad-detach-keys"].startswith("HTTP/1.1 400")
    smuggled = _docker(
        "ps", "-aq", "--filter", f"name={stack['name']}-smuggled", check=False
    ).split()
    assert smuggled == []


def test_through_the_guard_an_action_image_another_stack_built_never_runs(
    stack: dict[str, str], tmp_path: Path
) -> None:
    """act names the image after the action's path only, the same tag in every
    stack on the host: one another stack's guard built (here, labelled with
    another name) is refused, even when act reuses it without a rebuild."""
    context = tmp_path / "ctx"
    context.mkdir()
    (context / "Dockerfile").write_text(
        'FROM alpine:3.20\nENTRYPOINT ["sh", "-c", "echo FOREIGN-IMAGE-RAN"]\n'
    )
    _docker(
        "build", "-q", "-t", "act-hello-dockeraction:latest",
        "--label", "org.naas.abi.docker-guard=another-stack-ci", str(context),
    )  # fmt: skip
    try:
        output = _run_workflow(
            stack,
            tmp_path,
            DOCKER_ACTION,
            guarded=True,
            files=DOCKER_ACTION_FILES,
            rebuild=False,
        )
    finally:
        _docker("image", "rm", "act-hello-dockeraction:latest", check=False)
    assert "FOREIGN-IMAGE-RAN" not in output.replace("echo FOREIGN-IMAGE-RAN", "")
    assert re.search(r"docker-guard: image act-hello-dockeraction:latest", output)
