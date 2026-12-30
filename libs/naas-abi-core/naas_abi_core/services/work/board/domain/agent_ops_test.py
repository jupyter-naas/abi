import base64
import dataclasses
import hashlib
import itertools
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_column_sessions import (
    InMemoryColumnSessions,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_landing_status import (
    InMemoryLandingStatus,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_landings import (
    InMemoryLandings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_project_secrets import (
    InMemoryProjectSecrets,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_target_rules import (
    InMemoryTargetRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_file_repository import (
    InMemoryTaskFileRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_note_repository import (
    InMemoryTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_secrets import (
    InMemoryTaskSecrets,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.board.domain.agent_ops import MAX_CHUNK, AgentTaskOps
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import (
    AfterKind,
    AgentLink,
    AgentSecret,
    By,
    Column,
    ColumnAgent,
    Edge,
    FiledAtOnce,
    FileUpload,
    InvalidTask,
    SubtaskDraft,
    TaskNotFound,
    Workflow,
)
from naas_abi_core.services.work.board.domain.plan import parse_plan
from naas_abi_core.services.work.board.domain.uploads import AgentUploads

pytestmark = pytest.mark.anyio


class Projects:
    async def ids(self):
        return [1, 2, 5]

    async def exists(self, project_id):
        return True

    async def is_git(self, project_id):
        return project_id != 2


def ticking():
    """A clock a second further on at each look: no two changes happen at the same instant."""
    seconds = itertools.count()
    return lambda: (
        datetime(2026, 10, 13, 9, 0, tzinfo=UTC) + timedelta(seconds=next(seconds))
    )


@pytest.fixture
def landings():
    return InMemoryLandings(tasks={1})


@pytest.fixture
def files():
    return InMemoryTaskFileRepository()


@pytest.fixture
async def setup(landings, files):
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=ticking(),
        files=files,
    )
    task = await board.create(
        1, "Fix login", description="Old", links=["https://x.y/1"]
    )
    await board.link_agent(task.id, AgentLink("box:w6:p1"))
    return board, AgentTaskOps(board, landings), task


async def test_show_tells_the_agent_about_its_task(setup):
    _, ops, task = setup

    reply = await ops.handle("box:w6:p1", "show", {})

    assert reply == {
        "id": task.id,
        "title": "Fix login",
        "stage": "scoping",
        "workflow": {"id": 1, "name": "Standard"},
        "workflow_fixed": None,
        "description": "Old",
        "summary": "",
        "summary_by": None,
        "summary_at": None,
        "links": ["https://x.y/1"],
        "notes": [],
        "files": [],
        "label": "Scoping",
        "approved": False,
        "moves": ["ready"],
        "edges": [
            {
                "to": "ready",
                "label": "Ready",
                "by": "agents",
                "note": False,
                "approves": False,
                "limit": None,
                "backward": False,
            }
        ],
        "held": None,
        "parent": None,
        "from_task": None,
        "after": [],
        "subtasks": [],
        "agents": [],
        "branch": None,
        "landing": None,
        "pull_request": None,
        "target": None,
        "base": None,
        "base_remote": None,
        "family_branch": None,
        "family_lands_on": None,
        "new_branch": False,
        "new_from": None,
        "made_from": None,
        "default_branch": None,  # no default set: the remote's
        "lands": True,
        "landed": False,
        "ballot": None,
    }


async def test_show_says_where_the_task_lands_and_no_command_changes_it(setup):
    board, ops, task = setup
    await board.choose_target(task.id, "origin/release")
    await board.record_base(task.id, "release")
    await board.choose_landing(task.id, False)

    reply = await ops.handle("box:w6:p1", "show", {})

    assert {k: reply[k] for k in ("target", "base", "lands", "landed")} == {
        "target": "origin/release",
        "base": "release",
        "lands": False,
        "landed": False,
    }
    for op in ("target", "landing", "lands", "discard"):
        with pytest.raises(InvalidTask, match="Unknown command"):
            await ops.handle("box:w6:p1", op, {"target": "main", "lands": True})


async def test_describe_and_move(setup):
    board, ops, task = setup

    await ops.handle("box:w6:p1", "describe", {"description": "## Goal"})
    reply = await ops.handle("box:w6:p1", "move", {"stage": "ready"})

    assert reply["stage"] == "ready"
    assert (await board.task(task.id)).description == "## Goal"


async def test_a_refused_move_takes_back_the_head_it_offered(setup):
    board, _, task = setup
    heard = []
    ops = AgentTaskOps(
        board,
        InMemoryLandings(tasks={1}),
        heads=lambda task_id, head: heard.append((task_id, head)),
    )

    with pytest.raises(InvalidTask):
        await ops.handle(
            "box:w6:p1", "move", {"stage": "review", "head": "a" * 40}
        )  # Scoping goes only to Ready

    assert heard == [(task.id, "a" * 40), (task.id, "")]


@pytest.mark.parametrize(
    "sent, told", [({}, False), ({"head": 7}, False), ({"head": "a" * 40}, True)]
)
async def test_a_move_tells_what_commit_the_worktree_it_comes_from_is_on_when_it_says(
    setup, sent, told
):
    board, _, task = setup
    heard = []
    ops = AgentTaskOps(
        board,
        InMemoryLandings(tasks={1}),
        heads=lambda task_id, head: heard.append((task_id, head)),
    )

    await ops.handle("box:w6:p1", "move", {"stage": "ready", **sent})

    assert heard == ([(task.id, "a" * 40)] if told else [])
    assert (await board.task(task.id)).stage == "ready"


async def test_an_agent_writes_its_summary_which_show_prints_signed_and_a_second_one_replaces_it(
    setup,
):
    _, ops, task = setup

    first = await ops.handle(
        "box:w6:p1", "summary", {"text": "## What changed\n- the form"}
    )
    await ops.handle(
        "box:w6:p1",
        "summary",
        {"text": "## What changed\n- the form and its errors"},
    )
    shown = await ops.handle("box:w6:p1", "show", {})

    assert (first["id"], first["summary"], first["summary_by"]) == (
        task.id,
        "## What changed\n- the form",
        "scoping",
    )
    assert {k: shown[k] for k in ("summary", "summary_by")} == {
        "summary": "## What changed\n- the form and its errors",
        "summary_by": "scoping",
    }
    assert datetime.fromisoformat(shown["summary_at"]) > datetime.fromisoformat(
        first["summary_at"]
    )


async def test_the_same_pane_on_another_machine_is_another_agent(setup):
    _, ops, _ = setup

    with pytest.raises(TaskNotFound):
        await ops.handle("mac:w6:p1", "show", {})


async def test_reviewers_write_notes_and_security_approves(setup):
    board, ops, task = setup
    await board.move(task.id, "review")

    await ops.handle("box:w6:p1", "note", {"body": "## Findings\n- leaks the token"})
    await ops.handle("box:w6:p1", "move", {"stage": "security"})
    with pytest.raises(InvalidTask, match="in Review, and it is in Security now"):
        await ops.handle(
            "box:w6:p1", "approve", {}
        )  # the reviewer can't approve what it passed on
    await board.link_agent(task.id, AgentLink("box:w7:p1"), "security")
    reply = await ops.handle("box:w7:p1", "approve", {})

    assert [(n["author"], n["kind"], n["body"]) for n in reply["notes"]] == [
        ("review", "note", "## Findings\n- leaks the token"),
        ("security", "approval", "Approved by Security"),
    ]
    assert (reply["approved"], reply["moves"]) == (True, ["in_progress"])
    assert (reply["stage"], reply["label"]) == (
        "qa",
        "QA",
    )  # approving took Security's approving edge
    assert (reply["moved"], reply["approval"]) == (True, True)
    assert reply["notes"][0]["created_at"].startswith("20")


async def test_only_the_landing_agent_of_this_stay_in_done_lands(setup, landings):
    board, ops, task = setup
    lander = AgentLink("box:w8:p1")
    await board.link_agent(
        task.id, lander, "done"
    )  # one the work service started, for a stay in Done since gone
    await board.move(task.id, "done")

    with pytest.raises(InvalidTask, match="came back to Done after you were linked"):
        await ops.handle("box:w8:p1", "land", {})
    assert landings.asked == []


async def test_the_done_agent_sends_work_back_or_lands_the_task_again(setup, landings):
    board, ops, task = setup
    await board.move(task.id, "done")

    reply = await ops.handle("box:w6:p1", "land", {})

    assert (landings.asked, reply["stage"], reply["moves"]) == (
        [(task.id, AgentLink("box:w6:p1"))],
        "done",
        ["in_progress"],
    )
    reply = await ops.handle("box:w6:p1", "move", {"stage": "in_progress"})
    assert (reply["stage"], (await board.task(task.id)).send_backs) == (
        "in_progress",
        1,
    )


async def test_landing_is_refused_outside_done_and_with_the_reason_landing_gives(
    setup, landings
):
    board, ops, task = setup
    await board.move(task.id, "review")

    with pytest.raises(
        InvalidTask,
        match=r"^Only the Done agent lands tasks\. This one is in Review, where agents may move it to security or in_progress\.$",
    ):
        await ops.handle("box:w6:p1", "land", {})
    await board.move(task.id, "done")
    refused = AgentTaskOps(
        board, InMemoryLandings({task.id}, {task.id: "It has landed already."})
    )
    with pytest.raises(InvalidTask, match="It has landed already."):
        await refused.handle("box:w6:p1", "land", {})
    assert landings.asked == []


@pytest.mark.parametrize("stage", ["review", "security"])
async def test_reviewers_send_work_back_with_their_findings(setup, stage):
    board, ops, task = setup
    await board.move(task.id, stage)

    with pytest.raises(InvalidTask, match="Write your findings"):
        await ops.handle("box:w6:p1", "move", {"stage": "in_progress"})
    await ops.handle("box:w6:p1", "note", {"body": "## Findings\n- leaks the token"})
    reply = await ops.handle("box:w6:p1", "move", {"stage": "in_progress"})

    assert reply["stage"] == "in_progress"
    assert (await board.task(task.id)).send_backs == 1


@pytest.mark.parametrize(
    ("op", "args"),
    [
        ("delete", {}),
        ("archive", {}),  # only you archive
        ("unarchive", {}),
        ("move", {"stage": "nowhere"}),
        ("describe", {}),
        ("note", {}),
        ("note", {"body": " "}),
        ("note_to", {"task": 1, "body": " "}),
        ("summary", {}),
        ("summary", {"text": " "}),
    ],
)
async def test_unknown_or_malformed_requests_are_refused(setup, op, args):
    _, ops, _ = setup

    with pytest.raises(InvalidTask):
        await ops.handle("box:w6:p1", op, args)


# Subtasks

PLAN = """=== Board model
Adds the fields.

=== Conductor
after: 1
Starts subtasks.
"""


@pytest.fixture
def work():
    return InMemoryLandingStatus()


@pytest.fixture
async def family(work):
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=ticking(),
    )
    parent = await board.create(1, "Big job", description="The whole job")
    await board.link_agent(parent.id, AgentLink("box:w6:p1"))
    return board, AgentTaskOps(board, InMemoryLandings(set()), work), parent


async def test_a_scoping_agent_splits_its_task(family):
    board, ops, parent = family

    reply = await ops.handle("box:w6:p1", "split", {"plan": PLAN})

    a, b = await board.subtasks(parent.id)
    assert [(t.title, t.description, t.stage, t.after) for t in (a, b)] == [
        ("Board model", "Adds the fields.", "ready", ()),
        ("Conductor", "Starts subtasks.", "ready", (a.id,)),
    ]
    assert [
        (m["id"], m["title"], m["stage"], m["after"]) for m in reply["subtasks"]
    ] == [
        (a.id, "Board model", "ready", []),
        (b.id, "Conductor", "ready", [a.id]),
    ]
    assert reply["stage"] == "scoping"


async def test_a_bad_plan_is_refused_with_what_to_fix_and_creates_nothing(family):
    board, ops, parent = family

    with pytest.raises(
        InvalidTask, match="Subtask 2 comes after 3, but the plan has 2 subtasks."
    ):
        await ops.handle("box:w6:p1", "split", {"plan": "=== A\n=== B\nafter: 3"})
    with pytest.raises(InvalidTask, match="split needs the plan"):
        await ops.handle("box:w6:p1", "split", {})
    assert await board.subtasks(parent.id) == []


async def test_only_the_scoping_agent_splits_its_task(family):
    board, ops, parent = family
    await board.move(parent.id, "ready")

    with pytest.raises(
        InvalidTask,
        match=r"^Only a scoping agent splits its task: #\d+ is in Ready\. Ask me to add subtasks from its panel instead\.$",
    ):
        await ops.handle("box:w6:p1", "split", {"plan": PLAN})


async def test_a_task_whose_workflow_splits_in_no_column_says_so(family, monkeypatch):
    board, ops, parent = family
    whole = await board.workflow_of(parent)
    none = dataclasses.replace(
        whole,
        columns=tuple(dataclasses.replace(c, split=False) for c in whole.columns),
    )

    async def without(_task):
        return none

    monkeypatch.setattr(board, "workflow_of", without)
    said = rf"^#{parent.id} can't be split: its workflow has no column where "
    with pytest.raises(InvalidTask, match=said + "an agent splits a task. Ask me to"):
        await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    with pytest.raises(InvalidTask, match=said + "a task splits.$"):
        await board.split(parent.id, parse_plan(PLAN))


async def test_a_scoping_agent_from_an_earlier_stay_can_t_split(family):
    board, ops, parent = family
    scoping = AgentLink("box:w8:p1")
    await board.unlink_agent(parent.id, AgentLink("box:w6:p1"))
    await board.link_agent(
        parent.id, scoping, "scoping"
    )  # one the work service started
    await board.move(parent.id, "ready")
    await board.move(parent.id, "scoping")  # back for more scoping: a new stay

    with pytest.raises(InvalidTask, match="came back to Scoping after you were linked"):
        await ops.handle("box:w8:p1", "split", {"plan": PLAN})
    assert await board.subtasks(parent.id) == []


async def test_a_split_keeps_a_subtask_that_had_a_session_and_says_so(family, work):
    board, ops, parent = family
    first = await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    await ops.handle("box:w6:p1", "split", {"plan": "=== Only one"})
    [only] = await board.subtasks(parent.id)
    await work.started(only.id)

    reply = await ops.handle(
        "box:w6:p1", "split", {"plan": f"=== New one\nafter: #{only.id}"}
    )

    [kept, new] = await board.subtasks(parent.id)
    assert (kept.id, new.title, new.after) == (only.id, "New one", (only.id,))
    assert reply["kept"] == [
        {
            "id": only.id,
            "title": "Only one",
            "stage": "ready",
            "label": "Ready",
            "landed": False,
        }
    ]
    assert first["kept"] == []


async def test_a_split_names_the_kept_subtasks_that_landed(family, work):
    board, ops, parent = family
    await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    a, _b = await board.subtasks(parent.id)
    await board.move(a.id, "done")
    await board.landed(a.id)

    reply = await ops.handle(
        "box:w6:p1",
        "split",
        {"plan": f"=== X\nafter: #{a.id}\n=== Y\nafter: 1"},
    )

    assert [(k["id"], k["label"], k["landed"]) for k in reply["kept"]] == [
        (a.id, "Done", True)
    ]
    assert [m["title"] for m in reply["subtasks"]] == ["Board model", "X", "Y"]


async def test_a_bad_link_to_a_kept_subtask_is_refused_with_nothing_written(
    family, work
):
    board, ops, parent = family
    await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    a, b = await board.subtasks(parent.id)

    with pytest.raises(
        InvalidTask, match=f"#{a.id} hasn't started, so this plan replaces it"
    ):
        await ops.handle("box:w6:p1", "split", {"plan": f"=== X\nafter: #{a.id}"})
    assert [t.id for t in await board.subtasks(parent.id)] == [a.id, b.id]


async def test_show_prints_another_task_of_the_same_project_with_its_family_and_work(
    family, work
):
    board, ops, parent = family
    await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    a, _b = await board.subtasks(parent.id)
    await board.move(a.id, "done")
    await work.built(a.id, "work/2-board-model")
    await work.landing(a.id, "landed", "0dd5", "c0ffee")

    reply = await ops.handle("box:w6:p1", "show", {"id": a.id})

    assert {
        k: reply[k]
        for k in (
            "id",
            "title",
            "stage",
            "description",
            "parent",
            "after",
            "branch",
            "landing",
        )
    } == {
        "id": a.id,
        "title": "Board model",
        "stage": "done",
        "description": "Adds the fields.",
        "parent": {"id": parent.id, "title": "Big job", "stage": "scoping"},
        "after": [],
        "branch": "work/2-board-model",
        "landing": {
            "status": "landed",
            "base": "main",
            "onto": "0dd5",
            "commit": "c0ffee",
            "landed": True,
            "pushed_to": None,
            "pull_request": None,
            "branch_note": None,
            "pull_number": None,
            "waiting": None,
            "error": None,
            "nothing": None,
        },
    }
    assert reply["pull_request"] is None
    assert "moves" not in reply  # it isn't the agent's own: read-only
    own = await ops.handle("box:w6:p1", "show", {})
    assert [m["landed"] for m in own["subtasks"]] == [True, False]


async def test_show_carries_the_pull_request_and_its_checks(family, work):
    _, ops, parent = family
    await work.pulled(
        parent.id,
        41,
        "https://github.com/acme/web/pull/41",
        "open",
        (("test", "failing"),),
    )

    reply = await ops.handle("box:w6:p1", "show", {"id": parent.id})

    assert reply["pull_request"] == {
        "number": 41,
        "url": "https://github.com/acme/web/pull/41",
        "state": "open",
        "reason": None,
        "failed": False,
        "checks": [{"name": "test", "state": "failing"}],
    }


async def test_show_refuses_a_task_of_another_project_and_an_unknown_one(family):
    board, ops, _ = family
    other = await board.create(5, "Elsewhere")

    for task_id in (other.id, 999):
        with pytest.raises(
            InvalidTask,
            match=f"^#{task_id} isn't a task of this project: agents read the tasks of their own project.$",
        ):
            await ops.handle("box:w6:p1", "show", {"id": task_id})
    with pytest.raises(InvalidTask, match="a task number"):
        await ops.handle("box:w6:p1", "show", {"id": "two"})


async def test_an_agent_sees_its_task_s_links_to_another_project_by_number_and_reads_its_own_project_only(
    work,
):
    """Whoever drives an agent may not see the project of a task its task is linked to, so the agent reads
    such a task by number, kind and whether it landed alone, and is refused reading it, either way round."""
    from naas_abi_core.services.work.board.adapters.secondary.in_memory_project_labels import (
        InMemoryProjectLabels,
    )
    from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_links import (
        InMemoryTaskLinks,
    )
    from naas_abi_core.services.work.board.domain.task_order import TaskOrder

    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=ticking(),
    )
    order = TaskOrder(
        board,
        InMemoryTaskLinks(),
        work,
        InMemoryProjectLabels([(1, "acme", "web"), (5, "demo", "docs")]),
    )
    ops = AgentTaskOps(board, InMemoryLandings(set()), work, order=order)
    client, sibling = await board.create(1, "Client"), await board.create(1, "Docs")
    api, later = await board.create(5, "API"), await board.create(5, "Later")
    await board.link_agent(client.id, AgentLink("box:w6:p1"))
    await order.add(client.id, api.id)
    await order.add(client.id, sibling.id)
    await order.add(later.id, client.id, AfterKind.LANDS)

    own = await ops.handle("box:w6:p1", "show", {})

    hidden = {"title": None, "project": None, "project_id": None}
    assert own["comes_after"] == [
        {
            "id": sibling.id,
            "kind": "starts",
            "landed": False,
            "title": "Docs",
            "project": "acme / web",
            "project_id": 1,
        },
        {"id": api.id, "kind": "starts", "landed": False, **hidden},
    ]
    assert own["followed_by"] == [
        {"id": later.id, "kind": "lands", "landed": False, **hidden}
    ]
    for other in (api, later):
        with pytest.raises(
            InvalidTask, match=f"^#{other.id} isn't a task of this project"
        ):
            await ops.handle("box:w6:p1", "show", {"id": other.id})
    assert (await ops.handle("box:w6:p1", "show", {"id": sibling.id}))[
        "title"
    ] == "Docs"


async def test_family_lists_the_parent_and_its_subtasks_from_any_member(family, work):
    board, ops, parent = family
    await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    await board.move(parent.id, "in_progress")
    a, b = await board.subtasks(parent.id)
    await board.unlink_agent(parent.id, AgentLink("box:w6:p1"))
    await board.link_agent(b.id, AgentLink("box:w7:p1"))

    reply = await ops.handle("box:w7:p1", "family", {})

    assert (reply["parent"]["id"], reply["parent"]["parallel"], reply["you"]) == (
        parent.id,
        3,
        b.id,
    )
    assert [(m["id"], m["waits"]) for m in reply["subtasks"]] == [
        (a.id, None),
        (b.id, f"waits for #{a.id}"),
    ]


async def test_family_says_a_custom_parent_s_subtasks_wait_for_its_go_column(work):
    parent_flow = Workflow(
        1,
        "Custom",
        (
            Column("plan", "Plan", split=True),
            Column("build", "Build"),
            Column("final", "Final", final=True),
        ),
        subtasks=2,
        go="build",
        final_review="final",
        default=True,
    )
    subtask_flow = Workflow(
        2,
        "Custom subtasks",
        (
            Column("queue", "Queue"),
            Column("build", "Build"),
            Column("ship", "Ship", lands=True, final=True),
        ),
        start="build",
    )
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource([parent_flow, subtask_flow], {1: 1}),
        clock=ticking(),
    )
    parent = await board.create(1, "Big job")
    await board.link_agent(parent.id, AgentLink("box:w6:p1"))
    ops = AgentTaskOps(board, InMemoryLandings(set()), work)
    await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    a, _b = await board.subtasks(parent.id)

    waiting = await ops.handle("box:w6:p1", "family", {})
    await board.move(parent.id, "build")
    released = await ops.handle("box:w6:p1", "family", {})

    assert [(m["stage"], m["waits"]) for m in waiting["subtasks"]] == [
        ("queue", f"waits for #{parent.id} to start"),
        ("queue", f"waits for #{a.id}"),
    ]
    assert [m["waits"] for m in released["subtasks"]] == [None, f"waits for #{a.id}"]


async def test_a_task_with_no_family_says_so(setup):
    _, ops, task = setup

    with pytest.raises(
        InvalidTask, match=f"#{task.id} isn't split into subtasks, and isn't a subtask"
    ):
        await ops.handle("box:w6:p1", "family", {})


@pytest.mark.parametrize("fixed", [False, True])
async def test_show_uses_the_effective_branch_for_an_unbuilt_sibling(setup, fixed):
    from naas_abi_core.services.work.board.domain.models import SubtaskDraft

    board, ops, parent = setup
    await board.choose_target(parent.id, "origin/release")
    a, b = await board.split(parent.id, [SubtaskDraft("A"), SubtaskDraft("B")])
    if fixed:
        await board.record_base(a.id, "release")
    reply = await ops.handle("box:w6:p1", "show", {"id": b.id})
    assert (reply["target"], reply["base"]) == (
        "origin/release",
        "release" if fixed else None,
    )


async def test_show_and_family_name_the_family_branch_and_where_the_whole_job_lands(
    setup,
):
    """Subtasks land on the family branch; the parent lands the whole job on its own branch."""
    from naas_abi_core.services.work.board.domain.models import SubtaskDraft

    board, ops, parent = setup
    await board.choose_target(parent.id, "origin/release")
    a, b = await board.split(parent.id, [SubtaskDraft("A"), SubtaskDraft("B")])
    pending = await ops.handle("box:w6:p1", "show", {"id": b.id})
    family = await board.fix_family_branch(a.id)
    await board.record_base(a.id, family, family_base="release")

    sibling = await ops.handle("box:w6:p1", "show", {"id": b.id})
    own = await ops.handle("box:w6:p1", "show", {})
    listed = await ops.handle("box:w6:p1", "family", {})

    assert (pending["family_branch"], pending["base"], pending["family_lands_on"]) == (
        None,
        None,
        "origin/release",
    )
    assert (sibling["family_branch"], sibling["base"], sibling["family_lands_on"]) == (
        family,
        family,
        "release",
    )
    assert (own["family_branch"], own["base"], own["family_lands_on"]) == (
        family,
        "release",
        "release",
    )
    assert (listed["parent"]["family_branch"], listed["parent"]["lands_on"]) == (
        family,
        "release",
    )


# Notes to a subtask's family


async def handing_over(family):
    """A split family whose first subtask has a review session linked: w7:p1."""
    board, ops, parent = family
    await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    a, b = await board.subtasks(parent.id)
    await board.move(a.id, "review")
    await board.link_agent(a.id, AgentLink("box:w7:p1"), "review", as_agent="review")
    return board, ops, parent, a, b


async def test_a_subtask_s_session_adds_a_note_to_a_sibling_and_to_its_parent(family):
    _board, ops, parent, a, b = await handing_over(family)

    to_b = await ops.handle(
        "box:w7:p1", "note_to", {"task": b.id, "body": "Cover api and www."}
    )
    to_parent = await ops.handle(
        "box:w7:p1",
        "note_to",
        {"task": parent.id, "body": "Tell the DNS owner."},
    )

    assert (to_b, to_parent) == ({"id": b.id}, {"id": parent.id})
    shown = await ops.handle("box:w7:p1", "show", {"id": b.id})
    assert [(n["author"], n["body"], n["from_task_id"]) for n in shown["notes"]] == [
        ("review", "Cover api and www.", a.id)
    ]
    assert (await ops.handle("box:w7:p1", "show", {}))["notes"] == []


async def test_a_note_to_the_session_s_own_task_is_its_own_note(family):
    board, ops, _, a, _ = await handing_over(family)

    assert await ops.handle(
        "box:w7:p1", "note_to", {"task": a.id, "body": "Findings"}
    ) == {"id": a.id}
    assert [(n.task_id, n.from_task_id) for n in await board.notes(a.id)] == [
        (a.id, None)
    ]


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        ({"body": "Hi"}, "note_to needs the number of the task"),
        ({"task": "two", "body": "Hi"}, "note_to needs the number of the task"),
        ({"task": True, "body": "Hi"}, "note_to needs the number of the task"),
        ({"task": 1}, "note_to needs the note's text"),
    ],
)
async def test_a_malformed_note_to_is_refused(family, args, reason):
    board, ops, *_ = await handing_over(family)

    with pytest.raises(InvalidTask, match=reason):
        await ops.handle("box:w7:p1", "note_to", args)
    assert await board.all_notes() == {}


async def test_every_other_command_acts_on_the_session_s_own_task_whatever_task_it_names(
    family,
):
    board, ops, _, a, b = await handing_over(family)

    await ops.handle("box:w7:p1", "describe", {"description": "Mine", "task": b.id})
    await ops.handle(
        "box:w7:p1", "note", {"body": "## Findings\n- fix it", "task": b.id}
    )
    moved = await ops.handle(
        "box:w7:p1", "move", {"stage": "in_progress", "task": b.id}
    )

    assert (
        moved["id"],
        (await board.task(a.id)).description,
        await board.notes(b.id),
    ) == (a.id, "Mine", [])
    assert (await board.task(b.id)).stage == "ready"


# Files

SPEC = FileUpload(
    "spec.pdf", "application/pdf", bytes(range(256)) * 4096
)  # 1 MB: two chunks


async def test_files_lists_the_files_of_the_agent_s_own_task(setup):
    board, ops, task = setup
    [spec] = await board.add_files(task.id, [SPEC])

    reply = await ops.handle("box:w6:p1", "files", {})

    assert reply == {
        "id": task.id,
        "files": [
            {
                "id": spec.id,
                "name": "spec.pdf",
                "content_type": "application/pdf",
                "size": SPEC.size,
                "sha256": SPEC.sha256,
                "added_at": spec.added_at.isoformat(),
                "added_by": "you",
            }
        ],
    }
    assert (await ops.handle("box:w6:p1", "show", {}))["files"] == reply["files"]


async def test_file_hands_a_file_over_a_chunk_at_a_time(setup):
    board, ops, task = setup
    [spec] = await board.add_files(task.id, [SPEC])

    first = await ops.handle("box:w6:p1", "file", {"id": spec.id, "offset": 0})
    second = await ops.handle("box:w6:p1", "file", {"id": spec.id, "offset": MAX_CHUNK})
    past = await ops.handle("box:w6:p1", "file", {"id": spec.id, "offset": SPEC.size})

    assert MAX_CHUNK == 512 * 1024
    assert {k: first[k] for k in ("id", "offset", "size", "sha256")} == {
        "id": spec.id,
        "offset": 0,
        "size": SPEC.size,
        "sha256": SPEC.sha256,
    }
    assert (
        base64.b64decode(first["data"]) + base64.b64decode(second["data"]) == SPEC.data
    )
    assert past["data"] == ""


async def test_an_agent_gets_no_other_task_s_files(setup):
    board, ops, task = setup
    other = await board.create(1, "Other", files=[SPEC])
    [theirs] = await board.files(other.id)

    with pytest.raises(TaskNotFound, match="No such file"):
        await ops.handle("box:w6:p1", "file", {"id": theirs.id, "offset": 0})
    assert (await ops.handle("box:w6:p1", "files", {"id": other.id}))["id"] == task.id
    assert "files" not in await ops.handle("box:w6:p1", "show", {"id": other.id})


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"id": "1", "offset": 0},
        {"id": 1, "offset": -1},
        {"id": 1, "offset": "0"},
        {"id": True, "offset": 0},
    ],
)
async def test_a_malformed_chunk_request_is_refused(setup, args):
    _, ops, _ = setup

    with pytest.raises(InvalidTask, match="file takes a file's id and an offset"):
        await ops.handle("box:w6:p1", "file", args)


