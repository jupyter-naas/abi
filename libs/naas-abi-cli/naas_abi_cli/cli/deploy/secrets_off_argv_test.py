"""Secrets stay off the command line of the stacks' scripts (#915, Hn4).

A process's arguments are public on its host: `ps` shows them to every user,
and a container's processes are processes of the host. Fuseki's health check,
its compaction sidecar and the backup scripts hand the admin password to curl
through its config on stdin (`-K -`), never `-u admin:<password>`.

Each script runs here with a stand-in curl that records its arguments and its
stdin.
"""

from __future__ import annotations

import base64
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from naas_abi_cli.cli.deploy.local import setup_local_deploy

REPO = Path(__file__).resolve().parents[5]
TEMPLATES = Path(__file__).resolve().parent / "templates"
PASSWORD = "pw-of-the-test-0123456789"

FAKE_CURL = """#!/bin/sh
n=$(ls "$CURL_LOG" | wc -l)
printf '%s\\n' "$@" > "$CURL_LOG/$n.args"
cat > "$CURL_LOG/$n.stdin"
case "$*" in
  *'/$/tasks/'*) echo '{"finished": "2026-11-30", "success": true}' ;;
  *POST*) echo '{"taskId": "7"}' ;;
esac
"""


@pytest.fixture
def curl(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "curl-log"
    log.mkdir()
    fake = bin_dir / "curl"
    fake.write_text(FAKE_CURL, encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return {"bin": bin_dir, "log": log}


def _env(curl: dict[str, Path], **values: str) -> dict[str, str]:
    return {
        **os.environ,
        "PATH": f"{curl['bin']}{os.pathsep}{os.environ['PATH']}",
        "CURL_LOG": str(curl["log"]),
        **values,
    }


def _calls(curl: dict[str, Path]) -> list[tuple[list[str], str]]:
    calls = []
    for args in sorted(curl["log"].glob("*.args"), key=lambda p: int(p.stem)):
        stdin = args.with_suffix(".stdin")
        calls.append(
            (
                args.read_text(encoding="utf-8").splitlines(),
                stdin.read_text(encoding="utf-8") if stdin.exists() else "",
            )
        )
    return calls


def _assert_password_on_stdin_only(calls: list[tuple[list[str], str]]) -> None:
    assert calls
    expected = base64.b64encode(f"admin:{PASSWORD}".encode()).decode()
    for args, stdin in calls:
        assert not any(PASSWORD in arg for arg in args), args
        assert not any(expected in arg for arg in args), args
        assert ["-K", "-"] == args[args.index("-K") : args.index("-K") + 2], args
        header = re.search(r'header = "Authorization: Basic ([^"]+)"', stdin)
        assert header is not None, stdin
        assert base64.b64decode(header.group(1)).decode() == f"admin:{PASSWORD}"


# ----------------------------------------------------------- the stacks


@pytest.fixture(scope="module")
def stacks(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    tmp = tmp_path_factory.mktemp("stacks")
    project = tmp / "demo"
    project.mkdir()
    setup_local_deploy(str(project), base_domain="localhost", nats=True)
    from naas_abi_cli.cli.deploy.supply_chain_test import _dokploy

    dokploy = _dokploy(tmp, "dokploy-demo")
    return {
        "local": yaml.safe_load((project / "docker-compose.yml").read_text()),
        "dokploy": yaml.safe_load((dokploy / "docker-compose.dokploy.yml").read_text()),
        "root": yaml.safe_load((REPO / "docker-compose.yml").read_text()),
    }


def _shell(command: list[str] | str) -> str:
    """A compose command or health check as the container's shell runs it."""
    if isinstance(command, list):
        if command[0] == "CMD-SHELL" or command[:1] == ["-c"]:
            command = command[1]
    assert isinstance(command, str), command
    # Compose turns `$$` into `$` before the shell runs it.
    return command.replace("$$", "$")


@pytest.mark.parametrize("stack", ["local", "dokploy", "root"])
def test_the_fuseki_health_check_keeps_its_password_off_the_command_line(
    stacks: dict, stack: str, curl: dict[str, Path]
) -> None:
    check = _shell(stacks[stack]["services"]["fuseki"]["healthcheck"]["test"])
    result = subprocess.run(
        ["sh", "-c", check],
        env=_env(curl, ADMIN_PASSWORD=PASSWORD),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    _assert_password_on_stdin_only(_calls(curl))


@pytest.mark.parametrize("stack", ["local", "dokploy"])
def test_the_fuseki_compaction_keeps_its_password_off_the_command_line(
    stacks: dict, stack: str, curl: dict[str, Path], tmp_path: Path
) -> None:
    command = stacks[stack]["services"]["fuseki-compact"]["command"]
    if isinstance(command, str):  # `-c '<script>'`
        command = ["-c", command.split(" ", 1)[1].strip()[1:-1]]
    script = _shell(command)
    # One round of the loop: the stand-in sleep stops it the second time.
    sleep = curl["bin"] / "sleep"
    sleep.write_text(
        '#!/bin/sh\n[ -f "$CURL_LOG/../slept" ] && kill "$PPID"\n'
        ': > "$CURL_LOG/../slept"\n',
        encoding="utf-8",
    )
    sleep.chmod(sleep.stat().st_mode | stat.S_IEXEC)
    subprocess.run(
        ["sh", "-c", script],
        env=_env(curl, ADMIN_PASSWORD=PASSWORD, COMPACT_INTERVAL_SECONDS="0"),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=20,
        check=False,
    )
    _assert_password_on_stdin_only(_calls(curl))


@pytest.mark.parametrize(
    "script",
    [
        REPO / "scripts/fuseki_backup.sh",
        TEMPLATES / "local/docker/fuseki/backup.sh",
    ],
)
def test_the_fuseki_backup_keeps_its_password_off_the_command_line(
    script: Path, curl: dict[str, Path]
) -> None:
    result = subprocess.run(
        ["bash", str(script), "--compact"],
        env=_env(curl, FUSEKI_ADMIN_PASSWORD=PASSWORD),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls = _calls(curl)
    # Backup and compaction, each triggered and polled.
    assert len(calls) == 4
    _assert_password_on_stdin_only(calls)
