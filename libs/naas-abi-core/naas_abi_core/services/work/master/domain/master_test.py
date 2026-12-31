import asyncio
import json
import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import anyio
import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.approvers import InMemoryRequestApprovers
from naas_abi_core.services.work.master.adapters.contracts.master_board_contract import (
    ARCHIVED,
    PROJECTS,
    TASKS,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_api_dispatcher import (
    InMemoryApiDispatcher,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_board import (
    InMemoryMasterBoard,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_coordinators import (
    InMemoryMasterCoordinators,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_sessions import (
    InMemoryMasterSessions,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_request_log import (
    InMemoryRequestLog,
)
from naas_abi_core.services.work.master.domain.master import STOPPED, Master
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    GitResult,
    GitRun,
    GitUnavailable,
    InvalidRequest,
    MasterEnd,
    MasterError,
    MasterKey,
    MasterKind,
    MasterRequest,
    MasterSession,
    NotMaster,
    NotMine,
    Place,
    RequestNotFound,
    RequestState,
    RightsUnread,
    person_key,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
OWNER = person_key("o1", "usr_ada")
MASTER = MasterSession(
    OWNER, 1, "claude", "opus", session_id="session-9", live=True, run_id="r9"
)
ADA, BOB = Actor("usr_ada", "Ada"), Actor("usr_bob", "Bob")
SANDBOX_45 = Place(2, 45, "task 45's sandbox (api)")
DELETE = {"method": "DELETE", "path": "/api/work/tasks/12"}


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class FakeGit:
    """Answers `ran <argv>`; `available` False: its sandboxes can't run git now; `printed` replaces what it prints.
    `acting_as`: the approver of each run (None for a read)."""

    def __init__(self) -> None:
        self.runs: list[tuple[Place, GitRun]] = []
        self.acting_as: list[Actor | None] = []
        self.available = True
        self.printed: str | None = None

    async def run(self, place, run, *, by=None):
        if not self.available:
            raise GitUnavailable(
                f"The sandbox of {place.label} can't run git now: try again once it runs."
            )
        self.runs.append((place, run))
        self.acting_as.append(by)
        return GitResult(
            0,
            self.printed if self.printed is not None else f"ran {' '.join(run.argv)}\n",
        )


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def parts(clock):
    moves: list[str] = []

    def move(body, id):
        stage = body.get("stage") or body["column"]
        moves.append(stage)
        return 200, {"id": int(id), "stage": stage}

    return {
        "sessions": InMemoryMasterSessions(MASTER),
        "requests": InMemoryRequestLog(),
        "api": InMemoryApiDispatcher(
            {
                "GET /api/work/board": lambda body: (200, {"tasks": []}),
                "POST /api/work/tasks/{id}/move": move,
                "DELETE /api/work/tasks/{id}": lambda body, id: (204, None),
            }
        ),
        "board": InMemoryMasterBoard(PROJECTS, TASKS, ARCHIVED),
        "git": FakeGit(),
        "clock": clock,
        "moves": moves,
    }


NAMES = ("sessions", "requests", "api", "board", "git", "clock")


def build(parts, wait=5.0, **more) -> Master:
    return Master(**{name: parts[name] for name in NAMES}, wait=wait, **more)


@pytest.fixture
def master(parts):
    return build(parts)


async def ask(master, op, args, session="session-9"):
    return await master.handle(session, op, args)


async def until_pending(master, count=1):
    async def wait():
        while len(await master.pending()) < count:
            await asyncio.sleep(0.005)

    await asyncio.wait_for(wait(), 2)
    return (await master.pending())[-1]


def write(path="/api/work/tasks/12", why="x", method="DELETE", body=None):
    return {
        "method": method,
        "path": path,
        "why": why,
        **({"body": body} if body is not None else {}),
    }


# The session gate


@pytest.mark.parametrize(
    "session",
    ["session-1", "unknown", ""],
    ids=["a task agent's", "an unknown one", "none"],
)
async def test_only_the_master_s_own_agent_session_gets_an_answer(master, session):
    with pytest.raises(NotMaster, match="isn't a Master's") as refused:
        await ask(master, "tasks", {}, session=session)
    # Named as the agents' tools are, never as operations (`master.*`).
    assert "`master_*` tools" in str(refused.value)
    assert "`coordinator_*` tools" in str(refused.value)
    assert ".*" not in str(refused.value)


async def test_a_stopped_master_gets_no_answer(parts):
    await parts["sessions"].save(replace(MASTER, live=False))

    with pytest.raises(NotMaster, match="No Master is running"):
        await ask(build(parts), "tasks", {})


async def test_without_a_master_nobody_gets_an_answer(parts):
    parts["sessions"] = InMemoryMasterSessions()

    with pytest.raises(NotMaster, match="No Master is running"):
        await ask(build(parts), "tasks", {})


async def test_a_master_being_launched_gets_no_answer(parts):
    await parts["sessions"].save(replace(MASTER, live=False, launching=True))

    with pytest.raises(NotMaster, match="No Master is running"):
        await ask(build(parts), "tasks", {})


async def test_an_unknown_command_is_refused(master):
    with pytest.raises(InvalidRequest, match="Unknown command"):
        await ask(master, "drop", {})


async def test_the_sql_console_is_gone(master):
    with pytest.raises(InvalidRequest, match="Unknown command 'sql'"):
        await ask(master, "sql", {"statement": "SELECT 1"})


# Reads


async def test_tasks_and_show_read_the_person_s_tasks_of_any_project(master):
    assert {
        t["id"] for t in (await ask(master, "tasks", {"project": "api"}))["tasks"]
    } == {44, 45}
    shown = (await ask(master, "show", {"id": 45}))["task"]
    assert (
        shown["sessions"][0]["branch"] == "work/45-x"
        and shown["project"]["name"] == "api"
    )


async def test_a_master_never_reads_or_acts_on_another_person_s_task(master, parts):
    # Task 46 is usr_bob's: usr_ada's Master doesn't list it, and refuses it everywhere.
    assert {t["id"] for t in (await ask(master, "tasks", {}))["tasks"]} == {44, 45, 12}
    for op, args in (
        ("show", {"id": 46}),
        ("git", {"argv": ["log"], "task": 46}),
        ("api", {"method": "GET", "path": "/api/work/tasks/46"}),
        ("api", {"method": "DELETE", "path": "/api/work/tasks/46", "why": "Gone."}),
    ):
        with pytest.raises(NotMine, match="not in its scope"):
            await ask(master, op, args)
    assert parts["api"].calls == [] and parts["git"].runs == []
    assert await master.pending() == []


async def test_a_master_reads_the_board_with_its_person_s_tasks_alone(parts):
    board = {
        "tasks": [{"id": 44, "owner_id": "usr_ada"}, {"id": 12, "owner_id": "usr_bob"}],
        "sessions": {"44": [{"id": "r1"}], "12": [{"id": "r2"}]},
        "states": [{"task_id": 44, "held": None}, {"task_id": 12, "held": "Bob's"}],
        "waits": [
            {"task_id": 44},
            {"task_id": 12},
            {"task_id": None, "person": "usr_ada"},
            {"task_id": None, "person": "usr_bob"},
        ],
    }
    parts["api"] = InMemoryApiDispatcher(
        {"GET /api/work/board": lambda body: (200, board)}
    )

    body = (
        await ask(build(parts), "api", {"method": "GET", "path": "/api/work/board"})
    )["reply"]["body"]

    assert [t["id"] for t in body["tasks"]] == [44]
    assert list(body["sessions"]) == ["44"]
    assert body["states"] == [{"task_id": 44, "held": None}]
    assert body["waits"] == [{"task_id": 44}, {"task_id": None, "person": "usr_ada"}]


@pytest.mark.parametrize(
    "path",
    [
        "/api/work/tasks/%34%36",
        "/api/work/%74asks/46",
        "/api/work/tasks/046",
        "/api/work/tasks/46/",
        "/api/work/tasks/46/notes",
        "/api/tasks/46?full=1",
    ],
)
async def test_a_task_path_encoded_or_written_another_way_is_still_another_person_s(
    master, parts, path
):
    for args in (
        {"method": "GET", "path": path},
        {"method": "DELETE", "path": path, "why": "Gone."},
    ):
        with pytest.raises(NotMine, match="Task 46 is not your person's task"):
            await ask(master, "api", args)
    assert parts["api"].calls == [] and await master.pending() == []


# Forms the API reads as task 46 too, which name it by more than its digits.
NOT_DIGITS = ["+46", "%2B46", "46.0", "4_6", "%2046", "46%20", "%D9%A4%D9%A6"]


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH", "PUT", "DELETE"])
@pytest.mark.parametrize("segment", NOT_DIGITS)
async def test_a_task_named_by_more_than_its_digits_is_refused_for_every_method(
    master, parts, method, segment
):
    """Else no rule finds the task, and a write on another person's task would be filed for approval."""
    for path in (
        f"/api/work/tasks/{segment}",
        f"/api/work/tasks/{segment}/notes",
        f"/api/tasks/{segment}/links/12",
        f"/api/work/projects/2/tasks/{segment}",
    ):
        args = {"method": method, "path": path, "why": "Gone."}
        with pytest.raises(InvalidRequest, match="name it by its number alone"):
            await ask(master, "api", args)
    assert parts["api"].calls == [] and await master.pending() == []


# Forms the rule reads as task 44: each finds the task, its project and its owner.
DIGITS_44 = [
    "/api/work/tasks/44",
    "/api/work/tasks/%34%34",
    "/api/work/%74asks/44",
    "/api/work/tasks/044",
    "/api/tasks/44/notes",
]


@pytest.mark.parametrize("path", DIGITS_44)
async def test_each_form_of_a_task_path_finds_its_project_s_approvers(parts, path):
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"git"}}, approvers={2: {"usr_bob"}, None: {"usr_eve"}}
    )
    master = build(parts, wait=0.0, approvers=approvers)

    asked = await ask(master, "api", {"method": "DELETE", "path": path, "why": "Go."})

    who = await master.approvers(await master.request(asked["request"]["id"]))
    assert who.others == {"usr_bob"}  # project 2's, not the organisation's


@pytest.mark.parametrize("path", DIGITS_44)
async def test_each_form_of_a_task_path_is_denied_once_the_task_is_handed_over(
    parts, path
):
    master = build(parts, wait=0.0)
    asked = await ask(master, "api", {"method": "DELETE", "path": path, "why": "Go."})
    hand_over(parts, 44, "usr_bob")

    done = await master.approve(asked["request"]["id"], by=ADA)

    assert done.state is RequestState.DENIED and parts["api"].calls == []


@pytest.mark.parametrize(
    "path",
    ["/api/work/%62oard", "/api/work/workspaces/w1/board"],
)
async def test_a_board_path_encoded_or_of_a_workspace_is_read_with_its_person_s_tasks_alone(
    parts, path
):
    board = {
        "tasks": [{"id": 44, "owner_id": "usr_ada"}, {"id": 12, "owner_id": "usr_bob"}]
    }
    parts["api"] = InMemoryApiDispatcher({f"GET {path}": lambda body: (200, board)})

    body = (await ask(build(parts), "api", {"method": "GET", "path": path}))["reply"][
        "body"
    ]

    assert [t["id"] for t in body["tasks"]] == [44]


@pytest.mark.parametrize(
    "path",
    [
        "/api/work/workspaces/w1/changes",
        "/api/work/projects/2/tasks",
        "/api/work/%74asks",
        "/api/work/tasks?owner=usr_bob",
    ],
)
async def test_a_read_of_everyone_s_tasks_is_refused(master, parts, path):
    with pytest.raises(InvalidRequest, match="reads tasks of everyone"):
        await ask(master, "api", {"method": "GET", "path": path})
    assert parts["api"].calls == []


async def test_a_write_needing_a_right_its_person_lacks_goes_to_the_project_s_approvers(
    parts,
):
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"git"}, "usr_bob": {"api"}}, approvers={2: {"usr_bob"}}
    )
    master = build(parts, wait=0.0, approvers=approvers)
    asked = (
        await ask(
            master,
            "api",
            {"method": "DELETE", "path": "/api/work/tasks/44", "why": "Gone."},
        )
    )["request"]

    who = await master.approvers(await master.request(asked["id"]))
    assert who.needs == ("api:DELETE /api/work/tasks/44",) and who.others == {"usr_bob"}
    with pytest.raises(InvalidRequest, match="needs a right usr_ada doesn't hold"):
        await master.approve(asked["id"], by=ADA)
    with pytest.raises(InvalidRequest, match="usr_ada's to settle"):
        await master.approve(asked["id"], by=Actor("usr_eve", "Eve"))
    done = await master.approve(asked["id"], by=BOB)
    assert done.decided_by == BOB and parts["api"].acting_as == [BOB]


