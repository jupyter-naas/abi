"""`HostWaitFacts`: the platform's wait facts over every composed workspace. A workspace whose facts fail to read
gives its last ones, and never stops the others'."""

from dataclasses import dataclass
from datetime import UTC

import pytest

from naas_abi_core.services.work.coordinators.domain.models import CreatedTask
from naas_abi_core.services.work.host import organisation_adapters
from naas_abi_core.services.work.host.organisation_adapters import HostWaitFacts
from naas_abi_core.services.work.waits.domain.models import Facts, ProjectFact

pytestmark = pytest.mark.anyio


@dataclass
class Work:
    workspace: str


class Readings:
    """Each workspace's facts, or the failure of their read."""

    def __init__(self) -> None:
        self.failing: set[str] = set()
        self.reads = 0

    def facts_of(self, work: Work) -> "Reading":
        return Reading(self, work.workspace)


@dataclass
class Reading:
    readings: Readings
    workspace: str

    async def facts(self) -> Facts:
        self.readings.reads += 1
        if self.workspace in self.readings.failing:
            raise RuntimeError("the board does not answer")
        project = 1 if self.workspace == "ws-1" else 2
        return Facts(projects=(ProjectFact(project, self.workspace),))


async def no_agents() -> list:
    return []


async def test_a_workspace_that_fails_gives_its_last_facts_and_the_others_go_on(
    monkeypatch,
):
    readings = Readings()
    monkeypatch.setattr(organisation_adapters, "wait_facts", readings.facts_of)
    workspaces = [Work("ws-1"), Work("ws-2")]
    facts = HostWaitFacts(lambda: workspaces, no_agents)  # type: ignore[arg-type,return-value]

    first = await facts.facts()
    assert [p.workspace_id for p in first.projects] == ["ws-1", "ws-2"]

    readings.failing.add("ws-2")
    kept = await facts.facts()
    assert [p.workspace_id for p in kept.projects] == ["ws-1", "ws-2"]


async def test_a_workspace_that_never_read_is_left_out(monkeypatch):
    readings = Readings()
    readings.failing.add("ws-2")
    monkeypatch.setattr(organisation_adapters, "wait_facts", readings.facts_of)
    facts = HostWaitFacts(lambda: [Work("ws-1"), Work("ws-2")], no_agents)  # type: ignore[arg-type,return-value]

    read = await facts.facts()
    assert [p.workspace_id for p in read.projects] == ["ws-1"]


# A coordinator's own writes, checked as its person's own action


@dataclass
class Card:
    project_id: int


class Board:
    async def task(self, task_id: int) -> Card:
        return Card(7)


@dataclass
class TaskWork:
    board: Board


class TaskScope:
    """Task 44 in project 7. The host follows no session: its agent's has ended."""

    def __init__(self) -> None:
        self.work = TaskWork(Board())

    async def of_task(self, task_id: int):
        return self.work if task_id == 44 else None

    async def of_project(self, project_id: int):
        return self.work if project_id == 7 else None

    async def of_session(self, session_id: str):
        return None


class Recording:
    """The board's task agents: what ran."""

    def __init__(self) -> None:
        self.ran: list[str] = []

    async def restart(self, task_id, agent):
        self.ran.append("restart")

    async def resume(self, task_id, run_id):
        self.ran.append("resume")

    async def remind(self, task_id, run_id):
        self.ran.append("remind")

    async def link(self, task_id, other_id, lands, who):
        self.ran.append("link")
        return True

    async def subtask(self, parent_id, title, description, after, who):
        self.ran.append("subtask")
        return 45

    async def retry_landing(self, task_id):
        self.ran.append("retry_landing")

    async def reopen_pull(self, task_id):
        self.ran.append("reopen_pull")
        return 3

    async def note(self, task_id, author, body):
        self.ran.append("note")

    async def move(self, task_id, column, expect, who):
        self.ran.append("move")

    async def unlink(self, task_id, other_id, who):
        self.ran.append("unlink")
        return True

    async def new_task(
        self, project_id, title, description, column, who, key=None, owner=None
    ):
        self.ran.append("new_task")
        return CreatedTask(46, title, "Ready")


class Rights:
    def __init__(self, *denied: str) -> None:
        self.denied = set(denied)
        self.asked: list[tuple[str, int, int | None]] = []

    async def may(self, action, project_id, task_id=None):
        self.asked.append((action, project_id, task_id))
        return action not in self.denied


@pytest.mark.parametrize(
    ("verb", "call"),
    [
        ("restart", lambda agents: agents.restart(44, "builder")),
        ("resume", lambda agents: agents.resume(44, "s44-1")),
        ("remind", lambda agents: agents.remind(44, "s44-1")),
    ],
)
async def test_a_coordinator_starts_no_agent_its_person_may_not_start(
    monkeypatch, verb, call
):
    """Its person may not start a run (`StartRun`) on the task: a restart, a resume or a reminder of its agent is
    refused, saying which right, and nothing runs. Allowed, it runs."""
    inner = Recording()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner)
    denied = Rights("StartRun")
    agents = organisation_adapters.CheckedTaskAgents(TaskScope(), None, denied)  # type: ignore[arg-type]

    with pytest.raises(organisation_adapters.ActionRefused, match="work:StartRun"):
        await call(agents)
    assert inner.ran == [] and denied.asked == [("StartRun", 7, 44)]

    allowed = organisation_adapters.CheckedTaskAgents(TaskScope(), None, Rights())  # type: ignore[arg-type]
    await call(allowed)
    assert inner.ran == [verb]


