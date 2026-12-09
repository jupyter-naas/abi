from dataclasses import replace

from naas_abi_core.services.work.workflows.domain.models import (
    Agent,
    By,
    Column,
    Edge,
    Recipe,
    Role,
    SeedData,
    Start,
)
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    seed_plan,
    standard,
    standard_subtasks,
    without_agents,
    without_columns,
)
from naas_abi_core.services.work.workflows.domain.validation import validate

REVIEW = Recipe("codex", "gpt-6.1-sol", "high", "Be terse.")


def test_standard_is_today_s_workflow_with_the_saved_recipes_and_send_back_limit():
    workflow = standard(1, 2, {**DEFAULT_RECIPES, "review": REVIEW}, send_back_limit=3)

    assert [(c.id, c.label) for c in workflow.columns] == [
        ("incoming", "Incoming"),
        ("scoping", "Scoping"),
        ("ready", "Ready"),
        ("in_progress", "In progress"),
        ("review", "Review"),
        ("security", "Security"),
        ("qa", "QA"),
        ("done", "Done"),
    ]
    assert {c.id: c.agents for c in workflow.columns} == {
        "incoming": (),
        "scoping": (
            Agent("scoping", "Scoping", Role.PLANS, Start.ON_ENTRY, Recipe("claude")),
        ),
        "ready": (),
        "in_progress": (
            Agent("build", "Build", Role.BUILDS, Start.ON_ENTRY, Recipe("claude")),
        ),
        "review": (Agent("review", "Review", Role.REVIEWS, Start.ON_ENTRY, REVIEW),),
        "security": (
            Agent(
                "security",
                "Security",
                Role.REVIEWS,
                Start.ON_ENTRY,
                Recipe("claude", None, "high", "Use the security-review skill."),
            ),
        ),
        "qa": (Agent("qa", "QA helper", Role.HELPS, Start.ON_ENTRY, Recipe("claude")),),
        "done": (
            Agent(
                "landing",
                "Landing",
                Role.LANDS,
                Start.ON_LANDING_REFUSAL,
                Recipe("claude"),
            ),
        ),
    }
    assert [
        (c.id, c.lands, c.final, c.split, c.landing_refusal_limit)
        for c in workflow.columns
        if c.lands or c.final or c.split
    ] == [
        ("scoping", False, False, True, 3),
        ("done", True, True, False, 3),
    ]
    assert [c.id for c in workflow.columns if c.incoming] == ["incoming"]
    assert workflow.edges == (
        Edge("incoming", "scoping", By.YOU),
        Edge("scoping", "ready"),
        Edge("ready", "in_progress", By.YOU),
        Edge("in_progress", "review"),
        Edge("review", "security"),
        Edge("review", "in_progress", note=True),
        Edge("security", "qa", approves=True),
        Edge("security", "in_progress", note=True),
        Edge("qa", "in_progress", note=True),
        Edge("qa", "done", By.YOU),
        Edge("done", "in_progress"),
    )
    assert (
        workflow.id,
        workflow.name,
        workflow.send_back_limit,
        workflow.subtasks,
        workflow.go,
        workflow.final_review,
        workflow.start,
        workflow.default,
    ) == (1, "Standard", 3, 2, "in_progress", "review", None, True)


def test_standard_subtasks_skip_scoping_and_qa_and_start_in_progress():
    workflow = standard_subtasks(2, DEFAULT_RECIPES, send_back_limit=3)

    assert [c.id for c in workflow.columns] == [
        "ready",
        "in_progress",
        "review",
        "security",
        "done",
    ]
    assert workflow.columns == tuple(
        c
        for c in standard(1, 2, DEFAULT_RECIPES, 3).columns
        if c.id not in ("incoming", "scoping", "qa")
    )
    assert workflow.incoming is None
    assert workflow.edges == (
        Edge("ready", "in_progress", By.YOU),
        Edge("in_progress", "review"),
        Edge("review", "security"),
        Edge("review", "in_progress", note=True),
        Edge("security", "done", approves=True),
        Edge("security", "in_progress", note=True),
        Edge("done", "in_progress"),
    )
    assert (
        workflow.name,
        workflow.start,
        workflow.subtasks,
        workflow.default,
        workflow.send_back_limit,
    ) == ("Standard subtasks", "in_progress", None, False, 3)


