import dataclasses
from datetime import UTC, datetime

from naas_abi_core.services.work.coordinators.domain.models import (
    EntryKind,
    LogCounts,
    LogEntry,
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.views import (
    counts_json,
    entry_json,
    thread_json,
)


def test_an_entry_names_its_coordinator_kind_and_time():
    entry = LogEntry(
        9,
        project_key(3, "ann"),
        EntryKind.YOU,
        "Look at #44.",
        datetime(2026, 11, 11, 9, 30, tzinfo=UTC),
        "Ada",
        None,
        44,
    )

    assert entry_json(entry) == {
        "id": 9,
        "coordinator": {"kind": "project", "id": 3},
        "kind": "you",
        "text": "Look at #44.",
        "at": "2026-11-11T09:30:00+00:00",
        "author": "Ada",
        "recipient": None,
        "task_id": 44,
        "settled": None,
        "request": None,
        "master": None,
        "thread_id": None,
        "thread": None,
        "lost": None,
    }


def test_a_lost_entry_names_the_session_and_whether_its_sandbox_is_gone():
    from naas_abi_core.services.work.coordinators.domain.models import LostSession

    entry = LogEntry(
        9,
        project_key(3, "ann"),
        EntryKind.LOST,
        "…",
        datetime(2026, 11, 11, 9, 30, tzinfo=UTC),
        lost=LostSession("session-5", replaced=False),
    )

    assert entry_json(entry)["lost"] == {"session_id": "session-5", "replaced": False}


def test_a_proposal_entry_says_how_it_settled_the_proposal_as_fields():
    from naas_abi_core.services.work.coordinators.domain.models import ProposalOutcome

    at = datetime(2026, 11, 11, 9, 30, tzinfo=UTC)
    outcome = ProposalOutcome(7, "filed", False, "as #51 in Incoming: worth doing.")
    entry = LogEntry(
        9,
        project_key(3, "ann"),
        EntryKind.PROPOSAL,
        "…",
        at,
        task_id=51,
        settled=outcome,
    )

    assert entry_json(entry)["settled"] == {
        "proposal_id": 7,
        "how": "filed",
        "by_work": False,
        "rest": "as #51 in Incoming: worth doing.",
    }


def test_a_request_entry_carries_its_request_as_fields():
    from naas_abi_core.services.work.coordinators.domain.models import RequestOutcome

    at = datetime(2026, 11, 16, 9, 30, tzinfo=UTC)
    outcome = RequestOutcome(
        3, ("landing:off", "move:done"), "failed", 1, "Step 2 was refused."
    )
    entry = LogEntry(
        9,
        project_key(3, "ann"),
        EntryKind.REQUEST,
        "…",
        at,
        task_id=662,
        request=outcome,
    )

    assert entry_json(entry)["request"] == {
        "request_id": 3,
        "kind": "steps",
        "steps": ["landing:off", "move:done"],
        "state": "failed",
        "ran": 1,
        "detail": "Step 2 was refused.",
    }
    assert entry_json(entry)["settled"] is None


def test_a_master_request_entry_says_its_kind():
    from naas_abi_core.services.work.coordinators.domain.models import RequestOutcome

    at = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)
    outcome = RequestOutcome(
        5, (), "approved", 0, "A Master is starting for it.", True, "master"
    )
    entry = LogEntry(
        9, organisation_key("o1", "ann"), EntryKind.REQUEST, "…", at, request=outcome
    )

    assert entry_json(entry)["request"] == {
        "request_id": 5,
        "kind": "master",
        "steps": [],
        "state": "approved",
        "ran": 0,
        "detail": "A Master is starting for it.",
    }
    assert entry_json(entry)["task_id"] is None


def test_a_master_entry_carries_its_master_s_news_as_fields():
    from naas_abi_core.services.work.coordinators.domain.models import MasterNews

    at = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)
    entry = LogEntry(
        9,
        project_key(3, "ann"),
        EntryKind.MASTER,
        "…",
        at,
        master=MasterNews(5, "finished", "Fixed."),
    )

    assert entry_json(entry)["kind"] == "master"
    assert entry_json(entry)["master"] == {
        "request_id": 5,
        "life": "finished",
        "detail": "Fixed.",
        "by_you": False,
    }
    assert entry_json(entry)["request"] is None


def test_counts():
    assert counts_json(LogCounts(3, 1, 2)) == {
        "unread": 3,
        "escalations": 1,
        "open_items": 2,
        "proposals": 0,
        "requests": 0,
        "thread_unread": 0,
    }
    assert counts_json(LogCounts(0, 0, 2, 2))["proposals"] == 2
    assert counts_json(LogCounts(requests=4))["requests"] == 4


