"""The operations of a run's agent on its own task (`WorkService.agent_task`), with the built-in roles of a workspace
and its `work` feature: the session's owner calls them (ABI's MCP route, with the session's key), at most with their own
rights. The task is the one linked to the session, in the project of the session's container, never one the agent
names; the board refuses what an agent may not do (a gate of `you`, a task of another project)."""

import base64
import dataclasses
import hashlib
import json
import time
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import (
    NEXUS,
    IAMHarness,
    statement,
)
from naas_abi_core.services.source_control.iam_catalog import CATALOG as SC_CATALOG
from naas_abi_core.services.work import WorkService as work_service
from naas_abi_core.services.work.board.domain.models import AgentLink
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkRefused,
)
from naas_abi_core.services.work.WorkService import NO_LINKED_TASK, WorkService

WS = "ws-1"
REPOSITORY = "acme/web"  # where the tasks of these tests land, placed in the workspace
# Nexus's workspaces and their feature switches, as Nexus declares them.
NEXUS_FEATURES = ActionCatalog(
    service="nexus",
    version=NEXUS.version + 1,
    resource_types=(
        *NEXUS.resource_types,
        ResourceType("feature", id="opaque", policy_only=True),
    ),
    actions=(*NEXUS.actions, ActionSpec("UseFeature", "read", ("feature",))),
)


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def h() -> IAMHarness:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(NEXUS_FEATURES)
    iam._register_catalog(CATALOG)
    return IAMHarness(iam)


@pytest.fixture
def history() -> InMemoryHistory:
    return InMemoryHistory()


class _Audit:
    def __init__(self) -> None:
        self.emitted: list = []

    def emit(self, event) -> None:
        self.emitted.append(event)


@pytest.fixture
def audit() -> _Audit:
    return _Audit()


@pytest.fixture
def work(h, history, audit, work_store, object_storage) -> Iterator[WorkService]:
    # A long lease: a busy machine never loses it during a call.
    host = WorkHost(work_store, object_storage, lease_seconds=30.0)
    service = WorkService(host, history)
    service.set_services(IEngine.Services(iam=h.iam, events=audit))  # type: ignore[arg-type]
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield service
    finally:
        host.stop()


def _uses_work(h: IAMHarness, principal_id: str, workspace: str) -> None:
    h.grant(
        principal_id,
        statement("Allow", ["nexus:UseFeature"], ["${scope}/nexus:feature/work"]),
        scope=workspace,
    )


@pytest.fixture
def people(h):
    workspace = h.register(WS)
    found = {}
    for role in ("viewer", "member", "admin"):
        found[role] = h.user(role)
        h.attach(f"builtin.{role}", found[role].id, workspace)
        _uses_work(h, found[role].id, workspace)
    found["max"] = h.user("max")  # another member
    h.attach("builtin.member", found["max"].id, workspace)
    _uses_work(h, found["max"].id, workspace)
    # A member of the workspace who may not use Work there.
    found["no_work"] = h.user("no_work")
    h.attach("builtin.member", found["no_work"].id, workspace)
    # The admin of another workspace, where the others have no role.
    other = h.register("ws-2")
    found["stranger"] = h.user("stranger")
    h.attach("builtin.admin", found["stranger"].id, other)
    _uses_work(h, found["stranger"].id, other)
    return found


def may_not_merge(h: IAMHarness, person) -> None:
    """The repository is in the workspace, where each member may merge: this one is denied it."""
    h.iam._register_catalog(SC_CATALOG)
    canonical = ServiceGuard(SC_CATALOG, lambda: h.iam).canonical_id("repo", REPOSITORY)
    workspace = h.iam.container("nexus", "workspace", WS)
    for name in (canonical, f"{canonical}/*"):
        h.admin("put_placement", "source_control", name, workspace)
    h.grant(person.id, statement("Deny", ["source_control:Merge"], ["*"]))


def link(work: WorkService, task_id: int, session: str, stage: str, agent: str) -> None:
    """The run's session of `agent`, linked to the task for `stage`, as the stage engine links it."""
    work._in(
        WS,
        lambda w: w.board.link_agent(
            task_id, AgentLink(session), stage, as_agent=agent
        ),
    )


