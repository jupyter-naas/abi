from naas_abi_core.services.work.workflows.domain.models import (
    Agent,
    Column,
    Limits,
    Recipe,
    Role,
    Start,
    Workflow,
)


def test_a_workflow_finds_its_columns_and_lists_its_agents_left_to_right():
    build = Agent("build", "Build", Role.BUILDS)
    landing = Agent("landing", "Landing", Role.LANDS, Start.ON_LANDING_REFUSAL)
    workflow = Workflow(
        1,
        "Lean",
        (
            Column("todo", "To do"),
            Column("doing", "Doing", (build,)),
            Column("done", "Done", (landing,)),
        ),
    )

    assert workflow.column("doing") == Column("doing", "Doing", (build,))
    assert workflow.column("qa") is None
    assert workflow.agents == (build, landing)


def test_agents_start_on_entry_with_claude_and_landing_holds_after_three_refusals():
    agent = Agent("review", "Review", Role.REVIEWS)

    assert (agent.start, agent.recipe) == (Start.ON_ENTRY, Recipe("claude"))
    assert Column("done", "Done").landing_refusal_limit == 3
    assert Workflow(1, "Lean", (Column("done", "Done"),)).send_back_limit == 5


def test_the_editor_builds_up_to_fifteen_columns_with_up_to_four_agents_each():
    assert Limits() == Limits(columns=15, agents_per_column=4)
