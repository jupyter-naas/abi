"""A task that comes after tasks of other projects: its build waits for them to land, then starts by itself, and its
agents are told about its links."""

import dataclasses

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    Column,
    LinkInfo,
    Phase,
    Role,
    RunRefused,
    StageAgent,
    StageRecipe,
    Start,
)
from naas_abi_core.services.work.runs.domain.service_test import (
    STANDARD,
    moved,
    setup,
    task,
)

pytestmark = pytest.mark.anyio

WAITS = "Waits for #41 to land"  # by number alone, as the board's task order says it
LINKED = (
    LinkInfo(41, "starts", False, "The API", "acme / web"),
    LinkInfo(43, "lands", True, "The lib", "globex / lib"),
)
BEFORE = (LinkInfo(56, "lands", False, "Its client", "acme / app"),)


async def test_moved_into_in_progress_before_the_other_landed_it_waits_there_without_a_build_or_a_failure():
    w = await setup(task(stage="ready", starts_after=WAITS))

    await moved(w, "in_progress")

    assert (w.sessions.started, await w.service.sessions(12)) == ([], [])


async def test_starting_its_build_by_hand_is_refused_with_what_it_waits_for():
    w = await setup(task(stage="ready", starts_after=WAITS))

    with pytest.raises(
        RunRefused,
        match=r"#12 waits for #41 to land: its build starts by itself then. Remove the link to start it now.",
    ):
        await w.service.start(12, "build")


async def test_once_the_last_link_lifts_its_build_starts_by_itself():
    w = await setup(task(stage="in_progress", starts_after=WAITS))
    w.service.links_lifted(12)
    await w.service.settled()
    assert w.sessions.started == []  # still held, as the board says

    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], starts_after=None)
    w.service.links_lifted(12)
    await w.service.settled()

    assert [spec.phase for spec in w.sessions.started] == [Phase.BUILD]


async def test_a_lift_on_a_task_that_moved_on_starts_what_its_column_starts():
    w = await setup(task(stage="ready"))

    w.service.links_lifted(12)
    await w.service.settled()

    assert w.sessions.started == []  # Ready starts nothing


async def test_its_agents_are_told_each_link_with_its_kind_project_title_and_whether_it_landed():
    w = await setup(task(stage="ready", linked=LINKED, linked_before=BEFORE))

    await moved(w, "in_progress")

    brief = w.sessions.started[0].brief
    assert (
        "This task comes after other tasks, of its project or others: its build starts once each one it starts after "
        "has landed, and it lands once each one it comes after has.\n\n"
        '- starts after #41 (acme / web) "The API": not landed yet\n'
        '- lands after #43 (globex / lib) "The lib": landed\n\n'
        "These tasks come after this one, and wait for it to land:\n\n"
        '- #56 (acme / app) "Its client" lands after this one\n\n'
        "`task.show <id>` prints those of this project, read-only: their description, summary and notes say "
        "what their agents did. The others are shown by number alone, and `task.show` refuses them."
    ) in brief


def with_a_scribe_beside_the_builder():
    """Standard whose In progress also runs a second agent on entry, beside the builder."""
    building = next(c for c in STANDARD.columns if c.id == "in_progress")
    scribe = StageAgent(
        "scribe", "Scribe", Role.PLANS, Start.ON_ENTRY, StageRecipe("claude")
    )
    column = Column(building.id, building.label, (*building.agents, scribe))
    return dataclasses.replace(
        STANDARD,
        id=9,
        name="Scribe",
        columns=tuple(column if c.id == "in_progress" else c for c in STANDARD.columns),
    )


async def test_while_it_waits_no_agent_of_its_build_column_starts_and_on_the_lift_each_starts_once():
    w = await setup(
        task(stage="ready", starts_after=WAITS),
        workflow=with_a_scribe_beside_the_builder(),
    )

    await moved(w, "in_progress")
    assert w.sessions.started == []
    with pytest.raises(RunRefused, match="waits for #41"):
        await w.service.start(12, "scribe")

    w.tasks.by_id[12] = dataclasses.replace(w.tasks.by_id[12], starts_after=None)
    w.service.links_lifted(12)
    await w.service.settled()

    assert sorted(spec.agent for spec in w.sessions.started) == ["build", "scribe"]