async def test_an_approver_without_the_right_the_write_needs_runs_nothing(parts):
    """Bob approves requests on the project but holds no right of the write itself: it is checked for him as it
    runs, and nothing runs."""
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"git"}}, approvers={2: {"usr_bob"}}
    )
    master = build(parts, wait=0.0, approvers=approvers)
    asked = (
        await ask(
            master,
            "api",
            {"method": "DELETE", "path": "/api/work/tasks/44", "why": "Gone."},
        )
    )["request"]

    done = await master.approve(asked["id"], by=BOB)

    assert done.outcome is not None and done.outcome.error == (
        "Bob doesn't hold the right it needs (api:DELETE /api/work/tasks/44): it did not run."
    )
    assert parts["api"].acting_as == []


class Gates:
    """Moves to Done, and starts of its agent `qa-agent`, approve a stage."""

    def __init__(self) -> None:
        self.asked: list[tuple[int, str | None, str | None]] = []

    async def gate(self, task_id, *, stage=None, agent=None):
        self.asked.append((task_id, stage, agent))
        return "done" if stage == "done" or agent == "qa-agent" else None

    async def approval(self, task_id, stage=None):
        return stage or "done"

    async def lands(self, task_id, *, stage=None, agent=None):
        return None

    async def create_gate(self, project_id, stage, workflow_id=None):
        self.asked.append((project_id, stage, workflow_id))
        return "done" if stage == "done" else None


