"""Test a dependency pull request against its base branch, on this machine.

``python -m naas_abi_apps.dependabot.scripts.regression --pull 2305``

The pull request's own CI ran on the ``main`` of the day it was opened. This merges
it into today's, in a throwaway worktree, runs the checks its files call for
(``scripts/regression.yaml``) there and on the base, and reports what fails only
with the bump. Exit status: 0 no regression, 1 regression, 2 conflict, 3 the base
itself cannot be set up, so nothing was compared.

It installs and runs the bumped packages: use it on Dependabot's pull requests, not
on a stranger's.
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PLAN = Path(__file__).with_name("regression.yaml")
TREES = ("base", "candidate")
TIMEOUT_SECONDS = 1800


@dataclass(frozen=True)
class PlannedCheck:
    name: str
    directory: str
    # Run one after the other; the first failure stops the check.
    commands: tuple[str, ...]


@dataclass(frozen=True)
class Group:
    name: str
    paths: tuple[str, ...]
    directory: str
    setup: tuple[str, ...]
    checks: tuple[PlannedCheck, ...]


@dataclass(frozen=True)
class Outcome:
    check: str
    base: bool
    candidate: bool
    seconds: float

    @property
    def status(self) -> str:
        if self.candidate:
            return "ok"
        return "REGRESSION" if self.base else "already failing"


class SetupError(Exception):
    """The base branch cannot be set up: nothing to compare with."""


def parse_plan(data: dict[str, Any]) -> tuple[Group, ...]:
    return tuple(
        Group(
            name=group["name"],
            paths=tuple(group["paths"]),
            directory=group["directory"],
            setup=tuple(group.get("setup", ())),
            checks=tuple(
                PlannedCheck(
                    f"{group['name']}: {name}", group["directory"], tuple(commands)
                )
                for name, commands in group["checks"].items()
            ),
        )
        for group in data["groups"]
    )


def groups_for(plan: Sequence[Group], files: Sequence[str]) -> list[Group]:
    return [
        group
        for group in plan
        if any(fnmatch(file, pattern) for file in files for pattern in group.paths)
    ]


def git(repository: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def run_commands(commands: Sequence[str], directory: Path, log: Path) -> bool:
    with log.open("w", encoding="utf-8") as output:
        for command in commands:
            try:
                done = subprocess.run(
                    shlex.split(command),
                    cwd=directory,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    timeout=TIMEOUT_SECONDS,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                output.write(f"\n{exc}\n")
                return False
            if done.returncode:
                return False
    return True


def compare(
    groups: Sequence[Group], trees: dict[str, Path], logs: Path, jobs: int
) -> list[Outcome]:
    def log(tree: str, name: str) -> Path:
        return logs / f"{tree}-{name.replace(': ', '-').replace('/', '-')}.log"

    with ThreadPoolExecutor(jobs) as pool:

        def run(tree: str, check: PlannedCheck) -> tuple[bool, float]:
            started = time.monotonic()
            passed = run_commands(
                check.commands, trees[tree] / check.directory, log(tree, check.name)
            )
            return passed, time.monotonic() - started

        def run_all(checks: Sequence[PlannedCheck]) -> list[Outcome]:
            runs = {
                (tree, check.name): pool.submit(run, tree, check)
                for check in checks
                for tree in TREES
            }
            return [
                Outcome(
                    check.name,
                    runs["base", check.name].result()[0],
                    *runs["candidate", check.name].result(),
                )
                for check in checks
            ]

        setups = run_all(
            [PlannedCheck(f"{g.name}: setup", g.directory, g.setup) for g in groups]
        )
        if failed := [setup.check for setup in setups if not setup.base]:
            raise SetupError(", ".join(failed))
        # A bump that cannot be installed is a regression, with nothing to check.
        ready = [g for g, setup in zip(groups, setups, strict=True) if setup.candidate]
        checks = [check for group in ready for check in group.checks]
        return [s for s in setups if not s.candidate] + run_all(checks)


def report(pull: int, outcomes: Sequence[Outcome], logs: Path) -> str:
    lines = [f"Pull request #{pull}, merged into its base branch", ""]
    lines += [f"- {o.status}: {o.check} ({o.seconds:.0f} s)" for o in outcomes]
    if not outcomes:
        lines.append("- no check of the plan covers its files: read the change")
    return "\n".join([*lines, "", f"Logs: {logs}"])


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--pull", type=int, required=True)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--base", default="main")
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--jobs", type=int, default=3, help="commands run at once")
    options = parser.parse_args(arguments)
    repository = options.repository.resolve()

    git(repository, "fetch", "--quiet", "origin", options.base)
    base = git(repository, "rev-parse", "FETCH_HEAD")
    git(repository, "fetch", "--quiet", "origin", f"pull/{options.pull}/head")
    head = git(repository, "rev-parse", "FETCH_HEAD")
    files = git(repository, "diff", "--name-only", f"{base}...{head}").splitlines()
    groups = groups_for(parse_plan(yaml.safe_load(options.plan.read_text())), files)

    work = Path(tempfile.mkdtemp(prefix=f"dependabot-{options.pull}-"))
    logs = work / "logs"
    logs.mkdir()
    trees = {tree: work / tree for tree in TREES}
    try:
        for tree in trees.values():
            git(repository, "worktree", "add", "--quiet", "--detach", str(tree), base)
        try:
            git(
                trees["candidate"],
                *(
                    "-c",
                    "user.name=dependabot-review",
                    "-c",
                    "user.email=review@invalid",
                ),
                *("merge", "--quiet", "--no-edit", head),
            )
        except subprocess.CalledProcessError:
            print(f"Pull request #{options.pull} conflicts with {options.base}")
            return 2
        try:
            outcomes = compare(groups, trees, logs, options.jobs)
        except SetupError as exc:
            print(f"{options.base} cannot be set up ({exc}): see {logs}")
            return 3
    finally:
        for tree in trees.values():
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "worktree",
                    "remove",
                    "--force",
                    str(tree),
                ],
                check=False,
                capture_output=True,
            )
    print(report(options.pull, outcomes, logs))
    return int(any(outcome.status == "REGRESSION" for outcome in outcomes))


if __name__ == "__main__":
    sys.exit(main())