async def test_an_agent_with_no_task_gets_no_files(setup):
    _, ops, _ = setup

    with pytest.raises(TaskNotFound):
        await ops.handle("box:w9:p9", "files", {})


# Agents attach what they made

REPORT = b"<html>" + b"ok " * 300_000 + b"</html>"  # 900 KB: two chunks


@pytest.fixture
def attaching(setup, landings, secrets, files):
    board, _, task = setup
    return (
        board,
        AgentTaskOps(
            board,
            landings,
            secrets=secrets,
            uploads=AgentUploads(board, files, secrets),
        ),
        task,
    )


def declaration(name, data, content_type="text/html"):
    return {
        "name": name,
        "content_type": content_type,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


async def upload(ops, pane, *files):
    """Sends `files` (name, bytes) as `task_attach` does: start, every chunk in base64, then finish."""
    started = await ops.handle(
        f"box:{pane}",
        "upload_start",
        {"files": [declaration(name, data) for name, data in files]},
    )
    for index, (_, data) in enumerate(files):
        for offset in range(0, len(data), started["chunk"]):
            chunk = base64.b64encode(data[offset : offset + started["chunk"]]).decode()
            await ops.handle(
                f"box:{pane}",
                "upload_chunk",
                {
                    "upload": started["upload"],
                    "file": index,
                    "offset": offset,
                    "data": chunk,
                },
            )
    return await ops.handle(
        f"box:{pane}", "upload_finish", {"upload": started["upload"]}
    )


async def test_an_agent_attaches_files_in_chunks_and_show_lists_them_signed(attaching):
    board, ops, task = attaching

    started = await ops.handle(
        "box:w6:p1",
        "upload_start",
        {"files": [declaration("../out/report.html", REPORT)]},
    )
    assert started == {"id": task.id, "upload": started["upload"], "chunk": MAX_CHUNK}
    first = await ops.handle(
        "box:w6:p1",
        "upload_chunk",
        {
            "upload": started["upload"],
            "file": 0,
            "offset": 0,
            "data": base64.b64encode(REPORT[:MAX_CHUNK]).decode(),
        },
    )
    second = await ops.handle(
        "box:w6:p1",
        "upload_chunk",
        {
            "upload": started["upload"],
            "file": 0,
            "offset": MAX_CHUNK,
            "data": base64.b64encode(REPORT[MAX_CHUNK:]).decode(),
        },
    )
    finished = await ops.handle(
        "box:w6:p1", "upload_finish", {"upload": started["upload"]}
    )

    assert (first, second) == ({"received": MAX_CHUNK}, {"received": len(REPORT)})
    [report] = await board.files(task.id)
    assert finished == {
        "id": task.id,
        "files": [
            {
                "id": report.id,
                "name": "report.html",
                "content_type": "text/html",
                "size": len(REPORT),
                "sha256": hashlib.sha256(REPORT).hexdigest(),
                "added_at": report.added_at.isoformat(),
                "added_by": "scoping",
                "replaced": None,
            }
        ],
    }
    assert [
        (f["name"], f["added_by"])
        for f in (await ops.handle("box:w6:p1", "show", {}))["files"]
    ] == [("report.html", "scoping")]


async def test_attaching_again_says_which_file_it_replaced(attaching):
    board, ops, task = attaching
    await upload(ops, "w6:p1", ("report.html", b"round 1"))

    again = await upload(
        ops, "w6:p1", ("report.html", b"round 2"), ("shot.png", b"png")
    )

    assert [(f["name"], f["replaced"]) for f in again["files"]] == [
        ("report.html", "report.html"),
        ("shot.png", None),
    ]
    assert [f.name for f in await board.files(task.id)] == ["report.html", "shot.png"]


async def test_a_reviewer_downloads_the_builder_s_files(attaching):
    board, ops, task = attaching
    [file] = (await upload(ops, "w6:p1", ("report.html", REPORT)))["files"]
    await board.move(task.id, "review")
    await board.link_agent(task.id, AgentLink("box:w7:p1"), "review")

    listed = await ops.handle("box:w7:p1", "files", {})
    chunks = [
        await ops.handle("box:w7:p1", "file", {"id": file["id"], "offset": o})
        for o in (0, MAX_CHUNK)
    ]

    assert [(f["name"], f["added_by"]) for f in listed["files"]] == [
        ("report.html", "scoping")
    ]
    assert b"".join(base64.b64decode(c["data"]) for c in chunks) == REPORT


async def test_a_file_holding_a_secret_s_value_is_refused_naming_it(attaching):
    board, ops, task = attaching

    with pytest.raises(
        InvalidTask,
        match=r"^report\.html holds the value of STRIPE_KEY: nothing was attached\.",
    ):
        await upload(ops, "w6:p1", ("report.html", f"<p>{STRIPE}</p>".encode()))

    assert await board.files(task.id) == []


@pytest.mark.parametrize(
    ("op", "args", "refusal"),
    [
        ("upload_start", {}, "upload_start takes the files to attach, at least one"),
        (
            "upload_start",
            {"files": []},
            "upload_start takes the files to attach, at least one",
        ),
        ("upload_start", {"files": ["a.txt"]}, "upload_start takes each file's name"),
        (
            "upload_start",
            {"files": [{**declaration("a", b"x"), "size": -1}]},
            "upload_start takes each file's name",
        ),
        (
            "upload_start",
            {"files": [{**declaration("a", b"x"), "size": True}]},
            "upload_start takes each file's name",
        ),
        (
            "upload_start",
            {"files": [{**declaration("a", b"x"), "sha256": "F" * 64}]},
            "upload_start takes each file's name",
        ),
        (
            "upload_start",
            {"files": [{**declaration("a", b"x"), "content_type": None}]},
            "upload_start takes each file's name",
        ),
        (
            "upload_chunk",
            {"upload": "u", "file": 0, "offset": "0", "data": ""},
            "upload_chunk takes the upload's id",
        ),
        (
            "upload_chunk",
            {"upload": 1, "file": 0, "offset": 0, "data": ""},
            "upload_chunk takes the upload's id",
        ),
        (
            "upload_chunk",
            {"upload": "u", "file": 0, "offset": 0, "data": "not base64!"},
            "That chunk isn't base64",
        ),
        ("upload_finish", {}, "upload_finish takes the upload's id"),
    ],
)
async def test_a_malformed_upload_request_is_refused(attaching, op, args, refusal):
    _, ops, _ = attaching

    with pytest.raises(InvalidTask, match=refusal):
        await ops.handle("box:w6:p1", op, args)


async def test_without_uploads_attaching_is_refused(setup):
    _, ops, _ = setup

    with pytest.raises(
        InvalidTask, match="^This work service takes no files from agents\\.$"
    ):
        await ops.handle(
            "box:w6:p1", "upload_start", {"files": [declaration("a", b"x")]}
        )


async def test_show_lists_every_move_the_workflow_allows_with_who_takes_it(setup):
    board, ops, task = setup
    await board.move(task.id, "security")
    await board.link_agent(task.id, AgentLink("box:w7:p1"), "security")

    reply = await ops.handle("box:w7:p1", "show", {})

    assert reply["moves"] == ["qa", "in_progress"]
    assert [
        (e["to"], e["by"], e["note"], e["approves"], e["backward"])
        for e in reply["edges"]
    ] == [
        ("qa", "agents", False, True, False),
        ("in_progress", "agents", True, False, True),
    ]
    await board.move(task.id, "qa")
    await board.link_agent(task.id, AgentLink("box:w8:p1"), "qa")
    in_qa = await ops.handle("box:w8:p1", "show", {})
    assert [(e["to"], e["label"], e["by"]) for e in in_qa["edges"]] == [
        ("in_progress", "In progress", "agents"),
        ("done", "Done", "you"),
    ]


async def test_an_unknown_column_is_refused_naming_the_workflow_s(setup):
    _, ops, _ = setup

    with pytest.raises(
        InvalidTask,
        match="^Standard has no column 'perf': its columns are incoming, scoping, ready",
    ):
        await ops.handle("box:w6:p1", "move", {"stage": "perf"})
    with pytest.raises(InvalidTask, match="^move needs the column"):
        await ops.handle("box:w6:p1", "move", {})


async def test_a_vote_says_where_the_votes_stand_until_every_started_agent_voted_the_same():
    """Review holds two agents, `code` and `docs`, both started."""
    standard, subtasks = seeded()
    columns = tuple(
        Column("review", "Review", (ColumnAgent("code"), ColumnAgent("docs")))
        if c.id == "review"
        else c
        for c in standard.columns
    )
    sessions = InMemoryColumnSessions()
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(
            [dataclasses.replace(standard, columns=columns), subtasks]
        ),
        clock=ticking(),
        sessions=sessions,
    )
    ops = AgentTaskOps(board, InMemoryLandings(tasks={1}))
    task = await board.create(1, "Fix login", stage="review")
    since = (await board.task(task.id)).stage_since
    for pane, agent in (("w6:p1", "code"), ("w6:p2", "docs")):
        await board.link_agent(
            task.id, AgentLink(f"box:{pane}"), "review", since, as_agent=agent
        )
        sessions.record(task.id, agent, "review", since, live=True)

    voted = await ops.handle("box:w6:p1", "move", {"stage": "security"})

    ballot = {
        "votes": [{"agent": "code", "to": "security", "label": "Security"}],
        "waiting": ["docs"],
        "blocked": [],
    }
    assert (voted["moved"], voted["approval"], voted["vote"], voted["ballot"]) == (
        False,
        False,
        {**ballot, "you": "code"},
        ballot,
    )
    moved = await ops.handle("box:w6:p2", "move", {"stage": "security"})
    assert (moved["moved"], moved["vote"], moved["stage"], moved["ballot"]) == (
        True,
        None,
        "security",
        None,
    )


