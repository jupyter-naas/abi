"""What a project's image never receives from its build context (#915, H3).

The project Dockerfile copies the project folder (`COPY . .`), and
`abi deploy naas` pushes the image to a registry, `abi deploy dokploy` builds it
on the server. Its `.dockerignore` keeps out every `.env` (and the backups of
it), the dev and stack overlays (the broker's passwords, the auth-callout seed,
the identity provider's client secret) and private keys, at any depth: a
pattern without `**/` matches at the root only.

The matcher below follows Docker's rules (moby/patternmatcher): patterns are
rooted at the context, `**` spans folders, a pattern matching a folder matches
what it holds, the last matching line wins and `!` takes a path back. The
opt-in test at the end checks it against a real build (ABI_DOCKER_BUILD_E2E=1).
"""

from __future__ import annotations

import importlib
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from naas_abi_cli.cli.deploy.build_context import (
    BUILD_CONTEXT_EXCLUDES,
    with_build_context_excludes,
)
from naas_abi_cli.cli.deploy.dokploy import setup_dokploy_deploy

deploy_module = importlib.import_module("naas_abi_cli.cli.deploy.deploy")

PROJECT_DOCKERIGNORE = (
    Path(__file__).resolve().parents[1] / "new/templates/project/.dockerignore"
)

# Secrets and local state, where the CLI and the engine write them.
EXCLUDED = [
    ".env",
    ".env.local",
    ".env.dokploy",
    ".env.sidecar",
    "src/demo/.env",
    "src/demo/.env.production",
    ".abi-backups/deploy-local/20261130-101500/.env",
    ".abi-backups/deploy-local/20261130-101500/docker-compose.yml",
    ".abi-backups/deploy-dokploy/20261130-101500/.env.dokploy",
    ".abi/dev/dev.overlay.yaml",
    ".abi/dev/oxigraph.token",
    ".abi/stack/legacy.overlay.yaml",
    "certs/server.pem",
    "deploy/tls/server.key",
    ".git/config",
    ".venv/bin/python",
    "storage/datastore/file.txt",
]
# What the image needs: the project, the framework sources of the `.abi`
# submodule, and the CLI's .env templates (not secrets).
KEPT = [
    "pyproject.toml",
    "uv.lock",
    "config.yaml",
    "config.local.yaml",
    "Dockerfile",
    ".env.example",
    "src/demo/__init__.py",
    ".abi/libs/naas-abi-core/pyproject.toml",
    ".abi/libs/naas-abi-cli/naas_abi_cli/cli/new/templates/project/.env",
    ".abi/libs/naas-abi-cli/naas_abi_cli/cli/deploy/templates/local/.env",
]


def _regex(pattern: str) -> re.Pattern[str]:
    """A .dockerignore pattern as Docker compiles it."""
    out = "^"
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern[index + 1 : index + 2] == "*":
                index += 1
                if pattern[index + 1 : index + 2] == "/":
                    index += 1
                if index + 1 >= len(pattern):
                    out += ".*"
                else:
                    out += "(.*/)?"
            else:
                out += "[^/]*"
        elif char == "?":
            out += "[^/]"
        elif char == "\\" and index + 1 < len(pattern):
            index += 1
            out += re.escape(pattern[index])
        else:
            out += re.escape(char)
        index += 1
    return re.compile(out + "$")


def _patterns(text: str) -> list[tuple[bool, re.Pattern[str]]]:
    patterns = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        if negate:
            line = line[1:].strip()
        line = posixpath.normpath(line).lstrip("/")
        patterns.append((negate, _regex(line)))
    return patterns


def _ignored(path: str, text: str) -> bool:
    parts = path.split("/")
    prefixes = ["/".join(parts[: count + 1]) for count in range(len(parts))]
    ignored = False
    for negate, regex in _patterns(text):
        if any(regex.match(prefix) for prefix in prefixes):
            ignored = not negate
    return ignored


def test_the_matcher_reads_patterns_as_docker_does() -> None:
    # The audit's finding: `.env` matches at the root only.
    assert _ignored(".env", ".env\n")
    assert not _ignored("src/demo/.env", ".env\n")
    assert _ignored("src/demo/.env", "**/.env\n")
    assert _ignored(".abi/dev/dev.overlay.yaml", ".abi/dev\n")
    assert not _ignored(".env.example", "**/.env.*\n!**/.env.example\n")
    assert _ignored(".env.example", "!**/.env.example\n**/.env.*\n")