class LandingGates(Gates):
    """A move to Done, or a start of its agent, lands the task: the right to land stands for its approval."""

    async def gate(self, task_id, *, stage=None, agent=None):
        return None

    async def lands(self, task_id, *, stage=None, agent=None):
        return "done" if stage == "done" or agent == "qa-agent" else None


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("move", {"stage": "done"}),
        ("approve", {}),
        ("approve", {"stage": "done"}),
        ("runs", {"agent": "qa-agent"}),
    ],
)
async def test_a_write_that_lands_the_task_needs_the_right_to_land_and_no_approval(
    parts, route, body
):
    """As the person's own move or approval into the column that lands: Ada may not approve stages. Without the right
    to land it goes to Bob; with it, it is hers."""
    rights = {"usr_ada": {"api", "move"}, "usr_bob": {"*"}}
    approvers = InMemoryRequestApprovers(rights=rights, approvers={2: {"usr_bob"}})
    master = build(parts, wait=0.0, approvers=approvers, gates=LandingGates())
    asked = (
        await ask(
            master,
            "api",
            {
                "method": "POST",
                "path": f"/api/work/tasks/44/{route}",
                "body": body,
                "why": "x",
            },
        )
    )["request"]["id"]
    request = await master.request(asked)

    assert (await master.approvers(request)).needs == ("land",)
    approvers.rights["usr_ada"].add("land")
    assert (await master.approvers(request)).needs == ()


class BrokenGates(Gates):
    """A gate that can't be read: its workflow is gone, its workspace not composed."""

    async def gate(self, task_id, *, stage=None, agent=None):
        raise RuntimeError("no workflow")

    async def lands(self, task_id, *, stage=None, agent=None):
        raise RuntimeError("no workflow")

    async def create_gate(self, project_id, stage, workflow_id=None):
        raise RuntimeError("no workflow")


@pytest.mark.parametrize(
    ("body", "needs"),
    [
        ({"stage": "done"}, ("approve:done",)),
        ({"column": "done"}, ("approve:done",)),
        ({"stage": "ready"}, ()),
    ],
)
async def test_a_move_that_approves_a_stage_needs_the_right_to_approve_it(
    parts, body, needs
):
    """As a person's own move does: Ada may move tasks (`api`), not approve a stage; a move to Done goes to Bob."""
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"api"}, "usr_bob": {"api", "approve"}},
        approvers={2: {"usr_bob"}},
    )
    master = build(parts, wait=0.0, approvers=approvers, gates=Gates())
    asked = (
        await ask(
            master,
            "api",
            {
                "method": "POST",
                "path": "/api/work/tasks/44/move",
                "body": body,
                "why": "It is done.",
            },
        )
    )["request"]

    who = await master.approvers(await master.request(asked["id"]))
    assert who.needs == needs
    by = BOB if needs else ADA
    if needs:
        with pytest.raises(InvalidRequest, match="needs a right usr_ada doesn't hold"):
            await master.approve(asked["id"], by=ADA)
    done = await master.approve(asked["id"], by=by)
    assert done.outcome is not None and done.outcome.error is None
    assert parts["api"].acting_as == [by]


async def test_a_run_start_that_approves_a_stage_needs_the_right_to_approve_it(parts):
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"api"}}, approvers={2: {"usr_bob"}}
    )
    gates = Gates()
    master = build(parts, wait=0.0, approvers=approvers, gates=gates)
    asked = (
        await ask(
            master,
            "api",
            {
                "method": "POST",
                "path": "/api/work/tasks/44/runs",
                "body": {"agent": "qa-agent"},
                "why": "Check it.",
            },
        )
    )["request"]

    who = await master.approvers(await master.request(asked["id"]))
    assert who.needs == ("approve:done",) and (44, None, "qa-agent") in gates.asked


@pytest.mark.parametrize(
    ("stage", "needs"), [("done", ("approve:done",)), ("ready", ())]
)
async def test_a_create_is_on_its_project_and_past_a_gate_needs_the_right_to_approve_it(
    parts, stage, needs
):
    """A create names its project (`/api/work/projects/2/tasks`), not the organisation: the project's approvers
    settle it. Made in Done, it approves a stage, as the person's own create there does."""
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"api"}, "usr_bob": {"api", "approve"}},
        approvers={2: {"usr_bob"}},
    )
    master = build(parts, wait=0.0, approvers=approvers, gates=Gates())
    asked = (
        await ask(
            master,
            "api",
            {
                "method": "POST",
                "path": "/api/work/projects/2/tasks",
                "body": {"title": "Ship it", "stage": stage},
                "why": "Record it.",
            },
        )
    )["request"]
    request = await master.request(asked["id"])

    assert await master.project_of(request) == 2
    who = await master.approvers(request)
    assert who.needs == needs
    assert who.others == (frozenset({"usr_bob"}) if needs else frozenset())


async def test_a_create_s_gate_is_read_in_the_workflow_its_body_names(parts):
    """A create may name its workflow (`workflow_id`), as the person's own create does: its gate is that workflow's."""
    gates = Gates()
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"api"}, "usr_bob": {"api", "approve"}},
        approvers={2: {"usr_bob"}},
    )
    master = build(parts, wait=0.0, approvers=approvers, gates=gates)
    asked = (
        await ask(
            master,
            "api",
            {
                "method": "POST",
                "path": "/api/work/projects/2/tasks",
                "body": {"title": "Ship it", "stage": "done", "workflow_id": 7},
                "why": "Record it.",
            },
        )
    )["request"]
    who = await master.approvers(await master.request(asked["id"]))
    assert who.needs == ("approve:done",)
    assert set(gates.asked) == {(2, "done", 7)}


async def test_a_gate_that_can_t_be_read_needs_the_approvers_and_fails_nothing_else(
    parts,
):
    """One request whose gate can't be read never fails another's list or approval: it counts as a gate, so the
    approvers settle it, and the write's own call checks it again."""
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"api"}, "usr_bob": {"api", "approve"}},
        approvers={2: {"usr_bob"}},
    )
    master = build(parts, wait=0.0, approvers=approvers, gates=BrokenGates())
    asked = (
        await ask(
            master,
            "api",
            {
                "method": "POST",
                "path": "/api/work/tasks/44/move",
                "body": {"stage": "done"},
                "why": "It is done.",
            },
        )
    )["request"]

    who = await master.approvers(await master.request(asked["id"]))
    assert who.needs == ("approve:done",)


async def test_a_write_is_checked_on_its_own_task_for_its_approver(parts):
    """Bob may write anywhere, but a Deny on task 44 alone refuses his own call on it: the write never runs."""
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"git"}, "usr_bob": {"api"}}, approvers={2: {"usr_bob"}}
    )
    approvers.denied.add(("usr_bob", 44, "api:DELETE /api/work/tasks/44"))
    master = build(parts, wait=0.0, approvers=approvers)
    asked = (
        await ask(
            master,
            "api",
            {"method": "DELETE", "path": "/api/work/tasks/44", "why": "Gone."},
        )
    )["request"]

    done = await master.approve(asked["id"], by=BOB)

    assert done.outcome is not None and "it did not run" in (done.outcome.error or "")
    assert parts["api"].acting_as == []