# Secret values stay off the board

# A subtask added late, by an agent of the top-level task

QA = AgentLink("box:w20:p1")


@pytest.fixture
def builds():
    return InMemoryTargetRules()


@pytest.fixture
async def late(work, builds):
    """A split task in QA, with its QA helper linked for the stay."""
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=ticking(),
        target_rules=builds,
    )
    parent = await board.create(1, "Big job", description="The whole job")
    await board.split(parent.id, [SubtaskDraft("A"), SubtaskDraft("B")])
    await board.move(parent.id, "qa")
    await board.link_agent(parent.id, QA, "qa")
    return (
        board,
        AgentTaskOps(
            board, InMemoryLandings(set()), work, secrets=InMemoryProjectSecrets()
        ),
        parent,
    )


async def test_the_qa_helper_adds_a_subtask_and_is_told_what_happened(late):
    board, ops, parent = late

    reply = await ops.handle(
        "box:w20:p1",
        "add_subtask",
        {"title": "The glue", "description": "Wire it up", "after": []},
    )

    [_a, _b, glue] = await board.subtasks(parent.id)
    assert (glue.title, glue.description, glue.stage, glue.after) == (
        "The glue",
        "Wire it up",
        "ready",
        (),
    )
    assert reply == {
        "id": parent.id,
        "subtask": {"id": glue.id, "title": "The glue"},
        "stage": "in_progress",
        "label": "In progress",
        "back": True,
        "moved": True,
        "stopped": True,
        "family_branch": None,
        "go": "In progress",
        "final_review": "Review",
        "held": None,
    }
    assert (await board.task(parent.id)).agents == ()


