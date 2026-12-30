import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    workflow_fact,
)
from naas_abi_core.services.work.waits.domain.models import (
    AgentFact,
    BallotFact,
    Facts,
    LandingFact,
    ProjectFact,
    RunFact,
    TaskFact,
    WaitKind,
)
from naas_abi_core.services.work.waits.domain.rules import (
    BACKGROUND_PATIENCE,
    exited_worker,
    next_change,
    open_waits,
    working_tasks,
)
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    standard,
)

CASES = json.loads(Path(__file__).with_name("wait_cases.json").read_text())
STANDARD = workflow_fact(standard(1, 2, DEFAULT_RECIPES, 5))
NOW = datetime.fromisoformat(CASES["now"])


def time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def at(value: str) -> datetime:
    parsed = time(value)
    assert parsed is not None
    return parsed


def now_of(case: dict) -> datetime:
    return at(case.get("now", CASES["now"]))


def facts_of(case: dict) -> Facts:
    """A case's inputs as facts: each item is its overrides over the file's defaults."""
    defaults = CASES["defaults"]

    def agent(overrides: dict) -> AgentFact:
        a = defaults["agent"] | overrides
        coordinator = a["coordinator"]
        return AgentFact(
            a["session_id"],
            a["status"],
            at(a["since"]),
            a["project_id"],
            a["master"],
            coordinator=bool(coordinator),
            background=a["background"],
            coordinator_of=(coordinator["kind"], coordinator["id"])
            if coordinator
            else None,
        )

    def task(overrides: dict) -> TaskFact:
        t = defaults["task"] | overrides
        ballot = t["ballot"] and BallotFact(
            t["ballot"]["votes"],
            tuple(t["ballot"]["waiting"]),
            tuple(t["ballot"]["blocked"]),
        )
        # As the board's own read: no stage time, the time it was last updated.
        since = time(t["stage_since"]) or at(t["updated_at"])
        return TaskFact(
            t["id"],
            t["project_id"],
            t["stage"],
            since,
            STANDARD,
            t["held"],
            tuple(t["agents"]),
            ballot,
            t["after_hold"],
        )

    def session(overrides: dict) -> RunFact:
        s = (
            defaults["session"]
            | CASES["agents"][overrides.get("agent", defaults["session"]["agent"])]
            | overrides
        )
        return RunFact(
            s["id"],
            s["task_id"],
            s["agent"],
            s["column"],
            s["role"],
            s["status"],
            at(s["started_at"]),
            s["session_id"],
            time(s["ended_at"]),
            s["error"],
            s["origin"],
        )

    def landing(overrides: dict) -> tuple[int, LandingFact]:
        values = defaults["landing"] | overrides
        return values["task_id"], LandingFact(
            values["status"],
            at(values["started_at"]),
            time(values["ended_at"]),
            values["error"],
        )

    sessions: dict[int, tuple[RunFact, ...]] = {}
    for run in map(session, case.get("sessions", [])):
        sessions[run.task_id] = (*sessions.get(run.task_id, ()), run)
    return Facts(
        tuple(map(agent, case.get("agents", []))),
        tuple(map(task, case.get("tasks", []))),
        sessions,
        dict(map(landing, case.get("landings", []))),
        tuple(ProjectFact(p["id"], p["workspace_id"]) for p in CASES["projects"]),
    )


@pytest.mark.parametrize(
    "case", CASES["cases"], ids=[case["name"] for case in CASES["cases"]]
)
def test_the_rules_find_the_waits_of_each_case(case):
    found = [
        {
            "id": wait.id,
            "kind": wait.kind.value,
            "task": wait.task_id,
            "project": wait.project_id,
            "workspace": wait.workspace_id,
            "session": wait.session_id,
            "since": wait.since,
            "coordinator": wait.coordinator,
            "split": wait.split,
        }
        for wait in open_waits(facts_of(case), now_of(case))
    ]
    expected = [
        {"coordinator": False, "split": False} | wait | {"since": time(wait["since"])}
        for wait in case["waits"]
    ]
    assert found == expected


