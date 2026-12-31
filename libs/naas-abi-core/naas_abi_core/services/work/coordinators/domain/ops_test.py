import dataclasses
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_board import (
    InMemoryCoordinatorBoard,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secrets_test import (
    seeded,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_routed_waits import (
    InMemoryRoutedWaits,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_agents import (
    InMemoryTaskAgents,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_progress import (
    InMemoryTaskProgress,
)
from naas_abi_core.services.work.coordinators.domain.conversations_test import AT, Chat
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    API,
    ORG,
    ORG_PLACE,
    WEB,
    WEB_PLACE,
    woken,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    ActionRefused,
    ColumnView,
    CoordinatorConfig,
    EntryKind,
    Forbidden,
    InvalidRequest,
    NotCoordinator,
    OutOfScope,
    Place,
    ScopeProject,
    ScopeWorkspace,
    SessionView,
    TaskView,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.ops import (
    BUDGET,
    FORBIDDEN,
    MAX_NEW_TASKS,
    NOT_A_COORDINATOR,
    CoordinatorOps,
)
from naas_abi_core.services.work.coordinators.domain.routing import WaitRouting
from naas_abi_core.services.work.master.domain.fitting import encoded_size
from naas_abi_core.services.work.waits.domain.models import Wait, WaitKind

pytestmark = pytest.mark.anyio

ANN = Actor("ann", "Ann")  # the person of every coordinator here

AT_THREADS = datetime(
    2026, 11, 17, 9, 0, tzinfo=UTC
)  # when ThreadDesk's threads open (threads_test's AT)

TASKS = [
    {
        "id": 44,
        "project_id": 3,
        "title": "Talking",
        "stage": "In progress",
        "description": "long",
        "owner_id": "ann",
    },
    {
        "id": 45,
        "project_id": 4,
        "title": "Api work",
        "stage": "Review",
        "owner_id": "ann",
    },
    {
        "id": 46,
        "project_id": 3,
        "title": "Waiting",
        "stage": "Ready",
        "owner_id": "ann",
    },
]
SESSIONS = {
    44: [
        {
            "id": 7,
            "agent": "build",
            "role": "builds",
            "status": "running",
            "session_id": "a7",
            "ended_at": None,
            "worktree": "/x",
        },
        {
            "id": 6,
            "agent": "build",
            "role": "builds",
            "status": "ended",
            "ended_at": "2026-11-11T08:00:00+00:00",
        },
    ],
    45: [{"id": 8, "agent": "review", "status": "running", "ended_at": None}],
}
WAITS: list[dict[str, Any]] = [
    {"id": "agent:a7", "task_id": 44, "project_id": 3, "kind": "blocked"},
    {"id": "agent:a8", "task_id": 45, "project_id": 4, "kind": "blocked"},
    {
        "id": "agent:a9",
        "task_id": None,
        "project_id": 3,
        "kind": "idle",
        "session_id": "a9",
        "person": "ann",
    },
]
ARCHIVED = [
    {"id": 12, "project_id": 3, "title": "Old", "stage": "Done", "owner_id": "ann"},
    {"id": 13, "project_id": 4, "title": "Api old", "stage": "Done", "owner_id": "ann"},
]


class Desk(Chat):
    def __init__(self) -> None:
        super().__init__()
        self.board = InMemoryCoordinatorBoard(TASKS, SESSIONS, WAITS, ARCHIVED)
        # Where TASKS sit on Standard: task 45 in Review is closest to Done, then task 44, then task 46 in Ready.
        self.progress = InMemoryTaskProgress(
            {44: "in_progress", 45: "review", 46: "ready"}
        )
        self.ops = CoordinatorOps(
            self.coordinators,
            self.conversations,
            self.parts.places,
            self.board,
            progress=self.progress,
        )

    async def live(self, key):
        """Starts it: its agent session, `session-<n>`."""
        await woken(self.coordinators, key=key)
        session = await self.parts.sessions.get(key)
        return session.session_id


@pytest.fixture
async def desk():
    desk = Desk()
    yield desk
    await desk.coordinators.close()


# One chain per person


async def two_people() -> Desk:
    """ann's tasks 44 and 46 and bob's task 48, in project web; both have a coordinator of web, on."""
    desk = Desk()
    bob_task = {
        "id": 48,
        "project_id": 3,
        "title": "Bob's",
        "stage": "Ready",
        "owner_id": "bob",
    }
    desk.board.tasks = [*TASKS, bob_task]
    desk.board.waits = [
        *WAITS,
        {"id": "task:48:held", "task_id": 48, "project_id": 3, "kind": "held"},
        {
            "id": "agent:b1",
            "task_id": None,
            "project_id": 3,
            "kind": "idle",
            "person": "bob",
        },
    ]
    desk.progress.put(48, "ready")
    await desk.coordinators.configure(
        CoordinatorConfig(WEB.of("bob"), enabled=True), by="bob"
    )
    return desk


async def test_two_people_s_coordinators_of_one_project_each_see_their_person_s_tasks_alone():
    desk = await two_people()
    try:
        ann = await desk.ops.handle(await desk.live(WEB), "status", {})
        bob = await desk.ops.handle(await desk.live(WEB.of("bob")), "status", {})

        assert [t["id"] for t in ann["tasks"]] == [44, 46]
        assert [t["id"] for t in bob["tasks"]] == [48]
        assert {w["id"] for w in ann["waits"]} == {"agent:a7", "agent:a9"}
        assert {w["id"] for w in bob["waits"]} == {"task:48:held", "agent:b1"}
    finally:
        await desk.coordinators.close()


async def test_a_coordinator_refuses_to_show_another_person_s_task():
    desk = await two_people()
    try:
        session = await desk.live(WEB)

        with pytest.raises(
            OutOfScope, match="#48 is not your person's task: it is not in its scope"
        ):
            await desk.ops.handle(session, "show", {"task": 48})
    finally:
        await desk.coordinators.close()


async def test_a_task_agent_s_session_is_refused_as_the_wrong_sender(desk):
    await desk.live(WEB)

    with pytest.raises(NotCoordinator, match="isn't a live coordinator's"):
        await desk.ops.handle("a7", "status", {})
    assert not desk.ops.serves("a7")


async def test_the_master_s_session_is_refused_as_the_wrong_sender(desk):
    # The Master's session is no coordinator's: it reaches coordinators through `master_*`.
    session = await desk.live(WEB)

    with pytest.raises(NotCoordinator, match="master"):
        await desk.ops.handle("a9", "reply", {"text": "I am the Master"})
    assert await desk.entries() == []
    assert desk.ops.serves(session)


async def test_a_stopped_coordinator_s_session_is_refused(desk):
    session = await desk.live(WEB)
    await desk.coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")

    with pytest.raises(NotCoordinator):
        await desk.ops.handle(session, "status", {})


async def test_another_coordinator_s_session_acts_as_its_own_and_never_widens_through_arguments(
    desk,
):
    await desk.live(WEB)
    session = await desk.live(API)
    widen = {
        "kind": "workspace",
        "id": "w1",
        "coordinator": "project:3",
        "key": ["project", 3],
    }

    status = await desk.ops.handle(
        session, "status", {k: v for k, v in widen.items() if k != "coordinator"}
    )
    assert status["scope"]["label"] == "Coordinator · acme/api"
    assert [t["id"] for t in status["tasks"]] == [45]
    with pytest.raises(OutOfScope):
        await desk.ops.handle(session, "show", {"task": 44, **widen})
    await desk.ops.handle(session, "reply", {"text": "Mine.", **widen})
    assert await desk.entries(WEB) == []
    assert [e.text for e in await desk.entries(API)] == ["Mine."]
    with pytest.raises(OutOfScope, match="only go down"):
        await desk.ops.handle(
            session, "send", {"project": "web", "text": "Hi", **widen}
        )


async def test_status_lists_its_scope_s_tasks_their_live_sessions_and_the_open_waits(
    desk,
):
    session = await desk.live(WEB)

    status = await desk.ops.handle(session, "status", {})

    assert status["scope"] == {
        "label": "Coordinator · acme/web",
        "kind": "project",
        "projects": [{"id": 3, "name": "web", "workspace": "acme"}],
    }
    assert [(t["id"], t["project"], t["stage"]) for t in status["tasks"]] == [
        (44, "web", "In progress"),
        (46, "web", "Ready"),
    ]
    assert "description" not in status["tasks"][0]
    assert status["tasks"][0]["sessions"] == [
        {
            "id": 7,
            "agent": "build",
            "role": "builds",
            "status": "running",
            "session_id": "a7",
        }
    ]
    assert [w["id"] for w in status["waits"]] == ["agent:a7", "agent:a9"]
    assert status["truncated"] is False


async def test_a_workspace_s_coordinator_sees_every_project_of_its_workspace(desk):
    session = await desk.live(ACME)

    status = await desk.ops.handle(session, "status", {})

    assert {t["id"] for t in status["tasks"]} == {44, 45, 46}
    assert len(status["waits"]) == 3
    assert (await desk.ops.handle(session, "show", {"task": 13}))["task"]["task"][
        "title"
    ] == "Api old"


async def test_status_lists_tasks_and_waits_closest_to_done_first_each_task_with_its_columns_left(
    desk,
):
    """Task 45 in Review (3 left), task 44 In progress (4), task 46 Ready (5); the wait on no task last."""
    session = await desk.live(ACME)

    status = await desk.ops.handle(session, "status", {})

    assert [(t["id"], t["to_done"]) for t in status["tasks"]] == [
        (45, 3),
        (44, 4),
        (46, 5),
    ]
    assert [w["id"] for w in status["waits"]] == ["agent:a8", "agent:a7", "agent:a9"]


async def test_tasks_as_close_to_done_keep_their_board_order(desk):
    desk.progress.put(44, "review")
    desk.progress.put(46, "review")
    session = await desk.live(ACME)

    status = await desk.ops.handle(session, "status", {})

    assert [(t["id"], t["to_done"]) for t in status["tasks"]] == [
        (44, 3),
        (45, 3),
        (46, 3),
    ]


async def test_a_status_cut_short_drops_the_tasks_farthest_from_done(desk):
    stages = ["incoming", "ready", "review", "qa", "in_progress"]
    many = [
        {
            "id": n,
            "project_id": 3,
            "title": f"T{n} " + "x" * 3_000,
            "stage": stages[n % 5],
            "owner_id": "ann",
        }
        for n in range(100, 400)
    ]
    desk.board.tasks = many
    for task in many:
        desk.progress.put(task["id"], task["stage"])
    session = await desk.live(WEB)

    status = await desk.ops.handle(session, "status", {})

    kept = [t["to_done"] for t in status["tasks"]]
    assert status["truncated"] is True and 0 < len(kept) < len(many)
    assert kept == sorted(kept)
    left_out = {t["id"] for t in many} - {t["id"] for t in status["tasks"]}
    left = await desk.progress.columns_left(left_out)
    assert min(left.values()) >= max(kept)
    assert 7 not in kept  # the Incoming ones, farthest from Done, are the ones dropped
    assert encoded_size(status) <= BUDGET


async def test_a_status_whose_progress_can_t_be_read_is_in_board_order(desk):
    desk.progress.fails = OSError("disk")
    session = await desk.live(ACME)

    status = await desk.ops.handle(session, "status", {})

    assert [(t["id"], t["to_done"]) for t in status["tasks"]] == [
        (44, None),
        (45, None),
        (46, None),
    ]
    assert [w["id"] for w in status["waits"]] == [w["id"] for w in WAITS]


async def test_show_gives_a_task_of_its_scope_whole_archived_or_not(desk):
    session = await desk.live(WEB)

    shown = await desk.ops.handle(session, "show", {"task": 44})
    assert shown["task"]["task"]["title"] == "Talking" and shown["truncated"] is False
    assert (await desk.ops.handle(session, "show", {"task": 12}))["task"]["task"][
        "title"
    ] == "Old"
    with pytest.raises(OutOfScope, match="outside your scope"):
        await desk.ops.handle(session, "show", {"task": 13})
    with pytest.raises(InvalidRequest, match="No task #99"):
        await desk.ops.handle(session, "show", {"task": 99})
    with pytest.raises(
        InvalidRequest,
        match=r"`coordinator_show` takes a task number, like `coordinator_show\(task=44\)`",
    ):
        await desk.ops.handle(session, "show", {"task": "44"})


async def test_a_task_too_big_for_one_answer_is_cut_short(desk):
    desk.board.tasks[0] = {**TASKS[0], "description": "x" * 600_000}
    session = await desk.live(WEB)

    shown = await desk.ops.handle(session, "show", {"task": 44})

    assert shown["truncated"] is True and shown["task"].endswith("… (cut short)")


async def test_log_pages_its_own_chat(desk):
    session = await desk.live(WEB)
    added = [await desk.conversations.reply(WEB, f"#{n}") for n in range(3)]

    page = await desk.ops.handle(session, "log", {"limit": 2})
    assert [e["id"] for e in page["entries"]] == [added[1].id, added[2].id] and page[
        "more"
    ] is True
    older = await desk.ops.handle(session, "log", {"before": added[1].id})
    assert [e["text"] for e in older["entries"]] == ["#0"] and older["more"] is False


async def test_reply_puts_its_words_in_its_chat(desk):
    session = await desk.live(WEB)

    reply = await desk.ops.handle(
        session, "reply", {"text": "Answered #44's prompt.", "task": 44}
    )

    assert reply["entry"]["kind"] == "reply" and reply["entry"]["task_id"] == 44
    [entry] = await desk.entries()
    assert (entry.kind, entry.text) == (EntryKind.REPLY, "Answered #44's prompt.")
    with pytest.raises(InvalidRequest, match="empty"):
        await desk.ops.handle(session, "reply", {"text": ""})


async def test_a_reply_names_a_task_of_its_scope_only(desk):
    session = await desk.live(WEB)

    with pytest.raises(OutOfScope):
        await desk.ops.handle(session, "reply", {"text": "About api's.", "task": 45})
    with pytest.raises(InvalidRequest, match="No task #99"):
        await desk.ops.handle(session, "reply", {"text": "About nothing.", "task": 99})
    assert await desk.entries() == []


async def test_a_workspace_s_coordinator_sends_down_and_its_project_s_wakes(desk):
    session = await desk.live(ACME)

    sent = await desk.ops.handle(
        session, "send", {"project": "api", "text": "Ship #45 first."}
    )
    await desk.settled()

    assert (
        sent["to"] == "Coordinator · acme/api"
        and sent["entry"]["recipient"] == "Coordinator · acme/api"
    )
    [got] = await desk.entries(API)
    assert (got.author, got.text) == ("Coordinator · acme", "Ship #45 first.")
    assert (await desk.parts.sessions.get(API)).live


async def test_an_unknown_op_names_the_ops(desk):
    session = await desk.live(WEB)

    with pytest.raises(
        InvalidRequest,
        match="status, show, log, chat, reply, send, proposals, file, fold, subtask, drop, session",
    ):
        await desk.ops.handle(session, "frobnicate", {"task": 44})


def test_the_refusal_says_what_others_use_by_the_tools_names():
    assert (
        "`master_*` tools" in NOT_A_COORDINATOR
        and "task's own operations" in NOT_A_COORDINATOR
    )
    assert "." not in NOT_A_COORDINATOR.split("`")[1]


# Proposals: a project's coordinator settles the tasks agents filed for it


class Settling:
    """The proposals desk, with ops that settle them, and its coordinator live."""

    def __init__(self, *configs) -> None:
        from naas_abi_core.services.work.coordinators.domain.proposals_test import (
            Desk as ProposalDesk,
        )

        self.desk = ProposalDesk(*configs)
        self.board = InMemoryCoordinatorBoard(TASKS, SESSIONS, WAITS, ARCHIVED)
        self.ops = CoordinatorOps(
            self.desk.coordinators,
            self.desk.conversations,
            self.desk.parts.places,
            self.board,
            self.desk.proposals,
        )

    async def live(self, key=WEB):
        await woken(self.desk.coordinators, key=key)
        session = await self.desk.parts.sessions.get(key)
        return session.session_id


@pytest.fixture
async def settling():
    settling = Settling()
    yield settling
    await settling.desk.coordinators.close()


async def test_proposals_lists_its_open_ones_whole(settling):
    first = await settling.desk.propose(description="x" * 9_000)
    await settling.desk.propose("Another")
    await settling.desk.proposals.drop(WEB_PLACE, 2, "No.")
    session = await settling.live()

    listed = await settling.ops.handle(session, "proposals", {})

    assert [p["id"] for p in listed["proposals"]] == [first.id] and not listed[
        "truncated"
    ]
    assert listed["proposals"][0]["description"] == "x" * 9_000
    assert listed["proposals"][0]["by"] == f"#{settling.desk.origin}'s Builder agent"


@pytest.mark.parametrize(
    ("op", "extra", "state"),
    [
        ("file", {}, "filed"),
        ("fold", {"task": "other"}, "folded"),
        ("subtask", {"parent": "other"}, "subtask"),
        ("drop", {}, "dropped"),
    ],
)
async def test_each_way_settles_one_with_its_reason(settling, op, extra, state):
    proposal = await settling.desk.propose()
    session = await settling.live()
    args = {k: settling.desk.other if v == "other" else v for k, v in extra.items()}

    settled = await settling.ops.handle(
        session, op, {"proposal": proposal.id, "reason": "Because.", **args}
    )

    assert (settled["proposal"]["state"], settled["proposal"]["reason"]) == (
        state,
        "Because.",
    )
    assert (await settling.desk.chat())[-1][0] is EntryKind.PROPOSAL
    assert settling.desk.notes(settling.desk.origin)[-1][0] == "coordinator"


async def test_a_workspace_s_coordinator_settles_none_of_its_projects_proposals():
    settling = Settling(
        CoordinatorConfig(WEB, enabled=True), CoordinatorConfig(ACME, enabled=True)
    )
    proposal = await settling.desk.propose()
    session = await settling.live(ACME)

    assert (await settling.ops.handle(session, "proposals", {}))["proposals"] == []
    with pytest.raises(OutOfScope):
        await settling.ops.handle(
            session, "drop", {"proposal": proposal.id, "reason": "No."}
        )
    await settling.desk.coordinators.close()


async def test_without_proposals_the_ops_are_unknown(desk):
    session = await desk.live(WEB)

    with pytest.raises(InvalidRequest, match="Unknown command 'drop'"):
        await desk.ops.handle(session, "drop", {"proposal": 1, "reason": "No."})


# The ops on task agents

COLUMNS = (
    ColumnView("scoping", "Scoping", split=True),
    ColumnView("in_progress", "In progress"),
    ColumnView("review", "Review"),
    ColumnView("security", "Security"),
    ColumnView("qa", "QA", pull_request=True),
    ColumnView("done", "Done", lands=True, final=True),
    ColumnView("archive", "Archive", final=True),
)
BUILDER = SessionView(
    "s7", "build", "Builder", "in_progress", "running", "a7", owner="ann"
)
REVIEWER = SessionView(
    "s8", "review", "Reviewer", "in_progress", "running", "a8", owner="ann"
)
VIEWS = [
    TaskView(
        44,
        3,
        "Talking",
        "in_progress",
        COLUMNS,
        ("review",),
        (BUILDER,),
        owner_id="ann",
    ),
    TaskView(
        45,
        4,
        "Api work",
        "review",
        COLUMNS,
        ("security", "in_progress"),
        (),
        owner_id="ann",
    ),
    TaskView(
        46,
        3,
        "Gates",
        "security",
        COLUMNS,
        ("qa", "in_progress", "done", "archive"),
        (),
        owner_id="ann",
    ),
    TaskView(12, 3, "Old", "done", COLUMNS, (), (), archived=True, owner_id="ann"),
    TaskView(
        47,
        3,
        "Stuck",
        "done",
        COLUMNS,
        landing_error="PR #41 was closed on the forge: reopen it there, then Retry.",
        landing="failed",
        owner_id="ann",
    ),
]
SESSION = "Asks: edit src/app.py?\n  1. Yes\n  2. No\n"


class Agents(Desk):
    def __init__(self) -> None:
        super().__init__()
        self.tasks = InMemoryTaskAgents(VIEWS, {"a7": SESSION, "a8": "Reviewing"})
        self.waits: list[Wait] = []
        self.routing = WaitRouting(
            self.coordinators,
            self.conversations,
            self.parts.places,
            InMemoryRoutedWaits(),
            self.tasks,
            clock=lambda: datetime(2026, 11, 11, 9, 31, tzinfo=UTC),
            settle=0,
        )
        self.now = [datetime(2026, 11, 16, 9, 0, tzinfo=UTC)]
        self.ops = CoordinatorOps(
            self.coordinators,
            self.conversations,
            self.parts.places,
            self.board,
            tasks=self.tasks,
            routing=self.routing,
            waits=lambda: self.waits,
            clock=lambda: self.now[0],
            progress=self.progress,
        )
        self.sessions: dict = {}

    async def run(self, op, args, key=WEB):
        if key not in self.sessions:
            self.sessions[key] = await self.live(key)
        return await self.ops.handle(self.sessions[key], op, args)

    async def actions(self, key=WEB):
        return [
            (e.text, e.task_id)
            for e in await self.entries(key)
            if e.kind is EntryKind.ACTION
        ]


@pytest.fixture
async def agents():
    agents = Agents()
    await agents.routing.start()
    yield agents
    await agents.routing.close()
    await agents.coordinators.close()


@pytest.mark.parametrize("op", sorted(FORBIDDEN))
async def test_what_no_coordinator_ever_does_is_refused_by_name(agents, op):
    session = await agents.live(WEB)

    with pytest.raises(Forbidden):
        await agents.ops.handle(session, op, {"task": 44})
    with pytest.raises(Forbidden):
        await agents.ops.handle("a99", op, {"task": 44})  # whoever asks
    assert agents.tasks.done == []


# Every op on one task, with what else it takes.
TASK_OPS = [
    ("session", {}),
    ("answer", {"request": "r1", "answer": "y"}),
    ("tell", {"text": "Go on."}),
    ("remind", {}),
    ("restart", {}),
    ("resume", {}),
    ("note", {"text": "Hi"}),
    ("add-subtask", {"title": "Part"}),
    ("move", {"column": "security"}),
    ("escalate", {"why": "Not mine."}),
    ("retry-landing", {}),
    ("reopen-pr", {}),
]


@pytest.mark.parametrize(("op", "args"), TASK_OPS)
async def test_every_op_refuses_a_task_outside_its_scope(agents, op, args):
    with pytest.raises(OutOfScope, match="outside your scope"):
        await agents.run(op, {"task": 45, **args})
    assert agents.tasks.done == [] and await agents.actions() == []


@pytest.mark.parametrize(("op", "args"), TASK_OPS)
async def test_every_op_refuses_another_person_s_task_as_not_in_its_scope(
    agents, op, args
):
    """Task 44 handed to bob: ann's coordinator of its project neither reads nor acts on it."""
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], owner_id="bob")
    agents.board.tasks = [
        {**t, "owner_id": "bob"} if t["id"] == 44 else t for t in agents.board.tasks
    ]

    with pytest.raises(
        OutOfScope, match="#44 is not your person's task: it is not in its scope"
    ):
        await agents.run(op, {"task": 44, **args})
    with pytest.raises(OutOfScope, match="not in its scope"):
        await agents.run("show", {"task": 44})
    assert agents.tasks.done == [] and await agents.actions() == []


async def test_a_workspace_s_coordinator_acts_on_every_project_of_its_workspace(agents):
    await agents.run("note", {"task": 45, "text": "From the workspace."}, key=ACME)

    assert agents.tasks.notes[45] == [("coordinator", "From the workspace.")]


async def test_session_reads_the_waiting_agent_s_session_and_logs_it(agents):
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(REVIEWER, BUILDER))
    agents.waits = [
        Wait(
            "agent:a7",
            WaitKind.BLOCKED,
            44,
            3,
            "w1",
            AT,
            "a7",
            person="ann",
            task_owner="ann",
        )
    ]

    result = await agents.run("session", {"task": 44})

    assert (result["agent"], result["session_id"]) == ("Builder", "a7")
    assert result["text"] == "Asks: edit src/app.py?\n  1. Yes\n  2. No"
    assert await agents.actions() == [
        (
            "Read the agent session of #44's Builder (a7):\n\nAsks: edit src/app.py?\n  1. Yes\n  2. No",
            44,
        )
    ]


async def test_session_shows_the_latest_events_asked_for(agents):
    result = await agents.run("session", {"task": 44, "events": 1})

    assert result["text"] == "  2. No"


@pytest.mark.parametrize("events", [0, 201, "5", True, 1.5])
async def test_session_refuses_a_count_of_events_that_isn_t_one(agents, events):
    with pytest.raises(
        InvalidRequest, match="`events` is a number of events, 1 to 200"
    ):
        await agents.run("session", {"task": 44, "events": events})


async def test_an_op_on_a_task_with_several_live_agents_and_no_wait_names_one(agents):
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(REVIEWER, BUILDER))

    with pytest.raises(
        InvalidRequest, match="several live agents: name one with `agent`"
    ):
        await agents.run("session", {"task": 44})
    result = await agents.run("session", {"task": 44, "agent": "review"})
    assert result["text"] == "Reviewing"