async def test_a_subtask_is_added_after_the_siblings_it_names(late):
    board, ops, parent = late
    a, b = await board.subtasks(parent.id)

    await ops.handle("box:w20:p1", "add_subtask", {"title": "C", "after": [b.id, a.id]})

    assert (await board.subtasks(parent.id))[-1].after == (a.id, b.id)


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        ({}, "add_subtask needs the subtask's title"),
        ({"title": 3}, "add_subtask needs the subtask's title"),
        ({"title": "A", "description": 3}, "takes the description as text"),
        (
            {"title": "A", "after": "3"},
            "task numbers of the siblings it comes after as a list",
        ),
        (
            {"title": "A", "after": [True]},
            "task numbers of the siblings it comes after as a list",
        ),
        (
            {"title": "A", "after": ["3"]},
            "task numbers of the siblings it comes after as a list",
        ),
        ({"title": " "}, "A title needs 1 to 200 characters"),
        ({"title": "A", "after": [999]}, "#999 isn't a subtask of"),
        ({"title": "A", "description": "x" * 50_001}, "description"),
    ],
)
async def test_a_malformed_request_adds_nothing_and_moves_nothing(late, args, reason):
    board, ops, parent = late

    with pytest.raises(InvalidTask, match=reason):
        await ops.handle("box:w20:p1", "add_subtask", args)

    assert len(await board.subtasks(parent.id)) == 2
    assert (await board.task(parent.id)).stage == "qa" and (
        await board.task(parent.id)
    ).agents == (QA,)