@pytest.fixture
def board(h, work, people):
    """A project with a task in Build, its session `ses_build` linked; the session's container."""
    with h.as_(people["admin"]):
        project = work.create_project(WS, NewProject("web"))
        other = work.create_project(WS, NewProject("api"))
        task = work.create_task(
            project.id, NewTask("Fix the login", stage="in_progress")
        )
        elsewhere = work.create_task(other.id, NewTask("Elsewhere", stage="ready"))
    link(work, task.id, "ses_build", "in_progress", "build")
    container = h.iam.container("work", "project", str(project.id))
    assert container is not None
    return SimpleNamespace(
        project=project,
        other=other,
        task=task,
        elsewhere=elsewhere,
        container=container,
        other_container=h.iam.container("work", "project", str(other.id)),
    )


def call(work, b, op, session="ses_build", container=None, **args):
    return work.agent_task(session, container or b.container, op, args)


def test_an_agent_reads_notes_describes_and_summarizes_its_own_task(
    h, work, people, board, history
):
    b = board
    with h.as_(people["member"]):
        shown = call(work, b, "show")
        assert shown["id"] == b.task.id and shown["stage"] == "in_progress"
        assert (
            call(work, b, "note", body="Started on it.")["notes"][-1]["body"]
            == "Started on it."
        )
        assert (
            call(work, b, "describe", description="Fix it well.")["description"]
            == "Fix it well."
        )
        assert (
            call(work, b, "summary", text="Fixed the form.")["summary"]
            == "Fixed the form."
        )
        comment = {
            "path": "src/login.py",
            "line": 3,
            "commit": "a" * 40,
            "text": "check(password)",
            "body": "This misses the empty password.",
        }
        [pinned] = call(work, b, "note_at", comment=comment)["notes"][-1]["comments"]
        assert pinned["path"] == "src/login.py" and pinned["body"] == comment["body"]
        listed = call(work, b, "workflow")
        assert listed["id"] == b.task.id and listed["workflow"]["name"]
        kept = call(work, b, "workflow", name=listed["workflow"]["name"])
        assert kept["changed"] is False
    recorded = [(who, action) for who, action, _ in history.records]
    member = people["member"].id
    for action in (
        "agent_note",
        "agent_note_at",
        "agent_describe",
        "agent_summary",
        "agent_workflow",
    ):
        assert (member, action) in recorded
    # Reads are not recorded.
    assert (member, "agent_show") not in recorded
    note = next(a for _, action, a in history.records if action == "agent_note")
    assert note == {
        "workspace": WS,
        "project": b.project.id,
        "task": b.task.id,
        "session": "ses_build",
    }