async def test_answer_answers_the_request_it_names_and_is_logged(agents):
    await agents.run("answer", {"task": 44, "request": " r1 ", "answer": "  1  "})

    assert agents.tasks.done == [("answer", "a7", "r1", "1")]
    assert await agents.actions() == [
        ("Answered request r1 of #44's Builder (a7):\n\n1", 44)
    ]


@pytest.mark.parametrize("answer", [None, "", "   ", 1, "x" * 2_001])
async def test_an_answer_that_can_t_be_sent_is_refused(agents, answer):
    with pytest.raises(InvalidRequest):
        await agents.run("answer", {"task": 44, "request": "r1", "answer": answer})
    assert agents.tasks.done == []


@pytest.mark.parametrize("request_id", [None, "", "   ", 7, "r" * 201])
async def test_an_answer_that_names_no_request_is_refused(agents, request_id):
    """An answer names the request it is for, as `coordinator_session` showed it: never the one open at the time."""
    arguments = {"task": 44, "answer": "1"}
    if request_id is not None:
        arguments["request"] = request_id
    with pytest.raises(InvalidRequest, match="takes the request you answer"):
        await agents.run("answer", arguments)
    assert agents.tasks.done == []


async def test_tell_sends_text_marked_as_the_coordinator_s(agents):
    await agents.run("tell", {"task": 44, "text": "  Use the staging database.  "})

    assert agents.tasks.done == [
        ("tell", "a7", "From the web coordinator:\n\nUse the staging database.")
    ]
    assert await agents.actions() == [
        ("Told #44's Builder (a7):\n\nUse the staging database.", 44)
    ]


