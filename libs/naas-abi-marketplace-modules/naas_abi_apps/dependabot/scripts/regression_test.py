"""The regression script on a throwaway repository, with a real git."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml
from naas_abi_apps.dependabot.scripts import regression

PLAN = {
    "groups": [
        {
            "name": "lib",
            "paths": ["lock*"],
            "directory": ".",
            "checks": {
                "bumped": ["grep -q 1 lock"],
                "broken": ["false"],
                "fine": ["true", "test -f lock"],
            },
        }
    ]
}


def git(directory: Path, *arguments: str) -> str:
    identity = ("-c", "user.name=t", "-c", "user.email=t@invalid")
    return subprocess.run(
        ["git", "-C", str(directory), *identity, *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def commit(directory: Path, file: str, text: str) -> None:
    (directory / file).write_text(text)
    git(directory, "add", file)
    git(directory, "commit", "-q", "-m", f"{file}: {text}")


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A clone whose origin has pull request 7, which bumps lock from 1 to 2."""
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    commit(origin, "lock", "1\n")
    git(origin, "switch", "-q", "-c", "bump")
    commit(origin, "lock", "2\n")
    git(origin, "update-ref", "refs/pull/7/head", "HEAD")
    git(origin, "switch", "-q", "main")
    commit(origin, "other", "main moved\n")
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    (tmp_path / "plan.yaml").write_text(yaml.safe_dump(PLAN))
    return clone


def run(repository: Path, *setup: str) -> int:
    plan = repository.parent / "plan.yaml"
    if setup:
        group = {**PLAN["groups"][0], "setup": list(setup)}
        plan.write_text(yaml.safe_dump({"groups": [group]}))
    return regression.main(
        ["--pull", "7", "--repository", str(repository), "--plan", str(plan)]
    )


def test_what_fails_only_with_the_bump_is_a_regression(repository, capsys) -> None:
    assert run(repository) == 1

    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("- REGRESSION: lib: bumped") for line in lines)
    assert any(line.startswith("- already failing: lib: broken") for line in lines)
    assert any(line.startswith("- ok: lib: fine") for line in lines)
    assert len(git(repository, "worktree", "list").splitlines()) == 1


def test_a_conflict_with_the_base_branch_of_today(repository) -> None:
    commit(repository.parent / "origin", "lock", "3\n")

    assert run(repository) == 2
    assert len(git(repository, "worktree", "list").splitlines()) == 1


def test_a_bump_that_cannot_be_installed_is_a_regression(repository, capsys) -> None:
    assert run(repository, "grep -q 1 lock") == 1

    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("- ")]
    assert [line.split(" (")[0] for line in lines] == ["- REGRESSION: lib: setup"]


def test_a_base_that_cannot_be_installed_is_not_a_regression(
    repository, capsys
) -> None:
    assert run(repository, "false") == 3

    assert "main cannot be set up (lib: setup)" in capsys.readouterr().out
    assert len(git(repository, "worktree", "list").splitlines()) == 1


def test_the_plan_of_the_module_covers_the_locks_dependabot_bumps() -> None:
    plan = regression.parse_plan(yaml.safe_load(regression.DEFAULT_PLAN.read_text()))
    nexus = "libs/naas-abi/naas_abi/apps/nexus"

    for file, group in {
        "uv.lock": "python",
        f"{nexus}/pnpm-lock.yaml": "nexus-web",
        f"{nexus}/Dockerfile.release": "nexus-web-image",
    }.items():
        assert [g.name for g in regression.groups_for(plan, [file])] == [group]
