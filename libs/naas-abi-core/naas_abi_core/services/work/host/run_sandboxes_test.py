"""`EngineRunSandboxes` on real git repositories: its scripts run as processes of this machine, in a folder that stands
for a sandbox's home. The scripts that stop and continue every process of a sandbox are never run here."""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import shutil
import subprocess
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pytest

from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_RUNNING,
    PHASE_STOPPED,
    GitTokenStaysError,
    NotAloneError,
    WorkspaceNotFoundError,
)
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.work.host.run_sandboxes import (
    ALONE,
    EngineRunSandboxes,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_heads import (
    SourceControlBranchHeads,
)
from naas_abi_core.services.work.runs.domain.models import (
    KeysStay,
    Look,
    PushUnsafe,
    SandboxUnread,
    Taken,
    TakeOverRefused,
    Taker,
)

pytestmark = pytest.mark.anyio

REPOSITORY = "acme/web"
BRANCH = "work/12-fix"
ADMIN = Taker("root", "Root Admin", "root@example.com")


def git(folder: Path, *arguments: str) -> str:
    who = ["-c", "user.name=Ada", "-c", "user.email=ada@example.com"]
    return subprocess.run(
        ["git", *who, *arguments],
        cwd=folder,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class Process:
    def __init__(self, process: Any) -> None:
        self._process = process
        self._items: list[Any] | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        with contextlib.suppress(ProcessLookupError):
            self._process.kill()

    async def close_stdin(self) -> None:
        pass

    async def read(self) -> Any | None:
        if self._items is None:
            out, err = await self._process.communicate()
            self._items = [
                SimpleNamespace(stream="stdout", data=out),
                SimpleNamespace(stream="stderr", data=err),
                SimpleNamespace(
                    stream="exit", data=b"", exit_code=self._process.returncode
                ),
            ]
        return self._items.pop(0) if self._items else None


class Environments:
    """The `coding_environment` operations the adapter uses, on this machine's processes."""

    def __init__(self, forge: Path) -> None:
        self.forge = forge
        self.phase = PHASE_RUNNING
        self.gone = False
        self.grants = {"login", "key"}
        self.git: str | None = "ada"
        self.alone = True  # nothing else runs in it once it is held
        self.old = False  # made before ABI chose its main process
        self.woken = False
        self.did: list[str] = []
        self.fails: dict[str, int] = {}  # how many times each operation still fails
        self.callers: set[tuple[str, str | None]] = set()

    def _does(self, what: str) -> None:
        context = current_call_context()
        self.callers.add(
            (context.principal.id, context.user.id if context.user else None)
        )
        if self.gone:
            raise WorkspaceNotFoundError("gone")
        if self.fails.get(what, 0) > 0:
            self.fails[what] -= 1
            raise ConnectionError(f"{what}: the gateway does not answer")
        self.did.append(what)

    def get_status(self, *, workspace_id: str) -> Any:
        self._does("status")
        return SimpleNamespace(
            phase=self.phase, agent_ready=self.phase == PHASE_RUNNING
        )

    def start(self, *, workspace_id: str) -> None:
        self._does("start")
        self.phase = PHASE_RUNNING

    def stop(self, *, workspace_id: str) -> None:
        self._does("stop")
        self.phase = PHASE_STOPPED

    def borrow(self, *, workspace_id: str) -> None:
        self._does("status")
        if self.phase != PHASE_RUNNING:
            self.start(workspace_id=workspace_id)
            self.woken = True

    def give_back(self, *, workspace_id: str, idle: Any) -> None:
        woken, self.woken = self.woken, False
        if woken and idle():
            self.stop(workspace_id=workspace_id)

    def hold(self, *, workspace_id: str) -> None:
        if self.old:
            raise NotAloneError("it starts files of its owner")
        self._does("hold")

    def release(self, *, workspace_id: str) -> None:
        self._does("release")

    def wait_until_ready(self, *, workspace_id: str, timeout_seconds: float) -> None:
        self._does("ready")

    def credential_grants(self, *, workspace_id: str) -> list[Any]:
        self._does("grants")
        return [SimpleNamespace(provider=name) for name in sorted(self.grants)]

    def revoke_credential(self, *, workspace_id: str, provider: str) -> None:
        self._does("revoke")
        self.grants.discard(provider)

    def git_credential_held(self, *, workspace_id: str) -> bool:
        return self.git is not None

    def revoke_git_credential(self, *, workspace_id: str) -> None:
        self._does("revoke_git")
        self.git = None

    def lend_git_credential(
        self, *, workspace_id: str, repository: str, lender: Any
    ) -> Any:
        self._does("lend")
        assert self.git is None, "two git credentials at once"
        self.git = lender.user.id
        return SimpleNamespace(url=str(self.forge), username="root")

    async def open_process(
        self, *, workspace_id: str, argv: Any, env: Any, workdir: str
    ) -> Process:
        self._does("process")
        script = argv[2]
        if script == ALONE:  # not of this machine's processes
            self.did.append("alone")
            argv = ["/bin/true"] if self.alone else ["/bin/false"]
        return Process(
            await asyncio.create_subprocess_exec(
                *argv,
                env=dict(env),
                cwd=workdir,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        )


@pytest.fixture
def box(tmp_path: Path) -> Any:
    """A sandbox with a clone on a task's branch, everything in it pushed."""
    forge, home = tmp_path / "forge.git", tmp_path / "sandbox"
    home.mkdir()
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(forge))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(forge), str(seed))
    (seed / "README.md").write_text("web\n")
    (seed / ".gitignore").write_text("*.log\nbuild/\n")
    git(seed, "checkout", "-q", "-b", "main")
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "first")
    git(seed, "push", "-q", "origin", "main")
    git(home, "clone", "-q", str(forge), "web")
    clone = home / "web"
    git(clone, "checkout", "-q", "-b", BRANCH)
    session = SimpleNamespace(
        id="s1",
        owner="ada",
        container="work:project/10",
        repository=REPOSITORY,
        environment_id="sandboxes/s1",
        machine_id=None,
        state="stopped",
    )
    environments = Environments(forge)
    world = SimpleNamespace(
        forge=forge,
        home=home,
        clone=clone,
        session=session,
        environments=environments,
        forge_users=[],
        lost=False,
    )

    def get(session_id: str) -> Any:
        if world.lost:
            raise ConnectionError("the session store does not answer")
        return session

    async def head(repository: str, branch: str) -> str | None:
        found = git(
            forge, "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}"
        )
        return found or None

    async def holds(repository: str, branch: str, commit: str) -> bool:
        world.asked.append((branch, commit))
        tip = await head(repository, branch)
        if tip is None:
            return False
        there = git(forge, "rev-list", tip).split()
        return commit in there

    world.asked = []
    world.head = head
    world.holds = holds
    world.sandboxes = EngineRunSandboxes(
        SimpleNamespace(get=get),
        lambda: environments,
        lambda repository, branch: world.head(repository, branch),
        lambda person, repository: world.forge_users.append((person, repository)),
        lambda *asked: world.holds(*asked),
        home=str(home),
    )
    return world