async def test_remind_restart_and_resume_reach_the_runs(agents):
    failed = SessionView(
        "s9",
        "review",
        "Reviewer",
        "in_progress",
        "failed",
        None,
        error="no session",
        owner="ann",
    )
    stopped = SessionView(
        "s5", "build", "Builder", "in_progress", "stopped", None, owner="ann"
    )
    await agents.run("remind", {"task": 44})
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(failed,))
    await agents.run("restart", {"task": 44})
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(stopped,))
    await agents.run("resume", {"task": 44})

    assert agents.tasks.done == [
        ("remind", 44, "s7"),
        ("restart", 44, "review"),
        ("resume", 44, "s5"),
    ]
    assert [text for text, _ in await agents.actions()] == [
        "Reminded #44's Builder.",
        "Started #44's Reviewer again after a failed start.",
        "Resumed #44's Builder.",
    ]


async def test_resume_takes_the_session_of_an_ended_wait_whose_agent_exited(agents):
    """An `ended` wait is the task's latest session in its column, exited with nothing live."""
    exited = SessionView(
        "s6",
        "build",
        "Builder",
        "in_progress",
        "exited",
        "a7",
        end_reason="its agent exited",
        owner="ann",
    )
    earlier = SessionView(
        "s2", "build", "Builder", "in_progress", "stopped", None, owner="ann"
    )
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(exited, earlier))

    await agents.run("resume", {"task": 44})

    assert agents.tasks.done == [("resume", 44, "s6")]
    assert [text for text, _ in await agents.actions()] == ["Resumed #44's Builder."]


async def test_resume_of_an_agent_session_the_owner_linked_by_hand_is_refused(agents):
    """Closing an agent session you linked is your choice, as a Stop is: no coordinator opens it again."""
    linked = SessionView(
        "s6",
        "build",
        "Builder",
        "in_progress",
        "exited",
        "a7",
        origin="linked",
        owner="ann",
    )
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(linked,))

    with pytest.raises(
        Forbidden,
        match="#44's Builder ran in an agent session linked by hand: only your person opens it again.",
    ):
        await agents.run("resume", {"task": 44})
    assert agents.tasks.done == [] and await agents.actions() == []


async def test_resume_names_the_agent_when_its_column_has_several_ended_sessions(
    agents,
):
    """The `ended` wake names the agent: `resume` alone can't pick among each agent's newest session."""
    exited = SessionView(
        "s6", "build", "Builder", "in_progress", "exited", "a7", owner="ann"
    )
    stopped = SessionView(
        "s4", "pair", "Pair", "in_progress", "stopped", None, owner="ann"
    )
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(exited, stopped))

    with pytest.raises(InvalidRequest, match="has several"):
        await agents.run("resume", {"task": 44})
    await agents.run("resume", {"task": 44, "agent": "build"})

    assert agents.tasks.done == [("resume", 44, "s6")]


@pytest.mark.parametrize("named", ["build", "Builder", "a7", " A7 "])
async def test_an_agent_is_named_by_its_id_its_label_or_its_session(agents, named):
    """`remind`, `restart` and `resume` take the names `tell` and `answer` do."""
    builder = SessionView(
        "s7", "build", "Builder", "in_progress", "running", "a7", owner="ann"
    )
    reviewer = SessionView(
        "s8", "review", "Reviewer", "in_progress", "running", "a8", owner="ann"
    )
    for op, status in (
        ("remind", "running"),
        ("restart", "failed"),
        ("resume", "exited"),
    ):
        both = tuple(dataclasses.replace(s, status=status) for s in (reviewer, builder))
        agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=both)
        await agents.run(op, {"task": 44, "agent": named})

    assert agents.tasks.done == [
        ("remind", 44, "s7"),
        ("restart", 44, "build"),
        ("resume", 44, "s7"),
    ]


async def test_the_session_of_an_agent_s_earlier_run_resumes_nothing(agents):
    """The agent's newest session alone is resumed: its earlier one's id is no name for it, and doesn't pick it."""
    newest, earlier = (
        SessionView(
            run_id, "build", "Builder", "in_progress", "exited", session, owner="ann"
        )
        for run_id, session in (("s6", "a6"), ("s2", "a2"))
    )
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(newest, earlier))

    with pytest.raises(InvalidRequest, match="no ended session of your person's"):
        await agents.run("resume", {"task": 44, "agent": "a2"})
    assert agents.tasks.done == [] and await agents.actions() == []

    await agents.run("resume", {"task": 44, "agent": "a6"})
    assert agents.tasks.done == [("resume", 44, "s6")]


@pytest.mark.parametrize("op", ["restart", "resume"])
async def test_restart_and_resume_of_a_held_task_are_refused_since_only_the_owner_lifts_a_hold(
    agents, op
):
    """A manual start or resume lifts a hold: a coordinator gets neither on a held task."""
    failed = SessionView(
        "s9",
        "review",
        "Reviewer",
        "in_progress",
        "failed",
        None,
        error="no session",
        owner="ann",
    )
    stopped = SessionView(
        "s5", "build", "Builder", "in_progress", "stopped", None, owner="ann"
    )
    held = "Landing refused 3 times: read why it failed and the notes, then Retry."
    agents.tasks.tasks[44] = dataclasses.replace(
        VIEWS[0], sessions=(failed, stopped), held=held
    )

    with pytest.raises(
        Forbidden, match=f"#44 is held, a hold only your person lifts: {held}"
    ):
        await agents.run(op, {"task": 44})
    assert agents.tasks.done == [] and await agents.actions() == []


async def test_restart_never_starts_another_person_s_failed_session_again(agents):
    """Bob's Reviewer failed to start on ann's task 44: ann's coordinator doesn't start it again."""
    bobs = SessionView(
        "s9",
        "review",
        "Reviewer",
        "in_progress",
        "failed",
        None,
        error="no session",
        owner="bob",
    )
    agents.tasks.tasks[44] = dataclasses.replace(VIEWS[0], sessions=(bobs,))

    with pytest.raises(InvalidRequest, match="restart is for a failed start"):
        await agents.run("restart", {"task": 44})
    assert agents.tasks.done == [] and await agents.actions() == []


async def test_restart_is_for_a_failed_start_only(agents):
    with pytest.raises(InvalidRequest, match="restart is for a failed start"):
        await agents.run("restart", {"task": 44})


async def test_a_refusal_is_passed_on_and_nothing_is_logged(agents):
    agents.tasks.refuse["remind"] = (
        "Its agent waits for an answer to its open request: answer it first."
    )

    with pytest.raises(ActionRefused, match="answer it first"):
        await agents.run("remind", {"task": 44})
    assert await agents.actions() == []


async def test_note_and_add_subtask_write_in_the_owner_s_place(agents):
    await agents.run("note", {"task": 44, "text": "The builder is unstuck."})
    await agents.run(
        "add-subtask",
        {"task": 44, "title": "Docs", "description": "Write them.", "after": [43]},
    )

    assert agents.tasks.done == [
        ("note", 44, "coordinator", "The builder is unstuck."),
        ("subtask", 44, "Docs", "Write them.", (43,), "The acme/web coordinator"),
    ]
    assert [text for text, _ in await agents.actions()] == [
        "Noted on #44:\n\nThe builder is unstuck.",
        'Added #1001 "Docs" as a subtask of #44.',
    ]


async def test_move_goes_where_agents_may_move_the_task(agents):
    await agents.run("move", {"task": 44, "column": "Review"})

    assert agents.tasks.done == [
        ("move", 44, "review", "in_progress", "The acme/web coordinator")
    ]
    assert await agents.actions() == [("Moved #44 from In progress to Review.", 44)]


async def test_move_where_only_the_owner_moves_it_is_refused(agents):
    with pytest.raises(
        InvalidRequest,
        match="Agents may move #44 from In progress to review, not to Security",
    ):
        await agents.run("move", {"task": 44, "column": "security"})


@pytest.mark.parametrize(
    ("column", "says"),
    [("done", "lands"), ("archive", "is final"), ("qa", "opens a pull request")],
)
async def test_move_into_a_column_that_lands_is_final_or_opens_a_pull_request_is_forbidden(
    agents, column, says
):
    # Even along an edge agents take.
    with pytest.raises(Forbidden, match=says):
        await agents.run("move", {"task": 46, "column": column})
    assert agents.tasks.done == []


async def test_an_archived_task_takes_no_changes(agents):
    with pytest.raises(InvalidRequest, match="archived"):
        await agents.run("note", {"task": 12, "text": "Late."})


async def test_escalate_hands_the_wait_up_and_says_to_whom(agents):
    await agents.live(WEB)
    agents.routing.route(
        Wait(
            "agent:a7",
            WaitKind.BLOCKED,
            44,
            3,
            "w1",
            AT,
            "a7",
            person="ann",
            task_owner="ann",
        )
    )
    await agents.routing.settled()

    result = await agents.run("escalate", {"task": 44, "why": "It needs your key."})

    assert result == {"to": "Coordinator · acme", "waits": 1}


# Resolving a stuck landing

STUCK = VIEWS[-1]


async def test_reopen_pr_then_retry_landing_resolve_a_pull_request_closed_by_hand(
    agents,
):
    agents.tasks.closed_pulls[47] = 41

    await agents.run("reopen-pr", {"task": 47})
    await agents.run("retry-landing", {"task": 47})

    assert agents.tasks.done == [("reopen_pull", 47), ("retry_landing", 47)]
    assert await agents.actions() == [
        ("Reopened PR #41 of #47 on the forge.", 47),
        (
            "Retried the landing of #47, which had failed: PR #41 was closed on the forge: reopen it there, then Retry.",
            47,
        ),
    ]


async def test_a_workspace_s_coordinator_retries_a_landing_of_every_project_of_its_workspace(
    agents,
):
    agents.tasks.tasks[45] = dataclasses.replace(STUCK, id=45, project_id=4)

    await agents.run("retry-landing", {"task": 45}, key=ACME)

    assert agents.tasks.done == [("retry_landing", 45)]


async def test_retry_landing_of_a_held_task_is_refused_since_only_the_owner_goes_on(
    agents,
):
    held = "Landing failed 3 times. web stopped starting agents on it: read why it failed and the notes, then Retry."
    agents.tasks.tasks[47] = dataclasses.replace(STUCK, held=held)

    with pytest.raises(Forbidden) as refused:
        await agents.run("retry-landing", {"task": 47})

    assert str(refused.value) == f"#47 is held, a hold only your person lifts: {held}"
    assert agents.tasks.done == [] and await agents.actions() == []


@pytest.mark.parametrize(
    ("changes", "kind", "says"),
    [
        (
            {"stage": "qa"},
            InvalidRequest,
            "#47 is in QA, not Done: only a task in the column that lands has its landing retried.",
        ),
        (
            {"lands": False},
            Forbidden,
            "Landing is off for #47: that switch is your person's.",
        ),
        (
            {"landing": "landing", "landing_error": None},
            InvalidRequest,
            "#47 is landing now: wait for it to end.",
        ),
        (
            {"landing": "discarding", "landing_error": None},
            InvalidRequest,
            "#47 is discarding now: wait for it to end.",
        ),
        (
            {"landing": "landed", "landing_error": None},
            InvalidRequest,
            "#47's landing didn't fail (its latest landing is landed): retry-landing is for a landing that failed.",
        ),
        (
            {"landing": "not_landed", "landing_error": None},
            InvalidRequest,
            "#47's landing didn't fail (its latest landing is not landed): retry-landing is for a landing that failed.",
        ),
        (
            {"landing": None, "landing_error": None},
            InvalidRequest,
            "#47's landing didn't fail (it never tried to land): retry-landing is for a landing that failed.",
        ),
        (
            {"columns": COLUMNS[:5]},
            InvalidRequest,
            "#47's workflow has no column that lands: nothing lands it.",
        ),
        ({"archived": True}, InvalidRequest, "#47 is archived: it takes no changes."),
    ],
    ids=[
        "not in Done",
        "landing off",
        "landing now",
        "discarding",
        "landed",
        "not landed",
        "never landed",
        "no landing column",
        "archived",
    ],
)
async def test_retry_landing_is_refused_saying_why(agents, changes, kind, says):
    agents.tasks.tasks[47] = dataclasses.replace(STUCK, **changes)

    with pytest.raises(kind) as refused:
        await agents.run("retry-landing", {"task": 47})

    assert str(refused.value) == says
    assert agents.tasks.done == [] and await agents.actions() == []


