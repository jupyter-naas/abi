from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import (
    run_recipe,
    run_workflow,
    saved_recipe,
    seeded,
)
from naas_abi_core.services.work.runs.domain.models import (
    By,
    Column,
    Edge,
    Role,
    StageAgent,
    StageRecipe,
    Start,
)
from naas_abi_core.services.work.workflows.domain import models as workflows

PERF = workflows.Workflow(
    7,
    "Perf",
    (
        workflows.Column(
            "build", "Build", (workflows.Agent("dev", "Dev", workflows.Role.BUILDS),)
        ),
        workflows.Column(
            "perf",
            "Perf",
            (
                workflows.Agent(
                    "perf",
                    "Perf check",
                    workflows.Role.REVIEWS,
                    workflows.Start.BY_HAND,
                    workflows.Recipe("codex", "gpt-6.1-sol", "high", "Profile."),
                ),
            ),
        ),
        workflows.Column(
            "ship",
            "Ship",
            (
                workflows.Agent(
                    "lander",
                    "Lander",
                    workflows.Role.LANDS,
                    workflows.Start.ON_LANDING_REFUSAL,
                ),
            ),
            lands=True,
            final=True,
        ),
    ),
    (
        workflows.Edge("build", "perf"),
        workflows.Edge("perf", "build", note=True, limit=2),
        workflows.Edge("perf", "ship", workflows.By.YOU, approves=True),
    ),
    subtasks=9,
    go="build",
)


def test_a_workflow_keeps_each_agent_s_role_start_and_recipe_and_each_edge_s_rules():
    perf = run_workflow(PERF)

    assert (perf.id, perf.name, perf.subtasks) == (7, "Perf", 9)
    assert perf.column("perf") == Column(
        "perf",
        "Perf",
        (
            StageAgent(
                "perf",
                "Perf check",
                Role.REVIEWS,
                Start.BY_HAND,
                StageRecipe("codex", "gpt-6.1-sol", "high", "Profile."),
            ),
        ),
    )
    assert perf.agent("dev") == StageAgent(
        "dev", "Dev", Role.BUILDS, Start.ON_ENTRY, StageRecipe("claude")
    )
    lander, ship = perf.agent("lander"), perf.column("ship")
    assert lander is not None and lander.start is Start.ON_LANDING_REFUSAL
    assert ship is not None and ship.lands and ship.final
    # Limits stay the board's: runs read where agents may move, and what each move needs.
    assert perf.edges == (
        Edge("build", "perf"),
        Edge("perf", "build", note=True),
        Edge("perf", "ship", By.YOU, approves=True),
    )


def test_recipes_cross_both_ways_unchanged():
    recipe = StageRecipe("codex", "gpt-6.1-sol", "high", "Be terse.")

    assert run_recipe(saved_recipe(recipe)) == recipe


def test_seeded_is_standard_and_its_subtask_workflow_with_today_s_recipes_or_the_ones_given():
    standard, subtasks = seeded({"review": StageRecipe("codex")})

    assert (
        standard.id,
        standard.name,
        standard.subtasks,
        subtasks.id,
        subtasks.name,
    ) == (1, "Standard", 2, 2, "Standard subtasks")
    review, sub_review = standard.agent("review"), subtasks.agent("review")
    assert review is not None and sub_review is not None
    assert review.recipe == sub_review.recipe == StageRecipe("codex")
    security = standard.agent("security")
    assert security is not None and security.recipe == StageRecipe(
        "claude", None, "high", "Use the security-review skill."
    )
    qa = standard.agent("qa")
    assert qa is not None and (qa.label, qa.helps) == ("QA helper", True)