def test_request():
    from naas_abi_core.services.work.coordinators.domain.request_models import (
        CoordinatorRequest,
        RequestState,
        Step,
        StepKind,
    )
    from naas_abi_core.services.work.coordinators.domain.views import request_json

    at = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
    steps = (Step(StepKind.LANDING_OFF), Step(StepKind.MOVE, "done", "Done"))
    request = CoordinatorRequest(
        3, workspace_key("w1", "ann"), 662, steps, "No commits.", "done", at, at
    )

    assert request_json(request) == {
        "id": 3,
        "kind": "steps",
        "coordinator": {"kind": "workspace", "id": "w1"},
        "task_id": 662,
        "steps": [
            {"step": "landing:off", "says": "turn landing off"},
            {"step": "move:done", "says": "move it to Done"},
        ],
        "says": "turn landing off, then move it to Done",
        "reason": "No commits.",
        "at": "2026-11-16T09:00:00+00:00",
        "stage": "done",
        "state": "open",
        "settled_at": None,
        "outcome": None,
        "ran": 0,
        "thread_id": None,
    }
    assert (
        request_json(dataclasses.replace(request, thread_id=7))["thread_id"] == 7
    )  # asked from thread 7
    settled = CoordinatorRequest(
        3,
        workspace_key("w1", "ann"),
        662,
        steps,
        "x",
        "done",
        at,
        at,
        RequestState.STALE,
        at,
        "Task 662 is gone",
    )
    assert (request_json(settled)["state"], request_json(settled)["outcome"]) == (
        "stale",
        "Task 662 is gone",
    )


def test_a_master_request():
    from naas_abi_core.services.work.coordinators.domain.request_models import (
        CoordinatorRequest,
        RequestKind,
    )
    from naas_abi_core.services.work.coordinators.domain.views import request_json

    at = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
    request = CoordinatorRequest(
        5,
        organisation_key("o1", "ann"),
        None,
        (),
        "Locked.",
        None,
        None,
        at,
        kind=RequestKind.MASTER,
    )

    assert {
        k: request_json(request)[k]
        for k in ("kind", "task_id", "steps", "says", "stage")
    } == {
        "kind": "master",
        "task_id": None,
        "steps": [],
        "says": "start a Master for it",
        "stage": None,
    }


def test_a_master_view():
    from naas_abi_core.services.work.coordinators.domain.request_models import (
        MasterView,
    )
    from naas_abi_core.services.work.coordinators.domain.views import master_view_json

    at = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
    assert master_view_json(MasterView(5, True, False, "session-9", at)) == {
        "request_id": 5,
        "live": True,
        "starting": False,
        "session_id": "session-9",
        "started_at": "2026-11-17T09:00:00+00:00",
        "ended": None,
        "outcome": None,
        "error": None,
    }


def test_proposal():
    from naas_abi_core.services.work.coordinators.domain.proposal_models import (
        Proposal,
        Settled,
    )
    from naas_abi_core.services.work.coordinators.domain.views import proposal_json

    at = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)
    settled = Proposal(
        7,
        3,
        42,
        "the Builder agent of task 42",
        "Flaky",
        "Why",
        at,
        Settled.FOLDED,
        at,
        55,
        "Same bug",
        False,
    )

    assert proposal_json(settled) == {
        "id": 7,
        "project_id": 3,
        "origin_id": 42,
        "by": "the Builder agent of task 42",
        "title": "Flaky",
        "description": "Why",
        "at": "2026-11-13T09:00:00+00:00",
        "state": "folded",
        "settled_at": "2026-11-13T09:00:00+00:00",
        "task_id": 55,
        "reason": "Same bug",
        "by_work": False,
    }
    assert proposal_json(Proposal(8, 3, 42, "x", "y", "", at))["settled_at"] is None

    assert counts_json(LogCounts(thread_unread=2))["thread_unread"] == 2


def test_a_thread_entry_carries_what_happened_to_its_thread_as_fields():
    from naas_abi_core.services.work.coordinators.domain.models import (
        ThreadEvent,
        ThreadEventKind,
    )

    at = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)
    event = ThreadEvent(
        7,
        ThreadEventKind.WRAPPED_UP,
        "Fix the CI",
        "Coordinator · acme/web",
        "Green again.",
    )
    entry = LogEntry(9, project_key(3, "ann"), EntryKind.THREAD, "…", at, thread=event)
    in_thread = LogEntry(
        10, project_key(3, "ann"), EntryKind.REPLY, "On it.", at, thread_id=7
    )

    assert entry_json(entry)["thread"] == {
        "thread_id": 7,
        "event": "wrapped_up",
        "title": "Fix the CI",
        "by": "Coordinator · acme/web",
        "summary": "Green again.",
        "by_you": False,
    }
    assert (
        entry_json(entry)["thread_id"],
        entry_json(in_thread)["thread_id"],
        entry_json(in_thread)["thread"],
    ) == (
        None,
        7,
        None,
    )


