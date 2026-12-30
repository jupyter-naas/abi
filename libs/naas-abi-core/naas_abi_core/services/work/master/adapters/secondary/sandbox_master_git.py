"""`MasterGit` in the sandboxes of the agent sessions: git runs as a process of the sandbox (`coding_environment`'s
`open_process`), in the folder of its clone, with an argv and never through a shell.

**Where.** `Sandboxes.sandbox(place)` finds the sandbox: a task's is the sandbox of its newest run session that holds
a clone; a project's checkout is the clone in the asking Master's own sandbox (`Place.session_id`). The host binds it
(`host/master_sandboxes.py`): the sandbox must be its Master's person's, else PlaceRefused.

**A read** (`GitRun.read`) runs only when it is one (`git_policy.is_read`, which also refuses a path outside the work
tree), and only in a git work tree whose top is the clone's folder: elsewhere, `git diff a b` compares two files
wherever they are. It runs with none of the commands a repository can configure:

- `GitRun.config` (`READ_CONFIG`: `log.diffMerges=separate`, `core.fsmonitor=false`) as `-c name=value` before the
  subcommand, where no option of the Master can undo it;
- each clean, smudge and process filter that the repository's configuration names emptied and made optional (a read
  whose filters cannot all be listed does not run), no signature check (`gpg.*program` is `false`), no look into a
  submodule, and no fetch of an object that a partial clone lacks (`protocol.allow=never`, `GIT_NO_LAZY_FETCH`).
  These go through git's environment (`GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>`, `GIT_CONFIG_VALUE_<n>`), which keeps
  each key apart from its value: a filter's name may hold a `=`, where `-c` would split it.

**A write** is a request that its approver approved (`by`): it runs once, with `core.fsmonitor=false`. Its commits name
the sandbox's owner (`Sandboxes.identity`, git's own variables), whatever name the repository's or the sandbox's
configuration holds. It does not run while that name can't be read.

Nothing waits for a person: no editor, no credential prompt, no pager. What git prints is cut at `budget` characters
each (`GitResult.truncated`); the Master's domain hides the credentials in it. A run past `GitRun.timeout` is killed
(`GitResult.timed_out`)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.git_policy import is_read, refusal
from naas_abi_core.services.work.master.domain.models import (
    GitResult,
    GitRun,
    GitUnavailable,
    MasterError,
    Place,
    PlaceRefused,
)

log = logging.getLogger(__name__)

# Nothing may wait for a person: no editor, no credential prompt, no pager.
QUIET: Mapping[str, str] = {
    "GIT_EDITOR": "true",
    "GIT_SEQUENCE_EDITOR": "true",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_PAGER": "cat",
    "PAGER": "cat",
}
# A read takes no lock that it can skip, and never fetches what a partial clone lacks.
READ_ENV: Mapping[str, str] = {"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"}
# Every run: no file system monitor that the repository configures.
ALWAYS = ("core.fsmonitor=false",)
# A read never checks a signature, never looks into a submodule, never fetches.
READ_ONLY: tuple[tuple[str, str], ...] = (
    ("gpg.program", "false"),
    ("gpg.ssh.program", "false"),
    ("gpg.x509.program", "false"),
    ("log.showSignature", "false"),
    ("diff.ignoreSubmodules", "all"),
    ("protocol.allow", "never"),
)
FILTER_FIELDS = (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))
CHECK_TIMEOUT = 30.0
BUDGET = 200_000

NOT_A_READ = "That git command isn't a read: ask for it with a why."
NOT_A_WORK_TREE = "{label} is not a git work tree: a read runs only in one."
NO_FILTERS = "Couldn't list the filters of {label}, so the read didn't run: check `git config --list` there."
UNREADABLE_FILTER = (
    "A filter of {label} has a name that isn't UTF-8 text, so the read didn't run."
)
LOST = "The sandbox of {label} stopped answering while git ran."
CANT_RUN = "The sandbox of {label} can't run git now."
BAD_CONFIG = "A git setting is a `name=value` pair."
NO_SESSIONS = (
    "This engine runs no agent sessions: the Masters' git runs in their sandboxes."
)


@dataclass(frozen=True)
class Sandbox:
    """Where git runs: the `coding_environment` environment `environment_id`, in the folder of its clone (`folder`),
    for `owner`, the person whose sandbox it is, in the IAM container of its session (`container`)."""

    environment_id: str
    folder: str
    owner: str
    container: str | None = None


@runtime_checkable
class Sandboxes(Protocol):
    """The sandbox of a place, and its processes."""

    async def sandbox(self, place: Place, *, by: Actor | None = None) -> Sandbox:
        """The sandbox of `place` for a read (`by` None, read as the asking Master), or for a write that `by`
        approved. Raises PlaceRefused when there is none, or when it is not the Master's person's; GitUnavailable when
        it can't be read now."""
        ...

    async def identity(self, sandbox: Sandbox) -> Mapping[str, str]:
        """git's variables that name the sandbox's owner, the Master's person, as the author and the committer of
        what a write commits. Raises GitUnavailable when they can't be read now, PlaceRefused when the person has no
        email. Empty when there is nobody to name (no IAM)."""
        ...

    async def open_process(
        self, sandbox: Sandbox, argv: Sequence[str], env: Mapping[str, str]
    ) -> Any:
        """Starts `argv` in the sandbox, in its folder, with `env` on top of its own: a process as
        `coding_environment.SandboxProcess` gives it (`read`, `kill`). Raises GitUnavailable when it can't."""
        ...