async def test_a_retry_or_reopen_the_work_service_refuses_is_passed_on_and_nothing_is_logged(
    agents,
):
    agents.tasks.refuse["retry_landing"] = (
        "The forge refused the merge: update the token to merge pull requests."
    )
    agents.tasks.refuse["reopen_pull"] = (
        "PR #41 is open on the forge already: there is nothing to reopen."
    )
    agents.tasks.closed_pulls[47] = 41

    with pytest.raises(ActionRefused, match="The forge refused the merge"):
        await agents.run("retry-landing", {"task": 47})
    with pytest.raises(ActionRefused, match="open on the forge already"):
        await agents.run("reopen-pr", {"task": 47})
    assert await agents.actions() == []


async def test_reopen_pr_of_a_task_with_no_closed_pull_request_is_refused(agents):
    with pytest.raises(ActionRefused, match="no pull request closed"):
        await agents.run("reopen-pr", {"task": 44})
    with pytest.raises(InvalidRequest, match="archived"):
        await agents.run("reopen-pr", {"task": 12})


async def test_land_and_merge_stay_refused_by_name(agents):
    for op in ("land", "merge"):
        with pytest.raises(Forbidden):
            await agents.run(op, {"task": 47})
    assert agents.tasks.done == []


async def test_a_long_landing_error_keeps_its_start_and_its_end_in_the_chat(agents):
    """git's reason is usually at the end of its output."""
    error = "start " + "x" * 5_000 + " ! [rejected] main -> main (fetch first)"
    agents.tasks.tasks[47] = dataclasses.replace(STUCK, landing_error=error)

    await agents.run("retry-landing", {"task": 47})

    [(text, _)] = await agents.actions()
    assert text == (
        f"Retried the landing of #47, which had failed: {error[:300]} … (cut short: `coordinator_show(task=47)` has it "
        f"whole) … {error[-1_200:]}"
    )
    assert text.endswith("! [rejected] main -> main (fetch first)")


@pytest.mark.parametrize("landing", ["discarding", "discarded"])
async def test_reopen_pr_of_a_task_whose_work_was_discarded_is_refused(agents, landing):
    """Discarding is its person's, so undoing one is too (the service refuses it as well, under its lock)."""
    agents.tasks.tasks[47] = dataclasses.replace(
        STUCK, lands=False, landing=landing, landing_error=None
    )
    agents.tasks.closed_pulls[47] = 41

    with pytest.raises(Forbidden) as refused:
        await agents.run("reopen-pr", {"task": 47})

    assert (
        str(refused.value) == "#47's work was discarded: its pull request stays closed."
    )
    assert agents.tasks.done == [] and await agents.actions() == []


async def test_reopen_pr_says_whether_a_retry_goes_on_from_there(agents):
    """A landing that failed and may be retried, yes; a pull request closed while the task is in QA, no."""
    agents.tasks.closed_pulls[47] = 41
    in_qa = dataclasses.replace(
        STUCK, id=48, stage="qa", landing=None, landing_error=None
    )
    agents.tasks.tasks[48] = in_qa
    agents.tasks.closed_pulls[48] = 42

    assert (await agents.run("reopen-pr", {"task": 47}))["retry"] is True
    assert (await agents.run("reopen-pr", {"task": 48}))["retry"] is False


# The organisation coordinator: every project of every workspace, every coordinator's chat

HELD = {
    "on": "coordinator",
    "held_by": {"kind": "project", "id": 3, "label": "Coordinator · acme/web"},
}


async def test_the_organisation_s_status_is_an_overview_of_every_coordinator_and_project(
    agents,
):
    agents.board.waits[0] = {**WAITS[0], **HELD}
    await agents.run(
        "reply", {"text": "Done."}
    )  # web's coordinator is live and said something
    await agents.run("reply", {"text": "Hello."}, key=ORG)

    status = await agents.run("status", {}, key=ORG)

    assert status["scope"] == {
        "label": "Organisation coordinator",
        "kind": "organisation",
        "workspaces": ["acme"],
    }
    coordinators = {c["name"]: c for c in status["coordinators"]}
    assert list(coordinators) == [
        "workspace:acme",
        "acme/web",
        "acme/api",
    ]  # never itself
    web = coordinators["acme/web"]
    assert (web["enabled"], web["live"], web["label"], web["counts"]["unread"]) == (
        True,
        True,
        "Coordinator · acme/web",
        1,
    )
    assert web["holds"] == [{"id": "agent:a7", "task_id": 44, "kind": "blocked"}]
    assert (coordinators["acme/api"]["live"], coordinators["acme/api"]["holds"]) == (
        False,
        [],
    )
    projects = {p["name"]: p for p in status["projects"]}
    assert projects["web"] == {
        "id": 3,
        "name": "web",
        "workspace": "acme",
        "tasks": 2,
        "stages": {"In progress": 1, "Ready": 1},
        "waits": 2,
        "on_you": 1,
    }
    assert (projects["api"]["tasks"], projects["api"]["waits"]) == (1, 1)
    assert status["truncated"] is False
    assert status["waits"] == [], "nothing is escalated to the organisation coordinator"


async def test_the_organisation_s_status_lists_the_waits_escalated_to_it_on_it_or_gone_on_to_the_owner(
    agents,
):
    """Its own row is left out of `coordinators`, so `waits` says which tasks it holds, `status organisation` too."""
    organisation = {
        "kind": "organisation",
        "id": "o1",
        "label": "Organisation coordinator",
    }
    agents.board.waits = [
        {
            **WAITS[0],
            "on": "coordinator",
            "held_by": organisation,
            "escalated_by": "Coordinator · acme",
            "why": "Needs a key.",
        },
        {**WAITS[1], **HELD},
        {
            "id": "task:45:held",
            "task_id": 45,
            "project_id": 4,
            "kind": "held",
            "on": "you",
            "held_by": organisation,
            "escalated_by": "Organisation coordinator",
            "why": "Yours.",
        },
    ]

    for args in ({}, {"coordinator": "organisation"}):
        status = await agents.run("status", args, key=ORG)
        # Closest to Done first: task 45 in Review before task 44 In progress.
        assert [(w["task_id"], w["on"]) for w in status["waits"]] == [
            (45, "you"),
            (44, "coordinator"),
        ]
        assert status["waits"][1]["why"] == "Needs a key."


async def test_the_organisation_s_status_of_one_coordinator_is_what_that_coordinator_sees(
    agents,
):
    web = await agents.run("status", {"coordinator": "acme/web"}, key=ORG)
    workspace = await agents.run("status", {"coordinator": "workspace:acme"}, key=ORG)

    assert web["scope"]["label"] == "Coordinator · acme/web"
    assert [t["id"] for t in web["tasks"]] == [44, 46]
    assert [w["id"] for w in web["waits"]] == ["agent:a7", "agent:a9"]
    assert [t["id"] for t in workspace["tasks"]] == [
        45,
        44,
        46,
    ]  # closest to Done first
    assert "coordinators" in await agents.run(
        "status", {"coordinator": "organisation"}, key=ORG
    )
    with pytest.raises(InvalidRequest, match="No coordinator"):
        await agents.run("status", {"coordinator": "nowhere"}, key=ORG)


async def test_the_organisation_s_status_stays_within_one_answer(agents):
    many = [
        ScopeProject(n, f"p{n}" + "x" * 2_000, "acme" + "y" * 2_000, "w1")
        for n in range(100, 400)
    ]
    agents.parts.places.places_by_key[ORG.scope] = dataclasses.replace(
        ORG_PLACE, projects=many
    )

    status = await agents.run("status", {}, key=ORG)

    assert status["truncated"] is True and 0 < len(status["projects"]) < 300
    assert encoded_size(status) <= BUDGET


async def test_the_organisation_coordinator_shows_and_acts_on_a_task_of_any_project(
    agents,
):
    assert (await agents.run("show", {"task": 45}, key=ORG))["task"]["task"][
        "title"
    ] == "Api work"
    assert (await agents.run("show", {"task": 13}, key=ORG))["task"]["task"][
        "title"
    ] == "Api old"

    await agents.run("note", {"task": 45, "text": "Api first."}, key=ORG)
    await agents.run("tell", {"task": 44, "text": "Wait for api."}, key=ORG)
    await agents.run("add-subtask", {"task": 44, "title": "Docs"}, key=ORG)
    await agents.run("move", {"task": 44, "column": "Review"}, key=ORG)

    assert agents.tasks.notes[45] == [("coordinator", "Api first.")]
    assert (
        "tell",
        "a7",
        "From the organisation coordinator:\n\nWait for api.",
    ) in agents.tasks.done
    assert agents.tasks.done[-1] == (
        "move",
        44,
        "review",
        "in_progress",
        "The organisation coordinator",
    )
    assert [task for _, task in await agents.actions(ORG)] == [45, 44, 44, 44]


async def test_the_organisation_coordinator_sends_to_a_coordinator_which_wakes_with_it(
    agents,
):
    sent = await agents.run(
        "send", {"project": "acme", "text": "Ship #45 first."}, key=ORG
    )
    await agents.settled()

    assert (
        sent["to"] == "Coordinator · acme"
        and sent["entry"]["recipient"] == "Coordinator · acme"
    )
    [got] = await agents.entries(ACME)
    assert (got.author, got.text) == ("Organisation coordinator", "Ship #45 first.")
    assert (await agents.parts.sessions.get(ACME)).live
    # Fresh, it works on its brief first: the message waits to go in.
    assert [r.text for r in await agents.parts.reasons.pending(ACME)] == [
        "From the organisation coordinator:\n\nShip #45 first."
    ]


async def test_the_organisation_coordinator_reads_any_coordinator_s_chat(agents):
    said = [await agents.conversations.reply(API, f"api {n}") for n in range(3)]

    page = await agents.run("chat", {"coordinator": "acme/api", "limit": 2}, key=ORG)
    older = await agents.run(
        "chat", {"coordinator": "project:4", "before": said[1].id}, key=ORG
    )

    assert page["coordinator"] == "Coordinator · acme/api"
    assert [e["text"] for e in page["entries"]] == ["api 1", "api 2"] and page[
        "more"
    ] is True
    assert [e["text"] for e in older["entries"]] == ["api 0"] and older["more"] is False
    with pytest.raises(InvalidRequest, match="No coordinator"):
        await agents.run("chat", {"coordinator": "nowhere"}, key=ORG)


@pytest.mark.parametrize("key", [WEB, ACME])
async def test_no_other_coordinator_reads_another_s_chat(agents, key):
    await agents.conversations.reply(API, "api's own")

    with pytest.raises(
        OutOfScope,
        match="Only the organisation coordinator reads other coordinators' chats",
    ):
        await agents.run("chat", {"coordinator": "acme/api"}, key=key)


@pytest.mark.parametrize("key", [WEB, ACME])
async def test_no_coordinator_sends_to_the_organisation_coordinator(agents, key):
    with pytest.raises(OutOfScope):
        await agents.run("send", {"project": "organisation", "text": "Hello"}, key=key)

    assert await agents.entries(ORG) == []


@pytest.mark.parametrize("op", sorted(FORBIDDEN))
async def test_what_no_coordinator_ever_does_is_refused_from_the_organisation_s_session_too(
    agents, op
):
    session = await agents.live(ORG)

    with pytest.raises(Forbidden):
        await agents.ops.handle(session, op, {"task": 44})
    assert agents.tasks.done == []


@pytest.mark.parametrize("column", ["qa", "done", "archive"])
async def test_the_organisation_coordinator_never_moves_a_task_into_a_column_that_lands_is_final_or_opens_a_pull_request(
    agents, column
):
    with pytest.raises(Forbidden, match="Only your person moves a task into"):
        await agents.run("move", {"task": 46, "column": column}, key=ORG)
    assert agents.tasks.done == []


async def test_the_organisation_coordinator_holds_no_wait_first_hand_to_escalate(
    agents,
):
    agents.routing.route(
        Wait(
            "agent:a7",
            WaitKind.BLOCKED,
            44,
            3,
            "w1",
            AT,
            "a7",
            person="ann",
            task_owner="ann",
        )
    )
    await agents.routing.settled()

    with pytest.raises(InvalidRequest, match="No wait of #44 is on you"):
        await agents.run("escalate", {"task": 44, "why": "Not mine."}, key=ORG)