def test_the_cases_cover_every_kind_of_wait():
    kinds = {wait["kind"] for case in CASES["cases"] for wait in case["waits"]}
    assert kinds == {kind.value for kind in WaitKind}


def test_every_wait_starts_on_you():
    for case in CASES["cases"]:
        assert all(
            wait.on.value == "you" for wait in open_waits(facts_of(case), now_of(case))
        )


def test_a_task_works_while_one_of_its_agents_works():
    working = facts_of(
        {"agents": [{"status": "working"}], "tasks": [{}], "sessions": [{}]}
    )
    assert working_tasks(working, NOW) == {12}

    idle = facts_of({"agents": [{"status": "idle"}], "tasks": [{}], "sessions": [{}]})
    assert working_tasks(idle, NOW) == set()


def test_a_linked_agent_working_counts_for_its_task_and_one_on_no_task_for_none():
    facts = facts_of(
        {
            "agents": [
                {"status": "working", "session_id": "session-2"},
                {"status": "working", "session_id": "session-3"},
            ],
            "tasks": [{"id": 12, "agents": ["session-2"]}],
        }
    )
    assert working_tasks(facts, NOW) == {12}


def test_the_masters_session_works_for_no_task():
    facts = facts_of(
        {
            "agents": [{"status": "working", "master": True}],
            "tasks": [{}],
            "sessions": [{}],
        }
    )
    assert working_tasks(facts, NOW) == set()


def test_naive_times_are_never_given():
    for case in CASES["cases"]:
        for wait in open_waits(facts_of(case), now_of(case)):
            assert (
                wait.since.tzinfo is not None
                and wait.since.utcoffset() == UTC.utcoffset(None)
            )


def test_an_agent_working_in_the_background_works_for_its_task_until_its_patience_runs_out():
    facts = facts_of(
        {
            "agents": [
                {
                    "status": "idle",
                    "since": "2026-10-12T09:40:00Z",
                    "background": "1 shell",
                }
            ],
            "tasks": [{}],
            "sessions": [{}],
        }
    )
    ended = datetime(2026, 10, 12, 9, 40, tzinfo=UTC)

    assert working_tasks(facts, ended + BACKGROUND_PATIENCE - timedelta(seconds=1)) == {
        12
    }
    assert working_tasks(facts, ended + BACKGROUND_PATIENCE) == set()
    # Idle with nothing in the background, it never worked.
    assert (
        working_tasks(
            facts_of({"agents": [{"status": "idle"}], "tasks": [{}], "sessions": [{}]}),
            NOW,
        )
        == set()
    )


def test_the_next_change_is_when_the_first_patience_runs_out():
    facts = facts_of(
        {
            "agents": [
                {
                    "status": "idle",
                    "since": "2026-10-12T09:40:00Z",
                    "background": "1 shell",
                },
                {
                    "session_id": "session-2",
                    "status": "idle",
                    "since": "2026-10-12T09:35:00Z",
                    "background": "1 shell",
                },
                {
                    "session_id": "session-3",
                    "status": "working",
                    "since": "2026-10-12T09:00:00Z",
                    "background": "1 shell",
                },
            ],
        }
    )
    assert next_change(facts, NOW) == datetime(2026, 10, 12, 10, 5, tzinfo=UTC)
    # Once the first ran out, the next; once both did, time alone changes nothing.
    assert next_change(facts, datetime(2026, 10, 12, 10, 5, tzinfo=UTC)) == datetime(
        2026, 10, 12, 10, 10, tzinfo=UTC
    )
    assert next_change(facts, datetime(2026, 10, 12, 10, 10, tzinfo=UTC)) is None
    assert next_change(facts_of({"agents": [{"status": "idle"}]}), NOW) is None


def test_a_wait_in_a_column_where_tasks_split_says_so():
    """Scoping's waits stay on you, so the rules mark them."""
    scoping = facts_of(
        {
            "agents": [{"status": "blocked"}],
            "tasks": [{"stage": "scoping", "held": "Sent back too often"}],
            "sessions": [{"agent": "scoping"}],
        }
    )
    building = facts_of(
        {
            "agents": [{"status": "blocked"}],
            "tasks": [{"held": "Sent back too often"}],
            "sessions": [{}],
        }
    )

    assert {(w.kind, w.split) for w in open_waits(scoping, NOW)} == {
        (WaitKind.BLOCKED, True),
        (WaitKind.HELD, True),
    }
    assert {w.split for w in open_waits(building, NOW)} == {False}


