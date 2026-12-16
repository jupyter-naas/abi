"""A task's changes and its review rounds through the work service: the diff of its branch on in-memory forges (the
default forge and one named `github`), since a round's head, cut at the limits; the rounds of a task sent back with
line comments, whose builder is told the round's note and head; and the IAM checks of each operation."""

import time
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_heads import (
    SourceControlBranchHeads,
)
from naas_abi_core.services.work.runs.domain.changes import ChangeLimits
from naas_abi_core.services.work.runs.domain.models import SessionState
from naas_abi_core.services.work.WorkPorts import (
    LineComment,
    NewProject,
    NewTask,
    SendBack,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@dataclass
class World:
    h: IAMHarness
    work: WorkService
    runs: InMemoryRuns
    forges: SourceControlWorld
    people: dict
    history: InMemoryHistory


@pytest.fixture
def world(work_store, object_storage) -> Iterator[World]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(NEXUS)
    iam._register_catalog(CATALOG)
    h = IAMHarness(iam)
    workspace = h.register(WS)
    people = {}
    for name, role in (("ada", "admin"), ("mia", "member"), ("vera", "viewer")):
        people[name] = h.user(name)
        h.attach(f"builtin.{role}", people[name].id, workspace)
    people["sam"] = h.user("sam")
    h.attach("builtin.admin", people["sam"].id, h.register("ws-2"))

    forges = SourceControlWorld()
    runs = InMemoryRuns()
    host = WorkHost(
        work_store,
        object_storage,
        sessions=runs,
        lease_seconds=10.0,  # one host: a short lease is lost on a loaded machine, and nothing here takes it over
        heads=SourceControlBranchHeads(forges.source_control),
    )
    history = InMemoryHistory()
    work = WorkService(host, history)
    work.set_services(IEngine.Services(iam=iam, source_control=forges.source_control))
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield World(h, work, runs, forges, people, history)
    finally:
        host.stop()


@pytest.fixture(params=("acme/web", "github:acme/web"), ids=("default", "named"))
def repository(request, world: World) -> str:
    return world.forges.repository(request.param)


def _project(world: World, repository: str | None, name: str = "web"):
    with world.h.as_(world.people["ada"]):
        project = world.work.create_project(WS, NewProject(name, default_branch="main"))

    async def bind(work):
        return await work.projects.update_project(
            project.id, repository=repository or ""
        )

    if repository:
        with world.h.as_(world.people["ada"]):
            world.work.host.run(lambda: _in_workspace(world, bind))
    return project


async def _in_workspace(world: World, operation):
    return await operation(await world.work.host.workspace(WS))


def _built(world: World, project) -> tuple[int, str]:
    """A task that mia moves into In progress: its build starts on a branch cut from `main`."""
    with world.h.as_(world.people["mia"]):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")
    wait_for(lambda: any(s.task_id == task.id for s in world.runs.started))

    def recorded() -> bool:
        with world.h.as_(world.people["mia"]):
            return any(r.session_id for r in world.work.get_task(task.id).runs)

    wait_for(recorded)
    spec = next(s for s in world.runs.started if s.task_id == task.id)
    assert spec.branch is not None and spec.base == "main"
    return task.id, spec.branch


def test_the_changes_of_a_task_are_its_branch_against_its_base(
    world: World, repository
):
    project = _project(world, repository)
    task_id, branch = _built(world, project)
    head = world.forges.push(
        repository, branch, {"login.py": "def login():\n    return True\n"}
    )
    with world.h.as_(world.people["vera"]):
        changes = world.work.get_changes(task_id)
    assert (changes.branch, changes.head, changes.nothing) == (branch, head, None)
    assert changes.base == "main" and not changes.truncated
    [changed] = changes.files
    assert (changed.path, changed.status) == ("login.py", "added")
    assert changed.patch is not None and "+def login():" in changed.patch
    assert not changed.binary and not changed.too_large


def test_nothing_to_show_says_why(world: World, repository):
    unbound = _project(world, None)
    task_id, branch = _built(world, unbound)
    with world.h.as_(world.people["mia"]):
        changes = world.work.get_changes(task_id)
        assert (changes.nothing, changes.branch) == ("no_repository", branch)
        fresh = world.work.create_task(
            unbound.id, NewTask("Not started", stage="ready")
        )
        assert world.work.get_changes(fresh.id).nothing == "nothing"

    bound = _project(world, repository, "site")
    task_id, _ = _built(world, bound)
    with world.h.as_(world.people["mia"]):
        assert world.work.get_changes(task_id).nothing == "unpushed"


def test_each_limit_leaves_out_the_patches_over_it(
    world: World, repository, monkeypatch
):
    from naas_abi_core.services.work.host import task_changes

    project = _project(world, repository)
    task_id, branch = _built(world, project)
    world.forges.push(
        repository,
        branch,
        {
            "a.txt": "a\n" * 10,
            "b.txt": "b\n" * 400,
            "c.txt": "c\n" * 10,
            "logo.png": "png",
        },
    )
    world.forges.binary(repository, "logo.png")

    def as_mia():
        return world.h.as_(world.people["mia"])

    def read(limits: ChangeLimits):
        monkeypatch.setattr(task_changes, "LIMITS", limits)
        with as_mia():
            return {f.path: f for f in world.work.get_changes(task_id).files}

    found = read(ChangeLimits())
    assert found["logo.png"].binary and found["logo.png"].patch is None
    assert all(found[p].patch for p in ("a.txt", "b.txt", "c.txt"))

    # One file's patch over its limit: that file only.
    found = read(ChangeLimits(file_patch=500))
    assert found["b.txt"].too_large and found["b.txt"].patch is None
    assert found["a.txt"].patch and found["c.txt"].patch

    # All the patches over theirs: the files after the limit are left out of it.
    sizes = len(found["a.txt"].patch.encode())
    found = read(ChangeLimits(patches=sizes + 10))
    assert (
        found["a.txt"].patch and found["b.txt"].too_large and found["c.txt"].too_large
    )

    # The number of files: the list is cut, and says so.
    monkeypatch.setattr(task_changes, "LIMITS", ChangeLimits(files=2))
    with as_mia():
        changes = world.work.get_changes(task_id)
    assert len(changes.files) == 2 and changes.truncated

    # A forge that cuts its own list says so too.
    monkeypatch.setattr(task_changes, "LIMITS", ChangeLimits())
    world.forges.cut(repository, 1)
    with as_mia():
        changes = world.work.get_changes(task_id)
    assert len(changes.files) == 1 and changes.truncated


def _agents(world: World, task_id: int) -> list[str]:
    return [s.agent for s in world.runs.started if s.task_id == task_id]


def _turn_ends(world: World, task_id: int, agent: str) -> None:
    """The turn of the task's `agent` ends, as the agent session service reports it: a session the task left stops."""
    for session_id, session in list(world.runs.sessions.items()):
        if session.spec.task_id == task_id and session.spec.agent == agent:
            world.runs.set_state(session_id, SessionState.IDLE)
            world.work.host.session_reported(session_id)
            wait_for(lambda sid=session_id: sid in world.runs.stopped)


def _in_review(world: World, task_id: int) -> None:
    """Mia moves the task to Review: its build stops once its turn ends, and its reviewer starts."""
    with world.h.as_(world.people["mia"]):
        world.work.move_task(task_id, "review")
    wait_for(lambda: "review" in _agents(world, task_id))
    _turn_ends(world, task_id, "build")


def test_a_task_sent_back_with_comments_opens_a_round_its_builder_is_told(
    world: World, repository
):
    project = _project(world, repository)
    task_id, branch = _built(world, project)
    first = world.forges.push(
        repository, branch, {"login.py": "def login():\n    return 1\n"}
    )
    _in_review(world, task_id)
    comment = LineComment(
        path="login.py",
        line=2,
        end_line=2,
        commit=first,
        text="    return 1",
        body="Return a bool.",
    )
    review = SendBack("Two fixes.", (comment,), idempotency_key="review-1")
    with world.h.as_(world.people["mia"]):
        sent = world.work.send_back(task_id, review)
    _turn_ends(world, task_id, "review")
    assert (sent.task.stage, sent.repeated) == ("in_progress", False)
    assert sent.note.body == "Two fixes." and sent.note.comments == (comment,)

    # A repeat of the same call writes no second note, moves nothing and records nothing.
    with world.h.as_(world.people["mia"]):
        again = world.work.send_back(task_id, review)
        detail = world.work.get_task(task_id)
    assert again.note.id == sent.note.id and again.task.stage == "in_progress"
    assert again.repeated
    assert [n.id for n in detail.notes if n.body == "Two fixes."] == [sent.note.id]
    assert [a for _, a, _ in world.history.records].count("send_back") == 1

    def recorded() -> bool:
        with world.h.as_(world.people["vera"]):
            [round_] = world.work.list_rounds(task_id)
        return round_.head is not None

    # The stage engine reads the branch's head on the forge and records it on the round in the background.
    wait_for(recorded)
    with world.h.as_(world.people["vera"]):
        [round_] = world.work.list_rounds(task_id)
    assert (round_.number, round_.source, round_.target) == (1, "review", "in_progress")
    assert round_.head == first and round_.author == "you"
    assert round_.by_id == world.people["mia"].id
    assert round_.note is not None and round_.note.comments == (comment,)

    # The builder is told the round's note and its head.
    def told() -> str:
        return "\n".join(
            [p for _, p in world.runs.resumed + world.runs.prompted]
            + [s.brief for s in world.runs.started if s.agent == "build"][1:]
        )

    wait_for(lambda: first in told())
    assert "Two fixes." in told() and "Return a bool." in told()

    # The changes since the round: only what was pushed after its head.
    world.forges.push(repository, branch, {"session.py": "token = None\n"})
    with world.h.as_(world.people["vera"]):
        since = world.work.get_changes(task_id, since=1)
        whole = world.work.get_changes(task_id)
    assert since.since == 1 and [f.path for f in since.files] == ["session.py"]
    assert sorted(f.path for f in whole.files) == ["login.py", "session.py"]

    with (
        world.h.as_(world.people["vera"]),
        pytest.raises(WorkInvalid, match="no round 2"),
    ):
        world.work.get_changes(task_id, since=2)


def test_the_changes_since_a_round_the_branch_was_rebased_after_are_refused(
    world: World, repository
):
    project = _project(world, repository)
    task_id, branch = _built(world, project)
    world.forges.push(repository, branch, {"login.py": "return 1\n"})
    _in_review(world, task_id)
    with world.h.as_(world.people["mia"]):
        world.work.send_back(task_id, SendBack("Rebase it."))
    _turn_ends(world, task_id, "review")
    with world.h.as_(world.people["vera"]):
        wait_for(lambda: world.work.list_rounds(task_id)[0].head is not None)

    # The base moves on, and the agent rebases: its branch is made again on it, with new commits.
    world.forges.push(repository, "main", {"base.py": "x = 1\n"})
    double, path = world.forges.double(repository)
    double.delete_branch(repo_id=path, name=branch)
    world.forges.push(repository, branch, {"login.py": "return True\n"})

    with (
        world.h.as_(world.people["vera"]),
        pytest.raises(WorkInvalid, match="no longer holds round 1's head"),
    ):
        world.work.get_changes(task_id, since=1)
    with world.h.as_(world.people["vera"]):
        whole = world.work.get_changes(task_id)
    assert [f.path for f in whole.files] == ["login.py"]


def test_a_comment_the_board_refuses_moves_nothing(world: World, repository):
    project = _project(world, repository)
    task_id, branch = _built(world, project)
    head = world.forges.push(repository, branch)
    _in_review(world, task_id)
    outside = LineComment(
        path="../etc/passwd", line=1, commit=head, text="x", body="No."
    )
    with world.h.as_(world.people["mia"]), pytest.raises(WorkInvalid):
        world.work.send_back(task_id, SendBack("Fix it.", (outside,)))
    with world.h.as_(world.people["mia"]):
        assert world.work.get_task(task_id).task.stage == "review"
        assert world.work.list_rounds(task_id) == []


def test_each_operation_checks_the_caller(world: World, repository):
    project = _project(world, repository)
    task_id, branch = _built(world, project)
    world.forges.push(repository, branch)
    _in_review(world, task_id)

    # A viewer reads the changes and the rounds, and may not send a task back.
    with world.h.as_(world.people["vera"]):
        world.work.get_changes(task_id)
        world.work.list_rounds(task_id)
        with pytest.raises(PermissionDeniedError):
            world.work.send_back(task_id, SendBack("No."))

    # One who sees the task but may not read it is refused (403); a stranger sees nothing (404).
    world.h.grant(world.people["sam"].id, statement("Allow", ["work:ListTasks"], ["*"]))
    with world.h.as_(world.people["sam"]):
        with pytest.raises(PermissionDeniedError):
            world.work.get_changes(task_id)
        with pytest.raises(PermissionDeniedError):
            world.work.list_rounds(task_id)
    stranger = world.h.user("stranger")
    with world.h.as_(stranger), pytest.raises(WorkNotFound):
        world.work.get_changes(task_id)

    with world.h.as_(world.people["mia"]):
        assert world.work.get_task(task_id).task.stage == "review"


def test_an_unreachable_forge_is_unavailable(world: World, repository):
    project = _project(world, repository)
    task_id, branch = _built(world, project)
    world.forges.push(repository, branch)
    world.forges.unreachable()
    with world.h.as_(world.people["mia"]), pytest.raises(WorkUnavailable):
        world.work.get_changes(task_id)
