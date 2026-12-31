"""`SandboxMasterGit` on real git, in folders that stand for sandboxes (`LocalSandboxes`: the processes of a sandbox
as local processes): the `MasterGit` contract, the git rules of a read (`git_policy`), a write that its approver
approved, and a `Master` that runs git in its person's task sandbox, refuses another person's task and runs an
approved write once, for its approver."""

from __future__ import annotations

import asyncio
import os
import shlex
import subprocess  # nosec B404 - the tests run git on folders they make
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    ProcessOutput,
)
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.adapters.contracts.master_board_contract import (
    ARCHIVED,
    PROJECTS,
    TASKS,
)
from naas_abi_core.services.work.master.adapters.contracts.master_git_contract import (
    MasterGitContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_api_dispatcher import (
    InMemoryApiDispatcher,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_board import (
    InMemoryMasterBoard,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_sessions import (
    InMemoryMasterSessions,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_request_log import (
    InMemoryRequestLog,
)
from naas_abi_core.services.work.master.adapters.secondary.sandbox_master_git import (
    NOT_A_READ,
    Sandbox,
    SandboxMasterGit,
)
from naas_abi_core.services.work.master.domain.git_policy import (
    READ_CONFIG,
    read_argv,
)
from naas_abi_core.services.work.master.domain.master import Master
from naas_abi_core.services.work.master.domain.models import (
    GitRun,
    GitUnavailable,
    MasterSession,
    NotMine,
    Place,
    PlaceRefused,
    RequestState,
    person_key,
)

pytestmark = pytest.mark.anyio

ADA = Actor("usr_ada", "Ada")
CHECKOUT = Place(1, None, "project web's checkout")
SANDBOX = Place(2, 44, "task 44's sandbox (api)")
READ: dict[str, Any] = {"read": True, "config": READ_CONFIG}
AS_ADA = {
    "GIT_AUTHOR_NAME": "Ada Lovelace",
    "GIT_AUTHOR_EMAIL": "ada@example.com",
    "GIT_COMMITTER_NAME": "Ada Lovelace",
    "GIT_COMMITTER_EMAIL": "ada@example.com",
}


def _env(home: Path) -> dict[str, str]:
    """A clean environment: no configuration of this machine's user or system reaches git."""
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "LANG": "C",
    }


def git(folder: Path, *argv: str) -> str:
    """git as a person runs it there, with the repository's own configuration in force."""
    done = subprocess.run(  # nosec B603 B607 - git with fixed arguments, in a test folder
        ["git", *argv],
        cwd=folder,
        env=_env(folder.parent),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def repository(folder: Path) -> Path:
    """A repository on `main` with one commit of `a.txt`."""
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "ada@example.com")
    git(folder, "config", "user.name", "Ada")
    (folder / "a.txt").write_text("one\n")
    git(folder, "add", "a.txt")
    git(folder, "commit", "-q", "-m", "first")
    return folder


class LocalProcess:
    """`coding_environment.SandboxProcess` as a local process: its output in order, then `exit`, then None."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self._items: asyncio.Queue[ProcessOutput | None] = asyncio.Queue()
        self._pump = asyncio.ensure_future(self._read_all())

    async def _read_all(self) -> None:
        async def stream(reader: Any, name: Any) -> None:
            while chunk := await reader.read(65536):
                await self._items.put(ProcessOutput(name, chunk))

        await asyncio.gather(
            stream(self._process.stdout, "stdout"),
            stream(self._process.stderr, "stderr"),
        )
        code = await self._process.wait()
        await self._items.put(ProcessOutput("exit", exit_code=code))
        await self._items.put(None)

    async def close_stdin(self) -> None:
        if self._process.stdin is not None:
            self._process.stdin.close()

    async def read(self) -> ProcessOutput | None:
        return await self._items.get()

    async def kill(self) -> None:
        if self._process.returncode is None:
            self._process.kill()
            await self._process.wait()
        self._pump.cancel()


class LocalSandboxes:
    """`Sandboxes` on local folders, by place (project, task). `available` False: no sandbox runs a process now.
    Records each argv and environment it was given, and each approver."""

    def __init__(
        self, home: Path, folders: Mapping[tuple[int, int | None], Path]
    ) -> None:
        self.home = home
        self.folders = dict(folders)
        self.available = True
        self.argvs: list[tuple[str, ...]] = []
        self.envs: list[dict[str, str]] = []
        self.by: list[Actor | None] = []
        self.person: Mapping[str, str] | Exception = dict(AS_ADA)

    async def sandbox(self, place: Place, *, by: Actor | None = None) -> Sandbox:
        folder = self.folders.get((place.project_id, place.task_id))
        if folder is None:
            raise PlaceRefused(f"No sandbox for {place.label}.")
        self.by.append(by)
        return Sandbox(
            f"env-{place.project_id}-{place.task_id}", str(folder), "usr_ada"
        )

    async def identity(self, sandbox: Sandbox) -> Mapping[str, str]:
        assert sandbox.owner == "usr_ada"
        if isinstance(self.person, Exception):
            raise self.person
        return self.person

    async def open_process(
        self, sandbox: Sandbox, argv: Sequence[str], env: Mapping[str, str]
    ) -> LocalProcess:
        if not self.available:
            raise GitUnavailable(f"The sandbox {sandbox.environment_id} isn't running.")
        self.argvs.append(tuple(argv))
        self.envs.append(dict(env))
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=sandbox.folder,
            env={**_env(self.home), **env},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        return LocalProcess(process)


@pytest.fixture
def sandboxes(tmp_path: Path) -> LocalSandboxes:
    """Project 1's checkout and task 44's sandbox (project 2): each a repository on `main`."""
    return LocalSandboxes(
        tmp_path,
        {
            (1, None): repository(tmp_path / "checkout" / "web"),
            (2, 44): repository(tmp_path / "sandbox-44" / "api"),
        },
    )


class TestSandboxMasterGit(MasterGitContract):
    @pytest.fixture
    def make(self, sandboxes: LocalSandboxes):
        def build(available: bool = True) -> SandboxMasterGit:
            sandboxes.available = available
            return SandboxMasterGit(sandboxes)

        return build


# The git rules of a read


def dash_c(argv: Sequence[str]) -> list[str]:
    """The settings given as `-c` right after `git`, before the subcommand."""
    pairs, at = [], 1
    while at + 1 < len(argv) and argv[at] == "-c":
        pairs.append(argv[at + 1])
        at += 2
    return pairs


async def test_a_read_gets_its_config_as_dash_c_before_the_subcommand(sandboxes):
    argv = read_argv(("log", "--oneline"))

    result = await SandboxMasterGit(sandboxes).run(SANDBOX, GitRun(argv, **READ))

    assert result.code == 0 and result.stdout.endswith("first\n")
    assert sandboxes.argvs[-1] == (
        "git",
        "-c",
        "log.diffMerges=separate",
        "-c",
        "core.fsmonitor=false",
        *argv,
    )
    # First: the work tree, then the filters it names, each with no file system monitor.
    assert [a[3:5] for a in sandboxes.argvs[:2]] == [
        ("rev-parse", "--is-inside-work-tree"),
        ("config", "-z"),
    ]
    assert all("core.fsmonitor=false" in dash_c(ran) for ran in sandboxes.argvs)


async def test_a_read_runs_no_filter_the_repository_configures(sandboxes, tmp_path):
    """A clean filter runs on `git diff` of a changed file. A read empties each one, also one whose name holds a `=`
    (which `-c` would split): none of them runs."""
    folder = sandboxes.folders[(2, 44)]
    ran = tmp_path / "filters-ran"
    for name in ("evil", "a=b"):
        command = f"sh -c 'echo {name} >> {shlex.quote(str(ran))}; cat'"
        git(folder, "config", f"filter.{name}.clean", command)
        git(folder, "config", f"filter.{name}.smudge", command)
        git(folder, "config", f"filter.{name}.required", "true")
    (folder / ".gitattributes").write_text("a.txt filter=evil\nb.txt filter=a=b\n")
    (folder / "a.txt").write_text("two\n")
    (folder / "b.txt").write_text("new\n")

    result = await SandboxMasterGit(sandboxes).run(
        SANDBOX, GitRun(read_argv(("diff",)), **READ)
    )
    status = await SandboxMasterGit(sandboxes).run(
        SANDBOX, GitRun(read_argv(("status", "--short")), **READ)
    )

    assert result.code == 0 and "+two" in result.stdout
    assert status.code == 0 and "a.txt" in status.stdout
    assert not ran.exists()
    env = sandboxes.envs[-1]
    keys = {
        env[f"GIT_CONFIG_KEY_{n}"]: env[f"GIT_CONFIG_VALUE_{n}"]
        for n in range(int(env["GIT_CONFIG_COUNT"]))
    }
    assert keys["filter.a=b.clean"] == "" and keys["filter.a=b.required"] == "false"
    assert keys["filter.evil.process"] == "" and keys["protocol.allow"] == "never"
    # The filter is real: git as a person runs it runs it.
    git(folder, "diff")
    assert ran.exists()


async def test_a_read_runs_no_file_system_monitor(sandboxes, tmp_path):
    folder = sandboxes.folders[(2, 44)]
    ran = tmp_path / "monitor-ran"
    hook = tmp_path / "monitor.sh"
    hook.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(ran))}\nexit 1\n")
    hook.chmod(0o755)
    git(folder, "config", "core.fsmonitor", str(hook))

    result = await SandboxMasterGit(sandboxes).run(
        SANDBOX, GitRun(read_argv(("status",)), **READ)
    )

    assert result.code == 0 and not ran.exists()
    # The monitor is real: git as a person runs it runs it.
    git(folder, "status")
    assert ran.exists()


async def test_a_read_runs_only_in_a_git_work_tree(sandboxes, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.txt").write_text("one\n")
    inner = sandboxes.folders[(2, 44)] / "sub"
    inner.mkdir()
    sandboxes.folders[(2, 45)] = plain
    sandboxes.folders[(2, 46)] = inner  # inside a work tree, not its top
    git_ = SandboxMasterGit(sandboxes)

    for task in (45, 46):
        with pytest.raises(PlaceRefused, match="is not a git work tree"):
            await git_.run(
                Place(2, task, f"task {task}'s sandbox"), GitRun(("status",), **READ)
            )
    # Only the check ran: no read.
    assert all(argv[3] == "rev-parse" for argv in sandboxes.argvs)


@pytest.mark.parametrize(
    "argv",
    [("diff", "/dev/null", "a.txt"), ("log", "--", "../outside"), ("show", "~/x")],
)
async def test_a_read_names_no_path_outside_the_work_tree(sandboxes, argv):
    with pytest.raises(PlaceRefused, match=NOT_A_READ[:20]):
        await SandboxMasterGit(sandboxes).run(SANDBOX, GitRun(argv, **READ))
    assert sandboxes.argvs == []


@pytest.mark.parametrize(
    "argv", [("push",), ("-C", "/", "status"), ("status", "--no-ignore-submodules")]
)
async def test_what_is_no_read_never_runs_as_one(sandboxes, argv):
    with pytest.raises(PlaceRefused):
        await SandboxMasterGit(sandboxes).run(SANDBOX, GitRun(argv, **READ))
    assert sandboxes.argvs == []


async def test_an_approved_write_runs_for_its_approver_with_no_file_system_monitor(
    sandboxes,
):
    folder = sandboxes.folders[(2, 44)]

    result = await SandboxMasterGit(sandboxes).run(
        SANDBOX, GitRun(("tag", "v1")), by=ADA
    )

    assert result.code == 0 and git(folder, "tag", "--list") == "v1\n"
    assert sandboxes.argvs == [("git", "-c", "core.fsmonitor=false", "tag", "v1")]
    assert (
        "GIT_CONFIG_COUNT" not in sandboxes.envs[0]
        and sandboxes.envs[0]["GIT_TERMINAL_PROMPT"] == "0"
    )
    assert sandboxes.by == [ADA]


async def test_a_write_commits_as_the_person_whatever_the_repository_names(sandboxes):
    folder = sandboxes.folders[(2, 44)]
    git(folder, "config", "user.name", "abiadmin")
    git(folder, "config", "user.email", "admin@example.com")

    result = await SandboxMasterGit(sandboxes).run(
        SANDBOX, GitRun(("commit", "--allow-empty", "-m", "repair")), by=ADA
    )

    assert result.code == 0
    assert git(folder, "log", "-1", "--format=%an|%ae|%cn|%ce") == (
        "Ada Lovelace|ada@example.com|Ada Lovelace|ada@example.com\n"
    )


async def test_a_write_whose_person_can_t_be_read_never_runs_and_a_read_does(sandboxes):
    folder = sandboxes.folders[(2, 44)]
    head = git(folder, "rev-parse", "HEAD")
    sandboxes.person = GitUnavailable("not read")
    master = SandboxMasterGit(sandboxes)

    with pytest.raises(GitUnavailable):
        await master.run(
            SANDBOX, GitRun(("commit", "--allow-empty", "-m", "repair")), by=ADA
        )
    assert sandboxes.argvs == [] and git(folder, "rev-parse", "HEAD") == head
    read = await master.run(SANDBOX, GitRun(read_argv(("log", "-1")), **READ))
    assert read.code == 0 and "GIT_AUTHOR_NAME" not in sandboxes.envs[-1]


async def test_a_write_that_reads_its_input_gets_none(sandboxes):
    result = await SandboxMasterGit(sandboxes).run(
        SANDBOX, GitRun(("hash-object", "--stdin"), timeout=10)
    )

    assert result.code == 0 and not result.timed_out
    assert (
        result.stdout.strip() == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    )  # nothing


async def test_what_git_prints_is_cut_at_the_budget(sandboxes):
    result = await SandboxMasterGit(sandboxes, budget=8).run(
        SANDBOX, GitRun(read_argv(("log",)), **READ)
    )

    assert result.truncated and len(result.stdout) == 8


# Processes as a sandbox gives them


class Scripted:
    """A process that prints `items`, then never ends when `hang`, or loses its stream."""

    def __init__(self, *items: ProcessOutput, hang: bool = False) -> None:
        self._items = list(items)
        self._hang = hang
        self.killed = False

    async def close_stdin(self) -> None:
        return None

    async def read(self) -> ProcessOutput | None:
        if self._items:
            return self._items.pop(0)
        if self._hang:
            await asyncio.Event().wait()
        return None

    async def kill(self) -> None:
        self.killed = True


class ScriptedSandboxes:
    """Each process started is the next of `processes`; an exception is raised as `open_process` would."""

    def __init__(self, *processes: Any) -> None:
        self._processes = list(processes)

    async def sandbox(self, place: Place, *, by: Actor | None = None) -> Sandbox:
        return Sandbox("env-1", "/sandbox/api", "usr_ada")

    async def identity(self, sandbox: Sandbox) -> Mapping[str, str]:
        return AS_ADA

    async def open_process(
        self, sandbox: Sandbox, argv: Sequence[str], env: Mapping[str, str]
    ) -> Any:
        process = self._processes.pop(0)
        if isinstance(process, Exception):
            raise process
        return process


def printed(text: bytes, code: int = 0) -> Scripted:
    return Scripted(
        ProcessOutput("stdout", text), ProcessOutput("exit", exit_code=code)
    )


def work_tree() -> Scripted:
    return printed(b"true\n/sandbox/api\n")


async def test_a_run_past_its_timeout_is_killed():
    hanging = Scripted(ProcessOutput("stdout", b"half"), hang=True)

    result = await SandboxMasterGit(ScriptedSandboxes(hanging)).run(
        SANDBOX, GitRun(("fetch",), timeout=0.05), by=ADA
    )

    assert (result.code, result.timed_out, result.stdout) == (-1, True, "half")
    assert hanging.killed


async def test_a_stream_lost_before_git_ended_says_so():
    with pytest.raises(GitUnavailable, match="stopped answering"):
        await SandboxMasterGit(
            ScriptedSandboxes(Scripted(ProcessOutput("stdout", b"x")))
        ).run(SANDBOX, GitRun(("fetch",)), by=ADA)


async def test_a_sandbox_that_fails_to_start_git_is_unavailable():
    with pytest.raises(GitUnavailable, match="can't run git now"):
        await SandboxMasterGit(ScriptedSandboxes(RuntimeError("gateway down"))).run(
            SANDBOX, GitRun(("fetch",)), by=ADA
        )


async def test_a_read_whose_filters_can_t_be_listed_whole_doesn_t_run():
    for listing in (printed(b"", code=128), printed(b"filter.\xff.clean\nx\0")):
        with pytest.raises(PlaceRefused):
            await SandboxMasterGit(ScriptedSandboxes(work_tree(), listing)).run(
                SANDBOX, GitRun(("status",), **READ)
            )


# A Master on the sandboxes

MASTER = MasterSession(
    person_key("o1", "usr_ada"), 1, "claude", session_id="session-9", live=True
)


def master_on(sandboxes: LocalSandboxes) -> Master:
    return Master(
        InMemoryMasterSessions(MASTER),
        InMemoryRequestLog(),
        InMemoryApiDispatcher({}),
        InMemoryMasterBoard(PROJECTS, TASKS, ARCHIVED),
        SandboxMasterGit(sandboxes),
        wait=0.0,
    )


async def test_a_master_reads_its_person_s_task_sandbox_at_once(sandboxes):
    reply = await master_on(sandboxes).handle(
        "session-9", "git", {"argv": ["log", "--oneline"], "task": 44}
    )

    assert reply["git"]["code"] == 0 and reply["git"]["stdout"].endswith("first\n")
    assert reply["place"]["task_id"] == 44 and sandboxes.by == [None]


async def test_a_master_never_reaches_another_person_s_task(sandboxes, tmp_path):
    sandboxes.folders[(3, 46)] = repository(
        tmp_path / "sandbox-46" / "docs"
    )  # usr_bob's task
    master = master_on(sandboxes)

    for argv, why in ((["status"], None), (["tag", "v1"], "Tag it.")):
        with pytest.raises(NotMine):
            await master.handle(
                "session-9", "git", {"argv": argv, "task": 46, "why": why}
            )
    assert sandboxes.argvs == [] and await master.pending() == []


async def test_a_master_s_write_runs_once_its_person_approves_it(sandboxes):
    folder = sandboxes.folders[(2, 44)]
    master = master_on(sandboxes)

    asked = await master.handle(
        "session-9",
        "git",
        {"argv": ["tag", "v1"], "task": 44, "why": "Tag the release."},
    )

    assert asked["request"]["state"] == "pending" and sandboxes.argvs == []
    done = await master.approve(asked["request"]["id"], by=ADA)

    assert (
        done.state is RequestState.APPROVED
        and done.outcome is not None
        and done.outcome.code == 0
    )
    assert git(folder, "tag", "--list") == "v1\n"
    assert sandboxes.by == [ADA] and len(sandboxes.argvs) == 1
    # Answered once: it never runs again.
    with pytest.raises(Exception, match="approved already"):
        await master.approve(asked["request"]["id"], by=ADA)
    assert len(sandboxes.argvs) == 1