async def test_the_organisation_coordinator_escalates_what_was_escalated_to_it_to_the_owner_on_any_project(
    agents,
):
    """A workspace's coordinator hands a wait to the organisation coordinator, which acts on its task and hands it to
    the owner."""
    await agents.live(WEB)
    agents.routing.route(
        Wait(
            "agent:a7",
            WaitKind.BLOCKED,
            44,
            3,
            "w1",
            AT,
            "a7",
            person="ann",
            task_owner="ann",
        )
    )
    await agents.routing.settled()
    assert await agents.run("escalate", {"task": 44, "why": "It needs a key."}) == {
        "to": "Coordinator · acme",
        "waits": 1,
    }
    await agents.routing.settled()
    assert await agents.run(
        "escalate", {"task": 44, "why": "Only the owner."}, key=ACME
    ) == {"to": "Organisation coordinator", "waits": 1}
    await agents.routing.settled()
    assert agents.routing.held() == {ORG: 1}

    # What the board says of the wait, from routing's route, as the waits service gives it: the organisation's `status` lists it.
    wait = Wait(
        "agent:a7",
        WaitKind.BLOCKED,
        44,
        3,
        "w1",
        AT,
        "a7",
        person="ann",
        task_owner="ann",
    )
    route = agents.routing.route(wait)
    holder = {
        "kind": route.holder.kind,
        "id": route.holder.id,
        "label": route.holder.label,
    }
    agents.board.waits = [
        {
            "id": wait.id,
            "task_id": 44,
            "project_id": 3,
            "kind": "blocked",
            "on": route.on.value,
            "held_by": holder,
            "timed_out": route.timed_out,
            "escalated_by": route.escalated_by,
            "why": route.why,
        }
    ]
    status = await agents.run("status", {}, key=ORG)
    assert [
        (w["task_id"], w["on"], w["escalated_by"], w["why"]) for w in status["waits"]
    ] == [(44, "coordinator", "Coordinator · acme", "Only the owner.")]
    assert (await agents.run("session", {"task": 44}, key=ORG))["text"].startswith(
        "Asks: edit src/app.py?"
    )
    result = await agents.run("escalate", {"task": 44, "why": "Yours to say."}, key=ORG)

    assert result == {"to": "your person", "waits": 1}
    assert agents.routing.held() == {}


@pytest.mark.parametrize("key", [WEB, ACME])
async def test_no_other_coordinator_reads_another_s_status(agents, key):
    with pytest.raises(
        OutOfScope,
        match="Only the organisation coordinator reads another coordinator's scope",
    ):
        await agents.run("status", {"coordinator": "acme/api"}, key=key)
    assert (await agents.run("status", {"coordinator": "  "}, key=key))["scope"][
        "kind"
    ] == key.kind.value


async def test_the_organisation_coordinator_retries_a_landing_and_reopens_a_pull_request_of_any_project(
    agents,
):
    """The exception holds for the organisation coordinator too: every coordinator, within its scope."""
    agents.tasks.tasks[45] = dataclasses.replace(STUCK, id=45, project_id=4)
    agents.tasks.closed_pulls[45] = 41

    await agents.run("reopen-pr", {"task": 45}, key=ORG)
    await agents.run("retry-landing", {"task": 45}, key=ORG)

    assert agents.tasks.done == [("reopen_pull", 45), ("retry_landing", 45)]
    with pytest.raises(Forbidden):
        await agents.run("land", {"task": 45}, key=ORG)


# Requests its person approves


class Asking:
    """The requests desk, with ops that ask, and its coordinator live."""

    def __init__(self) -> None:
        from naas_abi_core.services.work.coordinators.domain.requests_test import (
            Desk as RequestDesk,
        )

        self.desk = RequestDesk()
        self.board = InMemoryCoordinatorBoard(TASKS, SESSIONS, WAITS, ARCHIVED)
        self.ops = CoordinatorOps(
            self.desk.coordinators,
            self.desk.conversations,
            self.desk.parts.places,
            self.board,
            requests=self.desk.requests,
            masters=self.desk.talk,
        )

    async def live(self, key=WEB):
        await woken(self.desk.coordinators, key=key)
        session = await self.desk.parts.sessions.get(key)
        return session.session_id


@pytest.fixture
async def asking():
    asking = Asking()
    yield asking
    await asking.desk.coordinators.close()


async def test_ask_keeps_a_request_and_logs_it(asking):
    session = await asking.live()
    task = asking.desk.done

    asked = await asking.ops.handle(
        session,
        "ask",
        {
            "task": task,
            "steps": ["landing:off", "move:done"],
            "reason": "No commits: fix it in the api.",
        },
    )

    request = asked["request"]
    assert (
        request["task_id"],
        request["state"],
        request["says"],
        asked["replaced"],
    ) == (task, "open", "turn landing off, then move it to Done", None)
    assert [s["step"] for s in request["steps"]] == ["landing:off", "move:done"]
    assert (await asking.desk.chat())[-1][0] is EntryKind.REQUEST
    again = await asking.ops.handle(
        session, "ask", {"task": task, "steps": ["land"], "reason": "Retry it."}
    )
    assert again["replaced"] == request["id"]


async def test_ask_refuses_a_task_outside_its_scope_and_an_unknown_step(asking):
    session = await asking.live()

    with pytest.raises(OutOfScope):
        await asking.ops.handle(
            session,
            "ask",
            {"task": asking.desk.elsewhere, "steps": ["land"], "reason": "x"},
        )
    with pytest.raises(InvalidRequest, match="There is no step"):
        await asking.ops.handle(
            session,
            "ask",
            {"task": asking.desk.done, "steps": ["reopen"], "reason": "x"},
        )
    with pytest.raises(Forbidden):
        await asking.ops.handle(
            session,
            "ask",
            {"task": asking.desk.done, "steps": ["discard"], "reason": "x"},
        )
    assert await asking.desk.requests.open() == []


@pytest.mark.parametrize("op", ["approve", "decline"])
async def test_no_op_settles_a_request(asking, op):
    session = await asking.live()
    asked = await asking.ops.handle(
        session, "ask", {"task": asking.desk.done, "steps": ["land"], "reason": "x"}
    )

    with pytest.raises(
        Forbidden, match="Only your person .or an approver they need. settles a request"
    ):
        await asking.ops.handle(session, op, {"request": asked["request"]["id"]})
    assert [r.id for r in await asking.desk.requests.open()] == [asked["request"]["id"]]


async def test_without_requests_ask_is_unknown(desk):
    session = await desk.live(WEB)

    with pytest.raises(InvalidRequest, match="Unknown command 'ask'"):
        await desk.ops.handle(
            session, "ask", {"task": 44, "steps": ["land"], "reason": "x"}
        )


# Its own Master


async def test_master_ask_send_and_status_reach_its_own_master(asking):
    session = await asking.live()

    asked = await asking.ops.handle(
        session, "master-ask", {"reason": "The landings table is odd."}
    )
    request = asked["request"]
    assert (
        request["kind"],
        request["task_id"],
        request["steps"],
        request["state"],
        asked["replaced"],
    ) == ("master", None, [], "open", None)
    again = await asking.ops.handle(
        session, "master-ask", {"task": asking.desk.done, "reason": "The first task's."}
    )
    assert (again["request"]["task_id"], again["replaced"]) == (
        asking.desk.done,
        request["id"],
    )
    status = await asking.ops.handle(session, "master-status", {})
    assert (status["master"], status["request"]["id"]) == (None, again["request"]["id"])

    await asking.desk.requests.approve(again["request"]["id"], by=ANN)
    asking.desk.masters.run(WEB)
    sent = await asking.ops.handle(session, "master-send", {"text": "Start with #1."})

    assert (
        sent["entry"]["recipient"] == f"your Master (request {again['request']['id']})"
    )
    assert asking.desk.masters.told == [
        (WEB, "From the acme/web coordinator:\n\nStart with #1.")
    ]
    status = await asking.ops.handle(session, "master-status", {})
    assert (
        status["master"]["live"],
        status["master"]["request_id"],
        status["request"],
    ) == (True, again["request"]["id"], None)


@pytest.mark.parametrize("op", ["master", "master-start", "master-approve"])
async def test_a_master_operation_other_than_ask_send_or_status_is_unknown(asking, op):
    session = await asking.live()

    with pytest.raises(InvalidRequest, match="Unknown command"):
        await asking.ops.handle(session, op, {})


@pytest.mark.parametrize("op", ["api", "approve", "decline"])
async def test_api_and_settling_stay_forbidden_while_the_master_ops_are_commands(
    asking, op
):
    session = await asking.live()

    assert not {"master-ask", "master-send", "master-status"} & FORBIDDEN.keys()
    with pytest.raises(Forbidden):
        await asking.ops.handle(
            session, op, {"method": "POST", "path": "/api/master/start"}
        )


async def test_without_masters_the_master_ops_are_unknown(desk):
    session = await desk.live(WEB)

    with pytest.raises(InvalidRequest, match="Unknown command 'master-status'"):
        await desk.ops.handle(session, "master-status", {})


async def test_master_from_a_session_that_isn_t_a_coordinator_s_is_refused(asking):
    await asking.live()

    with pytest.raises(NotCoordinator):
        await asking.ops.handle("a99", "master-ask", {"reason": "x"})
    assert await asking.desk.requests.open() == []


# Coordinators create tasks

GLOBEX = workspace_key("w2", "ann")
GLOBEX_API = project_key(5, "ann")
GLOBEX_API_SCOPE = ScopeProject(5, "api", "globex", "w2")
TASK = {"title": "Export as CSV", "description": "The owner asked for it."}


def with_globex(agents):
    """A second workspace, globex, whose one project is also called api (5): the organisation coordinator sees it,
    acme's coordinators don't."""
    places = agents.parts.places.places_by_key
    places[GLOBEX.scope] = Place(
        GLOBEX, "w2", "globex", None, (GLOBEX_API_SCOPE,), organisation_id="o1"
    )
    places[GLOBEX_API.scope] = Place(
        GLOBEX_API, "w2", "globex", "api", (GLOBEX_API_SCOPE,), organisation_id="o1"
    )
    places[ORG.scope] = dataclasses.replace(
        ORG_PLACE,
        projects=(*ORG_PLACE.projects, GLOBEX_API_SCOPE),
        workspaces=(*ORG_PLACE.workspaces, ScopeWorkspace("w2", "globex")),
    )
    agents.tasks.projects.add(5)


async def test_the_organisation_coordinator_creates_a_task_in_a_named_project_s_incoming_and_logs_it_with_the_task(
    agents,
):
    created = await agents.run("new", {"project": "acme/web", **TASK}, key=ORG)

    task_id = created["task_id"]
    assert agents.tasks.done == [
        (
            "new_task",
            3,
            "Export as CSV",
            "The owner asked for it.",
            "incoming",
            "The organisation coordinator",
        )
    ]
    assert agents.tasks.notes[task_id] == [
        ("coordinator", "Added by the organisation coordinator.")
    ]
    assert (created["column"], created["project"]) == ("Incoming", "acme/web")
    done = f'Created #{task_id} "Export as CSV" in Incoming of acme/web.'
    assert created["done"] == done
    assert await agents.actions(ORG) == [
        (done, task_id)
    ]  # task_id set: the web's Open links it
    assert created["entry"]["task_id"] == task_id


async def test_the_project_s_coordinator_wakes_with_a_message_naming_the_task(agents):
    created = await agents.run("new", {"project": "web", **TASK}, key=ORG)
    await agents.settled()

    said = f'Added #{created["task_id"]} "Export as CSV" in Incoming.'
    [got] = await agents.entries(WEB)
    assert (got.kind, got.author, got.text, got.task_id) == (
        EntryKind.MESSAGE,
        "Organisation coordinator",
        said,
        created["task_id"],
    )
    assert created["told"] == "Coordinator · acme/web"
    reasons = [r.text for r in await agents.parts.reasons.pending(WEB)]
    assert reasons[-1] == f"From the organisation coordinator:\n\n{said}"


async def test_a_workspace_s_coordinator_s_task_wakes_the_project_s_coordinator_marked_as_its(
    agents,
):
    created = await agents.run(
        "new", {"project": "api", "column": "ready", **TASK}, key=ACME
    )
    await agents.settled()

    assert agents.tasks.notes[created["task_id"]] == [
        ("coordinator", "Added by the acme coordinator.")
    ]
    reasons = [r.text for r in await agents.parts.reasons.pending(API)]
    assert (
        reasons[-1]
        == f'From the coordinator of acme:\n\nAdded #{created["task_id"]} "Export as CSV" in Ready.'
    )


async def test_a_project_s_coordinator_creates_in_its_own_project_named_or_not_and_tells_nobody(
    agents,
):
    unnamed = await agents.run("new", TASK)
    named = await agents.run("new", {"project": "acme/web", **TASK})
    by_id = await agents.run("new", {"project": "project:3", **TASK})

    assert [d[1] for d in agents.tasks.done] == [
        3,
        3,
        3,
    ]  # no key: each call makes a task
    assert agents.tasks.notes[unnamed["task_id"]] == [
        ("coordinator", "Added by the acme/web coordinator.")
    ]
    assert {unnamed["told"], named["told"], by_id["told"]} == {None}
    assert [e.kind for e in await agents.entries(WEB)] == [
        EntryKind.ACTION
    ] * 3  # no message to itself