def hand_over(parts, task_id, to):
    board = parts["board"]
    board._tasks = [
        {**t, "owner_id": to} if t["id"] == task_id else t for t in board._tasks
    ]


@pytest.mark.parametrize(
    "args",
    [
        {"method": "DELETE", "path": "/api/work/tasks/44", "why": "Gone."},
        {"method": "DELETE", "path": "/api/work/%74asks/44", "why": "Gone."},
        {"git": True},
    ],
)
async def test_a_write_on_a_task_handed_over_since_it_was_asked_never_runs(parts, args):
    """Asked on usr_ada's task 44; it goes to usr_bob; usr_ada approves: the write is denied, it never runs."""
    master = build(parts, wait=0.0)
    if args.get("git"):
        asked = await ask(
            master, "git", {"argv": ["push"], "task": 44, "why": "Push it."}
        )
    else:
        asked = await ask(master, "api", args)
    hand_over(parts, 44, "usr_bob")

    done = await master.approve(asked["request"]["id"], by=ADA)

    assert done.state is RequestState.DENIED and done.outcome is None
    assert done.comment == (
        "Task 44 is no longer usr_ada's: the write didn't run. Ask again on a task of theirs."
    )
    assert parts["api"].calls == [] and parts["git"].runs == []


async def test_a_task_not_read_at_an_approval_decides_nothing(parts):
    """The work API does not answer the read of the task: the approval is refused this time only, the request stays
    pending, nothing runs, and the next approval runs it."""
    master = build(parts, wait=0.0)
    asked = await ask(master, "api", write("/api/work/tasks/44", "Gone."))
    board = parts["board"]
    shown = board.show

    async def unread(task_id):
        raise MasterError("The work API didn't give task 44 (HTTP 503).")

    board.show = unread
    with pytest.raises(RightsUnread, match="still pending"):
        await master.approve(asked["request"]["id"], by=ADA)
    assert (await master.request(asked["request"]["id"])).state is RequestState.PENDING
    assert parts["api"].calls == []

    board.show = shown
    done = await master.approve(asked["request"]["id"], by=ADA)
    assert done.state is RequestState.APPROVED


async def test_a_person_gone_not_read_at_an_approval_or_a_check_decides_nothing(parts):
    """`gone` raises (IAM did not answer): the check leaves the request pending, and the approval is refused this
    time only; with an answer, the check denies it with why."""
    answers: list[str | None | Exception] = [RuntimeError("IAM did not answer")]

    async def gone(request):
        answer = answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    master = build(parts, wait=0.0, gone=gone)
    asked = await ask(master, "api", write("/api/work/tasks/44", "Gone."))
    request_id = asked["request"]["id"]

    assert await master.close_gone() == 0
    with pytest.raises(RightsUnread, match="still pending"):
        await master.approve(request_id, by=ADA)
    assert (await master.request(request_id)).state is RequestState.PENDING

    answers[0] = "its person no longer has a role in the organisation"
    assert await master.close_gone() == 1
    denied = await master.request(request_id)
    assert denied.state is RequestState.DENIED
    assert denied.comment == "its person no longer has a role in the organisation"
    assert parts["api"].calls == []


async def test_a_write_nobody_could_approve_is_refused_when_it_is_asked(parts):
    master = build(
        parts, wait=0.0, approvers=InMemoryRequestApprovers(rights={"usr_ada": {"git"}})
    )

    with pytest.raises(InvalidRequest, match="no one approves requests"):
        await ask(
            master,
            "api",
            {"method": "DELETE", "path": "/api/work/tasks/44", "why": "Gone."},
        )
    assert await master.pending() == []


async def test_a_write_its_person_may_do_is_theirs_alone_to_answer(parts):
    approvers = InMemoryRequestApprovers(
        rights={"usr_ada": {"git"}}, approvers={2: {"usr_bob"}}
    )
    master = build(parts, wait=0.0, approvers=approvers)
    asked = (
        await ask(master, "git", {"argv": ["push"], "task": 45, "why": "Push it."})
    )["request"]

    with pytest.raises(InvalidRequest, match="usr_ada's to settle"):
        await master.deny(asked["id"], by=BOB)
    assert (await master.deny(asked["id"], by=ADA)).decided_by == ADA


async def test_an_api_get_runs_at_once_as_the_master(master, parts):
    reply = await ask(master, "api", {"method": "get", "path": "/api/work/board"})

    assert reply == {
        "reply": {"status": 200, "body": {"tasks": []}, "truncated": False}
    }
    assert parts["api"].calls == [("GET", "/api/work/board", None)] and parts[
        "api"
    ].acting_as == [None]


async def test_a_read_only_git_command_runs_at_once_in_the_task_s_sandbox(
    master, parts
):
    reply = await ask(master, "git", {"argv": ["log", "--oneline"], "task": 45})

    assert (
        reply["git"]["stdout"]
        == "ran log --no-ext-diff --no-textconv --no-show-signature --ignore-submodules=all --oneline\n"
    )
    assert reply["place"] == {
        "project_id": 2,
        "task_id": 45,
        "label": "task 45's sandbox (api)",
    }
    [(place, run)] = parts["git"].runs
    assert place == SANDBOX_45 and run.read and parts["git"].acting_as == [None]
    assert run.config == (
        "log.diffMerges=separate",  # a merge's diff is never redone
        "core.fsmonitor=false",  # no file system monitor that the repository configures
    )
    assert await master.pending() == []


async def test_git_in_a_project_s_checkout(master, parts):
    await ask(master, "git", {"argv": ["status"], "project": "web"})

    # The clone in the asking Master's own sandbox.
    assert parts["git"].runs[0][0] == Place(
        1, None, "project web's checkout", session_id="session-9"
    )


async def test_what_git_prints_has_its_credentials_hidden(master, parts):
    parts[
        "git"
    ].printed = "origin\thttps://ada:s3cr3t@forge.example.com/acme/web.git (fetch)\n"

    reply = await ask(master, "git", {"argv": ["log", "--oneline"], "project": "web"})

    assert (
        "s3cr3t" not in reply["git"]["stdout"]
        and "forge.example.com" in reply["git"]["stdout"]
    )


async def test_git_says_where_it_runs(master):
    with pytest.raises(InvalidRequest, match="Say where git runs"):
        await ask(master, "git", {"argv": ["status"]})
    with pytest.raises(InvalidRequest, match="Say where git runs"):
        await ask(master, "git", {"argv": ["status"], "task": 45, "project": "api"})


async def test_git_where_the_sandbox_can_t_run_it_now_says_so(master, parts):
    parts["git"].available = False

    with pytest.raises(GitUnavailable, match="can't run git now"):
        await ask(master, "git", {"argv": ["status"], "task": 45})


@pytest.mark.parametrize(
    "argv", [["log", "--output=/tmp/x"], ["diff", "--ext-diff"], ["commit", "-m", "x"]]
)
async def test_a_git_command_outside_the_read_only_set_is_a_write(master, argv):
    with pytest.raises(InvalidRequest, match="with a why"):
        await ask(master, "git", {"argv": argv, "task": 45})


