"""Secrets stay off command lines in the workflows and the Makefile (#915, Hn4).

A process's arguments are public on its machine: every user of a runner or a
host reads them in the process list. A workflow step gets its secrets as
environment variables and hands them on by name (`docker run -e NAME`, the
space's environment read by `scripts/naas_space_deploy.py`), never expanded
into a command.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((REPO / ".github/workflows").glob("*.yml"))


def _script():
    spec = importlib.util.spec_from_file_location(
        "naas_space_deploy", REPO / "scripts/naas_space_deploy.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_no_step_expands_a_secret_into_a_command(workflow: Path) -> None:
    document = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    expanded = []
    for job_name, job in (document.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            env = {**(job.get("env") or {}), **(step.get("env") or {})}
            secrets = [name for name, value in env.items() if "secrets." in str(value)]
            run = step.get("run") or ""
            for name in secrets:
                if re.search(r"\$\{?" + re.escape(name) + r"\b", run):
                    expanded.append(f"{job_name} / {step.get('name')}: ${name}")
    assert expanded == []


def test_the_api_deploy_reads_the_space_environment_by_name() -> None:
    document = yaml.safe_load(
        (REPO / ".github/workflows/deploy_api.yml").read_text(encoding="utf-8")
    )
    runs = "\n".join(
        step.get("run") or "" for step in document["jobs"]["build"]["steps"]
    )
    assert "--env " not in runs
    for pair in (
        "OPENAI_API_KEY=OPENAI_API_KEY",
        "NAAS_API_KEY=NAAS_CREDENTIALS_JWT_TOKEN",
        "GITHUB_ACCESS_TOKEN=SUPPORT_ACCESS_TOKEN",
        "ABI_API_KEY=ABI_API_KEY",
    ):
        assert f"--env-from {pair}" in runs, pair


def test_the_makefile_passes_container_secrets_by_name() -> None:
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert re.findall(r"-e [A-Z_]+=\"?\$", makefile) == []


class _Domain:
    def __init__(self, create_fails: bool = False) -> None:
        self.create_fails = create_fails
        self.calls: list[tuple[str, dict]] = []

    def create(self, **kwargs):
        self.calls.append(("create", kwargs))
        if self.create_fails:
            raise RuntimeError("Space already exists")
        return SimpleNamespace(name=kwargs["name"])

    def update(self, **kwargs):
        self.calls.append(("update", kwargs))
        return SimpleNamespace(name=kwargs["name"])


ARGV = [
    "--name",
    "abi-api",
    "--image",
    "registry.example/abi@sha256:" + "0" * 64,
    "--port",
    "9879",
    "--cpu",
    "1",
    "--memory",
    "1Gi",
    "--env-from",
    "OPENAI_API_KEY=OPENAI_API_KEY",
    "--env-from",
    "NAAS_API_KEY=NAAS_CREDENTIALS_JWT_TOKEN",
]
ENVIRON = {"OPENAI_API_KEY": "sk-of-the-test", "NAAS_CREDENTIALS_JWT_TOKEN": "jwt"}


def test_the_space_gets_its_environment_from_variables(capsys) -> None:
    domain = _Domain()

    assert _script().main(ARGV, ENVIRON, domain) == 0

    ((kind, call),) = domain.calls
    assert kind == "create"
    assert call["name"] == "abi-api"
    (container,) = call["containers"]
    assert container["env"] == {
        "OPENAI_API_KEY": "sk-of-the-test",
        "NAAS_API_KEY": "jwt",
    }
    assert container["image"].endswith("0" * 64)
    assert (container["port"], container["cpu"], container["memory"]) == (
        "9879",
        "1",
        "1Gi",
    )
    output = capsys.readouterr()
    assert "sk-of-the-test" not in output.out + output.err


def test_an_existing_space_is_updated(capsys) -> None:
    domain = _Domain(create_fails=True)

    assert _script().main(ARGV, ENVIRON, domain) == 0

    assert [kind for kind, _ in domain.calls] == ["create", "update"]
    assert domain.calls[1][1]["containers"] == domain.calls[0][1]["containers"]
    output = capsys.readouterr()
    assert "jwt" not in output.out + output.err


def test_a_missing_variable_stops_before_any_call() -> None:
    domain = _Domain()
    with pytest.raises(SystemExit, match="NAAS_CREDENTIALS_JWT_TOKEN is not set"):
        _script().main(ARGV, {"OPENAI_API_KEY": "x"}, domain)
    assert domain.calls == []


def test_a_value_on_the_command_line_is_refused() -> None:
    with pytest.raises(SystemExit, match="NAME=VARIABLE"):
        _script().main([*ARGV[:10], "--env-from", "OPENAI_API_KEY"], ENVIRON, _Domain())