async def test_a_session_out_of_its_stay_adds_no_subtask(late):
    board, ops, parent = late
    await board.move(parent.id, "done")

    with pytest.raises(
        InvalidTask, match="You worked on #1 in QA, and it is in Done now"
    ):
        await ops.handle("box:w20:p1", "add_subtask", {"title": "Late"})

    assert len(await board.subtasks(parent.id)) == 2


SUB = AgentLink("box:w21:p1")


async def subtask_session(board, parent, stage="in_progress"):
    """The parent's first subtask moved to `stage`, with a session linked to it for the stay."""
    a, _ = await board.subtasks(parent.id)
    await board.move(a.id, stage)
    await board.link_agent(a.id, SUB, stage)
    return a


async def test_a_subtask_s_session_adds_a_sibling_and_is_told_what_happened(late):
    board, ops, parent = late
    a = await subtask_session(board, parent)

    reply = await ops.handle(
        "box:w21:p1",
        "add_subtask",
        {
            "title": "Follow-up",
            "description": "More",
            "after": [a.id],
            "siblings": True,
        },
    )

    [_, _, sibling] = await board.subtasks(parent.id)
    assert (sibling.title, sibling.stage, sibling.after, sibling.parent_id) == (
        "Follow-up",
        "ready",
        (a.id,),
        parent.id,
    )
    assert reply == {
        "sibling": True,
        "waiting": [a.id],
        "id": parent.id,
        "subtask": {"id": sibling.id, "title": "Follow-up"},
        "stage": "in_progress",
        "label": "In progress",
        "back": True,
        "moved": True,
        "stopped": True,
        "family_branch": None,
        "go": "In progress",
        "final_review": "Review",
        "held": None,
    }
    assert (await board.task(a.id)).agents == (SUB,)  # it carries on


async def test_a_sibling_with_no_links_waits_for_nobody(late):
    board, ops, parent = late
    await subtask_session(board, parent)

    reply = await ops.handle(
        "box:w21:p1", "add_subtask", {"title": "Alongside", "siblings": True}
    )

    assert reply["sibling"] is True and reply["waiting"] == []


async def test_a_subtask_s_session_out_of_its_stay_adds_no_sibling(late):
    board, ops, parent = late
    a = await subtask_session(board, parent)
    await board.move(a.id, "review")

    with pytest.raises(
        InvalidTask,
        match=f"You worked on #{a.id} in In progress, and it is in Review now",
    ):
        await ops.handle(
            "box:w21:p1", "add_subtask", {"title": "Sibling", "siblings": True}
        )

    assert len(await board.subtasks(parent.id)) == 2


async def test_a_subtask_holding_a_secret_s_value_in_a_sibling_is_refused(late):
    board, ops, parent = late
    await subtask_session(board, parent)
    ops._secrets.set(1, "STRIPE_KEY", "fake-stripe-value")

    for field in ("title", "description"):
        with pytest.raises(
            InvalidTask, match=f"That {field} holds the value of STRIPE_KEY"
        ):
            await ops.handle(
                "box:w21:p1",
                "add_subtask",
                {
                    "title": "A",
                    "description": "x",
                    field: "uses fake-stripe-value",
                    "siblings": True,
                },
            )

    assert len(await board.subtasks(parent.id)) == 2


async def test_a_top_level_task_s_reply_has_no_sibling_keys(late):
    _board, ops, _parent = late

    reply = await ops.handle(
        "box:w20:p1", "add_subtask", {"title": "A", "siblings": True}
    )

    assert "sibling" not in reply and "waiting" not in reply