async def test_git_never_moves_out_of_its_folder(master):
    with pytest.raises(InvalidRequest, match="out of its folder"):
        await ask(
            master, "git", {"argv": ["-C", "/etc", "status"], "task": 45, "why": "x"}
        )


# Writes, as requests an admin answers


@pytest.mark.alone
async def test_a_denial_runs_nothing_and_carries_the_admin_s_comment(master, parts):
    asked = asyncio.create_task(ask(master, "api", write(why="cleanup")))
    await master.deny((await until_pending(master)).id, "  not that way  ", by=ADA)

    reply = (await asked)["request"]

    assert (reply["state"], reply["comment"], reply["outcome"]) == (
        "denied",
        "not that way",
        None,
    )
    assert reply["decided_by"] == {"id": "usr_ada", "name": "Ada"}
    assert parts["api"].calls == []


@pytest.mark.alone
async def test_an_approved_api_call_runs_through_the_api_as_the_admin_who_approved_it(
    master, parts
):
    changes = []
    master.on_change(lambda: changes.append(1))
    asked = asyncio.create_task(
        ask(
            master,
            "api",
            write("/api/work/tasks/45/move", "restart", "POST", {"stage": "ready"}),
        )
    )
    pending = await until_pending(master)
    assert parts["moves"] == [] and changes and not asked.done()
    assert pending.action == ApiAction(
        "POST", "/api/work/tasks/45/move", {"stage": "ready"}
    )

    approved = await master.approve(pending.id, "go ahead", by=ADA)
    reply = (await asked)["request"]
    outcome = reply["outcome"]

    assert parts["moves"] == ["ready"]
    assert parts["api"].acting_as == [ADA]
    assert reply["decided_by"] == {"id": "usr_ada", "name": "Ada"}
    assert reply["state"] == "approved" and reply["comment"] == "go ahead"
    assert outcome["status"] == 200 and '"stage": "ready"' in outcome["output"]
    assert approved.finished_at is not None


@pytest.mark.alone
async def test_an_approved_call_the_api_refuses_records_its_failure(master, parts):
    asked = asyncio.create_task(
        ask(master, "api", write("/api/work/nowhere", method="POST", body={}))
    )
    await master.approve((await until_pending(master)).id, by=ADA)

    outcome = (await asked)["request"]["outcome"]

    assert outcome["failed"] and outcome["status"] == 404


@pytest.mark.parametrize(
    "path", ["/api/work/master/requests/1/approve", "/api/auth/login"]
)
async def test_the_master_can_t_ask_for_its_own_approvals_or_the_login(master, path):
    with pytest.raises(InvalidRequest, match="never"):
        await ask(master, "api", write(path, method="POST"))
    assert await master.pending() == []


@pytest.mark.parametrize("number", [math.nan, math.inf, -math.inf, 10**400, -(10**400)])
async def test_an_api_body_with_a_number_json_can_t_hold_is_refused(master, number):
    with pytest.raises(InvalidRequest, match="JSON numbers only"):
        await ask(
            master,
            "api",
            write("/api/work/tasks/45", method="PATCH", body={"a": [number]}),
        )
    assert await master.pending() == []


@pytest.mark.alone
async def test_an_api_body_with_a_big_integer_a_double_still_holds_is_asked_for(master):
    asked = asyncio.create_task(
        ask(
            master,
            "api",
            write("/api/work/tasks/45", method="PATCH", body={"a": 2**64, "b": True}),
        )
    )

    assert (await until_pending(master)).action.body == {"a": 2**64, "b": True}
    asked.cancel()


async def test_an_api_body_too_long_is_refused(master):
    with pytest.raises(InvalidRequest, match="at most"):
        await ask(
            master,
            "api",
            write("/api/work/tasks/45", method="PATCH", body={"a": "x" * 300_000}),
        )


async def test_an_api_write_needs_a_reason(master):
    with pytest.raises(InvalidRequest, match="with a why"):
        await ask(master, "api", write(why="  "))


@pytest.mark.alone
async def test_an_approved_git_write_runs_in_the_task_s_sandbox(master, parts):
    asked = asyncio.create_task(
        ask(
            master,
            "git",
            {"argv": ["branch", "-f", "x", "y"], "task": 45, "why": "rebase it"},
        )
    )
    pending = await until_pending(master)
    assert parts["git"].runs == []

    await master.approve(pending.id, by=ADA)
    reply = (await asked)["request"]

    assert reply["git"] == {
        "project_id": 2,
        "task_id": 45,
        "label": "task 45's sandbox (api)",
        "argv": ["branch", "-f", "x", "y"],
    }
    assert [(place, run.argv, run.read) for place, run in parts["git"].runs] == [
        (SANDBOX_45, ("branch", "-f", "x", "y"), False)
    ]
    assert parts["git"].acting_as == [ADA]  # it runs once, for its approver
    assert (
        reply["outcome"]["code"] == 0
        and reply["outcome"]["output"] == "ran branch -f x y\n"
    )


@pytest.mark.alone
async def test_an_approved_git_write_the_sandbox_can_t_run_records_why(master, parts):
    asked = asyncio.create_task(
        ask(master, "git", {"argv": ["branch", "-f", "x", "y"], "task": 45, "why": "x"})
    )
    pending = await until_pending(master)
    parts["git"].available = False

    await master.approve(pending.id, by=ADA)

    assert "can't run git now" in (await asked)["request"]["outcome"]["error"]


@pytest.mark.alone
async def test_a_request_is_answered_once(master):
    asked = asyncio.create_task(ask(master, "api", write()))
    pending = await until_pending(master)
    await master.deny(pending.id, by=ADA)
    await asked

    with pytest.raises(InvalidRequest, match="denied already"):
        await master.approve(pending.id, by=ADA)
    with pytest.raises(RequestNotFound):
        await master.approve(99, by=ADA)


class AnsweredElsewhere(InMemoryRequestLog):
    """Another process answers the request between this one's read and its save."""

    def __init__(self) -> None:
        super().__init__()
        self.armed = False

    async def save(self, request):
        if self.armed:
            self.armed = False
            current = await self.get(request.id)
            await super().save(current.decided(RequestState.DENIED, "no", T0, BOB))
        return await super().save(request)


async def test_of_two_answers_at_once_in_two_processes_one_wins(parts):
    parts["requests"] = AnsweredElsewhere()
    master = build(parts, wait=0.01)
    asked = (await ask(master, "api", write()))["request"]
    parts["requests"].armed = True

    with pytest.raises(InvalidRequest, match="denied already"):
        await master.approve(asked["id"], by=ADA)

    assert (
        parts["api"].calls == []
        and (await master.request(asked["id"])).decided_by == BOB
    )


# Waiting


async def test_with_no_answer_in_time_the_master_gets_the_id_and_waits_again(parts):
    master = build(parts, wait=0.05)

    first = (await ask(master, "api", write()))["request"]
    assert first["state"] == "pending"

    waiting = asyncio.create_task(ask(master, "wait", {"id": first["id"]}))
    await asyncio.sleep(0.01)
    await master.approve(first["id"], by=ADA)

    assert (await waiting)["request"]["state"] == "approved"