def test_qa_opens_the_pull_request_in_standard_and_its_copies_only():
    top = standard(1, 2, DEFAULT_RECIPES, 5)
    copy = without_agents(
        top, frozenset({"qa"}), 3, "Standard, no QA agent", subtasks=4
    )

    assert [c.id for c in top.columns if c.pull_request] == ["qa"]
    assert [c.id for c in copy.columns if c.pull_request] == ["qa"]
    assert not any(
        c.pull_request for c in standard_subtasks(2, DEFAULT_RECIPES, 5).columns
    )


def test_both_standard_workflows_keep_every_rule():
    top, subtasks = (
        standard(1, 2, DEFAULT_RECIPES, 5),
        standard_subtasks(2, DEFAULT_RECIPES, 5),
    )

    assert validate(top, [subtasks]) == top
    assert validate(subtasks, [top]) == subtasks


def test_a_copy_without_agents_keeps_their_columns_waiting_for_you():
    copy = without_agents(
        standard(1, 2, DEFAULT_RECIPES, 5),
        frozenset({"security"}),
        3,
        "Standard, no Security agent",
        subtasks=4,
    )

    assert copy.column("security") == Column("security", "Security")
    assert [c.id for c in copy.columns] == [
        c.id for c in standard(1, 2, DEFAULT_RECIPES, 5).columns
    ]
    assert copy.edges == standard(1, 2, DEFAULT_RECIPES, 5).edges
    assert (copy.id, copy.name, copy.subtasks, copy.default) == (
        3,
        "Standard, no Security agent",
        4,
        False,
    )


def test_a_subtask_copy_drops_columns_and_its_edges_go_on_to_the_next_column():
    subtasks = standard_subtasks(2, DEFAULT_RECIPES, 5)

    no_security = without_columns(
        subtasks, frozenset({"security"}), 4, "Standard subtasks, no Security agent"
    )
    assert [c.id for c in no_security.columns] == [
        "ready",
        "in_progress",
        "review",
        "done",
    ]
    assert no_security.edges == (
        Edge("ready", "in_progress", By.YOU),
        Edge("in_progress", "review"),
        Edge("review", "done"),
        Edge("review", "in_progress", note=True),
        Edge("done", "in_progress"),
    )
    no_review = without_columns(subtasks, frozenset({"review"}), 4, "x")
    assert [(e.source, e.target) for e in no_review.edges] == [
        ("ready", "in_progress"),
        ("in_progress", "security"),
        ("security", "done"),
        ("security", "in_progress"),
        ("done", "in_progress"),
    ]
    neither = without_columns(subtasks, frozenset({"review", "security"}), 4, "x")
    assert [(e.source, e.target) for e in neither.edges] == [
        ("ready", "in_progress"),
        ("in_progress", "done"),
        ("done", "in_progress"),
    ]
    assert (neither.id, neither.name, neither.start) == (4, "x", "in_progress")


def test_dropping_a_column_never_makes_an_edge_to_itself_or_a_second_one_and_edges_already_there_win():
    subtasks = replace(
        standard_subtasks(2, DEFAULT_RECIPES, 5),
        edges=(
            Edge("review", "security"),
            Edge("review", "done", By.YOU),
            Edge("done", "security"),
        ),
    )

    copy = without_columns(subtasks, frozenset({"security"}), 4, "x")
    assert copy.edges == (Edge("review", "done", By.YOU),)