def test_an_exited_lander_whose_failed_landing_says_it_already_gives_no_ended_wait():
    """In a column that lands but isn't final (no Standard column is: the shared cases can't hold it), one event, one
    wait."""
    not_final = dataclasses.replace(
        STANDARD,
        columns=tuple(
            dataclasses.replace(c, final=False) if c.id == "done" else c
            for c in STANDARD.columns
        ),
    )
    facts = facts_of(
        {
            "tasks": [{"stage": "done"}],
            "sessions": [
                {
                    "agent": "landing",
                    "status": "exited",
                    "ended_at": "2026-10-12T09:59:00Z",
                }
            ],
            "landings": [
                {
                    "status": "failed",
                    "error": "push refused",
                    "ended_at": "2026-10-12T09:58:00Z",
                }
            ],
        }
    )
    [task] = facts.tasks
    landing = dataclasses.replace(
        facts, tasks=(dataclasses.replace(task, workflow=not_final),)
    )
    no_landing = dataclasses.replace(landing, landings={})

    assert [w.kind for w in open_waits(landing, NOW)] == [WaitKind.LANDING]
    assert [w.kind for w in open_waits(no_landing, NOW)] == [WaitKind.ENDED]


def test_a_coordinator_s_own_wait_is_its_place_s_whatever_project_it_was_started_for():
    """The organisation coordinator's blocked session is no project's, a workspace's coordinator's is its
    workspace's, and a project's coordinator's is its project's."""
    projects = (ProjectFact(10, "w1"),)

    def blocked(session: str, of: tuple[str, int | str]) -> AgentFact:
        return AgentFact(
            session, "blocked", NOW, 10, coordinator=True, coordinator_of=of
        )

    facts = Facts(
        (
            blocked("session-1", ("organisation", "o1")),
            blocked("session-2", ("workspace", "w1")),
            blocked("session-3", ("project", 10)),
        ),
        projects=projects,
    )

    places = {
        w.session_id: (w.project_id, w.workspace_id, w.coordinator)
        for w in open_waits(facts, NOW)
    }
    assert places == {
        "session-1": (None, None, True),
        "session-2": (None, "w1", True),
        "session-3": (10, "w1", True),
    }


def test_an_agent_session_that_ended_is_no_live_agent_of_the_run_that_named_it():
    """A run with no agent session yet never owns a live agent: only the same session id does."""
    facts = facts_of(
        {
            "agents": [{"status": "idle", "session_id": "session-1"}],
            "tasks": [{}],
            "sessions": [{"session_id": None}],
        }
    )
    assert open_waits(facts, NOW) == []


@pytest.mark.parametrize(
    ("status", "waited"), [("waiting", 0), ("starting", 0), ("running", 1)]
)
def test_an_agent_that_starts_by_itself_did_not_finish(status, waited):
    """Its task does not wait for you, as it does once an agent that ran is idle."""
    facts = facts_of(
        {
            "agents": [{"status": "idle"}],
            "tasks": [{}],
            "sessions": [{"status": status}],
        }
    )
    [run] = facts.sessions[12]

    assert run.live
    assert len([w for w in open_waits(facts, NOW) if w.task_id == 12]) == waited


def test_the_exited_worker_is_the_newest_run_of_the_column_that_is_no_helper_s():
    def run(run_id: str, role: str, status: str, origin: str = "started") -> RunFact:
        return RunFact(
            run_id, 12, "build", "in_progress", role, status, NOW, origin=origin
        )

    assert exited_worker(
        [run("b", "helps", "exited"), run("a", "builds", "exited")], "in_progress"
    ) == run("a", "builds", "exited")
    assert exited_worker([run("a", "builds", "stopped")], "in_progress") is None
    assert (
        exited_worker([run("a", "builds", "exited", origin="linked")], "in_progress")
        is None
    )
    assert exited_worker([run("a", "builds", "exited")], "review") is None