def test_an_agent_attaches_files_lists_and_reads_them(h, work, people, board, history):
    b = board
    data = b"hello agent"
    with h.as_(people["member"]):
        started = call(
            work,
            b,
            "upload_start",
            files=[
                {
                    "name": "notes.txt",
                    "content_type": "text/plain",
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            ],
        )
        upload = started["upload"]
        call(
            work,
            b,
            "upload_chunk",
            upload=upload,
            file=0,
            offset=0,
            data=base64.b64encode(data).decode(),
        )
        [attached] = call(work, b, "upload_finish", upload=upload)["files"]
        [listed] = call(work, b, "files")["files"]
        assert listed["id"] == attached["id"] and listed["name"] == "notes.txt"
        chunk = call(work, b, "file", id=listed["id"], offset=0)
        assert base64.b64decode(chunk["data"]) == data
    # The attach is recorded, not each staged part of it.
    assert [a for _, a, _ in history.records if a.startswith("agent_upload")] == [
        "agent_upload_finish"
    ]


def test_an_agent_adds_a_task_to_its_project(h, work, people, board, history, audit):
    b = board
    with h.as_(people["member"]):
        made = call(work, b, "create_task", title="Clean the CSS")
        assert made["id"] == b.task.id and made["task"]["title"] == "Clean the CSS"
    with h.as_(people["admin"]):
        assert work.get_task(made["task"]["id"]).task.title == "Clean the CSS"
    [record] = [a for _, action, a in history.records if action == "agent_create_task"]
    assert record["task"] == b.task.id and record["made"] == [made["task"]["id"]]
    [created] = [e for e in audit.emitted if e.operation == "agent_create_task"]
    assert (type(created).__name__, created.made) == (
        "WorkTaskCreated",
        str(made["task"]["id"]),
    )
    assert "Clean the CSS" not in repr(created)


def test_a_task_an_agent_proposes_to_the_coordinator_is_audited_as_proposed():
    """With the project's coordinator on, `create_task` makes a proposal and no task: its event says so, by the
    proposal's id; once the coordinator files it, `proposal_file` says which task it made."""
    from naas_abi_core.services.work.ontologies.modules.WorkEventOntology import (
        work_event,
    )
    from naas_abi_core.services.work.WorkService import _agent_task_targets

    done = {"id": 44, "proposal": {"id": 9, "title": "Clean the CSS"}}
    ids = {"workspace": "w", "task": 44, **_agent_task_targets("create_task", {}, done)}
    assert ids == {"workspace": "w", "task": 44, "proposal": 9}
    proposed = work_event("agent_create_task", ids, "usr_mia")
    assert proposed is not None
    assert (type(proposed).__name__, proposed.proposal_id, proposed.made) == (
        "WorkTaskProposed",
        "9",
        None,
    )
    # Filed at once (the coordinator could not take it): a task, so created.
    done["task"] = {"id": 46, "title": "Clean the CSS"}
    ids = {"workspace": "w", "task": 44, **_agent_task_targets("create_task", {}, done)}
    filed = work_event("agent_create_task", ids, "usr_mia")
    assert filed is not None
    assert (type(filed).__name__, filed.made, filed.proposal_id) == (
        "WorkTaskCreated",
        "46",
        "9",
    )


def test_a_scoping_agent_splits_its_task_and_its_family_notes_each_other(
    h, work, people, board, history, audit
):
    b = board
    with h.as_(people["admin"]):
        scoped = work.create_task(b.project.id, NewTask("Plan it", stage="scoping"))
    link(work, scoped.id, "ses_scope", "scoping", "scoping")
    with h.as_(people["member"]):
        split = call(
            work,
            b,
            "split",
            session="ses_scope",
            plan="=== The API\nBuild it.\n=== The page\nShow it.\n",
        )
        assert split["id"] == scoped.id and split["kept"] == []
        family = call(work, b, "family", session="ses_scope")
        assert family["parent"]["id"] == scoped.id
        subtasks = [s["id"] for s in family["subtasks"]]
        assert len(subtasks) == 2
    with h.as_(people["admin"]):
        stage = work.get_task(subtasks[0]).task.stage
    link(work, subtasks[0], "ses_sub", stage, "build")
    with h.as_(people["member"]):
        noted = call(
            work, b, "note_to", session="ses_sub", task=scoped.id, body="Done here."
        )
        assert noted == {"id": scoped.id}
        # A subtask's agent adds a sibling.
        added = call(work, b, "add_subtask", session="ses_sub", title="The docs")
        assert added["id"] == scoped.id and added["sibling"] is True
        family = call(work, b, "family", session="ses_scope")
        assert added["subtask"]["id"] in [s["id"] for s in family["subtasks"]]
    # `note_to` is checked on its target: a viewer may not add a note there.
    with h.as_(people["viewer"]), pytest.raises(PermissionDeniedError):
        call(work, b, "note_to", session="ses_sub", task=scoped.id, body="Seen.")
    # The records name what each change reached.
    records = {action: a for _, action, a in history.records}
    assert records["agent_split"]["task"] == scoped.id
    assert sorted(records["agent_split"]["made"]) == sorted(subtasks)
    assert records["agent_note_to"]["task"] == subtasks[0]
    assert records["agent_note_to"]["target"] == scoped.id
    assert records["agent_add_subtask"]["made"] == [added["subtask"]["id"]]
    # Each change is audited as its owner's, by ids: never a plan's or a note's text.
    events = {e.operation: e for e in audit.emitted}
    member = people["member"].id
    split_event = events["agent_split"]
    assert (type(split_event).__name__, split_event.user, split_event.task_id) == (
        "WorkTaskCreated",
        member,
        str(scoped.id),
    )
    assert sorted(split_event.made.split(",")) == sorted(str(s) for s in subtasks)
    noted_event = events["agent_note_to"]
    assert (type(noted_event).__name__, noted_event.target) == (
        "WorkNoteAdded",
        str(scoped.id),
    )
    assert events["agent_add_subtask"].made == str(added["subtask"]["id"])
    for text in ("Build it", "Show it", "Done here", "The docs"):
        assert text not in repr(audit.emitted)


def test_an_agent_moves_its_task_along_an_edge_of_agents(
    h, work, people, board, history
):
    b = board
    with h.as_(people["member"]):
        moved = call(work, b, "move", stage="review")
        assert moved["stage"] == "review" and moved["moved"] is True
    assert (people["member"].id, "agent_move") in [
        (w, a) for w, a, _ in history.records
    ]


def test_a_member_s_agent_approves_its_task_with_no_approve_stage(
    h, work, people, board
):
    """Security approves its task on an edge of agents: a Member holds `MoveTask` and not `ApproveStage`."""
    b = board
    with h.as_(people["admin"]):
        task = work.create_task(b.project.id, NewTask("Check it", stage="security"))
    link(work, task.id, "ses_sec", "security", "security")
    with h.as_(people["member"]):
        with pytest.raises(WorkInvalid, match="waits for no approval"):
            work.approve_stage(task.id)
        approved = call(work, b, "approve", session="ses_sec")
        assert approved["id"] == task.id
        assert approved["stage"] == "qa" and approved["moved"] is True
        assert approved["approval"] is True


def test_an_agent_takes_no_gate_of_you(h, work, people, board):
    b = board
    with h.as_(people["admin"]):
        task = work.create_task(b.project.id, NewTask("Try it", stage="qa"))
    link(work, task.id, "ses_qa", "qa", "qa")
    with h.as_(people["admin"]):
        # Even an approver's agent: QA to Done waits for a person.
        with pytest.raises(WorkInvalid):
            call(work, b, "move", session="ses_qa", stage="done")
        assert work.get_task(task.id).task.stage == "qa"


def test_an_agent_reads_a_task_of_its_project_and_no_other(h, work, people, board):
    b = board
    with h.as_(people["admin"]):
        sibling = work.create_task(b.project.id, NewTask("Next", stage="ready"))
    with h.as_(people["member"]):
        assert call(work, b, "show", id=sibling.id)["id"] == sibling.id
        with pytest.raises(WorkInvalid, match="isn't a task of this project"):
            call(work, b, "show", id=b.elsewhere.id)
        with pytest.raises(WorkInvalid, match="isn't a task of this project"):
            call(work, b, "show", id=99999)


def test_a_task_of_another_workspace_reads_as_one_that_does_not_exist(
    h, work, people, board
):
    """The owner may not read it, and the agent learns not even that it exists: `show` and `note_to` refuse it with the
    words of a missing id, never with a refusal of rights."""
    b = board
    with h.as_(people["stranger"]):
        project = work.create_project("ws-2", NewProject("theirs"))
        foreign = work.create_task(project.id, NewTask("Theirs", stage="ready"))
    with h.as_(people["admin"]):
        scoped = work.create_task(b.project.id, NewTask("Plan it", stage="scoping"))
    link(work, scoped.id, "ses_scope", "scoping", "scoping")
    with h.as_(people["member"]):
        call(work, b, "split", session="ses_scope", plan="=== The API\nBuild it.\n")
        [subtask] = call(work, b, "family", session="ses_scope")["subtasks"]
    with h.as_(people["admin"]):
        stage = work.get_task(subtask["id"]).task.stage
    link(work, subtask["id"], "ses_sub", stage, "build")
    with h.as_(people["member"]):
        refusals = []
        for task_id in (foreign.id, 99999):
            with pytest.raises(WorkInvalid) as shown:
                call(work, b, "show", id=task_id)
            with pytest.raises(WorkInvalid) as noted:
                call(work, b, "note_to", session="ses_sub", task=task_id, body="Hi")
            refusals.append(
                (
                    str(shown.value).replace(str(task_id), "N"),
                    str(noted.value).replace(str(task_id), "N"),
                )
            )
        assert refusals[0] == refusals[1]


def test_a_session_with_no_linked_task_or_in_another_project_gets_nothing(
    h, work, people, board
):
    b = board
    with h.as_(people["member"]):
        with pytest.raises(WorkNotFound, match=NO_LINKED_TASK):
            call(work, b, "show", session="ses_nobody")
        # The container of another project: the session's task is not there.
        with pytest.raises(WorkNotFound, match=NO_LINKED_TASK):
            call(work, b, "show", container=b.other_container)
        workspace = h.iam.container("nexus", "workspace", WS)
        for container in (
            workspace,
            "not a container",
            f"{workspace}/work:project/99999",
        ):
            with pytest.raises(WorkNotFound, match=NO_LINKED_TASK):
                call(work, b, "note", container=container, body="Hi")


def test_an_owner_without_the_action_or_the_work_feature_is_refused(
    h, work, people, board
):
    b = board
    with h.as_(people["viewer"]):
        assert call(work, b, "show")["id"] == b.task.id
        for op, args in (
            ("note", {"body": "Seen."}),
            ("summary", {"text": "x"}),
            ("describe", {"description": "x"}),
            ("move", {"stage": "review"}),
            ("create_task", {"title": "More"}),
            ("upload_start", {"files": []}),
        ):
            with pytest.raises(PermissionDeniedError):
                call(work, b, op, **args)
    # Checked before the link is read: a session with no task gives the same refusal.
    for session in ("ses_build", "ses_nobody"):
        with (
            h.as_(people["no_work"]),
            pytest.raises(PermissionDeniedError, match="may not use Work"),
        ):
            call(work, b, "show", session=session)
    with h.as_(people["admin"]):
        assert work.get_task(b.task.id).task.stage == "in_progress"


@pytest.mark.parametrize("op", ["land", "secrets", "secret_values", "nothing"])
def test_landing_the_secrets_and_unknown_operations_are_refused(
    h, work, people, board, op
):
    with h.as_(people["admin"]), pytest.raises(WorkInvalid):
        call(work, board, op)


def test_a_change_is_checked_with_the_keys_scope_and_what_follows_runs_without_it(
    h, work, people, board, monkeypatch
):
    """The key of one session holds no right to start another: the next column's agent starts as the owner, once the
    narrowed call was allowed the move. A read keeps the narrowing."""
    b = board
    seen = {}
    ops = work._in(WS, _agent_ops)
    handle = ops.handle

    async def handling(session, op, args, **given):
        seen[op] = current_call_context()
        return await handle(session, op, args, **given)

    monkeypatch.setattr(ops, "handle", handling)

    def narrowed(*actions):
        return dataclasses.replace(
            current_call_context(),
            scope=({"effect": "Allow", "actions": list(actions), "resources": ["*"]},),
            token_id="t-1",
        )

    with h.as_(people["member"]):
        reads = narrowed("nexus:UseFeature", "work:GetTask")
        moves = narrowed("nexus:UseFeature", "work:MoveTask")
        with use_call_context(reads):
            call(work, b, "show")
            # The scope decides first: this key may only read.
            with pytest.raises(PermissionDeniedError):
                call(work, b, "move", stage="review")
        assert "move" not in seen
        with use_call_context(moves):
            assert call(work, b, "move", stage="review")["moved"] is True
    assert seen["show"].scope == reads.scope
    assert seen["move"].scope is None and seen["move"].token_id is None
    assert seen["move"].user == seen["show"].user == moves.user
    assert seen["move"].principal == moves.principal


@pytest.mark.parametrize("op, args", [("move", {"stage": "review"}), ("approve", {})])
def test_an_agents_move_that_lands_needs_its_owners_right_to_land(
    h, work, people, board, monkeypatch, op, args
):
    """The right to merge is the right to land: a person who may not merge into the repository may not land a task
    there, and their agent may not either. Another member's agent may."""
    b = board
    asked = []
    may_not_merge(h, people["member"])

    async def lands(_work, task, _workflow, target):
        asked.append((task.id, target))
        return (REPOSITORY, None)

    monkeypatch.setattr(work_service, "_lands_on_entering", lands)
    with h.as_(people["admin"]):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        definition = json.loads(json.dumps(standard.definition))
        for edge in definition["edges"]:
            if edge["from"] == "in_progress" and edge["to"] == "review":
                edge["approves"] = True
        work.update_workflow(WS, standard.id, definition, standard.version)

    with h.as_(people["member"]), pytest.raises(PermissionDeniedError) as refused:
        call(work, b, op, **args)

    assert isinstance(refused.value, WorkRefused)
    assert refused.value.action == "source_control:Merge"
    assert str(refused.value) == (
        f"You may not land #{b.task.id}: you don't have the right to merge into acme/web (source_control:Merge). "
        "An administrator of its workspace can give you that right."
    )
    assert asked == [(b.task.id, "review")]
    with h.as_(people["admin"]):
        assert work.get_task(b.task.id).task.stage == "in_progress"
    with h.as_(people["max"]):
        assert call(work, b, op, **args)["stage"] == "review"


@pytest.fixture
def landing(h, work, people, monkeypatch):
    """Two agents of Review vote, and agents may move Review to the column that lands. Each task lands in `places`, the
    last one again and again. `asked` holds each place a move was about to land in."""
    with h.as_(people["admin"]):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        definition = json.loads(json.dumps(standard.definition))
        review = next(c for c in definition["columns"] if c["id"] == "review")
        docs = json.loads(json.dumps(review["agents"][0]))
        review["agents"].append({**docs, "id": "docs", "name": "Docs"})
        done = next(c["id"] for c in definition["columns"] if c.get("lands"))
        edges = definition["edges"]
        ahead = next(e for e in edges if (e["from"], e["to"]) == ("review", "security"))
        definition["edges"] = [
            e
            for e in edges
            if (e["from"], e["to"]) not in (("review", done), ("review", "qa"))
        ] + [{**ahead, "to": to, "by": "agents"} for to in (done, "qa")]
        work.update_workflow(WS, standard.id, definition, standard.version)

    may_not_merge(h, people["member"])
    world = SimpleNamespace(done=done, places=[(REPOSITORY, None)], asked=[])

    async def lands(_work, _task, workflow, target):
        if target != workflow.landing:
            return None
        at = min(len(world.asked), len(world.places) - 1)
        world.asked.append(world.places[at])
        return world.places[at]

    monkeypatch.setattr(work_service, "_lands_on_entering", lands)

    async def itself(w):
        return w

    board = work._in(WS, itself).board
    sessions = board._sessions

    class Live:
        def __getattr__(self, name):
            return getattr(sessions, name)

        async def started(self, _task):
            return {"review": True, "docs": True}

    monkeypatch.setattr(board, "_sessions", Live())
    return world


def in_review(h, work, people, board):
    with h.as_(people["admin"]):
        task = work.create_task(board.project.id, NewTask("Votes", stage="review"))
    link(work, task.id, "ses_a", "review", "review")
    link(work, task.id, "ses_b", "review", "docs")
    return task


def test_the_vote_that_ends_a_dispute_lands_only_for_an_owner_who_may_land(
    h, work, people, board, landing
):
    """While agents disagree the task is held, so nothing lands it: the vote that ends the dispute does."""
    task = in_review(h, work, people, board)

    def vote(session, stage):
        return call(work, board, "move", session=session, stage=stage)

    def stage():
        with h.as_(people["admin"]):
            return work.get_task(task.id).task.stage

    with h.as_(people["member"]):
        vote("ses_a", "security")
        assert vote("ses_b", "qa")["moved"] is False  # a dispute
        # A vote for the column that lands, which leaves the task where it is, is a member's agent's too.
        assert vote("ses_b", landing.done)["moved"] is False
        assert landing.asked == []
        with pytest.raises(PermissionDeniedError) as refused:
            vote("ses_a", landing.done)
    assert refused.value.action == "source_control:Merge"
    assert landing.asked == [(REPOSITORY, None)]
    assert stage() == "review"

    # The refused vote was not kept: the agents may still agree on another column.
    with h.as_(people["member"]):
        ballot = call(work, board, "show", session="ses_a")["ballot"]
        votes = {v["agent"]: v["to"] for v in ballot["votes"]}
        assert votes == {"review": "security", "docs": landing.done}

    # Another member, who may merge.
    with h.as_(people["max"]):
        assert vote("ses_a", landing.done)["stage"] == landing.done


def test_a_vote_that_comes_between_the_checks_and_the_move_lands_nothing_for_a_member(
    h, work, people, board, landing, monkeypatch
):
    """The move itself asks for the right to land: what changed just before it counts."""
    task = in_review(h, work, people, board)
    ops = work._in(WS, _agent_ops)
    handle = ops.handle
    tries = []

    async def agreed_meanwhile(session, op, args, **given):
        tries.append(op)
        if len(tries) == 1:  # the other agent's vote, once this call passed its checks
            await handle("ses_b", "move", {"stage": landing.done})
        return await handle(session, op, args, **given)

    with h.as_(people["member"]):
        call(work, board, "move", session="ses_a", stage="security")
        call(work, board, "move", session="ses_b", stage="qa")
        monkeypatch.setattr(ops, "handle", agreed_meanwhile)
        with pytest.raises(PermissionDeniedError) as refused:
            call(work, board, "move", session="ses_a", stage=landing.done)

    assert refused.value.action == "source_control:Merge"
    with h.as_(people["admin"]):
        assert work.get_task(task.id).task.stage == "review"


def test_a_move_lands_only_in_the_place_its_owner_was_checked_for(
    h, work, people, board, landing, monkeypatch
):
    """The project's repository changes between the check and the move: the right to merge is asked for the new one."""
    first, second = ("acme/web", 1), ("acme/api", 2)
    merges = []
    refused_in = {"acme/api"}

    def may_merge(repository, number, what):
        merges.append((repository, number))
        if repository in refused_in:
            raise PermissionDeniedError("source_control:Merge", repository)

    monkeypatch.setattr(work, "_require_merge", may_merge)
    landing.places = [first, second]
    task = in_review(h, work, people, board)
    with h.as_(people["admin"]):
        call(work, board, "move", session="ses_b", stage=landing.done)
        with pytest.raises(PermissionDeniedError) as refused:
            call(work, board, "move", session="ses_a", stage=landing.done)
        assert refused.value.action == "source_control:Merge"
        assert merges == [first, second]
        assert work.get_task(task.id).task.stage == "review"

        # A place that never settles ends the call, with nothing moved.
        refused_in.clear()
        landing.places = [("acme/web", n) for n in range(20)]
        with pytest.raises(WorkConflict, match="try again"):
            call(work, board, "move", session="ses_a", stage=landing.done)
        assert work.get_task(task.id).task.stage == "review"

        landing.places = [first]
        moved = call(work, board, "move", session="ses_a", stage=landing.done)
        assert moved["stage"] == landing.done


def test_a_call_before_its_run_links_the_session_waits_for_the_link(
    h, work, people, board, monkeypatch
):
    """The agent of a run has its brief before its session is linked to the task."""
    b = board
    reads = []

    async def itself(w):
        return w

    here = work._in(WS, itself)

    async def starting(project_id, session_id):
        reads.append((project_id, session_id))
        if len(reads) == 2:
            await here.board.link_agent(
                b.task.id, AgentLink("ses_new"), "in_progress", as_agent="build"
            )
        return True

    monkeypatch.setattr(here.runs, "may_be_starting", starting)
    with h.as_(people["member"]):
        assert call(work, b, "show", session="ses_new")["id"] == b.task.id
        assert reads == [(b.project.id, "ses_new")] * 2
        # A run that never links it: the call gives up.
        monkeypatch.setattr(work_service, "LINK_SECONDS", 0.3)
        with pytest.raises(WorkNotFound, match=NO_LINKED_TASK):
            call(work, b, "show", session="ses_never")


def test_the_wait_for_the_link_reads_less_and_less_often(
    h, work, people, board, monkeypatch
):
    """A session of no task waits too while another run starts: it must not read the store all the time."""
    clock, pauses = [0.0], []

    def sleep(seconds):
        pauses.append(seconds)
        clock[0] += seconds

    async def itself(w):
        return w

    async def starting(_project_id, _session_id):
        return True

    monkeypatch.setattr(work._in(WS, itself).runs, "may_be_starting", starting)
    monkeypatch.setattr(
        work_service,
        "time",
        SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep),
    )
    with h.as_(people["member"]), pytest.raises(WorkNotFound, match=NO_LINKED_TASK):
        call(work, board, "show", session="ses_nobody")

    assert pauses[:4] == [0.1, 0.2, 0.4, 0.8] and max(pauses) == 2.0
    assert len(pauses) < 12 and sum(pauses) >= work_service.LINK_SECONDS


def test_a_link_made_between_the_two_reads_is_found(
    h, work, people, board, monkeypatch
):
    b = board

    async def itself(w):
        return w

    here = work._in(WS, itself)

    async def just_linked(_project_id, _session_id):
        await here.board.link_agent(
            b.task.id, AgentLink("ses_new"), "in_progress", as_agent="build"
        )
        return False

    monkeypatch.setattr(here.runs, "may_be_starting", just_linked)
    with h.as_(people["member"]):
        assert call(work, b, "show", session="ses_new")["id"] == b.task.id


def test_a_session_of_no_run_is_refused_at_once(h, work, people, board, monkeypatch):
    def never(_seconds):
        raise AssertionError("it waited")

    # The task of `board` starts a build: while that one may be starting, a session waits for its link.
    work.host.run_settled()
    monkeypatch.setattr(work_service.time, "sleep", never)
    with h.as_(people["member"]), pytest.raises(WorkNotFound, match=NO_LINKED_TASK):
        call(work, board, "show", session="ses_nobody")


async def _agent_ops(work):
    return work.agent_ops