@pytest.mark.alone
async def test_a_wait_hears_an_answer_another_process_gave(parts):
    master = build(parts, wait=5.0, poll=0.01)
    other = build(parts)
    asked = asyncio.create_task(ask(master, "api", write()))
    pending = await until_pending(master)

    await other.deny(pending.id, "no", by=ADA)

    assert (await asyncio.wait_for(asked, 1))["request"]["state"] == "denied"


async def test_a_request_nobody_answers_expires_after_30_minutes(parts, clock):
    master = build(parts, wait=0.01)
    asked = (await ask(master, "api", write()))["request"]
    clock.now = T0 + timedelta(minutes=29)
    assert (await ask(master, "wait", {"id": asked["id"]}))["request"][
        "state"
    ] == "pending"

    clock.now = T0 + timedelta(minutes=30)

    assert (await ask(master, "wait", {"id": asked["id"]}))["request"][
        "state"
    ] == "expired"
    with pytest.raises(InvalidRequest, match="expired already"):
        await master.approve(asked["id"], by=ADA)
    assert parts["api"].calls == []


@pytest.mark.alone
async def test_a_master_waiting_hears_of_the_expiry(parts, clock):
    master = build(parts, wait=5.0)
    asked = asyncio.create_task(ask(master, "api", write()))
    pending = await until_pending(master)

    clock.now = T0 + timedelta(minutes=31)
    await master.expire_due()

    assert (await asyncio.wait_for(asked, 1))["request"]["state"] == "expired"
    assert pending.expires_at == T0 + timedelta(minutes=30)


async def test_waiting_for_an_unknown_request_is_refused(master):
    with pytest.raises(RequestNotFound):
        await ask(master, "wait", {"id": 99})


async def test_pending_requests_survive_a_restart_and_never_run_unapproved(
    parts, clock
):
    before = build(parts, wait=0.01)
    kept = (await ask(before, "api", write("/api/work/tasks/7")))["request"]
    clock.now = T0 + timedelta(minutes=20)
    late = (await ask(before, "api", write("/api/work/tasks/12")))["request"]

    clock.now = T0 + timedelta(minutes=35)
    after = build(parts, wait=0.01)
    await after.adopt()

    assert [r.id for r in await after.pending()] == [late["id"]]
    assert (await after.request(kept["id"])).state is RequestState.EXPIRED
    assert parts["api"].calls == []
    await after.approve(late["id"], by=ADA)
    assert parts["api"].calls == [("DELETE", "/api/work/tasks/12", None)]


async def test_a_request_the_service_stopped_in_the_middle_of_says_so(parts):
    request = await parts["requests"].add(
        MasterRequest(
            0, ApiAction("DELETE", "/api/work/tasks/12"), "x", T0, master=OWNER
        )
    )
    await parts["requests"].save(request.decided(RequestState.APPROVED, None, T0))

    await build(parts).adopt()

    assert (await parts["requests"].get(request.id)).outcome.error == STOPPED


async def test_a_start_leaves_alone_a_request_another_process_still_runs(parts, clock):
    request = await parts["requests"].add(
        MasterRequest(
            0, ApiAction("DELETE", "/api/work/tasks/12"), "x", T0, master=OWNER
        )
    )
    held = request.decided(RequestState.APPROVED, None, T0)
    await parts["requests"].save(replace(held, running_until=T0 + timedelta(minutes=2)))
    clock.now = T0 + timedelta(minutes=1)

    await build(parts).adopt()

    assert (await parts["requests"].get(request.id)).outcome is None

    clock.now = T0 + timedelta(minutes=3)
    await build(parts).stop_abandoned()

    assert (await parts["requests"].get(request.id)).outcome.error == STOPPED


class SlowApi(InMemoryApiDispatcher):
    """Answers once `go` is set."""

    def __init__(self, routes) -> None:
        super().__init__(routes)
        self.go = asyncio.Event()

    async def call(self, method, path, body=None, as_actor=None):
        await self.go.wait()
        return await super().call(method, path, body, as_actor)


@pytest.mark.alone
async def test_the_process_that_runs_a_request_holds_it_and_renews_its_hold(
    parts, clock
):
    parts["api"] = SlowApi(
        {"DELETE /api/work/tasks/{id}": lambda body, id: (204, None)}
    )
    lease = timedelta(seconds=0.04)
    master = build(parts, wait=0.01, lease=lease)
    asked = (await ask(master, "api", write("/api/work/tasks/12")))["request"]
    approving = asyncio.create_task(master.approve(asked["id"], by=ADA))

    async def held_until(at):
        while (await parts["requests"].get(asked["id"])).running_until != at:
            await asyncio.sleep(0.005)

    with anyio.fail_after(2):
        await held_until(T0 + lease)
    clock.now = T0 + timedelta(minutes=1)
    with anyio.fail_after(2):
        await held_until(clock.now + lease)
    await build(parts).adopt()
    assert (await parts["requests"].get(asked["id"])).outcome is None

    parts["api"].go.set()
    done = await approving

    assert (done.outcome.status, done.running_until) == (204, None)
    assert (await parts["requests"].get(asked["id"])).running_until is None


@pytest.mark.alone
async def test_a_request_another_process_stopped_as_it_ran_keeps_what_it_did(
    parts, clock
):
    parts["api"] = SlowApi(
        {"DELETE /api/work/tasks/{id}": lambda body, id: (204, None)}
    )
    master = build(parts, wait=0.01)
    asked = (await ask(master, "api", write("/api/work/tasks/12")))["request"]
    approving = asyncio.create_task(master.approve(asked["id"], by=ADA))
    while (await parts["requests"].get(asked["id"])).running_until is None:
        await asyncio.sleep(0.005)

    clock.now = T0 + timedelta(minutes=3)  # its hold went by: another process stops it
    await build(parts).stop_abandoned()
    assert (await parts["requests"].get(asked["id"])).outcome.error == STOPPED

    parts["api"].go.set()
    done = await asyncio.wait_for(approving, 2)

    stored = await parts["requests"].get(asked["id"])
    assert (done.outcome.status, done.outcome.error) == (204, None)
    assert (stored.outcome.status, stored.outcome.error) == (204, None)
    assert stored.running_until is None


class LostRenewal(InMemoryRequestLog):
    """Writes the first renewal of a hold, then answers with an error: the write went through, its answer did not."""

    def __init__(self) -> None:
        super().__init__()
        self.lost = asyncio.Event()

    async def save(self, request):
        saved = await super().save(request)
        renewal = (
            request.state is RequestState.APPROVED
            and request.finished_at is None
            and request.decided_at is not None
            and request.version > 1
        )
        if renewal and not self.lost.is_set():
            self.lost.set()
            raise ConnectionError("the answer of the write was lost")
        return saved


@pytest.mark.alone
async def test_a_renewal_written_without_an_answer_keeps_what_the_request_did(
    parts,
):
    parts["requests"] = LostRenewal()
    parts["api"] = SlowApi(
        {"DELETE /api/work/tasks/{id}": lambda body, id: (204, None)}
    )
    master = build(parts, wait=0.01, lease=timedelta(seconds=0.04))
    asked = (await ask(master, "api", write("/api/work/tasks/12")))["request"]
    approving = asyncio.create_task(master.approve(asked["id"], by=ADA))
    await asyncio.wait_for(parts["requests"].lost.wait(), 2)

    parts["api"].go.set()
    done = await asyncio.wait_for(approving, 2)

    stored = await parts["requests"].get(asked["id"])
    assert (done.outcome.status, done.outcome.error) == (204, None)
    assert (stored.outcome.status, stored.finished_at is not None) == (204, True)


