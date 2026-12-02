from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.waits.domain.models import (
    BACKGROUND_PATIENCE,
    AgentFact,
    BallotFact,
    ColumnFact,
    Hand,
    Holder,
    On,
    Route,
    RunFact,
    Wait,
    WaitKind,
    WaitSpan,
    WorkflowFact,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
WORKFLOW = WorkflowFact(
    (
        ColumnFact("ready"),
        ColumnFact("in_progress", ("build",), on_entry=True),
        ColumnFact("done", ("landing",), final=True, lands=True),
    )
)


def test_a_workflow_tells_its_columns_apart():
    assert WORKFLOW.column("in_progress") == ColumnFact(
        "in_progress", ("build",), on_entry=True
    )
    assert WORKFLOW.column("gone") is None
    assert (WORKFLOW.has_agents("ready"), WORKFLOW.has_agents("in_progress")) == (
        False,
        True,
    )
    assert (
        WORKFLOW.starts_on_entry("in_progress"),
        WORKFLOW.starts_on_entry("done"),
    ) == (True, False)
    assert (
        WORKFLOW.is_final("done"),
        WORKFLOW.lands_in("done"),
        WORKFLOW.is_final("ready"),
    ) == (True, True, False)


def test_a_column_the_workflow_doesnt_have_is_none_of_those():
    checks = (
        WORKFLOW.has_agents,
        WORKFLOW.starts_on_entry,
        WORKFLOW.is_final,
        WORKFLOW.lands_in,
    )
    assert not any(check("gone") for check in checks)


def test_a_ballots_votes_cant_change_once_made():
    votes = {"review": "security"}
    ballot = BallotFact(votes, ("security",))
    votes["security"] = "qa"

    assert dict(ballot.votes) == {"review": "security"}
    with pytest.raises(TypeError):
        ballot.votes["qa"] = "done"  # type: ignore[index]


def test_an_agent_is_keyed_by_its_agent_session_and_a_run_is_live_until_it_ends():
    assert AgentFact("session-1", "idle", T0).key == "session-1"
    statuses = ("starting", "running", "needs_you", "failed", "stopped", "exited")
    live = {
        status: RunFact(
            "a", 1, "build", "in_progress", "builds", status, T0, "session-1"
        ).live
        for status in statuses
    }
    assert [status for status, is_live in live.items() if is_live] == [
        "starting",
        "running",
        "needs_you",
    ]


def span(
    task_id,
    kind=WaitKind.BLOCKED,
    project_id=10,
    workspace_id="w1",
    hands=(Hand(On.YOU, T0),),
) -> WaitSpan:
    return WaitSpan(
        "agent:session-1",
        kind,
        task_id,
        project_id,
        workspace_id,
        "session-1",
        T0,
        None,
        hands,
    )


def test_a_span_is_merged_within_its_task_or_its_agent_session_and_is_on_its_latest_hand():
    assert span(12).unit == "task:12"
    assert span(None).unit == "agent:session-1"
    assert (
        span(12, hands=(Hand(On.YOU, T0, T0), Hand(On.COORDINATOR, T0))).on
        is On.COORDINATOR
    )


def test_a_wait_is_in_the_same_place_as_a_span_only_with_the_same_kind_task_project_and_workspace():
    wait = Wait("agent:session-1", WaitKind.BLOCKED, 12, 10, "w1", T0, "session-1")

    assert wait.same_place(span(12))
    assert not wait.same_place(span(None))
    assert not wait.same_place(span(12, kind=WaitKind.READY))
    assert not wait.same_place(span(12, project_id=20))
    assert not wait.same_place(span(12, workspace_id="w2"))


def test_a_wait_behind_background_work_begins_once_its_patience_ran_out():
    """The timeout counts from when a wait began."""
    background = Wait(
        "agent:session-1", WaitKind.BACKGROUND, 12, 10, "w1", T0, "session-1"
    )

    assert background.began == T0 + BACKGROUND_PATIENCE
    assert Wait("task:12:held", WaitKind.HELD, 12, 10, "w1", T0).began == T0


def test_a_wait_recorded_in_the_history_begins_when_its_span_opened_whatever_its_since():
    """A status flip moves `since`, not the span."""
    flipped = Wait(
        "agent:session-1",
        WaitKind.BACKGROUND,
        12,
        10,
        "w1",
        T0,
        "session-1",
        opened=T0.replace(hour=8),
    )

    assert flipped.began == T0.replace(hour=8)


def test_a_route_puts_a_wait_on_someone_with_why():
    route = Route(On.YOU, Holder("project", 3, "Coordinator · web"), timed_out=True)
    routed = Wait("task:12:held", WaitKind.HELD, 12, 10, "w1", T0).routed(route)

    assert (
        routed.on,
        routed.holder,
        routed.timed_out,
        routed.escalated_by,
        routed.why,
    ) == (
        On.YOU,
        Holder("project", 3, "Coordinator · web"),
        True,
        None,
        None,
    )
    assert Route() == Route(On.YOU)


def test_a_column_where_tasks_split_says_so():
    workflow = WorkflowFact(
        (ColumnFact("scoping", ("scoping",), split=True), ColumnFact("ready"))
    )

    assert (
        workflow.splits_in("scoping"),
        workflow.splits_in("ready"),
        workflow.splits_in("gone"),
    ) == (
        True,
        False,
        False,
    )