async def test_the_scoping_agent_is_sent_to_split(family):
    board, ops, parent = family
    scoping = AgentLink("box:w8:p1")
    await board.link_agent(parent.id, scoping, "scoping")

    with pytest.raises(InvalidTask) as refused:
        await ops.handle("box:w8:p1", "add_subtask", {"title": "A"})

    assert (
        str(refused.value)
        == "In Scoping, give the whole plan to `task_split`: it keeps the subtasks that have started and replaces the others."
    )
    assert await board.subtasks(parent.id) == []


async def test_a_subtask_holding_a_secret_s_value_is_refused_naming_the_secret(late):
    board, ops, parent = late
    ops._secrets.set(1, "STRIPE_KEY", "fake-stripe-value")

    for field in ("title", "description"):
        with pytest.raises(
            InvalidTask, match=f"That {field} holds the value of STRIPE_KEY"
        ):
            await ops.handle(
                "box:w20:p1",
                "add_subtask",
                {"title": "A", "description": "x", field: "uses fake-stripe-value"},
            )

    assert (
        len(await board.subtasks(parent.id)) == 2
        and (await board.task(parent.id)).stage == "qa"
    )


async def test_a_plain_task_that_built_takes_its_first_subtask_and_reads_as_a_parent_with_a_family_branch(
    builds, work
):
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=ticking(),
        target_rules=builds,
    )
    ops = AgentTaskOps(board, InMemoryLandings(set()), work)
    task = await board.create(1, "Permissions", stage="ready")
    builds.set_built(task.id, "work/1-permissions")
    await board.record_base(task.id, "main")
    await board.move(task.id, "qa")
    await board.link_agent(task.id, QA, "qa")

    reply = await ops.handle("box:w20:p1", "add_subtask", {"title": "Part"})
    await board.link_agent(task.id, AgentLink("box:w22:p1"))
    shown = await ops.handle("box:w22:p1", "show", {})
    family = await ops.handle("box:w22:p1", "family", {})

    assert (reply["family_branch"], reply["moved"]) == ("work/1-permissions", True)
    assert (shown["family_branch"], shown["family_lands_on"], shown["base"]) == (
        "work/1-permissions",
        "main",
        "main",
    )
    assert [m["title"] for m in shown["subtasks"]] == ["Part"]
    assert (family["parent"]["family_branch"], family["parent"]["lands_on"]) == (
        "work/1-permissions",
        "main",
    )
    assert shown["notes"][-1]["body"].endswith(
        "Its branch work/1-permissions is now its family branch."
    )


STRIPE = "fake-stripe-value"
PEM_LINE = "MIIBOgIBAAJBAKj34GkxFhD9"
PEM = f"-----BEGIN KEY-----\n{PEM_LINE}\n-----END KEY-----"


@pytest.fixture
def secrets():
    secrets = InMemoryProjectSecrets()
    secrets.set(1, "STRIPE_KEY", STRIPE)
    secrets.set(1, "PEM_KEY", PEM, PEM_LINE)
    secrets.set(2, "OTHER_KEY", "other_project_value")
    return secrets


@pytest.fixture
def guarded(setup, landings, secrets):
    board, _, task = setup
    return board, AgentTaskOps(board, landings, secrets=secrets), task


async def test_a_note_holding_a_value_is_refused_naming_the_secret_and_nothing_is_saved(
    guarded,
):
    board, ops, task = guarded

    with pytest.raises(InvalidTask) as refused:
        await ops.handle(
            "box:w6:p1", "note", {"body": f"Called the service with {STRIPE}."}
        )

    assert (
        str(refused.value)
        == "That note holds the value of STRIPE_KEY: refer to it by name."
    )
    assert await board.notes(task.id) == []


async def test_a_description_holding_one_line_of_a_multi_line_value_is_refused(guarded):
    board, ops, task = guarded

    with pytest.raises(
        InvalidTask,
        match=r"^That description holds the value of PEM_KEY: refer to it by name\.$",
    ):
        await ops.handle(
            "box:w6:p1",
            "describe",
            {"description": f"The key's body is {PEM_LINE}"},
        )

    assert (await board.task(task.id)).description == "Old"


async def test_text_naming_secrets_or_holding_another_project_s_value_goes_through(
    guarded,
):
    board, ops, task = guarded

    await ops.handle(
        "box:w6:p1",
        "note",
        {"body": "Run it with `work secret run STRIPE_KEY -- curl`."},
    )
    await ops.handle(
        "box:w6:p1", "describe", {"description": "Mentions other_project_value"}
    )

    assert [n.body for n in await board.notes(task.id)] == [
        "Run it with `work secret run STRIPE_KEY -- curl`."
    ]
    assert (await board.task(task.id)).description == "Mentions other_project_value"


async def test_a_summary_holding_a_value_is_refused_naming_the_secret_and_nothing_is_saved(
    guarded,
):
    board, ops, task = guarded

    with pytest.raises(
        InvalidTask,
        match=r"^That summary holds the value of STRIPE_KEY: refer to it by name\.$",
    ):
        await ops.handle(
            "box:w6:p1",
            "summary",
            {"text": f"## Check it\ncurl -u {STRIPE}: https://api"},
        )

    assert (await board.task(task.id)).summary == ""


async def test_without_secrets_nothing_is_checked(setup, landings):
    board, _, task = setup
    ops = AgentTaskOps(board, landings, secrets=InMemoryProjectSecrets())

    await ops.handle("box:w6:p1", "note", {"body": STRIPE})

    assert [n.body for n in await board.notes(task.id)] == [STRIPE]


async def test_a_plan_holding_a_value_in_a_title_or_a_description_creates_nothing(
    family, secrets
):
    board, _, parent = family
    ops = AgentTaskOps(board, InMemoryLandings(set()), secrets=secrets)

    for plan in (f"=== Use {STRIPE}\nAdds it.", f"=== Board model\nThe key is:\n{PEM}"):
        with pytest.raises(InvalidTask) as refused:
            await ops.handle("box:w6:p1", "split", {"plan": plan})
        assert str(refused.value).startswith("That plan holds the value of ")
        assert STRIPE not in str(refused.value) and PEM_LINE not in str(refused.value)

    assert await board.subtasks(parent.id) == []
    await ops.handle("box:w6:p1", "split", {"plan": PLAN})
    assert len(await board.subtasks(parent.id)) == 2


async def test_a_note_to_a_sibling_or_the_parent_holding_a_value_is_refused_too(
    family, secrets
):
    board, _, parent, _a, b = await handing_over(family)
    ops = AgentTaskOps(board, InMemoryLandings(set()), secrets=secrets)

    for task in (b, parent):
        with pytest.raises(
            InvalidTask,
            match=r"^That note holds the value of STRIPE_KEY: refer to it by name\.$",
        ):
            await ops.handle(
                "box:w7:p1",
                "note_to",
                {"task": task.id, "body": f"Use {STRIPE}"},
            )

    assert await board.notes(b.id) == [] and await board.notes(parent.id) == []


# Secrets handed out to agents

STRIPE_SECRET = AgentSecret("STRIPE_KEY", "project", "Stripe test key")
TOKEN_SECRET = AgentSecret("TOKEN", "global", "")
SECRET_VALUES = {
    STRIPE_SECRET: "fake-web-stripe-value",
    TOKEN_SECRET: "every-project-token",
}


@pytest.fixture
async def secured():
    """Task 1 of project 1, which has two secrets, its agent you linked in Scoping."""
    tasks = InMemoryTaskRepository()
    board = TaskBoard(
        tasks,
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=ticking(),
    )
    task = await board.create(1, "Call Stripe")
    await board.link_agent(task.id, AgentLink("box:w6:p1"))
    secrets = InMemoryTaskSecrets({1: dict(SECRET_VALUES)})
    return (
        board,
        tasks,
        secrets,
        AgentTaskOps(board, InMemoryLandings({task.id}), task_secrets=secrets),
        task,
    )


async def test_secrets_lists_the_names_levels_and_descriptions_of_the_task_s_project(
    secured,
):
    _, _, _, ops, task = secured

    reply = await ops.handle("box:w6:p1", "secrets", {})

    assert reply == {
        "id": task.id,
        "secrets": [
            {
                "name": "STRIPE_KEY",
                "level": "project",
                "description": "Stripe test key",
            },
            {"name": "TOKEN", "level": "global", "description": ""},
        ],
    }


async def test_secret_values_hands_out_the_names_asked_and_records_a_use_of_each(
    secured,
):
    board, _, secrets, ops, task = secured
    await board.move(task.id, "in_progress")

    reply = await ops.handle("box:w6:p1", "secret_values", {"names": ["TOKEN"]})

    assert reply == {"id": task.id, "values": {"TOKEN": "every-project-token"}}
    assert secrets.used == [(1, "TOKEN", task.id, "in_progress", "box:w6:p1")]


async def test_an_unknown_name_is_refused_with_the_names_available_and_nothing_is_handed_out(
    secured,
):
    _, _, secrets, ops, _ = secured

    with pytest.raises(
        InvalidTask,
        match=r"^This project has no secret STRPE_KEY\. It has STRIPE_KEY, TOKEN\.$",
    ):
        await ops.handle(
            "box:w6:p1", "secret_values", {"names": ["TOKEN", "STRPE_KEY"]}
        )
    assert secrets.used == []


@pytest.mark.parametrize(
    "args", [{}, {"names": []}, {"names": "TOKEN"}, {"names": ["TOKEN", 3]}]
)
async def test_secret_values_needs_names(secured, args):
    _, _, secrets, ops, _ = secured

    with pytest.raises(InvalidTask, match="secret_values takes the names"):
        await ops.handle("box:w6:p1", "secret_values", args)
    assert secrets.used == []