@pytest.mark.parametrize("path", EXCLUDED)
def test_the_project_image_receives_no_secret_and_no_local_state(path: str) -> None:
    assert _ignored(path, PROJECT_DOCKERIGNORE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", KEPT)
def test_the_project_image_receives_what_it_runs(path: str) -> None:
    assert not _ignored(path, PROJECT_DOCKERIGNORE.read_text(encoding="utf-8"))


def test_the_template_holds_every_exclude_the_commands_add() -> None:
    lines = PROJECT_DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
    for entry in BUILD_CONTEXT_EXCLUDES:
        assert entry in lines, entry


OLDER = ".env\n.env.*\n.snapshots/\n.git\n.venv\nstorage\n"


def test_an_older_project_gets_the_excludes_once() -> None:
    content = with_build_context_excludes(OLDER)
    assert content is not None
    assert with_build_context_excludes(content) is None
    assert with_build_context_excludes(content + "# a comment\n") is None
    for excluded in EXCLUDED:
        assert _ignored(excluded, content), excluded
    for kept in KEPT:
        assert not _ignored(kept, content), kept
    assert content.startswith(OLDER)


def test_an_older_project_keeps_its_exceptions_after_the_excludes() -> None:
    """A line of the block already in the file, but before a newer exclude,
    does not count: the last matching line wins."""
    content = with_build_context_excludes("!**/.env.example\n**/.env.*\n")
    assert content is not None
    assert not _ignored(".env.example", content)
    assert _ignored("src/.env", content)
    # A line the project adds after the block puts it back at the end, once.
    again = with_build_context_excludes(content + "!.env\n")
    assert again is not None and _ignored(".env", again)
    assert with_build_context_excludes(again) is None


_CONFIG = """\
api:
  title: demo
services:
  secret:
    secret_adapters:
      - adapter: "dotenv"
        config: {}
"""


def test_dokploy_adds_the_excludes_to_an_older_project(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    project.mkdir()
    (project / "config.local.yaml").write_text(_CONFIG, encoding="utf-8")
    (project / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (project / ".dockerignore").write_text(OLDER, encoding="utf-8")

    setup_dokploy_deploy(str(project), domain="example.com", nats=False)

    content = (project / ".dockerignore").read_text(encoding="utf-8")
    for excluded in EXCLUDED:
        assert _ignored(excluded, content), excluded
    for kept in KEPT:
        assert not _ignored(kept, content), kept


# ----------------------------------------------------------- abi deploy naas


class _FakeNaas:
    def __init__(self, api_key: str) -> None:
        self.spaces: list = []

    def create_registry(self, name: str) -> dict:
        return {"registry": {"uri": "registry.example/demo"}}

    def get_registry_credentials(self, name: str) -> dict:
        return {"credentials": {"username": "robot", "password": "REGISTRY-SECRET"}}

    def create_space(self, space) -> None:
        self.spaces.append(space)

    def get_space(self, name: str) -> None:
        return None


@pytest.fixture
def naas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".dockerignore").write_text(OLDER, encoding="utf-8")
    calls: list[dict] = []

    def run(command, **kwargs):
        calls.append(
            {
                "command": command,
                "input": kwargs.get("input"),
                "dockerignore": (tmp_path / ".dockerignore").read_text(
                    encoding="utf-8"
                ),
            }
        )
        stdout = b"sha256:" + b"0" * 64 if isinstance(command, str) else b""
        return SimpleNamespace(returncode=0, stdout=stdout, stderr=b"")

    monkeypatch.setattr(deploy_module.subprocess, "run", run)
    monkeypatch.setattr(deploy_module, "NaasAPIClient", _FakeNaas)
    configuration = SimpleNamespace(
        deploy=SimpleNamespace(naas_api_key="k", space_name="demo", env={})
    )
    deploy_module.NaasDeployer(configuration).deploy()
    return {"calls": calls, "project": tmp_path}


def _call(calls: list[dict], *prefix: str) -> dict:
    for call in calls:
        command = call["command"]
        if isinstance(command, list) and command[: len(prefix)] == list(prefix):
            return call
    raise AssertionError(f"no {prefix} call in {calls}")


def test_naas_deploy_logs_in_with_the_password_on_stdin(naas: dict) -> None:
    login = _call(naas["calls"], "docker", "login")
    assert "REGISTRY-SECRET" not in " ".join(login["command"])
    assert "-p" not in login["command"] and "--password" not in login["command"]
    assert "--password-stdin" in login["command"]
    assert login["input"] in ("REGISTRY-SECRET", b"REGISTRY-SECRET")


def test_naas_deploy_keeps_secrets_out_of_the_image_it_pushes(naas: dict) -> None:
    build = _call(naas["calls"], "docker", "build")
    for excluded in EXCLUDED:
        assert _ignored(excluded, build["dockerignore"]), excluded


# ------------------------------------------------- against a real build


@pytest.mark.skipif(
    os.environ.get("ABI_DOCKER_BUILD_E2E") != "1" or shutil.which("docker") is None,
    reason="builds with Docker: ABI_DOCKER_BUILD_E2E=1",
)
def test_docker_sends_what_the_matcher_says(tmp_path: Path) -> None:
    context = tmp_path / "context"
    for path in EXCLUDED + KEPT:
        target = context / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path, encoding="utf-8")
    ignore = PROJECT_DOCKERIGNORE.read_text(encoding="utf-8")
    (context / ".dockerignore").write_text(ignore, encoding="utf-8")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM scratch\nCOPY . /context\n", encoding="utf-8")
    out = tmp_path / "out"

    subprocess.run(
        [
            "docker",
            "build",
            "--quiet",
            "-f",
            str(dockerfile),
            "--output",
            f"type=local,dest={out}",
            str(context),
        ],
        check=True,
        env={**os.environ, "DOCKER_BUILDKIT": "1"},
    )

    received = {
        str(path.relative_to(out / "context"))
        for path in (out / "context").rglob("*")
        if path.is_file()
    }
    expected = {
        path
        for path in EXCLUDED + KEPT + [".dockerignore"]
        if not _ignored(path, ignore)
    }
    assert received == expected