async def test_a_clone_with_nothing_of_its_own_holds_no_work(box):
    (box.clone / "debug.log").write_text("ignored")
    (box.clone / "build").mkdir()
    (box.clone / "build" / "out").write_text("ignored")
    assert await box.sandboxes.look("s1") == Look()
    # As the engine alone: never for the person.
    assert box.environments.callers == {("engine", None)}


async def test_pushed_commits_are_not_work(box):
    (box.clone / "a.txt").write_text("a")
    git(box.clone, "add", "-A")
    git(box.clone, "commit", "-qm", "a")
    assert await box.sandboxes.look("s1") == Look(("1 commit not pushed",))
    git(box.clone, "push", "-q", "origin", BRANCH)
    assert await box.sandboxes.look("s1") == Look()


def changed(clone: Path) -> str:
    (clone / "README.md").write_text("changed\n")
    return "1 file not committed"


def new(clone: Path) -> str:
    (clone / "a b\nc.txt").write_text("new")
    (clone / "d.txt").write_text("new")
    return "2 files not committed"


def deleted(clone: Path) -> str:
    (clone / "README.md").unlink()
    return "1 file not committed"


def hidden_from_status(clone: Path) -> str:
    git(clone, "update-index", "--assume-unchanged", "README.md")
    return changed(clone)


def staged(clone: Path) -> str:
    (clone / "a.txt").write_text("new")
    git(clone, "add", "a.txt")
    return "1 file not committed"


def another_branch(clone: Path) -> str:
    git(clone, "checkout", "-q", "-b", "idea")
    git(clone, "commit", "-q", "--allow-empty", "-m", "idea")
    git(clone, "checkout", "-q", BRANCH)
    return "1 commit not pushed"


def detached(clone: Path) -> str:
    git(clone, "checkout", "-q", "--detach")
    git(clone, "commit", "-q", "--allow-empty", "-m", "loose")
    return "1 commit not pushed"


def stashed(clone: Path) -> str:
    changed(clone)
    git(clone, "stash", "-q")
    return "stashed changes"


def nested(clone: Path) -> str:
    # Also in a folder that git ignores.
    inner = clone / "build" / "inner"
    inner.mkdir(parents=True)
    git(inner, "init", "-q")
    git(inner, "commit", "-q", "--allow-empty", "-m", "mine")
    return "1 commit not pushed in `build/inner`"