@pytest.mark.parametrize("op", ["secrets", "secret_values"])
async def test_an_agent_linked_to_no_task_gets_no_secrets(secured, op):
    _, _, secrets, ops, _ = secured

    with pytest.raises(TaskNotFound, match="No task is linked to this agent."):
        await ops.handle("box:w9:p9", op, {"names": ["TOKEN"]})
    with pytest.raises(
        TaskNotFound
    ):  # the same pane on another sandbox is another agent
        await ops.handle("koan:w6:p1", op, {"names": ["TOKEN"]})
    assert secrets.used == []


@pytest.mark.parametrize("op", ["secrets", "secret_values"])
async def test_an_archived_task_s_agents_get_no_secrets(secured, op):
    board, tasks, secrets, ops, task = secured
    await board.move(task.id, "done")
    archived = await board.archive(task.id)
    # Archiving unlinks its agents: one left linked, all the same, gets nothing.
    await tasks.save_many(
        [dataclasses.replace(archived, agents=(AgentLink("box:w6:p1"),))]
    )

    with pytest.raises(
        InvalidTask, match=f"^#{task.id} is archived: its agents get no secrets.$"
    ):
        await ops.handle("box:w6:p1", op, {"names": ["TOKEN"]})
    assert secrets.used == []


@pytest.mark.parametrize("op", ["secrets", "secret_values"])
async def test_the_landing_agent_gets_no_secrets(secured, op):
    board, _, secrets, ops, task = secured
    await board.move(task.id, "done")
    await board.link_agent(
        task.id, AgentLink("box:w8:p1"), "done"
    )  # the one the work service starts

    for pane in ("w8:p1", "w6:p1"):  # yours, linked by hand, follows the task into Done
        with pytest.raises(InvalidTask, match="^Landing agents get no secrets.$"):
            await ops.handle(f"box:{pane}", op, {"names": ["TOKEN"]})
    assert secrets.used == []


async def test_your_agent_linked_in_done_gets_the_secrets_again_once_the_task_is_sent_back(
    secured,
):
    """An agent you link follows the task: it was refused in Done, not after."""
    board, _, _secrets, ops, task = secured
    await board.move(task.id, "done")
    await board.link_agent(task.id, AgentLink("box:w8:p1"))
    with pytest.raises(InvalidTask, match="^Landing agents get no secrets.$"):
        await ops.handle("box:w8:p1", "secrets", {})

    await board.move(task.id, "in_progress")

    assert (await ops.handle("box:w8:p1", "secret_values", {"names": ["TOKEN"]}))[
        "values"
    ] == {"TOKEN": "every-project-token"}


async def test_any_other_agent_of_the_task_gets_its_secrets(secured):
    board, _, secrets, ops, task = secured
    for stage in ("in_progress", "review", "security"):
        await board.move(task.id, stage)
        pane = f"w{stage}:p1"
        await board.link_agent(task.id, AgentLink(f"box:{pane}"), stage)

        assert (
            await ops.handle(f"box:{pane}", "secret_values", {"names": ["STRIPE_KEY"]})
        )["values"] == {"STRIPE_KEY": "fake-web-stripe-value"}
    assert [use[3] for use in secrets.used] == ["in_progress", "review", "security"]


async def test_without_secrets_an_api_hands_none_out(setup):
    _, ops, _ = setup

    with pytest.raises(InvalidTask, match="hands out no secrets"):
        await ops.handle("box:w6:p1", "secrets", {})


# A workflow for each task


@pytest.fixture
def source():
    return InMemoryWorkflowSource()


@pytest.fixture
async def choosing(landings, files, source):
    """A task in Scoping on Standard, with Docs (3) and Notes (4) saved besides it."""
    source.put(
        Workflow(
            3,
            "Docs",
            (
                Column("scoping", "Scoping", (ColumnAgent("scoping"),)),
                Column("write", "Write", (ColumnAgent("writer", builds=True),)),
                Column(
                    "done",
                    "Done",
                    (ColumnAgent("landing", lands=True),),
                    lands=True,
                    final=True,
                ),
            ),
            (Edge("scoping", "write"), Edge("write", "done", By.YOU)),
        )
    )
    source.put(
        Workflow(
            4,
            "Notes",
            (Column("ideas", "Ideas"), Column("filed", "Filed", final=True)),
            (Edge("ideas", "filed"),),
        )
    )
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        source,
        clock=ticking(),
        files=files,
    )
    task = await board.create(1, "Fix login")
    await board.link_agent(
        task.id, AgentLink("box:w6:p1"), "scoping", as_agent="scoping"
    )
    return board, AgentTaskOps(board, landings), task


async def test_the_workflow_op_lists_the_saved_workflows_with_the_task_s_marked(
    choosing,
):
    _, ops, task = choosing

    reply = await ops.handle("box:w6:p1", "workflow", {})

    assert (
        reply["id"] == task.id
        and reply["workflow"] == {"id": 1, "name": "Standard"}
        and reply["fixed"] is None
    )
    # Standard waits for a person between the build and the landing: its agent picks no workflow that doesn't.
    assert [w["name"] for w in reply["workflows"] if not w["choosable"]] == [
        "Standard subtasks"
    ]
    assert [(w["name"], w["current"], w["splits"]) for w in reply["workflows"]] == [
        ("Standard", True, True),
        ("Standard subtasks", False, False),
        ("Docs", False, False),
        ("Notes", False, False),
    ]
    assert reply["workflows"][2]["columns"] == [
        {"id": "scoping", "label": "Scoping"},
        {"id": "write", "label": "Write"},
        {"id": "done", "label": "Done"},
    ]


async def test_the_workflow_op_puts_the_task_on_the_workflow_named_ignoring_case_and_answers_where_it_sits(
    choosing,
):
    board, ops, task = choosing

    reply = await ops.handle("box:w6:p1", "workflow", {"name": "dOcS"})

    assert (reply["changed"], reply["workflow"], reply["stage"], reply["label"]) == (
        True,
        {"id": 3, "name": "Docs"},
        "scoping",
        "Scoping",
    )
    assert reply["moves"] == ["write"] and reply["edges"][0]["to"] == "write"
    assert (await board.task(task.id)).workflow_id == 3
    # the same agent goes on in the column it kept
    await ops.handle("box:w6:p1", "note", {"body": "Still here"})
    again = await ops.handle("box:w6:p1", "workflow", {"name": "Docs"})
    assert again["changed"] is False


async def test_an_agent_picks_no_workflow_that_takes_a_person_s_approval_away(choosing):
    board, ops, task = choosing

    with pytest.raises(InvalidTask, match="only a person puts #1 on it"):
        await ops.handle("box:w6:p1", "workflow", {"name": "Standard subtasks"})
    assert (await board.task(task.id)).workflow_id == 1
    # Not in two steps either: Notes lands nothing, so it waits for no one.
    await ops.handle("box:w6:p1", "workflow", {"name": "Docs"})
    with pytest.raises(InvalidTask, match="only a person puts #1 on it"):
        await ops.handle("box:w6:p1", "workflow", {"name": "Standard subtasks"})

    # You put it there: its agent goes on, and may put it on any other.
    assert (await board.change_workflow(task.id, 2)).workflow_id == 2


async def test_the_workflow_op_takes_a_number_too(choosing):
    _board, ops, _task = choosing

    reply = await ops.handle("box:w6:p1", "workflow", {"name": "4"})

    assert (reply["workflow"]["name"], reply["stage"]) == ("Notes", "ideas")


async def test_the_workflow_op_refuses_an_unknown_name_an_ambiguous_one_and_a_fixed_workflow(
    choosing, source
):
    board, ops, task = choosing
    source.put(Workflow(5, "docs", (Column("ideas", "Ideas"),), ()))

    with pytest.raises(
        InvalidTask,
        match="There is no workflow called 'nope': `task_workflow` lists them.",
    ):
        await ops.handle("box:w6:p1", "workflow", {"name": "nope"})
    with pytest.raises(InvalidTask, match="More than one workflow is called 'DOCS'"):
        await ops.handle("box:w6:p1", "workflow", {"name": "DOCS"})
    with pytest.raises(InvalidTask, match="takes the name or number"):
        await ops.handle("box:w6:p1", "workflow", {"name": 3})
    await board.move(task.id, "in_progress")
    listed = await ops.handle("box:w6:p1", "workflow", {})
    with pytest.raises(
        InvalidTask, match="You worked on #1 in Scoping, and it is in In progress now"
    ):
        await ops.handle(
            "box:w6:p1", "workflow", {"name": "3"}
        )  # its stay ended: it changes nothing

    assert (
        listed["fixed"]
        == f"#{task.id} has started: it entered a column that builds or lands, so it keeps following Standard."
    )
    assert (await board.task(task.id)).workflow_id == 1


async def test_show_says_why_the_workflow_can_t_change(choosing):
    board, ops, task = choosing

    assert (await ops.handle("box:w6:p1", "show", {}))["workflow_fixed"] is None
    await board.split(task.id, [SubtaskDraft("A")])
    shown = await ops.handle("box:w6:p1", "show", {})

    assert (
        shown["workflow_fixed"]
        == f"#{task.id} has subtasks, which follow Standard subtasks: delete them first."
    )


# Comments on code lines