async def test_a_repeated_create_with_the_same_key_makes_one_task(agents):
    first = await agents.run("new", {"key": "csv-export", **TASK})
    again = await agents.run("new", {"key": "csv-export", **TASK})
    other = await agents.run(
        "new", {"project": "acme/web", "key": "csv-export", **TASK}, key=ORG
    )

    assert (
        first["task_id"] == again["task_id"] != other["task_id"]
    )  # a key is one coordinator's
    assert [d[0] for d in agents.tasks.done] == ["new_task", "new_task"]


async def test_a_repeat_with_its_key_takes_no_slot_logs_nothing_and_wakes_no_one(
    agents,
):
    first = await agents.run("new", {"project": "api", "key": "csv", **TASK}, key=ORG)
    await agents.settled()
    entries = len(await agents.entries(ORG))
    woken = len(await agents.parts.reasons.pending(API))
    start = agents.now[0]
    for n in range(MAX_NEW_TASKS - 1):
        agents.now[0] = start + timedelta(minutes=n)
        await agents.run("new", {"project": "api", **TASK}, key=ORG)
    entries += MAX_NEW_TASKS - 1

    again = await agents.run("new", {"project": "api", "key": "csv", **TASK}, key=ORG)
    await agents.settled()

    assert again["task_id"] == first["task_id"] and again["entry"] is None
    assert again["done"].startswith(
        f'#{first["task_id"]} "Export as CSV" was created already with this key'
    )
    assert len(await agents.entries(ORG)) == entries
    assert len(await agents.parts.reasons.pending(API)) == woken + MAX_NEW_TASKS - 1
    assert (
        len(agents.tasks.done) == MAX_NEW_TASKS
    )  # the cap is full, and the repeat was still answered


async def test_a_key_that_made_a_task_in_another_project_is_refused(agents):
    await agents.run("new", {"project": "api", "key": "csv", **TASK}, key=ORG)

    with pytest.raises(InvalidRequest, match="in another project, not in acme/web"):
        await agents.run("new", {"project": "web", "key": "csv", **TASK}, key=ORG)
    assert len(agents.tasks.done) == 1


@pytest.mark.parametrize("key", ["", "   ", 7, "x" * 201])
async def test_a_key_that_isn_t_text_is_refused(agents, key):
    with pytest.raises(InvalidRequest, match="`key` is the call's idempotency key"):
        await agents.run("new", {"key": key, **TASK})
    assert agents.tasks.done == []


async def test_nobody_is_told_when_the_project_s_coordinator_is_off(agents):
    await agents.coordinators.configure(CoordinatorConfig(API, enabled=False), by="ann")

    created = await agents.run("new", {"project": "api", **TASK}, key=ORG)

    assert created["told"] is None
    assert (
        await agents.entries(API) == [] and await agents.parts.sessions.get(API) is None
    )


@pytest.mark.parametrize(
    ("key", "project"),
    [
        (WEB, "api"),
        (WEB, "acme/api"),
        (WEB, "project:4"),
        (ACME, "globex/api"),
        (ACME, "project:5"),
    ],
)
async def test_a_project_outside_the_coordinator_s_scope_is_refused(
    agents, key, project
):
    with_globex(agents)

    with pytest.raises(OutOfScope, match="outside your scope"):
        await agents.run("new", {"project": project, **TASK}, key=key)
    assert agents.tasks.done == [] and await agents.actions(key) == []


async def test_a_workspace_s_coordinator_names_its_own_project_where_another_workspace_s_has_the_same_name(
    agents,
):
    with_globex(agents)

    await agents.run("new", {"project": "api", **TASK}, key=ACME)

    assert agents.tasks.done[0][1] == 4


async def test_the_organisation_coordinator_creates_in_any_workspace_s_project_and_refuses_a_name_several_answer_to(
    agents,
):
    with_globex(agents)

    with pytest.raises(InvalidRequest) as refused:
        await agents.run("new", {"project": "api", **TASK}, key=ORG)
    assert (
        str(refused.value)
        == "Several projects answer to 'api': acme/api, globex/api. Name one as workspace/project."
    )
    await agents.run("new", {"project": "globex/api", **TASK}, key=ORG)
    await agents.run("new", {"project": "project:5", **TASK}, key=ORG)
    assert [d[1] for d in agents.tasks.done] == [5, 5]


@pytest.mark.parametrize("key", [ORG, ACME, WEB])
async def test_an_unknown_project_is_refused(agents, key):
    with pytest.raises(InvalidRequest, match="No project 'nowhere'"):
        await agents.run("new", {"project": "nowhere", **TASK}, key=key)
    with pytest.raises(InvalidRequest, match="No project 'project:99'"):
        await agents.run("new", {"project": "project:99", **TASK}, key=key)
    assert agents.tasks.done == []


@pytest.mark.parametrize("key", [ORG, ACME])
async def test_a_coordinator_over_several_projects_names_one(agents, key):
    with pytest.raises(InvalidRequest, match="Name the project"):
        await agents.run("new", TASK, key=key)


async def test_a_task_needs_a_title(agents):
    with pytest.raises(InvalidRequest, match="A task needs a title"):
        await agents.run("new", {"title": "  ", "description": "x"})
    assert agents.tasks.done == []


@pytest.mark.parametrize("column", ["in_progress", "review", "done"])
async def test_a_column_that_builds_or_later_is_refused_and_nothing_is_made_or_logged(
    agents, column
):
    with pytest.raises(ActionRefused, match="Incoming, Scoping or Ready"):
        await agents.run("new", {"project": "api", "column": column, **TASK}, key=ORG)
    assert await agents.actions(ORG) == [] and await agents.entries(API) == []


async def test_scoping_is_named_like_any_allowed_column(agents):
    created = await agents.run("new", {"column": "Scoping", **TASK})

    assert created["column"] == "Scoping" and agents.tasks.done[0][4] == "scoping"


async def test_a_coordinator_creates_at_most_twenty_tasks_in_a_rolling_hour(agents):
    start = agents.now[0]
    for n in range(MAX_NEW_TASKS):
        agents.now[0] = start + timedelta(minutes=n)
        await agents.run("new", {"project": "api", **TASK}, key=ORG)

    agents.now[0] = start + timedelta(minutes=30)
    with pytest.raises(InvalidRequest) as refused:
        await agents.run("new", {"project": "api", **TASK}, key=ORG)
    assert str(refused.value) == (
        "You created 20 tasks in the last hour, the most a coordinator creates in an hour: the next one can be made at "
        "10:00 UTC, in 30 minutes."
    )
    assert len(agents.tasks.done) == MAX_NEW_TASKS

    # Another coordinator has a cap of its own.
    await agents.run("new", TASK)
    # An hour after the first, its slot is free again.
    agents.now[0] = start + timedelta(hours=1)
    await agents.run("new", {"project": "api", **TASK}, key=ORG)
    assert len(agents.tasks.done) == MAX_NEW_TASKS + 2


async def test_a_refused_task_takes_no_slot_of_the_cap(agents):
    for _ in range(MAX_NEW_TASKS):
        with pytest.raises(ActionRefused):
            await agents.run("new", {"column": "review", **TASK})

    await agents.run("new", TASK)
    assert len(agents.tasks.done) == 1


async def test_a_task_made_answers_with_its_number_though_its_chat_entry_fails(
    agents, monkeypatch
):
    """Review round 1: once the task exists, the op never fails, or the coordinator would make it again."""
    await agents.live(ORG)

    async def broken(entry):
        raise OSError("database is locked")

    monkeypatch.setattr(agents.log, "add", broken)
    created = await agents.run("new", {"project": "api", **TASK}, key=ORG)

    assert (
        created["task_id"] in agents.tasks.tasks
        and created["entry"] is None
        and created["told"] is None
    )
    assert (
        created["done"]
        == f'Created #{created["task_id"]} "Export as CSV" in Incoming of acme/api.'
    )


async def test_a_task_made_answers_with_its_number_though_its_project_is_gone_before_the_notice(
    agents, monkeypatch
):
    places = agents.parts.places
    found = places.place

    async def gone_after_creation(key):
        if key == API and agents.tasks.done:
            raise LookupError(key)
        return await found(key)

    monkeypatch.setattr(places, "place", gone_after_creation)
    created = await agents.run("new", {"project": "api", **TASK}, key=ORG)

    assert created["task_id"] in agents.tasks.tasks and created["told"] is None
    assert [task for _, task in await agents.actions(ORG)] == [created["task_id"]]


async def test_a_task_made_answers_with_its_number_though_the_notice_fails(
    agents, monkeypatch
):
    async def broken(*args, **kwargs):
        raise RuntimeError("the reasons store is down")

    monkeypatch.setattr(agents.conversations, "notify", broken)
    created = await agents.run("new", {"project": "api", **TASK}, key=ORG)

    assert created["task_id"] in agents.tasks.tasks and created["told"] is None


@pytest.mark.parametrize("project", ["²", "project:٣", "3²"])
async def test_a_project_named_by_digits_other_than_0_to_9_is_unknown(agents, project):
    with pytest.raises(InvalidRequest, match="No project"):
        await agents.run("new", {"project": project, **TASK}, key=ORG)


# Threads: a thread's agent session acts as its coordinator, on the thread's projects, logged in the thread.


class ThreadDesk:
    def __init__(self, *configs) -> None:
        from naas_abi_core.services.work.coordinators.domain.threads_test import Setup

        self.setup = Setup(*configs)
        self.coordinators, self.threads, self.routing = self.setup.routed()
        board_tasks = [
            *TASKS,
            {
                "id": 47,
                "project_id": 5,
                "title": "Docs'",
                "stage": "Ready",
                "owner_id": "ann",
            },
        ]
        self.board = InMemoryCoordinatorBoard(board_tasks, SESSIONS, WAITS, ARCHIVED)
        self.ops = CoordinatorOps(
            self.coordinators,
            self.threads._conversations,
            self.setup.places,
            self.board,
            tasks=self.setup.tasks,
            routing=self.routing,
            threads=self.threads,
        )

    async def start(self) -> "ThreadDesk":
        await self.routing.start()
        return self

    async def close(self) -> None:
        await self.routing.close()
        await self.coordinators.close()

    async def opened(self, key=WEB, **given):
        from naas_abi_core.services.work.coordinators.domain.models import Opener

        thread = await self.threads.open(
            key,
            given.pop("title", "Fix the CI"),
            "Find why.",
            Opener("Ada", "ann"),
            **given,
        )
        await self.coordinators.settled()
        session = await self.setup.sessions.get(key, thread.id)
        return thread, session.session_id

    def log(self, key=WEB, thread=None):
        return [
            e for e in self.setup.log.entries if e.key == key and e.thread_id == thread
        ]


@pytest.fixture
async def thread_desk():
    desk = await ThreadDesk().start()
    yield desk
    await desk.close()


async def test_a_thread_s_reply_lands_in_its_log_alone(thread_desk):
    thread, session = await thread_desk.opened(tasks=[44])

    answer = await thread_desk.ops.handle(
        session, "reply", {"text": "Found it: a flaky test.", "task": 44}
    )

    assert answer["entry"]["thread_id"] == thread.id
    assert [e.text for e in thread_desk.log(thread=thread.id)] == [
        "Find why.",
        "Found it: a flaky test.",
    ]
    assert all(
        e.kind is EntryKind.THREAD for e in thread_desk.log()
    )  # the main chat has its opening alone
    logged = await thread_desk.ops.handle(session, "log", {})
    assert [e["text"] for e in logged["entries"]] == [
        "Find why.",
        "Found it: a flaky test.",
    ]


async def test_a_thread_reads_its_coordinator_s_scope_and_acts_on_its_own_projects_alone():
    desk = await ThreadDesk(CoordinatorConfig(ACME, enabled=True)).start()
    thread, session = await desk.opened(ACME, projects=[3])

    status = await desk.ops.handle(session, "status", {})
    assert status["scope"]["label"] == "Coordinator · acme"
    assert {t["id"] for t in status["tasks"]} == {
        44,
        45,
        46,
    }  # its coordinator's whole scope, read
    assert (
        status["thread"]["id"],
        [p["name"] for p in status["thread"]["projects"]],
    ) == (thread.id, ["web"])
    assert (await desk.ops.handle(session, "show", {"task": 46}))["task"]["task"][
        "id"
    ] == 46  # api's, read
    with pytest.raises(OutOfScope, match="outside your scope"):
        await desk.ops.handle(session, "note", {"task": 46, "text": "Api's, not mine."})
    with pytest.raises(OutOfScope):
        await desk.ops.handle(
            session, "new", {"project": "acme/api", "title": "Api thing"}
        )

    done = await desk.ops.handle(session, "note", {"task": 44, "text": "Looked at it."})

    assert done["entry"]["thread_id"] == thread.id
    assert [e.kind for e in desk.log(ACME, thread.id)][-1] is EntryKind.ACTION
    assert not any(e.kind is EntryKind.ACTION for e in desk.log(ACME))
    await desk.close()