@pytest.mark.alone
async def test_the_log_keeps_every_request_newest_first(master):
    for n in (44, 45, 12):
        asked = asyncio.create_task(ask(master, "api", write(f"/api/work/tasks/{n}")))
        await master.deny((await until_pending(master)).id, by=ADA)
        await asked

    assert [r.action.path for r in await master.latest()] == [
        f"/api/work/tasks/{n}" for n in (12, 45, 44)
    ]


@pytest.mark.alone
async def test_as_the_service_stops_a_master_waiting_hears_its_request_still_pending(
    parts,
):
    master = build(parts, wait=30.0)
    asked = asyncio.create_task(ask(master, "api", write()))
    pending = await until_pending(master)

    master.close()

    assert (await asyncio.wait_for(asked, 1))["request"]["state"] == "pending"
    assert [r.id for r in await master.pending()] == [pending.id]


class StaleRead(InMemoryRequestLog):
    """Its first read of a request gives the request as it stood, but only once `release` is set: an answer can come
    in between."""

    def __init__(self) -> None:
        super().__init__()
        self.reading = asyncio.Event()
        self.release = asyncio.Event()
        self._held = False

    async def get(self, request_id):
        request = await super().get(request_id)
        if (
            not self._held
            and request is not None
            and request.state is RequestState.PENDING
        ):
            self._held = True
            self.reading.set()
            await self.release.wait()
        return request


@pytest.mark.alone
async def test_an_answer_that_comes_while_the_wait_reads_the_request_ends_the_wait_at_once(
    parts,
):
    parts["requests"] = StaleRead()
    master = build(parts, wait=30.0, poll=30.0)
    request = await parts["requests"].add(
        MasterRequest(0, ApiAction(**DELETE), "x", T0, master=OWNER)
    )
    waiting = asyncio.create_task(master.wait(request.id))
    await parts["requests"].reading.wait()

    parts["requests"]._held = True  # the deny reads it at once
    await master.deny(request.id, "no", by=ADA)
    parts["requests"].release.set()

    assert (await asyncio.wait_for(waiting, 1)).state is RequestState.DENIED


async def test_answers_too_big_for_one_message_are_cut_short_and_say_so(parts):
    huge = [
        {**TASKS[0], "id": n, "notes": [{"author": "Ada", "body": "n" * 5000}] * 100}
        for n in range(1, 30)
    ]
    parts["board"] = InMemoryMasterBoard(PROJECTS, huge, ARCHIVED)
    parts["api"].route(
        "GET /api/work/huge", lambda body: (200, {"rows": ["é" * 1000] * 200})
    )
    master = build(parts)

    listed = await ask(master, "tasks", {})
    shown = await ask(master, "show", {"id": 1})
    reply = await ask(master, "api", {"method": "GET", "path": "/api/work/huge"})

    assert listed["truncated"] is False and len(listed["tasks"]) == 29
    assert (
        shown["truncated"]
        and isinstance(shown["task"], str)
        and len(json.dumps(shown)) < 450_000
    )
    assert reply["reply"]["truncated"] and len(json.dumps(reply)) < 450_000


async def test_a_long_task_list_is_cut_short_and_says_so(parts):
    many = [{**TASKS[0], "id": n, "title": "t" * 2000} for n in range(1, 400)]
    parts["board"] = InMemoryMasterBoard(PROJECTS, many, [])

    listed = await ask(build(parts), "tasks", {})

    assert (
        listed["truncated"]
        and 0 < len(listed["tasks"]) < 399
        and len(json.dumps(listed)) < 450_000
    )


async def test_the_overview_expires_what_fell_due_once_and_leaves_outputs_out(
    parts, clock
):
    master = build(parts, wait=0.01)
    done = (
        await ask(
            master,
            "api",
            write("/api/work/tasks/45/move", method="POST", body={"stage": "ready"}),
        )
    )["request"]
    await master.approve(done["id"], by=ADA)
    late = (await ask(master, "api", write()))["request"]
    clock.now = T0 + timedelta(minutes=31)

    pending, latest = await master.overview()

    assert (
        pending == []
        and latest[0].id == late["id"]
        and latest[0].state is RequestState.EXPIRED
    )
    assert latest[1].outcome.output is None and latest[1].outcome.output_omitted


@pytest.mark.alone
async def test_what_an_approved_call_gives_is_kept_to_the_output_budget(parts):
    parts["api"].route(
        "POST /api/work/big", lambda body: (200, {"rows": ["é" * 200] * 3000})
    )
    master = build(parts)
    asked = asyncio.create_task(
        ask(master, "api", write("/api/work/big", method="POST", body={}))
    )
    done = await master.approve((await until_pending(master)).id, by=ADA)
    await asked

    assert (
        done.outcome.output.endswith("… (cut short)")
        and len(json.dumps(done.outcome.output)) <= 300_000
    )


async def test_a_text_reply_too_big_is_cut_as_text(parts):
    parts["api"].route("GET /api/work/text", lambda body: (200, "line\n" * 200_000))

    reply = (
        await ask(build(parts), "api", {"method": "GET", "path": "/api/work/text"})
    )["reply"]

    assert reply["truncated"] and reply["body"].startswith("line\nline\n")


# Coordinators' Masters

ACME = MasterKey(MasterKind.WORKSPACE, "w1", "usr_ada")
FOR_ACME = MasterSession(
    ACME,
    1,
    "claude",
    session_id="session-10",
    live=True,
    run_id="r10",
    label="Coordinator · acme",
    request_id=12,
)


class FakeAgents:
    def __init__(self) -> None:
        self.finished: list[tuple[MasterKey, object]] = []

    async def finish(self, key, outcome):
        if key.personal:
            raise InvalidRequest(
                "Only a coordinator's Master finishes: the owner stops their own Master from its panel."
            )
        self.finished.append((key, outcome))
        return replace(FOR_ACME, live=False, ended=MasterEnd.FINISHED, outcome=outcome)


def with_masters(parts) -> tuple[Master, FakeAgents]:
    agents = FakeAgents()
    return build(parts, wait=0.05, agents=agents), agents


async def test_every_live_master_s_session_gets_an_answer_as_itself(parts):
    await parts["sessions"].save(FOR_ACME)
    master, _ = with_masters(parts)

    assert (await ask(master, "tasks", {}))["tasks"]
    assert (await ask(master, "tasks", {}, session="session-10"))["tasks"]
    await ask(master, "api", write("/api/work/tasks/7", "owner's"))
    await ask(
        master, "api", write("/api/work/tasks/12", "acme's"), session="session-10"
    )

    pending = await master.pending()
    assert [(r.why, r.master, r.master_label, r.master_run) for r in pending] == [
        ("owner's", OWNER, None, "r9"),
        ("acme's", ACME, "Coordinator · acme", "r10"),
    ]
    done = await master.approve(pending[1].id, by=ADA)
    assert (done.state, done.master, parts["api"].calls[-1][1]) == (
        RequestState.APPROVED,
        ACME,
        "/api/work/tasks/12",
    )