@dataclass
class _Ran:
    code: int
    stdout: str
    stderr: str
    truncated: bool
    timed_out: bool


class SandboxMasterGit:
    """`master.MasterGit` on `sandboxes`. `budget`: the most characters of out and of errors that a result keeps."""

    def __init__(self, sandboxes: Sandboxes, budget: int = BUDGET) -> None:
        self._sandboxes = sandboxes
        self._budget = budget

    async def run(
        self, place: Place, run: GitRun, *, by: Actor | None = None
    ) -> GitResult:
        if why := refusal(run.argv):
            raise PlaceRefused(why)
        if run.read and not is_read(run.argv):
            raise PlaceRefused(NOT_A_READ)
        if any("=" not in pair or "\0" in pair for pair in run.config):
            raise PlaceRefused(BAD_CONFIG)
        label = place.label or "that place"
        sandbox = await self._sandboxes.sandbox(place, by=by)
        config = (*_missing(ALWAYS, run.config), *run.config)
        env = dict(QUIET)
        if run.read:
            await self._work_tree(sandbox, label)
            env.update(READ_ENV)
            env.update(_environment((*READ_ONLY, *await self._filters(sandbox, label))))
        else:
            env.update(await self._sandboxes.identity(sandbox))
        argv = ("git", *_dash_c(config), *run.argv)
        ran = await self._run(sandbox, argv, env, run.timeout, label)
        return GitResult(
            ran.code,
            ran.stdout,
            ran.stderr,
            truncated=ran.truncated,
            timed_out=ran.timed_out,
        )

    async def _work_tree(self, sandbox: Sandbox, label: str) -> None:
        """A read runs only where git sees a work tree whose top is the clone's folder."""
        ran = await self._run(
            sandbox,
            (
                "git",
                *_dash_c(ALWAYS),
                "rev-parse",
                "--is-inside-work-tree",
                "--show-toplevel",
            ),
            {**QUIET, **READ_ENV},
            CHECK_TIMEOUT,
            label,
            budget=BUDGET,
        )
        lines = ran.stdout.splitlines()
        if (
            ran.code != 0
            or ran.truncated
            or len(lines) != 2
            or lines[0] != "true"
            or lines[1].rstrip("/") != sandbox.folder.rstrip("/")
        ):
            raise PlaceRefused(NOT_A_WORK_TREE.format(label=label))

    async def _filters(
        self, sandbox: Sandbox, label: str
    ) -> tuple[tuple[str, str], ...]:
        """Each filter that the repository's configuration names, emptied and made optional."""
        ran = await self._run(
            sandbox,
            ("git", *_dash_c(ALWAYS), "config", "-z", "--get-regexp", r"^filter\."),
            {**QUIET, **READ_ENV},
            CHECK_TIMEOUT,
            label,
            text=False,
            budget=BUDGET,
        )
        if (
            ran.code not in (0, 1) or ran.truncated or ran.timed_out
        ):  # 1: no filter at all
            raise PlaceRefused(NO_FILTERS.format(label=label))
        names: set[str] = set()
        for entry in ran.stdout.split("\0") if ran.code == 0 else ():
            key = entry.split("\n", 1)[0]
            if key.count(".") >= 2:
                names.add(key[len("filter.") : key.rindex(".")])
        return tuple(
            (f"filter.{name}.{field}", value)
            for name in sorted(names)
            for field, value in FILTER_FIELDS
        )

    async def _run(
        self,
        sandbox: Sandbox,
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout: float,
        label: str,
        text: bool = True,
        budget: int | None = None,
    ) -> _Ran:
        """git's exit code, what it printed (each cut at `budget`, else the adapter's) and whether it ran out of time.
        `text` False: the output must be UTF-8, else PlaceRefused (a filter's name, which must go back to git as it
        is)."""
        try:
            process = await self._sandboxes.open_process(sandbox, argv, env)
        except MasterError:
            raise
        except Exception:
            log.warning(
                "work: the Master's git did not start in %s",
                sandbox.environment_id,
                exc_info=True,
            )
            raise GitUnavailable(CANT_RUN.format(label=label)) from None
        try:
            # git never waits for input that no one sends.
            await process.close_stdin()
        except Exception:
            log.debug("work: closing a git process's stdin failed", exc_info=True)
        size = self._budget if budget is None else budget
        out, err = _Budget(size), _Budget(size)
        exit_code: list[int | None] = [None]

        async def read() -> bool:
            """True once the process exited, False when the stream was lost."""
            while (item := await process.read()) is not None:
                if item.stream == "stdout":
                    out.add(item.data)
                elif item.stream == "stderr":
                    err.add(item.data)
                elif item.stream == "exit":
                    exit_code[0] = item.exit_code
            return exit_code[0] is not None

        timed_out = False
        try:
            exited = await asyncio.wait_for(read(), timeout)
        except TimeoutError:
            timed_out, exited = True, True
        finally:
            try:
                await process.kill()
            except Exception:
                log.debug("work: killing a git process failed", exc_info=True)
        if not exited:
            raise GitUnavailable(LOST.format(label=label))
        try:
            stdout = out.text(strict=not text)
        except UnicodeDecodeError:
            raise PlaceRefused(UNREADABLE_FILTER.format(label=label)) from None
        code = -1 if timed_out or exit_code[0] is None else exit_code[0]
        return _Ran(code, stdout, err.text(), out.cut or err.cut, timed_out)