def test_a_thread():
    from naas_abi_core.services.work.coordinators.domain.models import (
        CoordinatorThread,
        LogTally,
        Opener,
        ThreadRun,
        ThreadStatus,
    )
    from naas_abi_core.services.work.coordinators.domain.threads import (
        ProjectName,
        ThreadView,
    )

    at = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)
    thread = CoordinatorThread(
        7,
        workspace_key("w1", "ann"),
        "Fix the CI",
        "go",
        Opener("Grace", "p4"),
        (3, 4),
        (44,),
        ThreadStatus.OPEN,
        at,
        at,
    )
    view = ThreadView(
        thread,
        (ProjectName(3, "web", "acme"), ProjectName(4, "api", "acme")),
        LogTally(2),
        ThreadRun(True, session_id="session-5"),
    )

    assert thread_json(view) == {
        "id": 7,
        "coordinator": {"kind": "workspace", "id": "w1"},
        "title": "Fix the CI",
        "status": "open",
        "opened_by": {"name": "Grace", "principal_id": "p4", "coordinator": False},
        "projects": [
            {"id": 3, "name": "web", "workspace": "acme"},
            {"id": 4, "name": "api", "workspace": "acme"},
        ],
        "tasks": [44],
        "summary": "",
        "opened_at": "2026-11-17T09:30:00+00:00",
        "updated_at": "2026-11-17T09:30:00+00:00",
        "ended_at": None,
        "unread": 2,
        "agent": {
            "status": "live",
            "session_id": "session-5",
            "error": None,
            "stop_unanswered": False,
        },
    }
    failed = ThreadView(
        thread, (), LogTally(), ThreadRun(error="The agent session failed.")
    )
    assert thread_json(failed)["agent"] == {
        "status": "failed",
        "session_id": None,
        "error": "The agent session failed.",
        "stop_unanswered": False,
    }
    unanswered = ThreadView(
        thread,
        (),
        LogTally(),
        ThreadRun(
            error="The agent session service did not answer.", stop_unanswered=True
        ),
    )
    assert (
        thread_json(unanswered)["agent"]["status"] == "idle"
    )  # a stop the service didn't answer is no failed start
    assert (
        thread_json(ThreadView(thread, (), LogTally(), ThreadRun()))["agent"]["status"]
        == "idle"
    )


def test_open_requests_are_counted_by_coordinator_for_the_tasks_a_reader_keeps():
    """A coordinator's count of open requests is of those on the tasks its reader keeps, wherever it goes out."""
    from naas_abi_core.services.work.coordinators.domain.views import (
        asked_counts,
        counts_seen,
    )

    requests = [
        {
            "coordinator": {"kind": "organisation", "id": "o1"},
            "task_id": 7,
            "kind": "steps",
        },
        {
            "coordinator": {"kind": "organisation", "id": "o1"},
            "task_id": 8,
            "kind": "steps",
        },
        {"coordinator": {"kind": "project", "id": 3}, "task_id": 9, "kind": "steps"},
        # A Master's: the admins', on a task they keep or none.
        {"coordinator": {"kind": "project", "id": 3}, "task_id": 7, "kind": "master"},
        {
            "coordinator": {"kind": "workspace", "id": "w2"},
            "task_id": None,
            "kind": "master",
        },
    ]
    asked = asked_counts(requests, False, lambda task_id: task_id != 8)
    # Every admin keeps every Master's request, a workspace's they have no role on included: only admins settle them.
    assert asked_counts(requests, True, lambda task_id: task_id != 8) == {
        ("organisation", "o1"): 1,
        ("project", 3): 2,
        ("workspace", "w2"): 1,
    }
    counts = {
        "unread": 2,
        "escalations": 1,
        "open_items": 0,
        "proposals": 0,
        "requests": 3,
    }

    assert asked == {("organisation", "o1"): 1, ("project", 3): 1}
    assert counts_seen(counts, "organisation", "o1", asked) == {**counts, "requests": 1}
    assert (
        counts_seen(counts, "workspace", "w2", asked)["requests"] == 0
    )  # none of theirs it keeps
    assert (
        counts_seen(counts, "organisation", "o1", None) is counts
    )  # no reader to narrow for: every one, as before users