async def test_a_stopped_coordinator_s_master_gets_no_answer_while_the_owner_s_does(
    parts,
):
    await parts["sessions"].save(replace(FOR_ACME, live=False, ended=MasterEnd.IDLE))
    master, _ = with_masters(parts)

    with pytest.raises(NotMaster, match="isn't a Master's"):
        await ask(master, "tasks", {}, session="session-10")
    assert await ask(master, "tasks", {})


async def test_a_master_waits_on_its_own_requests_only(parts):
    await parts["sessions"].save(FOR_ACME)
    master, _ = with_masters(parts)
    await ask(master, "api", write(why="owner's"))
    await ask(master, "api", write(why="acme's"), session="session-10")
    owners, acme = await master.pending()

    with pytest.raises(RequestNotFound, match="another Master's"):
        await ask(master, "wait", {"id": owners.id}, session="session-10")
    with pytest.raises(RequestNotFound, match="another Master's"):
        await ask(master, "wait", {"id": acme.id})
    assert (await ask(master, "wait", {"id": acme.id}, session="session-10"))[
        "request"
    ]["state"] == "pending"
    with pytest.raises(RequestNotFound, match="No request 99"):
        await ask(master, "wait", {"id": 99})


async def test_a_coordinator_s_master_finishes_with_its_outcome(parts):
    await parts["sessions"].save(FOR_ACME)
    master, agents = with_masters(parts)

    finished = await ask(
        master, "finish", {"outcome": "Reset task 44's base."}, session="session-10"
    )

    assert finished == {
        "finished": {"coordinator": "Coordinator · acme", "request_id": 12}
    }
    assert agents.finished == [(ACME, "Reset task 44's base.")]


async def test_the_owner_s_master_can_t_finish(parts):
    master, agents = with_masters(parts)

    with pytest.raises(InvalidRequest, match="the owner stops"):
        await ask(master, "finish", {"outcome": "Done."})
    assert agents.finished == []


async def test_finish_is_refused_where_masters_can_t_end(master):
    with pytest.raises(InvalidRequest, match="finish"):
        await ask(master, "finish", {"outcome": "Done."})


async def test_a_second_master_of_a_coordinator_is_refused_on_wait_for_the_first_one_s_request(
    parts,
):
    await parts["sessions"].save(FOR_ACME)
    master, _ = with_masters(parts)
    await ask(master, "api", write(why="the first one's"), session="session-10")
    [request] = await master.pending()
    assert (request.master, request.master_run) == (ACME, "r10")
    await parts["sessions"].save(
        replace(FOR_ACME, session_id="session-11", run_id="r11", request_id=14)
    )

    with pytest.raises(RequestNotFound, match="another Master's"):
        await ask(master, "wait", {"id": request.id}, session="session-11")


async def test_the_owner_s_master_waits_on_its_requests_across_its_restarts(parts):
    """Start picks its conversation up again under a new run: its requests stay its own."""
    master, _ = with_masters(parts)
    await ask(master, "api", write(why="owner's"))
    [request] = await master.pending()
    await parts["sessions"].save(replace(MASTER, session_id="session-12", run_id="r12"))

    assert (await ask(master, "wait", {"id": request.id}, session="session-12"))[
        "request"
    ]["state"] == "pending"


# Coordinators


def with_coordinators(parts):
    coordinators = InMemoryMasterCoordinators(
        {
            "workspace:acme": ("Coordinator · acme", True),
            "acme/api": ("Coordinator · acme/api", False),
        }
    )
    return build(parts, coordinators=coordinators), coordinators


async def test_the_master_lists_every_coordinator_at_once(parts):
    master, _ = with_coordinators(parts)

    listed = await ask(master, "coordinator", {"action": "list"})

    assert [c["name"] for c in listed["coordinators"]] == ["workspace:acme", "acme/api"]


async def test_the_master_s_instructions_land_in_the_target_s_chat_without_a_request(
    parts,
):
    master, coordinators = with_coordinators(parts)

    sent = await ask(
        master,
        "coordinator",
        {"action": "send", "target": "acme", "text": "Check task 44."},
    )

    assert (
        sent["sent"]["entry"]["author"] == "the Master"
        and sent["sent"]["coordinator"] == "Coordinator · acme"
    )
    assert coordinators.sent == [("workspace:acme", "Check task 44.")]
    assert await master.pending() == [] and await parts["requests"].latest(10) == []
    chat = await ask(
        master, "coordinator", {"action": "log", "target": "workspace:acme"}
    )
    assert [e["text"] for e in chat["log"]["entries"]] == ["Check task 44."]


async def test_instructions_name_the_master_that_sent_them(parts):
    master, coordinators = with_coordinators(parts)
    await parts["sessions"].save(FOR_ACME)

    await ask(
        master,
        "coordinator",
        {"action": "send", "target": "acme", "text": "Check task 44."},
    )
    await ask(
        master,
        "coordinator",
        {"action": "send", "target": "acme", "text": "Fixed."},
        session="session-10",
    )

    assert [(by.key, by.request_id) for by in coordinators.by] == [
        (MASTER.key, None),
        (ACME, 12),
    ]


async def test_the_master_s_instructions_to_a_coordinator_that_is_off_are_refused(
    parts,
):
    master, _ = with_coordinators(parts)

    with pytest.raises(MasterError, match="off"):
        await ask(
            master, "coordinator", {"action": "send", "target": "api", "text": "Hello"}
        )


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ({}, "list, log or send"),
        ({"action": "delete", "target": "api"}, "list, log or send"),
        ({"action": "send", "text": "x"}, "Name the coordinator"),
        ({"action": "send", "target": "api"}, "as `text`"),
        ({"action": "log", "target": "api", "before": "3"}, "before"),
        ({"action": "log", "target": "api", "limit": 0}, "limit"),
    ],
)
async def test_coordinator_asked_for_wrongly_is_refused(parts, args, why):
    master, _ = with_coordinators(parts)

    with pytest.raises(InvalidRequest, match=why):
        await ask(master, "coordinator", args)


async def test_a_long_chat_is_cut_to_its_newest_entries_that_fit(parts):
    master, coordinators = with_coordinators(parts)
    coordinators.entries["workspace:acme"] = [
        {"id": n, "text": "x" * 7_500} for n in range(1, 101)
    ]

    chat = (
        await ask(
            master, "coordinator", {"action": "log", "target": "acme", "limit": 100}
        )
    )["log"]

    assert (
        chat["more"] is True
        and chat["entries"][-1]["id"] == 100
        and len(chat["entries"]) < 100
    )


async def test_coordinator_is_the_master_s_alone_and_refused_without_coordinators(
    master,
):
    with pytest.raises(NotMaster):
        await ask(master, "coordinator", {"action": "list"}, session="session-1")
    with pytest.raises(InvalidRequest, match="no coordinators"):
        await ask(master, "coordinator", {"action": "list"})