async def test_a_thread_follows_unfollows_and_wraps_up_through_its_ops():
    desk = await ThreadDesk(CoordinatorConfig(ACME, enabled=True)).start()
    _thread, session = await desk.opened(ACME, tasks=[44])

    followed = await desk.ops.handle(session, "follow", {"task": 46})
    assert (
        followed["thread"]["tasks"],
        [p["name"] for p in followed["thread"]["projects"]],
    ) == ([44, 46], ["web", "api"])
    assert "joins this thread's projects" in followed["entry"]["text"]
    assert (await desk.ops.handle(session, "follow", {"task": 46}))["entry"] is None
    await desk.ops.handle(
        session, "note", {"task": 46, "text": "Mine now."}
    )  # api joined: it acts there
    assert (await desk.ops.handle(session, "unfollow", {"task": 44}))["thread"][
        "tasks"
    ] == [46]

    wrapped = await desk.ops.handle(
        session, "wrap-up", {"summary": "Done: both landed."}
    )

    assert wrapped["thread"]["status"] == "wrapped_up"
    assert wrapped["entry"]["thread"]["event"] == "wrapped_up"
    with pytest.raises(NotCoordinator):  # its agent stopped: its session is no one's
        await desk.ops.handle(session, "status", {})
    await desk.close()


async def test_a_thread_is_refused_what_threads_never_do_saying_why(thread_desk):
    _, session = await thread_desk.opened()

    for op, said in (
        ("thread-open", "no threads inside threads"),
        ("proposals", "Proposals stay"),
        ("drop", "Proposals stay"),
    ):
        with pytest.raises(OutOfScope, match=said):
            await thread_desk.ops.handle(session, op, {"task": 44})
    for op in (
        "master-ask",
        "master-send",
        "master-status",
    ):  # its coordinator's Master is the main chat's
        with pytest.raises(OutOfScope, match="doesn't ask for a Master or talk to one"):
            await thread_desk.ops.handle(session, op, {"reason": "Why.", "text": "Hi."})
    with pytest.raises(InvalidRequest, match="follow, unfollow or wrap-up"):
        await thread_desk.ops.handle(session, "nope", {})


async def test_the_main_session_doesn_t_run_the_thread_ops(thread_desk):
    await woken(thread_desk.coordinators, key=WEB)
    main = await thread_desk.setup.sessions.get(WEB)

    for op, tool in (
        ("follow", "coordinator_follow"),
        ("unfollow", "coordinator_unfollow"),
        ("wrap-up", "coordinator_wrap_up"),
    ):
        with pytest.raises(OutOfScope, match=f"Only a thread's agent calls `{tool}`"):
            await thread_desk.ops.handle(main.session_id, op, {"task": 44})
    with pytest.raises(InvalidRequest, match="A thread needs a title"):
        await thread_desk.ops.handle(main.session_id, "thread-open", {})


# Threads take their tasks' waits


async def test_a_thread_escalates_the_wait_it_holds_to_the_owner(thread_desk):
    thread, session = await thread_desk.opened(tasks=[44])
    thread_desk.setup.now = AT_THREADS + timedelta(minutes=2)
    wait = Wait(
        "agent:a7",
        WaitKind.BLOCKED,
        44,
        3,
        "w1",
        AT_THREADS + timedelta(minutes=1),
        "a7",
        person="ann",
        task_owner="ann",
    )
    assert thread_desk.routing.route(wait).holder.thread == thread.id
    await thread_desk.routing.settled()

    with pytest.raises(
        OutOfScope, match="outside your scope"
    ):  # a task of another project: not the thread's to act on
        await thread_desk.ops.handle(session, "escalate", {"task": 45, "why": "Api's."})
    answer = await thread_desk.ops.handle(
        session, "escalate", {"task": 44, "why": "It needs your key."}
    )

    assert answer == {"to": "your person", "waits": 1}
    route = thread_desk.routing.route(wait)
    assert (route.on.value, route.escalated_by, route.why) == (
        "you",
        'Thread 1 "Fix the CI"',
        "It needs your key.",
    )
    assert [e.kind for e in thread_desk.log(thread=thread.id)][
        -1
    ] is EntryKind.ESCALATION


async def test_a_coordinator_s_status_names_the_thread_that_follows_each_task(
    thread_desk,
):
    await thread_desk.opened(tasks=[44])
    await woken(thread_desk.coordinators, key=WEB)
    main = await thread_desk.setup.sessions.get(WEB)

    status = await thread_desk.ops.handle(main.session_id, "status", {})

    threads = {t["id"]: t["thread"] for t in status["tasks"]}
    assert threads[44] == {"id": 1, "title": "Fix the CI"} and threads[46] is None


async def test_a_thread_can_t_unfollow_a_task_it_holds_a_wait_on(thread_desk):
    from naas_abi_core.services.work.coordinators.domain.threads import ThreadRefused

    _thread, session = await thread_desk.opened(tasks=[44])
    thread_desk.setup.now = AT_THREADS + timedelta(minutes=2)
    thread_desk.routing.route(
        Wait(
            "agent:a7",
            WaitKind.BLOCKED,
            44,
            3,
            "w1",
            AT_THREADS + timedelta(minutes=1),
            "a7",
            person="ann",
            task_owner="ann",
        )
    )
    await thread_desk.routing.settled()

    with pytest.raises(ThreadRefused, match="holds 1 wait on #44"):
        await thread_desk.ops.handle(session, "unfollow", {"task": 44})


# Coordinators open threads and link tasks

ORG_ON = CoordinatorConfig(ORG, enabled=True)
ACME_ON = CoordinatorConfig(ACME, enabled=True)


async def main_session(desk, key=WEB):
    await woken(desk.coordinators, key=key)
    main = await desk.setup.sessions.get(key)
    return main.session_id


def opening(**given):
    return {
        "title": "Unstick #44",
        "text": "Its builder waits on a prompt: I'd answer it.",
        **given,
    }


async def test_thread_open_opens_one_following_its_task_and_its_agent_starts_on_the_opening(
    thread_desk,
):
    session = await main_session(thread_desk)

    answer = await thread_desk.ops.handle(session, "thread-open", opening(tasks=[44]))
    await thread_desk.coordinators.settled()

    thread = answer["thread"]
    assert (
        thread["title"],
        thread["tasks"],
        [p["name"] for p in thread["projects"]],
    ) == ("Unstick #44", [44], ["web"])
    assert thread["opened_by"] == {
        "name": "The acme/web coordinator",
        "principal_id": None,
        "coordinator": True,
    }
    agent = await thread_desk.setup.sessions.get(WEB, thread["id"])
    assert agent is not None and agent.thread_id == thread["id"]
    [card] = [e for e in thread_desk.log() if e.kind is EntryKind.THREAD]
    assert (
        card.text
        == f'The acme/web coordinator opened thread {thread["id"]} "Unstick #44" on acme/web.'
    )
    assert card.thread.by_you is False  # news to me: unread
    assert [e.text for e in thread_desk.log(thread=thread["id"])] == [
        "Its builder waits on a prompt: I'd answer it."
    ]


async def test_thread_open_names_projects_as_new_does_and_refuses_one_outside_its_scope():
    desk = ThreadDesk(ACME_ON)
    session = await main_session(desk, ACME)

    answer = await desk.ops.handle(
        session, "thread-open", opening(projects=["api", "acme/web"])
    )

    assert [p["name"] for p in answer["thread"]["projects"]] == ["api", "web"]
    with pytest.raises(OutOfScope, match="you open threads on acme/api, acme/web"):
        await desk.ops.handle(session, "thread-open", opening(projects=["globex/docs"]))
    with pytest.raises(OutOfScope, match="outside your scope"):
        await desk.ops.handle(session, "thread-open", opening(tasks=[47]))
    with pytest.raises(InvalidRequest, match="Name the thread's projects or tasks"):
        await desk.ops.handle(session, "thread-open", opening())
    await desk.coordinators.close()


async def test_thread_open_passes_the_cap_and_a_task_followed_elsewhere_on_as_they_are(
    thread_desk,
):
    from naas_abi_core.services.work.coordinators.domain.threads import ThreadRefused

    session = await main_session(thread_desk)
    first = await thread_desk.ops.handle(session, "thread-open", opening(tasks=[44]))

    with pytest.raises(
        ThreadRefused,
        match=f'#44 is followed by thread {first["thread"]["id"]} "Unstick #44"',
    ):
        await thread_desk.ops.handle(
            session, "thread-open", opening(title="Again", tasks=[44])
        )
    settings = await thread_desk.coordinators.settings()
    await thread_desk.coordinators.configure_settings(
        dataclasses.replace(settings, max_open_threads=1)
    )
    with pytest.raises(ThreadRefused, match="has 1 open threads"):
        await thread_desk.ops.handle(
            session, "thread-open", opening(title="Another", tasks=[45])
        )


async def test_threads_lists_the_open_ones_first_then_the_ended_with_their_summaries():
    desk = ThreadDesk(ACME_ON)
    session = await main_session(desk, ACME)
    done = (
        await desk.ops.handle(
            session, "thread-open", opening(title="Done one", tasks=[44])
        )
    )["thread"]
    await desk.coordinators.settled()
    agent = await desk.setup.sessions.get(ACME, done["id"])
    await desk.ops.handle(agent.session_id, "wrap-up", {"summary": "Task 44 landed."})
    still = (
        await desk.ops.handle(
            session, "thread-open", opening(title="Still open", tasks=[46])
        )
    )["thread"]

    listed = await desk.ops.handle(session, "threads", {})

    assert [
        (t["id"], t["status"], t["tasks"], t["summary"]) for t in listed["threads"]
    ] == [
        (still["id"], "open", [46], ""),
        (done["id"], "wrapped_up", [44], "Task 44 landed."),
    ]
    assert listed["older"] == 0
    await desk.coordinators.close()


async def test_a_thread_lists_its_siblings_and_reads_their_logs_but_opens_none(
    thread_desk,
):
    session = await main_session(thread_desk)
    first = (await thread_desk.ops.handle(session, "thread-open", opening(tasks=[44])))[
        "thread"
    ]
    second = (
        await thread_desk.ops.handle(
            session, "thread-open", opening(title="Other", tasks=[45])
        )
    )["thread"]
    await thread_desk.coordinators.settled()
    agent = await thread_desk.setup.sessions.get(WEB, second["id"])

    siblings = await thread_desk.ops.handle(agent.session_id, "threads", {})
    assert [t["id"] for t in siblings["threads"]] == [first["id"]]
    read = await thread_desk.ops.handle(
        agent.session_id, "thread", {"thread": first["id"]}
    )
    assert [e["text"] for e in read["entries"]] == [
        "Its builder waits on a prompt: I'd answer it."
    ]
    with pytest.raises(OutOfScope, match="no threads inside threads"):
        await thread_desk.ops.handle(
            agent.session_id, "thread-open", opening(tasks=[46])
        )


async def test_thread_n_reads_one_of_its_threads_logs_and_no_other_coordinator_s(
    thread_desk,
):
    from naas_abi_core.services.work.coordinators.domain.models import (
        CoordinatorNotFound,
    )

    session = await main_session(thread_desk)
    opened = (
        await thread_desk.ops.handle(session, "thread-open", opening(tasks=[44]))
    )["thread"]

    read = await thread_desk.ops.handle(
        session, "thread", {"thread": opened["id"], "limit": 5}
    )

    assert read["thread"]["id"] == opened["id"]
    assert [e["text"] for e in read["entries"]] == [
        "Its builder waits on a prompt: I'd answer it."
    ]
    with pytest.raises(CoordinatorNotFound):
        await thread_desk.ops.handle(session, "thread", {"thread": 999})
    with pytest.raises(InvalidRequest, match="thread takes a thread's number"):
        await thread_desk.ops.handle(session, "thread", {})


async def test_the_organisation_s_thread_links_tasks_of_its_projects_and_notes_who_linked_them():
    desk = ThreadDesk(ORG_ON)
    thread, session = await desk.opened(ORG, tasks=[46, 47])

    done = await desk.ops.handle(
        session, "after", {"task": 47, "others": [46], "lands": True}
    )

    assert done["done"] == "Linked #47 to land after #46 (acme/api)."
    assert desk.setup.tasks.links == {47: {46: True}}
    assert desk.setup.tasks.notes[47][-1] == (
        "work",
        "The organisation coordinator linked #47 to land after #46.",
    )
    assert [e.text for e in desk.log(ORG, thread.id)][-1] == done["done"]
    removed = await desk.ops.handle(
        session, "after", {"task": 47, "others": [46, 44], "drop": True}
    )
    assert (
        removed["done"]
        == "Removed the links that had #47 come after #46 (acme/api). It didn't come after #44 (acme/web)."
    )
    with pytest.raises(InvalidRequest, match="no link to remove"):
        await desk.ops.handle(
            session, "after", {"task": 47, "others": [46], "drop": True}
        )
    await desk.coordinators.close()