async def test_a_coordinator_s_subtask_is_asked_on_a_new_task_of_the_project(
    monkeypatch,
):
    """A subtask is a create in the parent's project: checked on that project's new task (`task/-`), as a person's own
    create is, never on the parent's own resource."""
    inner = Recording()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner)
    rights = Rights()
    agents = organisation_adapters.CheckedTaskAgents(TaskScope(), None, rights)  # type: ignore[arg-type]

    await agents.subtask(44, "A part", "", (), "usr_mia")
    assert rights.asked == [("CreateTask", 7, None)] and inner.ran == ["subtask"]


@pytest.mark.parametrize(
    ("verb", "call"),
    [
        ("retry_landing", lambda agents: agents.retry_landing(44)),
        ("reopen_pull", lambda agents: agents.reopen_pull(44)),
    ],
)
async def test_a_coordinator_lands_nothing_its_person_may_not_land(
    monkeypatch, verb, call
):
    """A landing tried again, or a pull request opened again, needs `LandTask` on the task, as its person's own Retry
    does. The agent's account never holds it: the refusal says to ask a request with a `land` step."""
    inner = Recording()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner)
    denied = Rights("LandTask")
    agents = organisation_adapters.CheckedTaskAgents(TaskScope(), None, denied)  # type: ignore[arg-type]

    with pytest.raises(
        organisation_adapters.ActionRefused, match="work:LandTask"
    ) as refused:
        await call(agents)
    assert "a request that has a `land` step" in str(refused.value)
    assert inner.ran == [] and denied.asked == [("LandTask", 7, 44)]

    allowed = organisation_adapters.CheckedTaskAgents(TaskScope(), None, Rights())  # type: ignore[arg-type]
    await call(allowed)
    assert inner.ran == [verb]


async def test_a_coordinator_links_only_to_a_task_its_person_reads(monkeypatch):
    """As the person's own link: `LinkTasks` on the task, and `GetTask` on the other one."""
    inner = Recording()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner)
    denied = Rights("GetTask")
    agents = organisation_adapters.CheckedTaskAgents(TaskScope(), None, denied)  # type: ignore[arg-type]

    with pytest.raises(organisation_adapters.ActionRefused, match="work:GetTask"):
        await agents.link(44, 44, True, "usr_mia")
    assert inner.ran == []
    assert denied.asked == [("LinkTasks", 7, 44), ("GetTask", 7, 44)]


async def test_each_checked_write_of_a_coordinator_is_audited_by_its_ids(monkeypatch):
    """Each write done records `coordinator_<write>` with its ids, never its title, body or note text; a refused one
    records nothing."""
    inner = Recording()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner)
    audited: list[tuple[str, dict]] = []

    def audit(operation, ids):
        audited.append((operation, ids))

    denied = organisation_adapters.CheckedTaskAgents(
        TaskScope(),
        None,
        Rights("AddNote"),
        audit=audit,  # type: ignore[arg-type]
    )
    with pytest.raises(organisation_adapters.ActionRefused):
        await denied.note(44, "usr_mia", "A secret note")
    assert audited == []

    agents = organisation_adapters.CheckedTaskAgents(
        TaskScope(),
        None,
        Rights(),
        audit=audit,  # type: ignore[arg-type]
    )
    await agents.restart(44, "builder")
    await agents.resume(44, "s44-1")
    await agents.remind(44, "s44-1")
    await agents.note(44, "usr_mia", "A secret note")
    await agents.subtask(44, "A secret title", "", (), "usr_mia")
    await agents.move(44, "review", "in_progress", "usr_mia")
    await agents.retry_landing(44)
    await agents.reopen_pull(44)
    await agents.new_task(7, "A secret title", "A secret body", None, "usr_mia")
    await agents.link(44, 44, True, "usr_mia")
    await agents.unlink(44, 44, "usr_mia")
    assert audited == [
        ("coordinator_restart", {"task": 44}),
        ("coordinator_resume", {"task": 44, "run": "s44-1"}),
        ("coordinator_remind", {"task": 44, "run": "s44-1"}),
        ("coordinator_note", {"task": 44}),
        ("coordinator_subtask", {"task": 45, "other": 44}),
        ("coordinator_move", {"task": 44, "source": "in_progress", "target": "review"}),
        ("coordinator_retry_landing", {"task": 44}),
        ("coordinator_reopen_pull", {"task": 44}),
        ("coordinator_new_task", {"project": 7, "task": 46}),
        ("coordinator_link", {"task": 44, "other": 44, "kind": "lands"}),
        ("coordinator_unlink", {"task": 44, "other": 44}),
    ]
    assert "secret" not in repr(audited)