def test_the_seed_puts_projects_that_turned_agents_off_on_copies_that_behave_as_before():
    data = SeedData(
        {"review": REVIEW},
        send_back_limit=3,
        turned_off={
            10: frozenset({"security"}),
            11: frozenset({"qa"}),
            12: frozenset({"security"}),
            13: frozenset({"review", "qa"}),
            14: frozenset({"review"}),
        },
    )

    workflows, placed = seed_plan(data, first_id=1)

    names = {w.id: w.name for w in workflows}
    assert names == {
        1: "Standard",
        2: "Standard subtasks",
        3: "Standard, no Review agent",
        4: "Standard subtasks, no Review agent",
        5: "Standard, no Security agent",
        6: "Standard subtasks, no Security agent",
        7: "Standard, no QA agent",
        8: "Standard, no Review or QA agent",
    }
    by_id = {w.id: w for w in workflows}
    assert placed == {10: 5, 11: 7, 12: 5, 13: 8, 14: 3}
    # Copies with the same subtask columns share their subtask workflow; Standard subtasks has no QA to drop.
    assert {w.name: by_id[w.subtasks].name for w in workflows if w.subtasks} == {
        "Standard": "Standard subtasks",
        "Standard, no Review agent": "Standard subtasks, no Review agent",
        "Standard, no Security agent": "Standard subtasks, no Security agent",
        "Standard, no QA agent": "Standard subtasks",
        "Standard, no Review or QA agent": "Standard subtasks, no Review agent",
    }
    assert by_id[1].column("review").agents[0].recipe == REVIEW
    assert (
        by_id[1].column("in_progress").agents[0].recipe
        == DEFAULT_RECIPES["in_progress"]
    )
    assert all(w.send_back_limit == 3 for w in workflows)
    assert [w.id for w in workflows if w.default] == [1]
    assert by_id[8].column("review").agents == () and by_id[8].column("qa").agents == ()
    assert by_id[8].column("security").agents != ()
    for workflow in workflows:
        validate(workflow, [w for w in workflows if w.id != workflow.id])


def test_three_columns_off_and_ids_after_the_saved_ones():
    workflows, placed = seed_plan(
        SeedData(turned_off={7: frozenset({"qa", "security", "review", "scoping"})}),
        first_id=4,
    )

    assert [(w.id, w.name) for w in workflows] == [
        (4, "Standard"),
        (5, "Standard subtasks"),
        (6, "Standard, no Review, Security or QA agent"),
        (7, "Standard subtasks, no Review or Security agent"),
    ]
    assert placed == {7: 6}
    assert workflows[2].column("scoping").agents != ()


def test_without_projects_turning_agents_off_only_the_standard_workflows_are_seeded():
    workflows, placed = seed_plan(SeedData(turned_off={3: frozenset()}), first_id=1)

    assert [w.name for w in workflows] == ["Standard", "Standard subtasks"]
    assert placed == {}


def test_copies_of_standard_keep_its_incoming_column_and_subtask_copies_have_none():
    workflows, _ = seed_plan(
        SeedData(turned_off={1: frozenset({"security"})}), first_id=1
    )

    assert {w.name: w.incoming is not None for w in workflows} == {
        "Standard": True,
        "Standard subtasks": False,
        "Standard, no Security agent": True,
        "Standard subtasks, no Security agent": False,
    }


def test_the_seed_s_recipes_name_the_profile_it_is_given():
    """The engine's profile for Claude Code (`SeedData.agent`); a saved recipe keeps its own."""
    workflows, _ = seed_plan(
        SeedData({"review": REVIEW}, agent="claude-code"), first_id=1
    )

    for workflow in workflows:
        for column in workflow.columns:
            for agent in column.agents:
                expected = REVIEW if column.id == "review" else None
                assert (
                    agent.recipe == expected or agent.recipe.provider == "claude-code"
                )
    security = workflows[0].column("security")
    assert security is not None
    assert security.agents[0].recipe == Recipe(
        "claude-code", None, "high", "Use the security-review skill."
    )