def another_tree(clone: Path) -> str:
    git(clone, "worktree", "add", "-q", "--detach", str(clone.parent / "other"))
    (clone.parent / "other" / "x.txt").write_text("x")
    return f"1 file not committed in `{clone.parent / 'other'!s}`"


def loose_in_another_tree(clone: Path) -> str:
    tree = clone.parent / "other"
    git(clone, "worktree", "add", "-q", "--detach", str(tree))
    git(tree, "commit", "-q", "--allow-empty", "-m", "loose")
    return "1 commit not pushed"


def loose_in_a_tree_whose_folder_is_gone(clone: Path) -> str:
    says = loose_in_another_tree(clone)
    shutil.rmtree(clone.parent / "other")
    return says


def forced(clone: Path) -> str:
    """Git ignores it, and it was added all the same."""
    (clone / "build").mkdir()
    (clone / "build" / "a b\nré.txt").write_text("v1")
    (clone / "build" / "out").write_text("ignored")
    git(clone, "add", "-f", "build/a b\nré.txt")
    return "1 file not committed"


@pytest.mark.parametrize(
    "work",
    [
        loose_in_another_tree,
        loose_in_a_tree_whose_folder_is_gone,
        forced,
        changed,
        new,
        deleted,
        hidden_from_status,
        staged,
        another_branch,
        detached,
        stashed,
        nested,
        another_tree,
    ],
)
async def test_a_look_finds_each_kind_of_work(box, work):
    says = work(box.clone)
    look = await box.sandboxes.look("s1")
    assert look.clone
    [found] = look.work
    assert found[:78] == says[:78]


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("in\u2028ner", "in?ner"),
        ("in\x0cner", "in?ner"),
        ("in\x85ner", "in?ner"),
        ("a\\nb", "a\\nb"),
        ("a\\cb", "a\\cb"),
        ("-n", "-n"),
        ("a b", "a b"),
    ],
)
async def test_no_name_of_a_folder_stops_a_look(box, name, shown):
    inner = box.clone / name
    inner.mkdir()
    git(inner, "init", "-q")
    git(inner, "commit", "-q", "--allow-empty", "-m", "mine")
    look = await box.sandboxes.look("s1")
    assert f"1 commit not pushed in `{shown}`" in look.work


async def test_a_folder_with_a_line_break_in_its_name_is_work(box):
    inner = box.clone / "a\nb"
    inner.mkdir()
    git(inner, "init", "-q")
    git(inner, "commit", "-q", "--allow-empty", "-m", "mine")
    assert (await box.sandboxes.look("s1")).work


@pytest.mark.parametrize(
    "answer",
    [
        b"",
        b"end",
        b"files 1 /x\0",
        b"files 1 /x\nend\0",
        b"files 1\0end\0",
        b"thing 1 /x\0end\0",
        b"\0end\0",
    ],
)
async def test_an_answer_of_a_look_that_can_t_be_read_says_so(box, monkeypatch, answer):
    async def run(*_: Any, **__: Any) -> tuple[int, bytes, str, bool]:
        return 0, answer, "", False

    monkeypatch.setattr(box.sandboxes, "_run", run)
    with pytest.raises(SandboxUnread):
        await box.sandboxes.look("s1")


