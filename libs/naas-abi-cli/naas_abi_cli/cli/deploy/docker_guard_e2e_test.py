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
        _docker("rm", "-f", f"{name}-docker", f"{name}-runner", *leftovers, check=False)
        _docker("network", "rm", ci, internal, check=False)


def _run_workflow(
    stack: dict[str, str], tmp_path: Path, workflow: str, guarded: bool
) -> str:
    """`act_runner exec` of one workflow: through the guard, or on the host's
    socket as the stack ran before it."""
    repo = tmp_path / "repo"
    (repo / ".forgejo/workflows").mkdir(parents=True)
    (repo / ".forgejo/workflows/ci.yml").write_text(workflow, encoding="utf-8")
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