async def test_after_logs_only_the_links_it_changed():
    desk = ThreadDesk(ORG_ON)
    thread, session = await desk.opened(ORG, tasks=[46, 47])
    await desk.ops.handle(session, "after", {"task": 47, "others": [46]})
    logged = [e.text for e in desk.log(ORG, thread.id)]
    notes = list(desk.setup.tasks.notes[47])

    with pytest.raises(
        InvalidRequest,
        match=r"^#47 already starts after #46 \(acme/api\): nothing changed\.$",
    ):
        await desk.ops.handle(session, "after", {"task": 47, "others": [46]})
    assert [e.text for e in desk.log(ORG, thread.id)] == logged  # nothing logged again
    assert desk.setup.tasks.notes[47] == notes
    done = await desk.ops.handle(session, "after", {"task": 47, "others": [46, 44]})
    assert (
        done["done"]
        == "Linked #47 to start after #44 (acme/web). It already starts after #46 (acme/api)."
    )
    changed = await desk.ops.handle(
        session, "after", {"task": 47, "others": [46], "lands": True}
    )
    assert (
        changed["done"] == "Linked #47 to land after #46 (acme/api)."
    )  # the other kind: a change
    await desk.coordinators.close()


async def test_after_is_refused_on_a_task_outside_the_asker_s_scope():
    desk = ThreadDesk(ORG_ON, CoordinatorConfig(WEB, enabled=True))
    _, session = await desk.opened(ORG, tasks=[46])

    # The thread acts on api alone: task 44 (web) waits on nothing it may link, though the organisation coordinator reads it.
    with pytest.raises(OutOfScope, match="outside your scope"):
        await desk.ops.handle(session, "after", {"task": 44, "others": [46]})
    await desk.ops.handle(
        session, "after", {"task": 46, "others": [44]}
    )  # Task 44 is read: it may come after it
    project_session = await main_session(desk)
    with pytest.raises(OutOfScope):  # web's coordinator reads its own project alone
        await desk.ops.handle(project_session, "after", {"task": 44, "others": [46]})
    with pytest.raises(InvalidRequest, match="`drop` removes links"):
        await desk.ops.handle(
            session, "after", {"task": 46, "others": [44], "drop": True, "lands": True}
        )
    await desk.coordinators.close()


async def test_a_refused_link_says_what_was_linked_before_it(thread_desk):
    session = await main_session(thread_desk)

    with pytest.raises(
        InvalidRequest,
        match=r"Linked #44 to start after #45 \(acme/web\)\. Then: .*can't come after itself",
    ):
        await thread_desk.ops.handle(session, "after", {"task": 44, "others": [45, 44]})


async def test_the_organisation_s_thread_creates_a_task_in_each_workspace_s_project_already_linked():
    desk = ThreadDesk(ORG_ON)
    thread, session = await desk.opened(ORG, projects=[3, 5])

    api = await desk.ops.handle(
        session,
        "new",
        {"project": "globex/docs", "title": "The API", "description": "x"},
    )
    client = await desk.ops.handle(
        session,
        "new",
        {
            "project": "acme/web",
            "title": "Its client",
            "description": "x",
            "after": [api["task_id"]],
            "lands": True,
        },
    )

    assert client["done"].endswith(f"It lands after #{api['task_id']} (globex/docs).")
    assert desk.setup.tasks.links == {client["task_id"]: {api["task_id"]: True}}
    assert [e.text for e in desk.log(ORG, thread.id)][-1] == client["done"]
    await desk.coordinators.close()


async def test_new_after_a_task_it_can_t_link_makes_no_task():
    desk = ThreadDesk(ORG_ON)
    _, session = await desk.opened(ORG, projects=[3])
    desk.setup.tasks.tasks[48] = dataclasses.replace(
        desk.setup.tasks.tasks[44], id=48, parent_id=44
    )
    desk.setup.tasks.tasks[49] = dataclasses.replace(
        desk.setup.tasks.tasks[44], id=49, archived=True
    )

    for after, said in (
        ([48], "subtask of #44"),
        ([49], "archived"),
        ([999], "No task #999"),
        ([], "`after` takes"),
    ):
        with pytest.raises(InvalidRequest, match=said):
            await desk.ops.handle(
                session,
                "new",
                {"project": "acme/web", "title": "T", "after": after or "x"},
            )
    with pytest.raises(InvalidRequest, match="`lands` goes with `after`"):
        await desk.ops.handle(
            session, "new", {"project": "acme/web", "title": "T", "lands": True}
        )
    assert not any(act[0] == "new_task" for act in desk.setup.tasks.done)
    await desk.coordinators.close()


async def test_a_link_refused_once_the_task_is_made_is_said_and_the_task_kept():
    desk = ThreadDesk(ORG_ON)
    _, session = await desk.opened(ORG, projects=[3])
    desk.setup.tasks.refuse["link"] = "#44 comes after 10 tasks already."

    made = await desk.ops.handle(
        session, "new", {"project": "acme/web", "title": "T", "after": [44]}
    )

    assert made["done"].endswith(
        "Not linked: #44 (acme/web): #44 comes after 10 tasks already."
    )
    assert made["task_id"] in desk.setup.tasks.tasks
    await desk.coordinators.close()


async def test_a_thread_asks_me_and_its_request_and_outcome_stay_in_the_thread():
    from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_requests import (
        InMemoryCoordinatorRequests,
    )
    from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_request_tasks import (
        InMemoryRequestTasks,
    )
    from naas_abi_core.services.work.coordinators.domain.requests import Requests

    desk = ThreadDesk()
    tasks = InMemoryRequestTasks()
    task_id = tasks.add(3, "done", owner_id="ann")
    requests = Requests(
        InMemoryCoordinatorRequests(),
        desk.coordinators,
        desk.threads._conversations,
        desk.setup.places,
        tasks,
    )
    desk.ops._requests = requests
    thread, session = await desk.opened(WEB, tasks=[44])

    asked = await desk.ops.handle(
        session,
        "ask",
        {"task": task_id, "steps": ["land"], "reason": "Both are reviewed."},
    )
    assert asked["request"]["thread_id"] == thread.id
    assert [e.kind for e in desk.log(thread=thread.id)][-1] is EntryKind.REQUEST
    assert not any(e.kind is EntryKind.REQUEST for e in desk.log())

    await requests.decline(asked["request"]["id"], "Wait for the API.", by=ANN)
    await requests.settled()

    assert [r.text for r in await desk.setup.reasons.pending(WEB, thread.id)] == [
        f"Your person declined your request {asked['request']['id']} on #{task_id} (land it): Wait for the API."
    ]
    await requests.close()
    await desk.coordinators.close()


# Secrets: coordinators use them through `secret.*`, never `coordinator_*`, and never write a value


@pytest.mark.parametrize("op", ["secret", "secrets"])
async def test_coordinator_secret_is_refused_naming_the_secret_ops(agents, op):
    session = await agents.live(WEB)

    with pytest.raises(Forbidden) as refused:
        await agents.ops.handle(session, op, {"name": "TOKEN", "value": "x"})

    assert str(refused.value) == (
        "Coordinators use secrets through `secret.list` and `secret.run`, and never create, change or "
        "delete one."
    )


def guarded(agents):
    agents.secrets = seeded()
    agents.ops = CoordinatorOps(
        agents.coordinators,
        agents.conversations,
        agents.parts.places,
        agents.board,
        tasks=agents.tasks,
        routing=agents.routing,
        waits=lambda: agents.waits,
        clock=lambda: agents.now[0],
        secrets=agents.secrets,
    )
    return agents


LEAK = "deploy_token_value"
WRITES = [
    ("answer", {"task": 44, "request": "r1", "answer": f"Use {LEAK}"}, "answer"),
    ("reply", {"text": f"Deploying with {LEAK}."}, "reply"),
    ("tell", {"task": 44, "text": f"Use {LEAK}"}, "message"),
    ("note", {"task": 44, "text": f"Token: {LEAK}"}, "note"),
    ("new", {"title": "Rotate", "description": f"Old one is {LEAK}"}, "task"),
    ("add-subtask", {"task": 44, "title": LEAK}, "subtask"),
    ("escalate", {"task": 44, "why": f"{LEAK} expired"}, "reason"),
    ("ask", {"task": 44, "steps": ["land"], "reason": f"Needs {LEAK}"}, "request"),
    ("file", {"proposal": 1, "reason": LEAK}, "reason"),
    ("fold", {"proposal": 1, "task": 44, "reason": LEAK}, "reason"),
    ("subtask", {"proposal": 1, "parent": 44, "reason": LEAK}, "reason"),
    ("drop", {"proposal": 1, "reason": LEAK}, "reason"),
    ("master-ask", {"reason": f"Read {LEAK}"}, "request"),  # its own Master
    ("master-send", {"text": f"Use {LEAK}"}, "message"),
]


@pytest.mark.parametrize("op, args, what", WRITES)
async def test_a_project_s_coordinator_s_write_holding_a_value_is_refused_and_nothing_is_written(
    agents, op, args, what
):
    guarded(agents)

    with pytest.raises(InvalidRequest) as refused:
        await agents.run(op, args)

    assert (
        str(refused.value)
        == f"That {what} holds the value of DEPLOY_TOKEN: refer to it by name."
    )
    assert LEAK not in str(refused.value)
    assert agents.tasks.done == [] and agents.tasks.notes == {}
    assert await agents.entries(WEB) == []


async def test_a_workspace_s_message_holding_a_value_of_one_of_its_projects_is_refused(
    agents,
):
    guarded(agents)

    with pytest.raises(
        InvalidRequest,
        match="^That message holds the value of API_ONLY: refer to it by name.$",
    ):
        await agents.run("send", {"project": "api", "text": "api_only_value"}, key=ACME)
    assert await agents.entries(ACME) == [] and await agents.entries(API) == []


async def test_the_organisation_s_writes_are_checked_against_every_secret(agents):
    guarded(agents)

    with pytest.raises(InvalidRequest, match="GLOBEX_KEY"):
        await agents.run("reply", {"text": "globex_key_value"}, key=ORG)
    assert await agents.entries(ORG) == []


async def test_a_write_without_a_value_goes_through_and_a_value_outside_the_scope_is_not_its_to_guard(
    agents,
):
    guarded(agents)

    await agents.run("reply", {"text": "Deploying with DEPLOY_TOKEN, by name."})
    await agents.run(
        "reply", {"text": "api_only_value"}
    )  # api's own: web's coordinator never gets it

    assert [e.text for e in await agents.entries(WEB)] == [
        "Deploying with DEPLOY_TOKEN, by name.",
        "api_only_value",
    ]


# The leak guard on threads' writes: a thread's agent session is checked against its coordinator's whole scope


async def guarded_threads():
    desk = await ThreadDesk(CoordinatorConfig(ACME, enabled=True)).start()
    desk.ops = CoordinatorOps(
        desk.coordinators,
        desk.threads._conversations,
        desk.setup.places,
        desk.board,
        tasks=desk.setup.tasks,
        routing=desk.routing,
        threads=desk.threads,
        secrets=seeded(),
    )
    return desk


@pytest.mark.parametrize(
    "op, args, what",
    [
        ("reply", {"text": f"It is {LEAK}"}, "reply"),
        ("escalate", {"task": 44, "why": f"Needs {LEAK}"}, "reason"),
        ("ask", {"task": 44, "steps": ["land"], "reason": f"Needs {LEAK}"}, "request"),
        ("wrap-up", {"summary": f"Deployed with {LEAK}"}, "summary"),
        (
            "new",
            {
                "project": "web",
                "title": "Its client",
                "description": LEAK,
                "after": [46],
            },
            "task",
        ),
        ("note", {"task": 44, "text": LEAK}, "note"),
    ],
)
async def test_a_thread_s_write_holding_a_value_is_refused_and_nothing_is_written(
    op, args, what
):
    desk = await guarded_threads()
    try:
        thread, session = await desk.opened(ACME, tasks=[44])
        before = [e.id for e in desk.setup.log.entries]

        with pytest.raises(
            InvalidRequest,
            match=f"^That {what} holds the value of DEPLOY_TOKEN: refer to it by name.$",
        ):
            await desk.ops.handle(session, op, args)

        assert [e.id for e in desk.setup.log.entries] == before
        assert (await desk.threads.get(thread.id)).is_open
    finally:
        await desk.close()


async def test_thread_open_holding_a_value_is_refused_and_no_thread_opens():
    desk = await guarded_threads()
    try:
        await woken(desk.coordinators, key=ACME)
        main = await desk.setup.sessions.get(ACME)
        for title, text in (("Deploy", f"Use {LEAK}"), (f"Deploy {LEAK}", "Go.")):
            with pytest.raises(
                InvalidRequest, match="^That thread holds the value of DEPLOY_TOKEN"
            ):
                await desk.ops.handle(
                    main.session_id,
                    "thread-open",
                    {"title": title, "text": text, "tasks": [44]},
                )
        assert await desk.setup.sessions.get(ACME, 1) is None
    finally:
        await desk.close()