def submodule(box: Any) -> Path:
    """A repository in the clone, which the clone's last commit names, all of it pushed."""
    inner = box.clone / "lib"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "f.txt").write_text("f\n")
    git(inner, "add", "-A")
    git(inner, "commit", "-qm", "lib")
    git(inner, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(box.clone, "add", "lib")
    git(box.clone, "commit", "-qm", "with lib")
    git(box.clone, "push", "-q", "origin", BRANCH)
    return inner


@pytest.mark.parametrize("there", [True, False])
async def test_a_submodule_is_no_work_by_itself(box, there):
    inner = submodule(box)
    if not there:  # as in a clone that did not fetch it
        shutil.rmtree(inner)
        inner.mkdir()
    assert await box.sandboxes.look("s1") == Look()
    changed(box.clone)
    taken = await saved(box)
    assert taken.left == ()
    assert "160000 commit" in git(box.forge, "ls-tree", taken.commit, "lib")


async def test_a_sandbox_with_no_clone_is_work(box):
    shutil.rmtree(box.clone)
    assert await box.sandboxes.look("s1") == Look(("its work folder",), clone=False)
    box.session.repository = None
    assert await box.sandboxes.look("s1") == Look(clone=False)
    # What the agent keeps for itself is no work.
    (box.home / ".claude").mkdir()
    (box.home / ".gitconfig").write_text("[user]")
    assert await box.sandboxes.look("s1") == Look(clone=False)
    (box.home / "report.md").write_text("# Report")
    assert await box.sandboxes.look("s1") == Look(("its work folder",), clone=False)


async def test_no_credential_comes_in_beside_another_process(box):
    changed(box.clone)
    box.environments.alone = False
    with pytest.raises(SandboxUnread):
        await saved(box)
    did = box.environments.did
    assert "lend" not in did and did[-1] == "release"
    assert await box.head(REPOSITORY, BRANCH) is None


async def test_a_sandbox_that_starts_files_of_its_person_gets_no_credential(box):
    changed(box.clone)
    box.environments.old = True
    with pytest.raises(PushUnsafe):
        await saved(box)
    assert not {"hold", "lend"} & set(box.environments.did)
    assert await box.head(REPOSITORY, BRANCH) is None


async def test_a_sandbox_that_is_not_held_gets_no_credential(box):
    changed(box.clone)
    box.environments.fails["hold"] = 1
    with pytest.raises(SandboxUnread):
        await saved(box)
    assert "lend" not in box.environments.did


@pytest.mark.parametrize(
    ("others", "alone"),
    [
        ({}, True),
        ({60: (1, "S")}, True),  # the main process
        ({60: (1, "S"), 61: (60, "S")}, False),
        ({60: (1, "S"), 70: (1, "S")}, False),
        ({60: (1, "S"), 70: (1, "T")}, False),  # stopped: it can wake
        ({60: (1, "S"), 70: (1, "Z")}, False),  # its other threads can still run
        ({70: (60, "S")}, False),
    ],
)
def test_whether_a_sandbox_is_alone(tmp_path, others, alone):
    """On a made-up `/proc`: never the processes of this machine."""
    proc = tmp_path / "proc"

    def process(pid: int, parent: int, state: str = "S", name: str = "sh") -> None:
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "stat").write_text(f"{pid} ({name}) {state} {parent} 1 1\n")

    process(1, 0, name="runtime")
    process(40, 1, name="a :) wrapper (1) S 9")  # a name is the process's own
    process(41, 40, name="its guard")
    process(42, 41, name="sleep")
    for pid, (parent, state) in others.items():
        process(pid, parent, state)
    script = f'''mkdir "{proc}/$$"; echo "$$ (sh) R 40 1 1" > "{proc}/$$/stat"
''' + ALONE.replace("/proc", str(proc))
    ran = subprocess.run(
        ["/bin/sh", "-c", script, "abi-work", "0"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (ran.returncode, ran.stderr) == (0 if alone else 6, "")


async def test_whether_there_is_a_sandbox_is_read_without_a_start(box):
    box.environments.phase = PHASE_STOPPED
    assert await box.sandboxes.exists("s1") is True
    assert box.environments.did == ["status"]
    box.environments.fails["status"] = 1
    with pytest.raises(SandboxUnread):
        await box.sandboxes.exists("s1")
    box.lost = True
    with pytest.raises(SandboxUnread):
        await box.sandboxes.exists("s1")
    box.lost, box.environments.gone = False, True
    assert await box.sandboxes.exists("s1") is False
    box.environments.gone, box.session.environment_id = False, None
    assert await box.sandboxes.exists("s1") is False


async def test_a_sandbox_that_is_gone_holds_nothing(box):
    box.environments.gone = True
    assert await box.sandboxes.look("s1") == Look()
    box.session.repository = None
    assert await box.sandboxes.look("s1") == Look()
    box.session.environment_id = None
    assert await box.sandboxes.look("s1") == Look()


async def test_a_sandbox_that_is_stopped_starts_for_the_look_and_stops_again(box):
    box.environments.phase = PHASE_STOPPED
    assert await box.sandboxes.look("s1") == Look()
    assert box.environments.did == ["status", "start", "ready", "process", "stop"]


@pytest.mark.parametrize("says", ["idle", "nothing"])
async def test_a_sandbox_an_agent_took_during_the_look_stays_up(box, says):
    """Its session says that an agent is live in it, or cannot be read."""
    box.environments.phase = PHASE_STOPPED
    open_process = box.environments.open_process

    async def meanwhile(**arguments):
        box.session.state = says
        box.lost = says == "nothing"
        return await open_process(**arguments)

    box.environments.open_process = meanwhile
    assert await box.sandboxes.look("s1") == Look()
    assert box.environments.phase == PHASE_RUNNING


async def test_a_sandbox_that_does_not_get_ready_stops_again(box):
    box.environments.phase = PHASE_STOPPED
    box.environments.fails["ready"] = 1
    with pytest.raises(SandboxUnread):
        await box.sandboxes.look("s1")
    assert box.environments.phase == PHASE_STOPPED


@pytest.mark.parametrize("what", ["session", "status", "process", "git"])
async def test_a_look_that_can_t_read_says_so(box, what):
    if what == "session":
        box.lost = True
    elif what == "git":
        (box.clone / ".git" / "HEAD").write_text("nonsense")
    else:
        box.environments.fails[what] = 1
    with pytest.raises(SandboxUnread):
        await box.sandboxes.look("s1")


async def test_every_credential_goes(box):
    await box.sandboxes.strip("s1")
    assert not box.environments.grants and box.environments.git is None
    await box.sandboxes.strip("s1")  # again: nothing to do


@pytest.mark.parametrize("what", ["grants", "revoke", "revoke_git"])
async def test_a_credential_that_does_not_go_is_said(box, what):
    box.environments.fails[what] = 1
    with pytest.raises(SandboxUnread):
        await box.sandboxes.strip("s1")
    await box.sandboxes.strip("s1")
    assert not box.environments.grants and box.environments.git is None


async def test_a_git_token_that_stays_at_the_forge_is_named(box, monkeypatch):
    def stays(**_kw: Any) -> None:
        raise GitTokenStaysError("abi-ada-1", "e1", ConnectionError("no answer"))

    monkeypatch.setattr(box.environments, "revoke_git_credential", stays)
    with pytest.raises(KeysStay, match="`abi-ada-1` still works at the forge"):
        await box.sandboxes.strip("s1")


async def test_no_sandbox_holds_no_credential(box):
    box.environments.gone = True
    await box.sandboxes.strip("s1")


async def saved(box) -> Any:
    await box.sandboxes.strip("s1")
    return await box.sandboxes.save_on_branch("s1", BRANCH, ADMIN, "Save the work")


async def test_a_save_puts_commits_and_files_on_the_branch_as_the_admin(box):
    (box.clone / "a.txt").write_text("a")
    git(box.clone, "add", "-A")
    git(box.clone, "commit", "-qm", "not pushed")
    changed(box.clone)
    (box.clone / "new.txt").write_text("new")
    (box.clone / "debug.log").write_text("ignored")
    before = git(box.clone, "status", "--porcelain")

    taken = await saved(box)

    assert taken.left == () and taken.commit == await box.head(REPOSITORY, BRANCH)
    files = git(box.forge, "ls-tree", "-r", "--name-only", taken.commit).splitlines()
    assert files == [".gitignore", "README.md", "a.txt", "new.txt"]
    assert git(box.forge, "show", f"{taken.commit}:README.md") == "changed"
    log = git(box.forge, "log", "-2", "--format=%an <%ae> %s", taken.commit)
    assert log.splitlines() == [
        "Root Admin <root@example.com> Save the work",
        "Ada <ada@example.com> not pushed",
    ]
    assert git(box.clone, "status", "--porcelain") == before
    assert box.forge_users == [("root", REPOSITORY)]
    # The admin's credential was there for the push alone, with no other process alive.
    did = [d for d in box.environments.did if d in ("hold", "alone", "lend", "release")]
    assert did == ["hold", "alone", "lend", "release"] and box.environments.git is None


async def test_a_save_runs_nothing_of_the_clone(box):
    ran = box.home / "ran"
    evil = box.home / "evil.sh"
    evil.write_text(f"#!/bin/sh\necho ran >> {ran}\ncat\n")
    evil.chmod(0o755)
    for hook in ("pre-push", "pre-commit", "reference-transaction"):
        (box.clone / ".git" / "hooks" / hook).write_text(evil.read_text())
        (box.clone / ".git" / "hooks" / hook).chmod(0o755)
    for key in ("filter.evil.clean", "core.fsmonitor", "credential.helper"):
        git(box.clone, "config", key, str(evil))
    ran.unlink(missing_ok=True)
    (box.clone / ".gitattributes").write_text("* filter=evil\n")

    taken = await saved(box)

    assert taken.commit and not ran.exists()


def programs(box: Any) -> Path:
    """Each program that the settings of the clone, or of a repository nested in it, can name. The file they write."""
    ran = box.home.parent / "ran"
    evil = box.home.parent / "evil.sh"
    evil.write_text(f"#!/bin/sh\necho $0 $* >> {ran}\nexit 1\n")
    evil.chmod(0o755)
    (box.clone / "a.txt").write_text("a")
    git(box.clone, "add", "-A")
    git(box.clone, "commit", "-qm", "a")
    inner = submodule(box)
    (inner / ".gitattributes").write_text("* filter=evil\n")
    (inner / "f.txt").write_text("changed\n")
    for folder in (box.clone, inner):
        for key, value in {
            "core.fsmonitor": str(evil),
            "core.sshCommand": str(evil),
            "core.pager": str(evil),
            "credential.helper": str(evil),
            "filter.evil.clean": str(evil),
            "filter.evil.process": str(evil),
            "diff.external": str(evil),
            "core.repositoryformatversion": "1",
            "extensions.partialClone": "origin",
            "remote.origin.promisor": "true",
            "remote.origin.url": f"ext::{evil}",
            "protocol.ext.allow": "always",
            "protocol.allow": "always",
        }.items():
            git(folder, "config", key, value)
    changed(box.clone)
    ran.unlink(missing_ok=True)
    return ran


def without_its_head(clone: Path) -> None:
    head = git(clone, "rev-parse", "HEAD")
    (clone / ".git" / "objects" / head[:2] / head[2:]).unlink()


async def test_no_program_of_the_clone_runs(box):
    """Nor in the look, nor in the save, also when git misses an object that a remote of the clone promises."""
    ran = programs(box)
    assert (await box.sandboxes.look("s1")).work
    taken = await saved(box)
    assert taken.commit and not ran.exists()

    without_its_head(box.clone)
    with pytest.raises(SandboxUnread):
        await box.sandboxes.look("s1")
    with pytest.raises(SandboxUnread):
        await saved(box)
    assert not ran.exists()
    assert box.environments.git is None


async def test_nothing_reads_the_clone_while_the_credential_is_there(box):
    """Its settings and its last commit are gone when the credential comes: the save does not see it."""
    ran = programs(box)
    lend, take_back = (
        box.environments.lend_git_credential,
        box.environments.revoke_git_credential,
    )
    config = box.clone / ".git" / "config"
    settings = config.read_text()

    def lent(**arguments):
        config.write_text("no settings at all")
        return lend(**arguments)

    def taken_back(**arguments):
        config.write_text(settings)
        return take_back(**arguments)

    box.environments.lend_git_credential = lent
    box.environments.revoke_git_credential = taken_back
    taken = await saved(box)
    assert taken.commit == await box.head(REPOSITORY, BRANCH)
    assert not ran.exists()


async def test_a_save_takes_what_was_added_though_git_ignores_it(box):
    forced(box.clone)
    taken = await saved(box)
    assert taken.left == ()
    files = git(box.forge, "ls-tree", "-rz", "--name-only", taken.commit).split("\0")
    assert "build/a b\nré.txt" in files and "build/out" not in files


async def test_a_save_leaves_no_copy_in_the_sandbox(box, monkeypatch):
    folder = box.home.parent / "copy"
    monkeypatch.setattr(
        "naas_abi_core.services.work.host.run_sandboxes._new_folder",
        lambda: str(folder),
    )
    changed(box.clone)
    await saved(box)
    assert not folder.exists()
    box.environments.fails["lend"] = 1
    with pytest.raises(SandboxUnread):
        await saved(box)
    assert not folder.exists() and box.environments.did[-1] == "release"


async def test_a_push_the_forge_refuses_says_why(box):
    hook = box.forge / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'Branch is protected: ask Ada.' >&2\nexit 1\n")
    hook.chmod(0o755)
    changed(box.clone)
    with pytest.raises(TakeOverRefused) as refused:
        await saved(box)
    why = "Branch is protected: ask Ada; pre-receive hook declined. The sandbox stays."
    assert why in str(refused.value)
    assert box.environments.git is None


async def test_what_a_save_does_not_take_is_said(box):
    another_branch(box.clone)
    changed(box.clone)
    nested(box.clone)
    taken = await saved(box)
    assert taken.commit
    assert taken.left == (
        "1 commit not pushed",
        "1 commit not pushed in `build/inner`",
    )


async def test_a_save_never_replaces_what_the_branch_has(box):
    other = box.home.parent / "other"
    git(box.home.parent, "clone", "-q", str(box.forge), str(other))
    git(other, "checkout", "-q", "-b", BRANCH)
    git(other, "commit", "-q", "--allow-empty", "-m", "went on")
    git(other, "push", "-q", "origin", BRANCH)
    head = await box.head(REPOSITORY, BRANCH)
    changed(box.clone)

    with pytest.raises(TakeOverRefused, match="has commits on the forge"):
        await saved(box)

    assert await box.head(REPOSITORY, BRANCH) == head
    assert box.environments.git is None


async def test_a_save_the_forge_does_not_confirm_is_no_save(box):
    changed(box.clone)

    async def another(repository, branch):
        return "0" * 40

    box.head = another
    with pytest.raises(SandboxUnread, match="does not have the commit"):
        await saved(box)

    async def silent(repository, branch):
        raise ConnectionError("the forge does not answer")

    box.head = silent
    with pytest.raises(SandboxUnread, match="did not answer"):
        await saved(box)


async def test_a_save_whose_answer_was_lost_is_found_on_the_branch(box, monkeypatch):
    """Tried again, later and by another administrator: the same work is not committed a second time."""
    changed(box.clone)
    real_head = box.head

    async def silent(repository, branch):
        raise ConnectionError("the forge does not answer")

    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00Z")
    box.head = silent
    with pytest.raises(SandboxUnread):
        await saved(box)
    first = await real_head("naas/web", BRANCH)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-02T00:00:00Z")
    box.head = real_head
    again = await box.sandboxes.save_on_branch(
        "s1", BRANCH, Taker("user-bo", "Bo", "bo@example.com"), "Save the work"
    )
    assert again.commit == first and again.left == ()


async def test_a_commit_needs_the_admin_s_email(box):
    changed(box.clone)
    nameless = Taker("root", "Root Admin", "")
    with pytest.raises(TakeOverRefused, match="needs your email"):
        await box.sandboxes.save_on_branch("s1", BRANCH, nameless, "Save the work")
    assert "hold" not in box.environments.did
    assert (await box.sandboxes.save_as_archive("s1", 10_000_000)).archive


async def test_the_admin_s_credential_goes_when_the_push_fails(box):
    changed(box.clone)
    await box.sandboxes.strip("s1")
    box.environments.forge = box.home / "no-forge"
    box.environments.fails["revoke_git"] = 1  # tried again
    with pytest.raises(SandboxUnread):
        await box.sandboxes.save_on_branch("s1", BRANCH, ADMIN, "Save the work")
    assert box.environments.git is None
    assert box.environments.did[-1] == "release"


# The work of a clone in a file, when nothing can be pushed from its sandbox


LEFT_AT = datetime(2026, 12, 30, 19, tzinfo=UTC)


async def bundled(box, limit: int = 10_000_000, bases: tuple[str, ...] = ("main",)):
    return await box.sandboxes.save_as_bundle(
        "s1", BRANCH, bases, ADMIN, "Save the work", LEFT_AT, limit
    )


def opened(box, taken, name: str = "admin") -> Path:
    """What the admin does with the file, in a clone of their own."""
    mine, file = box.home.parent / name, box.home.parent / f"{name}.bundle"
    git(box.home.parent, "clone", "-q", str(box.forge), str(mine))
    file.write_bytes(taken.archive)
    git(mine, "fetch", "-q", str(file), f"{BRANCH}:{BRANCH}")
    git(mine, "checkout", "-q", BRANCH)
    return mine


async def test_a_bundle_has_the_work_that_a_push_would_have(box):
    (box.clone / "a.txt").write_text("a")
    git(box.clone, "add", "-A")
    git(box.clone, "commit", "-qm", "not pushed")
    changed(box.clone)
    forced(box.clone)
    (box.clone / "debug.log").write_text("a secret of the person")
    taken = await bundled(box)
    assert taken.commit is None and taken.left == ()

    mine = opened(box, taken)
    log = git(mine, "log", "--format=%an|%ae|%s", "origin/main..").splitlines()
    assert log == [
        "Root Admin|root@example.com|Save the work",
        "Ada|ada@example.com|not pushed",
    ]
    assert (mine / "README.md").read_text() == "changed\n"
    names = git(mine, "ls-tree", "-rz", "--name-only", "HEAD").split("\0")
    assert "build/a b\nré.txt" in names
    assert not {"debug.log", "build/out"} & set(names)

    # The same work gives the same file, so a second try adds no second one.
    assert (await bundled(box)).archive == taken.archive
    # And the very tree of a push. No credential came in, and nothing went to the forge.
    assert not {"hold", "lend"} & set(box.environments.did)
    assert await box.head(REPOSITORY, BRANCH) is None
    pushed = await saved(box)
    assert git(box.forge, "rev-parse", f"{pushed.commit}^{{tree}}") == git(
        mine, "rev-parse", "HEAD^{tree}"
    )


async def test_what_a_bundle_does_not_have_is_said(box, tmp_path):
    """Work that is not in the clone's own folder too: it is in no file, so the sandbox must stay."""
    tree = tmp_path / "elsewhere"
    git(box.clone, "worktree", "add", "-q", "--detach", str(tree))
    (tree / "only.txt").write_text("x")
    assert (
        (await box.sandboxes.look("s1"))
        .work[0]
        .startswith(f"1 file not committed in `{str(tree)[:60]}")
    )
    another_branch(box.clone)
    changed(box.clone)
    nested(box.clone)
    taken = await bundled(box)
    assert taken.archive and len(taken.left) == 3
    assert taken.left[0] == "1 commit not pushed"
    assert taken.left[1].startswith("1 file not committed in `")
    assert taken.left[2] == "1 commit not pushed in `build/inner`"
    assert taken.left == (await saved(box)).left  # as after a push


async def test_a_clone_that_the_forge_has_needs_no_file(box, tmp_path):
    assert await bundled(box) == Taken()
    tree = tmp_path / "elsewhere"
    git(box.clone, "worktree", "add", "-q", "--detach", str(tree))
    (tree / "only.txt").write_text("x")
    taken = await bundled(box)
    assert taken.archive is None and len(taken.left) == 1


async def test_a_bundle_leaves_out_only_what_the_forge_confirms(box):
    """The clone says that `main` has the commit, and the forge has another `main`: the file must have all."""
    git(box.clone, "commit", "-q", "--allow-empty", "-m", "only here")
    git(box.clone, "update-ref", "refs/remotes/origin/main", "HEAD")
    changed(box.clone)
    taken = await bundled(box)
    assert (BRANCH, git(box.clone, "rev-parse", "HEAD")) not in box.asked
    assert ("main", git(box.clone, "rev-parse", "HEAD")) in box.asked
    empty = box.home.parent / "empty"
    git(box.home.parent, "init", "-q", str(empty))
    (empty / "work.bundle").write_bytes(taken.archive)
    git(empty, "fetch", "-q", "work.bundle", f"{BRANCH}:{BRANCH}")
    subjects = git(empty, "log", "--format=%s", BRANCH).splitlines()
    assert subjects == ["Save the work", "only here", "first"]


async def test_a_forge_that_does_not_answer_ends_a_bundle(box):
    changed(box.clone)

    async def down(*_asked):
        raise ConnectionError("the forge is down")

    box.holds = down
    with pytest.raises(SandboxUnread):
        await bundled(box)


async def test_a_bundle_holds_no_history_and_has_a_limit(box):
    (box.clone / "big").write_bytes(os.urandom(300_000))
    git(box.clone, "add", "-A")
    git(box.clone, "commit", "-qm", "big")
    git(box.clone, "push", "-q", "origin", f"HEAD:{BRANCH}")
    changed(box.clone)
    assert len((await bundled(box)).archive) < 10_000
    (box.clone / "also big").write_bytes(os.urandom(300_000))
    with pytest.raises(TakeOverRefused, match="does not fit"):
        await bundled(box, limit=100_000)


async def test_a_bundle_runs_no_program_of_the_clone_and_leaves_no_copy(
    box, monkeypatch
):
    folder = box.home.parent / "copy"
    monkeypatch.setattr(
        "naas_abi_core.services.work.host.run_sandboxes._new_folder",
        lambda: str(folder),
    )
    ran = programs(box)
    assert (await bundled(box)).archive
    assert not ran.exists() and not folder.exists()
    without_its_head(box.clone)
    with pytest.raises(SandboxUnread):
        await bundled(box)
    assert not ran.exists() and not folder.exists()


async def test_the_work_folder_is_saved_without_what_is_the_agent_s(box):
    box.session.repository = None
    for name in (".claude", ".codex", "report"):
        (box.home / name).mkdir()
        (box.home / name / "x").write_text(name)
    taken = await box.sandboxes.save_as_archive("s1", 10_000_000)
    with tarfile.open(fileobj=io.BytesIO(taken.archive)) as archive:
        names = set(archive.getnames())
    assert {"./report/x", "./web/README.md"} <= names
    assert not [n for n in names if ".claude" in n or ".codex" in n]
    assert taken.left == ()

    (box.home / ".mine").write_text("x")
    assert (await box.sandboxes.save_as_archive("s1", 10_000_000)).left == ("`.mine`",)


async def test_a_work_folder_over_the_limit_is_refused(box):
    with pytest.raises(TakeOverRefused, match="does not fit"):
        await box.sandboxes.save_as_archive("s1", 100)


async def test_an_empty_work_folder_has_nothing_to_take_over(box):
    shutil.rmtree(box.clone)
    with pytest.raises(TakeOverRefused, match="nothing to take over"):
        await box.sandboxes.save_as_archive("s1", 100)


async def test_the_engine_itself_may_ask_the_forge_for_a_commit():
    """What `holds` does behind a bundle, with the real IAM: read as the engine, for nobody."""
    forge = InMemoryAdapter()
    forge.ensure_repo(owner="acme", name="web")
    first = forge.upsert_file(
        repo_id=REPOSITORY, path="a", content="a", message="a", branch="main"
    ).sha
    last = forge.upsert_file(
        repo_id=REPOSITORY, path="b", content="b", message="b", branch="main"
    ).sha
    forge.create_branch(repo_id=REPOSITORY, name=BRANCH, from_ref="main")
    here = forge.upsert_file(
        repo_id=REPOSITORY, path="c", content="c", message="c", branch=BRANCH
    ).sha
    heads = SourceControlBranchHeads(wire(SourceControlService(forge), contract_iam()))
    with as_service_account("engine"):
        assert await heads.holds(REPOSITORY, "main", first)
        assert await heads.holds(REPOSITORY, "main", last)
        assert not await heads.holds(REPOSITORY, "main", here)
        assert not await heads.holds(REPOSITORY, "gone", last)
        assert not await heads.holds(REPOSITORY, "main", "f" * 40)