class ProposalBoard:
    """The board's side of a settled proposal: what it wrote."""

    def __init__(self) -> None:
        self.wrote: list[str] = []

    async def file(self, proposal, author, note):
        self.wrote.append("file")
        return 46, "Incoming"

    async def subtask(self, proposal, parent_id, note):
        self.wrote.append("subtask")
        return 47

    async def note(self, task_id, author, body):
        self.wrote.append("note")


async def test_each_write_of_a_settled_proposal_is_audited_by_its_ids(monkeypatch):
    """A coordinator's settled proposal records `proposal_<write>` with its ids and the person whose agent proposed
    it: never the proposal's title, description or the note's text."""
    from datetime import datetime

    from naas_abi_core.services.work.coordinators.domain.proposal_models import (
        Proposal,
    )

    board = ProposalBoard()
    monkeypatch.setattr(organisation_adapters, "_joined", lambda *a: board)
    audited: list[tuple[str, dict]] = []

    def audit(operation, ids):
        audited.append((operation, ids))

    tasks = organisation_adapters.OrganisationProposalTasks(
        TaskScope(),
        audit=audit,  # type: ignore[arg-type]
    )
    proposal = Proposal(
        id=3,
        project_id=7,
        origin_id=44,
        by="s-44",
        title="A secret title",
        description="A secret body",
        at=datetime(2026, 1, 1, tzinfo=UTC),
        person="usr_mia",
    )
    assert await tasks.file(proposal, "coordinator", "A secret note") == (
        46,
        "Incoming",
    )
    assert await tasks.subtask(proposal, 44, "A secret note") == 47
    await tasks.note(44, "coordinator", "A secret note")
    # A task that is gone: refused, nothing written, nothing audited.
    with pytest.raises(organisation_adapters.ProposalRefused):
        await tasks.note(99, "coordinator", "A secret note")
    assert board.wrote == ["file", "subtask", "note"]
    assert audited == [
        (
            "proposal_file",
            {"project": 7, "task": 46, "proposal": 3, "person": "usr_mia"},
        ),
        (
            "proposal_subtask",
            {"project": 7, "task": 47, "other": 44, "proposal": 3, "person": "usr_mia"},
        ),
        ("proposal_note", {"task": 44}),
    ]
    assert "secret" not in repr(audited)


def test_the_events_of_a_settled_proposal_are_those_of_its_actions():
    from naas_abi_core.services.work.ontologies.modules.WorkEventOntology import (
        OPERATION_EVENTS,
        work_event,
    )

    for write, event in (
        ("proposal_file", "WorkTaskCreated"),
        ("proposal_subtask", "WorkTaskCreated"),
        ("proposal_note", "WorkNoteAdded"),
    ):
        assert OPERATION_EVENTS[write].__name__ == event
    made = work_event(
        "proposal_file",
        {
            "workspace": "w",
            "project": 7,
            "task": 46,
            "proposal": 3,
            "person": "usr_mia",
        },
        "usr_mia",
    )
    assert made is not None
    assert (made.task_id, made.proposal_id, made.person) == ("46", "3", "usr_mia")


async def test_a_coordinator_s_link_that_changes_nothing_is_not_audited(monkeypatch):
    """A link already there, or an unlink of no link: the board says False, and no event is written."""

    class Unchanged(Recording):
        async def link(self, task_id, other_id, lands, who):
            self.ran.append("link")
            return False

        async def unlink(self, task_id, other_id, who):
            self.ran.append("unlink")
            return False

    inner = Unchanged()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner)
    audited: list[tuple[str, dict]] = []
    agents = organisation_adapters.CheckedTaskAgents(
        TaskScope(),
        None,
        Rights(),
        audit=lambda operation, ids: audited.append((operation, ids)),  # type: ignore[arg-type]
    )
    assert await agents.link(44, 44, False, "usr_mia") is False
    assert await agents.unlink(44, 44, "usr_mia") is False
    assert inner.ran == ["link", "unlink"]
    assert audited == []
    inner2 = Recording()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner2)
    await agents.link(44, 44, False, "usr_mia")
    assert audited == [
        ("coordinator_link", {"task": 44, "other": 44, "kind": "starts"})
    ]


async def test_a_cancel_after_a_coordinator_s_write_never_loses_its_event(monkeypatch):
    """The write is made: a cancel while its event is written cancels the call, and the event is still written."""
    import asyncio
    import threading

    inner = Recording()
    monkeypatch.setattr(organisation_adapters, "task_agents", lambda *a: inner)
    started, release = threading.Event(), threading.Event()
    audited: list[str] = []

    def audit(operation, ids):
        started.set()
        release.wait(10)
        audited.append(operation)

    agents = organisation_adapters.CheckedTaskAgents(
        TaskScope(),
        None,
        Rights(),
        audit=audit,  # type: ignore[arg-type]
    )
    call = asyncio.ensure_future(agents.note(44, "usr_mia", "A note"))
    while not started.is_set():
        await asyncio.sleep(0.01)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    release.set()
    for _ in range(500):
        if audited:
            break
        await asyncio.sleep(0.01)
    assert inner.ran == ["note"]
    assert audited == ["coordinator_note"]
