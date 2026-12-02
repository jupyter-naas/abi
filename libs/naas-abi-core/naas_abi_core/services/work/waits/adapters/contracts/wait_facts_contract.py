"""Generic tests every WaitFacts adapter must pass. Subclass and provide an `arranged` fixture: an async function that
gives the adapter, and the ids it gave, in a `Placed`, once it holds:

- workspace "Acme" with project "web";
- task "Fix login" of web in In progress on Standard, with the agent session `session-2` linked to it, and its two
  runs: the build agent's first one, stopped (started at T0, ended a minute later), then its second, running on the
  agent session `session-1` since T0 + 2 minutes; its latest landing failed at T0 + 3 minutes, saying "conflict";
- task "Old" of web in Done, archived, with a run and a landing of its own;
- two live agent sessions: `session-1` blocked since T0 + 4 minutes, started for web, and `session-9` working, a
  Master's."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.waits.domain.models import (
    AgentFact,
    ColumnFact,
    LandingFact,
    ProjectFact,
)

T0 = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


@dataclass(frozen=True)
class Placed:
    facts: object  # the adapter
    workspace: str
    project: int
    task: int  # "Fix login"
    old: int  # "Old", archived


class WaitFactsContract:
    async def test_it_gives_the_live_agent_sessions_with_the_masters_marked(
        self, arranged
    ):
        placed = await arranged()
        facts = await placed.facts.facts()

        agents = {agent.session_id: agent for agent in facts.agents}
        assert set(agents) == {"session-1", "session-9"}
        assert agents["session-1"] == AgentFact(
            "session-1", "blocked", T0 + 4 * MIN, placed.project
        )
        assert (agents["session-9"].status, agents["session-9"].master) == (
            "working",
            True,
        )

    async def test_it_gives_the_tasks_on_the_board_with_their_stage_links_and_workflow(
        self, arranged
    ):
        placed = await arranged()
        facts = await placed.facts.facts()

        [task] = facts.tasks
        assert (task.id, task.project_id, task.stage, task.held, task.agents) == (
            placed.task,
            placed.project,
            "in_progress",
            None,
            ("session-2",),
        )
        assert task.stage_since.tzinfo is not None
        assert task.workflow.column("in_progress") == ColumnFact(
            "in_progress", ("build",), on_entry=True
        )
        assert task.workflow.column("ready") == ColumnFact("ready")
        assert task.workflow.column("done") == ColumnFact(
            "done", ("landing",), on_entry=False, final=True, lands=True
        )
        assert task.workflow.starts_on_entry("review") and not task.workflow.has_agents(
            "ready"
        )

    async def test_it_gives_each_tasks_runs_newest_first_and_its_latest_landing(
        self, arranged
    ):
        placed = await arranged()
        facts = await placed.facts.facts()

        assert set(facts.sessions) == {placed.task}
        newest, oldest = facts.sessions[placed.task]
        assert (
            newest.status,
            newest.agent,
            newest.column,
            newest.role,
            newest.session_id,
        ) == (
            "running",
            "build",
            "in_progress",
            "builds",
            "session-1",
        )
        assert (newest.started_at, newest.live) == (T0 + 2 * MIN, True)
        assert (oldest.status, oldest.started_at, oldest.ended_at, oldest.live) == (
            "stopped",
            T0,
            T0 + MIN,
            False,
        )
        assert facts.landings == {
            placed.task: LandingFact(
                "failed",
                facts.landings[placed.task].started_at,
                T0 + 3 * MIN,
                "conflict",
            )
        }

    async def test_it_gives_the_projects_with_their_workspaces(self, arranged):
        placed = await arranged()
        facts = await placed.facts.facts()

        assert facts.projects == (ProjectFact(placed.project, placed.workspace),)