COMMENT = {
    "path": "src/a.py",
    "side": "new",
    "line": 12,
    "end_line": 14,
    "commit": "abc1234",
    "text": "a\nb\nc",
    "body": "Rename this.",
}


async def test_a_reviewer_pins_a_comment_to_code_lines_and_it_counts_as_its_findings(
    setup,
):
    board, ops, task = setup
    await board.move(task.id, "review")

    reply = await ops.handle("box:w6:p1", "note_at", {"comment": COMMENT})
    back = await ops.handle("box:w6:p1", "move", {"stage": "in_progress"})

    assert reply["notes"][0]["comments"] == [COMMENT]
    assert [(n["author"], n["body"]) for n in reply["notes"]] == [("review", "")]
    assert back["stage"] == "in_progress"


async def test_notes_without_comments_say_so(setup):
    _, ops, _ = setup

    reply = await ops.handle("box:w6:p1", "note", {"body": "plain"})

    assert reply["notes"][0]["comments"] == []


@pytest.mark.parametrize(
    "comment",
    [
        None,
        "src/a.py:1",
        {**COMMENT, "path": "../a.py"},
        {**COMMENT, "text": "one line"},
        {**COMMENT, "body": ""},
        {**COMMENT, "commit": "HEAD"},
    ],
)
async def test_a_malformed_comment_is_refused_and_writes_nothing(setup, comment):
    board, ops, task = setup

    with pytest.raises(InvalidTask):
        await ops.handle("box:w6:p1", "note_at", {"comment": comment})

    assert await board.notes(task.id) == []


async def test_a_task_with_no_worktree_yet_takes_no_comment(setup, landings):
    board, _, task = setup
    work = InMemoryLandingStatus()
    ops = AgentTaskOps(board, landings, work)

    with pytest.raises(InvalidTask, match=rf"#{task.id} has no checkout yet"):
        await ops.handle("box:w6:p1", "note_at", {"comment": COMMENT})
    await work.built(task.id, "work/1-fix-login")  # its build made one
    await ops.handle("box:w6:p1", "note_at", {"comment": COMMENT})

    assert [n.comments[0].path for n in await board.notes(task.id)] == ["src/a.py"]


async def test_a_folder_build_takes_comments_once_it_started(setup, landings):
    board, _, task = setup
    ops = AgentTaskOps(board, landings, InMemoryLandingStatus())
    await board.move(
        task.id, "in_progress"
    )  # no branch: it builds in the project's checkout

    await ops.handle("box:w6:p1", "note_at", {"comment": COMMENT})

    assert len(await board.notes(task.id)) == 1


async def test_lines_or_a_comment_holding_a_secret_s_value_are_refused_naming_it(
    guarded,
):
    board, ops, task = guarded

    for change in ({"text": f"a\nkey = '{STRIPE}'\nc"}, {"body": f"Rotate {STRIPE}."}):
        with pytest.raises(
            InvalidTask,
            match="That note holds the value of STRIPE_KEY: refer to it by name.",
        ):
            await ops.handle("box:w6:p1", "note_at", {"comment": {**COMMENT, **change}})

    assert await board.notes(task.id) == []


@pytest.mark.parametrize("path", [None, 5])
async def test_a_comment_whose_path_is_not_text_is_refused_as_invalid(setup, path):
    board, ops, task = setup

    with pytest.raises(InvalidTask, match="path of the file"):
        await ops.handle("box:w6:p1", "note_at", {"comment": {**COMMENT, "path": path}})

    assert await board.notes(task.id) == []


async def test_a_comment_whose_path_or_commit_holds_a_secret_s_value_is_refused_naming_it(
    guarded, secrets
):
    board, ops, task = guarded
    secrets.set(1, "HEX_KEY", "deadbeef0123456789")

    for change in ({"path": f"src/{STRIPE}.py"}, {"commit": "deadbeef0123456789"}):
        name = "HEX_KEY" if "commit" in change else "STRIPE_KEY"
        with pytest.raises(InvalidTask) as refused:
            await ops.handle("box:w6:p1", "note_at", {"comment": {**COMMENT, **change}})
        assert (
            str(refused.value)
            == f"That note holds the value of {name}: refer to it by name."
        )

    assert await board.notes(task.id) == []


# Agents add tasks to Incoming


async def test_create_task_adds_a_task_to_incoming_and_replies_with_it_and_the_origin(
    setup,
):
    board, ops, task = setup

    reply = await ops.handle(
        "box:w6:p1",
        "create_task",
        {"title": "Flaky upload test", "description": "1 in 8"},
    )

    made = await board.task(reply["task"]["id"])
    assert reply == {
        "id": task.id,
        "task": {
            "id": made.id,
            "title": "Flaky upload test",
            "stage": "incoming",
            "label": "Incoming",
        },
    }
    assert (made.stage, made.description, made.from_task_id, made.project_id) == (
        "incoming",
        "1 in 8",
        task.id,
        1,
    )
    assert [n.author for n in await board.notes(task.id)] == ["work"]


class Proposing:
    """A project coordinator that keeps each proposal (`on`), or files it at once saying `refuse`."""

    def __init__(self, board, on=True, refuse=None):
        self.board, self.on, self.refuse = board, on, refuse

    async def made_from(self, origin_id):
        return 0

    async def propose(self, draft):
        return 7 if self.on else None

    async def hand_over(self, proposal_id):
        if self.refuse is None:
            return None
        task, _ = await self.board.file_proposal(
            1, 1, "Flaky upload test", "", self.refuse, "work"
        )
        return FiledAtOnce(task.id, self.refuse)


async def test_create_task_with_its_coordinator_on_replies_with_the_proposal(setup):
    board, ops, task = setup
    board.propose_through(Proposing(board))

    reply = await ops.handle(
        "box:w6:p1",
        "create_task",
        {"title": " Flaky upload test ", "description": "1 in 8"},
    )

    assert reply == {
        "id": task.id,
        "proposal": {"id": 7, "title": "Flaky upload test", "why": None},
    }
    assert [t.id for t in await board.tasks()] == [task.id]


async def test_create_task_filed_at_once_replies_with_both_and_why(setup):
    board, ops, _task = setup
    board.propose_through(
        Proposing(
            board, refuse="the project coordinator couldn't start (mac is offline)"
        )
    )

    reply = await ops.handle("box:w6:p1", "create_task", {"title": "Flaky upload test"})

    assert reply["task"]["stage"] == "incoming" and reply["task"]["label"] == "Incoming"
    assert reply["proposal"] == {
        "id": 7,
        "title": "Flaky upload test",
        "why": "the project coordinator couldn't start (mac is offline)",
    }


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ({}, "create_task needs the task's title"),
        ({"title": 3}, "create_task needs the task's title"),
        (
            {"title": "A", "description": ["x"]},
            "create_task takes the description as text",
        ),
    ],
)
async def test_create_task_checks_its_arguments_and_adds_nothing(setup, args, error):
    board, ops, task = setup

    with pytest.raises(InvalidTask, match=error):
        await ops.handle("box:w6:p1", "create_task", args)

    assert [t.id for t in await board.tasks()] == [task.id]


@pytest.mark.parametrize(
    "args", [{"project": 2}, {"workflow": 3}, {"stage": "ready"}, {"column": "ready"}]
)
async def test_create_task_takes_no_project_workflow_or_column(setup, args):
    board, ops, _task = setup

    reply = await ops.handle("box:w6:p1", "create_task", {"title": "A", **args})

    made = await board.task(reply["task"]["id"])
    assert (made.project_id, made.workflow_id, made.stage) == (1, 1, "incoming")


@pytest.mark.parametrize("field", ["title", "description"])
async def test_a_task_holding_a_secret_s_value_is_refused_naming_it_and_nothing_is_added(
    guarded, field
):
    board, ops, task = guarded

    with pytest.raises(
        InvalidTask,
        match=rf"^That {field} holds the value of STRIPE_KEY: refer to it by name\.$",
    ):
        await ops.handle(
            "box:w6:p1",
            "create_task",
            {"title": "A", "description": "x", field: f"uses {STRIPE}"},
        )

    assert [t.id for t in await board.tasks()] == [task.id]
    assert await board.notes(task.id) == []


async def test_create_task_is_listed_among_the_ops(setup):
    _, ops, _ = setup

    with pytest.raises(
        InvalidTask, match=r"Unknown command 'nope'; use .*\bcreate_task\b"
    ):
        await ops.handle("box:w6:p1", "nope", {})


async def test_show_says_which_task_a_task_came_from_and_only_its_number_once_that_one_is_deleted(
    setup,
):
    board, ops, task = setup
    made = await ops.handle("box:w6:p1", "create_task", {"title": "Elsewhere"})
    plain = await board.create(1, "Plain")

    assert (await ops.handle("box:w6:p1", "show", {"id": made["task"]["id"]}))[
        "from_task"
    ] == {"id": task.id, "title": "Fix login"}
    assert (await ops.handle("box:w6:p1", "show", {}))["from_task"] is None
    assert (await ops.handle("box:w6:p1", "show", {"id": plain.id}))[
        "from_task"
    ] is None

    await board.unlink_agent(task.id, AgentLink("box:w6:p1"))
    await board.link_agent(plain.id, AgentLink("box:w6:p1"))
    await board.delete(task.id)
    assert (await ops.handle("box:w6:p1", "show", {"id": made["task"]["id"]}))[
        "from_task"
    ] == {"id": task.id}
