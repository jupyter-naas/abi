import dataclasses
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_offered_models import (
    InMemoryOfferedModels,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_recipe_repository import (
    InMemoryRecipeRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_workflows import (
    InMemoryRunWorkflows,
)
from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.model_catalog import ModelCatalog
from naas_abi_core.services.work.runs.domain.models import (
    InvalidRecipe,
    OfferedModel,
    OverrideMode,
    StageOverride,
    StageRecipe,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.domain.recipes import (
    StageRecipes,
    agent_named,
    check_recipe,
)

pytestmark = pytest.mark.anyio

CODEX = StageRecipe("codex", "gpt-6.1-sol", "high", "Check the migrations too.")
REVIEW = StageRecipe("claude", None, "high", "Use the code-review skill.")
SECURITY = StageRecipe("claude", None, "high", "Use the security-review skill.")


class Projects:
    """Projects 10 and 11 follow Standard (1), in the workspace acme; project 20 too, in demo."""

    async def project(self, project_id):
        if project_id not in (10, 11, 20):
            raise LookupError(project_id)
        return SimpleNamespace(
            workspace_id="demo" if project_id == 20 else "acme", workflow_id=1
        )


@pytest.fixture
def workflows():
    return InMemoryRunWorkflows()


@pytest.fixture
def recipes(workflows):
    return StageRecipes(InMemoryRecipeRepository(), Projects(), workflows)


async def agent(workflows, agent_id):
    return (await workflows.workflow(1)).agent(agent_id)


def give(workflows, column, recipe):
    """Standard's agent in `column` runs `recipe`, as the workflow editor saves it."""
    standard = workflows.saved[1]
    columns = tuple(
        dataclasses.replace(
            c,
            agents=tuple(dataclasses.replace(a, recipe=recipe) for a in c.agents),
        )
        if c.id == column
        else c
        for c in standard.columns
    )
    workflows.put(dataclasses.replace(standard, columns=columns))


async def test_an_agent_runs_its_own_recipe_without_a_project_one(recipes, workflows):
    assert await recipes.recipe_for(10, await agent(workflows, "review")) == REVIEW
    assert await recipes.recipe_for(10, await agent(workflows, "security")) == SECURITY
    assert await recipes.recipe_for(10, await agent(workflows, "build")) == StageRecipe(
        "claude"
    )


@pytest.mark.parametrize(
    ("recipe", "reason"),
    [
        (StageRecipe("gemini"), "Unknown provider"),
        (StageRecipe("claude", effort="extreme"), "effort must be one of"),
        (StageRecipe("cursor", effort="high"), "choose a model too"),
        (StageRecipe("claude", prompt="x" * 10_001), "10000 characters"),
    ],
)
async def test_recipes_are_checked_like_a_task_s_agent_choice(recipes, recipe, reason):
    with pytest.raises(InvalidRecipe, match=reason):
        await recipes.save_override(
            10, "review", StageOverride(OverrideMode.CUSTOM, recipe)
        )


async def test_only_agent_columns_have_recipes(recipes):
    with pytest.raises(InvalidRecipe, match="agent columns"):
        await recipes.save_override(
            10, "ready", StageOverride(OverrideMode.CUSTOM, CODEX)
        )


async def test_done_s_landing_agent_has_a_recipe_like_any_column(recipes, workflows):
    give(workflows, "done", CODEX)
    mine = StageRecipe("claude", "sonnet", "low", "Never touch the shared checkout.")
    await recipes.save_override(10, "done", StageOverride(OverrideMode.CUSTOM, mine))
    landing = await agent(workflows, "landing")

    assert await recipes.recipe_for(11, landing) == CODEX
    assert await recipes.recipe_for(10, landing) == mine
    assert await recipes.recipe_for(10, landing, AgentPreset("codex")) == StageRecipe(
        "codex", prompt=mine.prompt
    )


async def test_a_project_s_own_recipes_are_kept_by_agent_named_by_its_id_or_its_column(
    recipes, workflows
):
    assert await recipes.save_override(
        10, "in_progress", StageOverride(OverrideMode.CUSTOM, CODEX)
    ) == ("build", StageOverride(OverrideMode.CUSTOM, CODEX))
    await recipes.save_override(
        10, "security", StageOverride(OverrideMode.CUSTOM, CODEX)
    )
    await recipes.save_override(
        11, "landing", StageOverride(OverrideMode.CUSTOM, CODEX)
    )

    assert await recipes.overrides(10) == {
        "build": StageOverride(OverrideMode.CUSTOM, CODEX),
        "security": StageOverride(OverrideMode.CUSTOM, CODEX),
    }
    assert await recipes.overrides(11) == {
        "landing": StageOverride(OverrideMode.CUSTOM, CODEX)
    }
    assert await recipes.recipe_for(10, await agent(workflows, "build")) == CODEX
    assert await recipes.recipe_for(11, await agent(workflows, "build")) == StageRecipe(
        "claude"
    )

    await recipes.save_override(10, "build", StageOverride(OverrideMode.INHERIT))
    assert await recipes.recipe_for(10, await agent(workflows, "build")) == StageRecipe(
        "claude"
    )


async def test_project_recipes_are_checked_and_need_a_known_project(recipes):
    with pytest.raises(InvalidRecipe, match="needs a recipe"):
        await recipes.save_override(10, "review", StageOverride(OverrideMode.CUSTOM))
    with pytest.raises(InvalidRecipe, match="effort must be one of"):
        await recipes.save_override(
            10,
            "review",
            StageOverride(OverrideMode.CUSTOM, StageRecipe("codex", effort="minimal")),
        )
    with pytest.raises(LookupError):
        await recipes.save_override(
            99, "review", StageOverride(OverrideMode.CUSTOM, CODEX)
        )


async def test_changes_are_announced(recipes):
    heard = []
    recipes.on_change(lambda: heard.append(1))

    await recipes.save_override(10, "review", StageOverride(OverrideMode.CUSTOM, CODEX))

    assert len(heard) == 1


def test_an_agent_is_named_by_its_id_or_by_its_column():
    standard, _ = seeded()

    assert (
        agent_named(standard, "build").id
        == agent_named(standard, "in_progress").id
        == "build"
    )
    assert agent_named(standard, "done").label == "Landing"
    with pytest.raises(InvalidRecipe, match="agent columns"):
        agent_named(standard, "ready")


# The precedence matrix: its stages are Standard's columns. A project turns an agent off by following a workflow
# without it, so the matrix has no off switch.
CASES = json.loads(Path(__file__).with_name("recipe_cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
async def test_shared_precedence_cases(recipes, workflows, case):
    stage = case["stage"]
    give(workflows, stage, StageRecipe(**case["settings"]))
    own = case["project"]
    await recipes.save_override(
        10,
        stage,
        StageOverride(
            OverrideMode(own["mode"]),
            StageRecipe(**own["recipe"]) if own["recipe"] else None,
        ),
    )
    standard = await workflows.workflow(1)
    result = await recipes.recipe_for(
        10,
        agent_named(standard, stage),
        AgentPreset(**case["choice"]) if case["choice"] else None,
    )
    assert asdict(result) == case["expected"]


# New models must be ones the workspace's offer lists.


class Offer(InMemoryOfferedModels):
    """What each workspace offers, with the checks it was asked for."""

    def __init__(self, **workspaces: dict[str, set[str]]) -> None:
        super().__init__()
        self.set(**workspaces)
        self.checked: list[tuple[str | None, str]] = []

    def set(self, **workspaces: dict[str, set[str]]) -> None:
        self.offer = {
            workspace: {
                provider: tuple(
                    OfferedModel(provider, model) for model in sorted(models)
                )
                for provider, models in providers.items()
            }
            for workspace, providers in workspaces.items()
        }

    async def models(self, workspace_id, provider):
        self.checked.append((workspace_id, provider))
        return self.offer.get(workspace_id, {}).get(provider, ())


@pytest.fixture
def offer():
    return Offer(
        acme={"claude": {"opus", "haiku"}, "codex": {"gpt-6.1-sol"}},
        demo={"claude": {"haiku"}},
    )


@pytest.fixture
def checked(offer, workflows):
    return StageRecipes(
        InMemoryRecipeRepository(), Projects(), workflows, models=ModelCatalog(offer)
    )


async def test_the_agent_s_default_model_needs_no_check(checked, offer):
    await checked.save_override(
        10,
        "review",
        StageOverride(OverrideMode.CUSTOM, StageRecipe("opencode", None, None, "Go.")),
    )
    assert await checked.check_choice(
        10, 1, "build", None, AgentPreset("codex", None, "high")
    ) == AgentPreset("codex", None, "high")

    assert offer.checked == []


async def test_a_saved_model_stays_saved_when_the_offer_no_longer_lists_it(
    checked, offer
):
    await checked.save_override(
        10,
        "in_progress",
        StageOverride(OverrideMode.CUSTOM, StageRecipe("claude", "opus")),
    )
    offer.set()

    _, kept = await checked.save_override(
        10,
        "in_progress",
        StageOverride(
            OverrideMode.CUSTOM,
            StageRecipe("claude", "opus", None, "Now with a prompt."),
        ),
    )

    assert kept.recipe is not None
    assert (kept.recipe.model, kept.recipe.prompt) == ("opus", "Now with a prompt.")
    with pytest.raises(
        InvalidRecipe
    ):  # the same name for another agent is a new choice
        await checked.save_override(
            10,
            "in_progress",
            StageOverride(OverrideMode.CUSTOM, StageRecipe("cursor", "opus")),
        )


async def test_a_project_takes_a_model_its_own_workspace_offers(checked):
    custom = StageOverride(
        OverrideMode.CUSTOM, StageRecipe("claude", "opus", None, "Review.")
    )

    saved = (await checked.save_override(10, "review", custom))[1]
    assert saved.recipe is not None and saved.recipe.model == "opus"
    with pytest.raises(InvalidRecipe, match="doesn't list 'opus' for Claude"):
        await checked.save_override(20, "review", custom)


async def test_a_project_can_make_its_own_what_it_inherited_or_keep_what_it_saved(
    checked, offer, workflows
):
    give(workflows, "security", StageRecipe("claude", "opus", "high", "Check."))
    inherited = StageOverride(
        OverrideMode.CUSTOM, StageRecipe("claude", "opus", "high", "Check harder.")
    )

    # demo's offer doesn't list it
    saved = (await checked.save_override(20, "security", inherited))[1]
    assert saved.recipe is not None and saved.recipe.model == "opus"
    offer.set()
    again = StageOverride(
        OverrideMode.CUSTOM, StageRecipe("claude", "opus", "max", "Check harder.")
    )
    saved = (await checked.save_override(20, "security", again))[1]
    assert saved.recipe is not None and saved.recipe.effort == "max"


async def test_a_task_takes_a_model_its_project_s_workspace_offers(checked):
    assert (
        await checked.check_choice(
            10, 1, "build", None, AgentPreset("codex", "gpt-6.1-sol", "high")
        )
    ).model == "gpt-6.1-sol"
    with pytest.raises(InvalidRecipe, match="gives no Codex model"):
        await checked.check_choice(
            20, 1, "build", None, AgentPreset("codex", "gpt-6.1-sol")
        )


async def test_a_task_keeps_its_own_model_and_what_its_agent_runs_already(
    checked, offer
):
    await checked.save_override(
        10,
        "review",
        StageOverride(OverrideMode.CUSTOM, StageRecipe("claude", "opus", "high")),
    )
    offer.set()
    offer.checked = []

    # Changing the effort of what the agent runs sends its model along: nothing new to check.
    assert await checked.check_choice(
        10, 1, "review", None, AgentPreset("claude", "opus", "max")
    ) == AgentPreset("claude", "opus", "max")
    assert await checked.check_choice(
        10,
        1,
        "build",
        AgentPreset("codex", "gpt-6.1-sol"),
        AgentPreset("codex", "gpt-6.1-sol", "low"),
    )
    with pytest.raises(InvalidRecipe):
        await checked.check_choice(
            10, 1, "build", None, AgentPreset("codex", "gpt-6.1-sol")
        )
    assert offer.checked == [("acme", "codex")]


async def test_a_task_choice_is_still_checked_like_any_preset(checked):
    with pytest.raises(InvalidRecipe, match="effort must be one of"):
        await checked.check_choice(
            10, 1, "build", None, AgentPreset("claude", None, "extreme")
        )


async def test_the_qa_helper_is_set_like_the_other_agents(recipes, workflows):
    """Its workflow, the project and the task choose QA's helper, as they do any column's agent."""
    qa = await agent(workflows, "qa")
    assert await recipes.recipe_for(10, qa) == StageRecipe("claude")

    give(workflows, "qa", CODEX)
    mine = StageRecipe("claude", "opus", "high", "Run `make up` first.")
    await recipes.save_override(10, "qa", StageOverride(OverrideMode.CUSTOM, mine))
    qa = await agent(workflows, "qa")

    assert await recipes.recipe_for(11, qa) == CODEX
    assert await recipes.recipe_for(10, qa, AgentPreset("codex")) == StageRecipe(
        "codex", prompt=mine.prompt
    )


def test_a_recipe_is_checked_and_trimmed_as_it_is_saved():
    assert check_recipe(
        StageRecipe(" codex ", " gpt-6.1-sol ", "high", " Be terse. ")
    ) == StageRecipe("codex", "gpt-6.1-sol", "high", "Be terse.")
    with pytest.raises(InvalidRecipe, match="Unknown provider"):
        check_recipe(StageRecipe("gemini"))
    with pytest.raises(InvalidRecipe, match="10000 characters"):
        check_recipe(StageRecipe("claude", prompt="x" * 10_001))


CLAUDE_CODE = {"claude": "claude-code"}


@pytest.fixture
def on_profiles(workflows):
    """Recipes on the engine's map: `claude` starts the profile `claude-code`."""
    return StageRecipes(
        InMemoryRecipeRepository(), Projects(), workflows, profiles=CLAUDE_CODE
    )


async def test_a_task_s_choice_on_the_agent_s_own_profile_is_accepted(
    on_profiles, workflows
):
    # The workflow editor stores profile ids: a choice that copies the agent's recipe is that agent.
    give(workflows, "review", StageRecipe("claude-code", None, "high"))
    assert await on_profiles.check_choice(
        10, 1, "review", None, AgentPreset("claude-code", None, "high")
    ) == AgentPreset("claude-code", None, "high")
    # The profile is Claude's: Claude's efforts, Claude's rules.
    assert await on_profiles.check_choice(
        10, 1, "review", None, AgentPreset(" claude-code ", None, "max")
    ) == AgentPreset("claude-code", None, "max")
    with pytest.raises(InvalidRecipe, match="effort must be one of"):
        await on_profiles.check_choice(
            10, 1, "review", None, AgentPreset("claude-code", None, "extreme")
        )
    with pytest.raises(InvalidRecipe, match="Unknown provider 'gemini'"):
        await on_profiles.check_choice(10, 1, "review", None, AgentPreset("gemini"))


async def test_a_profile_off_the_map_is_accepted_where_the_agent_runs_it_already(
    on_profiles, workflows
):
    # A workspace's own profile, which the workflows domain checked: the agent's recipe names it.
    give(workflows, "review", StageRecipe("team-claude"))
    assert await on_profiles.check_choice(
        10, 1, "review", None, AgentPreset("team-claude")
    ) == AgentPreset("team-claude")
    saved = await on_profiles.save_override(
        10,
        "review",
        StageOverride(
            OverrideMode.CUSTOM, StageRecipe("team-claude", prompt=" Be terse. ")
        ),
    )
    assert saved == (
        "review",
        StageOverride(
            OverrideMode.CUSTOM, StageRecipe("team-claude", prompt="Be terse.")
        ),
    )
    # Elsewhere it is not known here.
    with pytest.raises(InvalidRecipe, match="Unknown provider 'team-claude'"):
        await on_profiles.check_choice(10, 1, "build", None, AgentPreset("team-claude"))


async def test_a_project_s_own_recipe_may_name_the_profile_of_a_provider(on_profiles):
    mine = StageRecipe("claude-code", None, "high", "Run `make up` first.")
    assert await on_profiles.save_override(
        10, "build", StageOverride(OverrideMode.CUSTOM, mine)
    ) == ("build", StageOverride(OverrideMode.CUSTOM, mine))
    with pytest.raises(InvalidRecipe, match="10000 characters"):
        await on_profiles.save_override(
            10,
            "build",
            StageOverride(
                OverrideMode.CUSTOM, StageRecipe("claude-code", prompt="x" * 10_001)
            ),
        )