class RefusingMasterGit:
    """`master.MasterGit` where this engine has no agent sessions, so no sandbox: every run is unavailable."""

    async def run(
        self, place: Place, run: GitRun, *, by: Actor | None = None
    ) -> GitResult:
        raise GitUnavailable(NO_SESSIONS)


class _Budget:
    """Bytes up to `size`, then whether more came: the rest is read and dropped, so the process never blocks."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._kept = bytearray()
        self.cut = False

    def add(self, data: bytes) -> None:
        room = self._size - len(self._kept)
        self._kept += data[: max(room, 0)]
        self.cut = self.cut or len(data) > room

    def text(self, strict: bool = False) -> str:
        return self._kept.decode("utf-8", errors="strict" if strict else "replace")


def _missing(pairs: Sequence[str], given: Sequence[str]) -> tuple[str, ...]:
    """The pairs of `pairs` whose name `given` does not set."""
    names = {pair.split("=", 1)[0].lower() for pair in given}
    return tuple(pair for pair in pairs if pair.split("=", 1)[0].lower() not in names)


def _dash_c(pairs: Sequence[str]) -> tuple[str, ...]:
    """Each pair as `-c name=value`, before the subcommand."""
    return tuple(arg for pair in pairs for arg in ("-c", pair))


def _environment(pairs: Sequence[tuple[str, str]]) -> dict[str, str]:
    """git's settings through its environment, as `-c` gives them, each key apart from its value."""
    env = {"GIT_CONFIG_COUNT": str(len(pairs))}
    for n, (key, value) in enumerate(pairs):
        env[f"GIT_CONFIG_KEY_{n}"] = key
        env[f"GIT_CONFIG_VALUE_{n}"] = value
    return env
