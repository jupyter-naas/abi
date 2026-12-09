import pytest

from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_agent_profiles import (
    InMemoryAgentProfiles,
)
from naas_abi_core.services.work.workflows.domain.models import (
    InvalidWorkflow,
    ProfileChoice,
    ProfilesUnavailable,
    Recipe,
)
from naas_abi_core.services.work.workflows.domain.recipes import (
    ProfileNames,
    ProfileRecipeCheck,
    RecipeOption,
    recipe_options,
)

pytestmark = pytest.mark.anyio

CLAUDE_CODE = ProfileChoice(
    "claude-code", "Claude Code", "claude-sonnet-5", True, True, "claude-code"
)
LOCKED = ProfileChoice(
    "locked", "Locked", "claude-sonnet-5", False, True, "claude-code"
)
NOT_OFFERED = ProfileChoice(
    "big", "Big model", "claude-opus-5-5", True, False, "claude-code"
)
OPEN_CODE = ProfileChoice("open", "OpenCode", "glm-5", True, True, "opencode")
NAMES = ProfileNames(
    {"claude": "claude-code"},
    {"claude": ("low", "medium", "high"), "opencode": ()},
)


@pytest.fixture
def profiles() -> InMemoryAgentProfiles:
    return InMemoryAgentProfiles([CLAUDE_CODE, LOCKED, NOT_OFFERED, OPEN_CODE])


@pytest.fixture
def check(profiles) -> ProfileRecipeCheck:
    return ProfileRecipeCheck(profiles, NAMES)


async def test_a_recipe_names_a_profile_and_comes_back_trimmed(check):
    assert await check.check(
        Recipe(" claude-code ", " claude-sonnet-5 ", " high ", "  Be terse.\n")
    ) == Recipe("claude-code", "claude-sonnet-5", "high", "Be terse.")


async def test_an_agent_provider_names_the_profile_the_engine_maps_it_to(check):
    """The one map of the engine (`claude` -> `claude-code`): the recipe is saved with the profile's id."""
    assert await check.check(Recipe("claude", effort="high")) == Recipe(
        "claude-code", None, "high"
    )


async def test_a_profile_that_is_not_there_is_refused(check):
    with pytest.raises(InvalidWorkflow, match="no agent profile 'gone'"):
        await check.check(Recipe("gone"))
    with pytest.raises(InvalidWorkflow, match="no agent profile 'gone'"):
        await check.check(Recipe("gone"), saved=Recipe("gone"))
    with pytest.raises(InvalidWorkflow, match="Choose the agent profile"):
        await check.check(Recipe("  "))


async def test_a_profile_the_caller_may_not_use_is_refused_when_chosen(check):
    with pytest.raises(InvalidWorkflow, match="may not use the agent profile Locked"):
        await check.check(Recipe("locked"))
    with pytest.raises(InvalidWorkflow, match="administrators"):
        await check.check(Recipe("locked"), saved=Recipe("claude-code"))


async def test_a_profile_kept_from_before_is_not_checked_for_its_use_again(check):
    """Who may start it is checked at each run's start."""
    assert await check.check(
        Recipe("locked", prompt="New prompt."), saved=Recipe("locked")
    ) == Recipe("locked", prompt="New prompt.")


async def test_a_newly_chosen_model_is_the_profile_s_model_that_the_workspace_offers(
    check,
):
    with pytest.raises(InvalidWorkflow, match="runs claude-sonnet-5 only, not haiku"):
        await check.check(Recipe("claude-code", "haiku"))
    with pytest.raises(InvalidWorkflow) as refused:
        await check.check(Recipe("big", "claude-opus-5-5"))
    assert "does not offer claude-opus-5-5" in str(refused.value)
    assert "ask the workspace's administrators" in str(refused.value)
    # The profile's own model, not chosen: the run's start checks the offer.
    assert await check.check(Recipe("big")) == Recipe("big")


async def test_the_model_already_saved_is_not_checked_again(check):
    saved = Recipe("big", "claude-opus-5-5", None, "Old prompt.")

    assert await check.check(
        Recipe("big", "claude-opus-5-5", None, "New prompt."), saved
    ) == Recipe("big", "claude-opus-5-5", None, "New prompt.")
    # Another profile: its model is chosen newly.
    with pytest.raises(InvalidWorkflow):
        await check.check(
            Recipe("big", "claude-opus-5-5"), saved=Recipe("claude-code", "x")
        )


async def test_an_effort_is_one_the_profile_s_program_takes(check):
    with pytest.raises(InvalidWorkflow, match="effort is one of low, medium, high"):
        await check.check(Recipe("claude-code", effort="max"))
    with pytest.raises(InvalidWorkflow, match="OpenCode has no effort setting"):
        await check.check(Recipe("open", effort="high"))
    # Kept from before: not checked again.
    assert await check.check(
        Recipe("open", effort="high"), saved=Recipe("open", effort="high")
    ) == Recipe("open", effort="high")


async def test_prompts_are_limited_to_ten_thousand_characters(check):
    assert (await check.check(Recipe("claude-code", prompt="x" * 10_000))).prompt
    with pytest.raises(InvalidWorkflow, match="10000 characters"):
        await check.check(Recipe("claude-code", prompt="x" * 10_001))


async def test_profiles_that_cannot_be_read_refuse_nothing_and_accept_nothing(
    check, profiles
):
    profiles.unavailable = True

    with pytest.raises(ProfilesUnavailable):
        await check.check(Recipe("claude-code"))


def test_the_options_are_the_profiles_the_caller_may_use_with_their_offered_models():
    assert recipe_options([CLAUDE_CODE, LOCKED, NOT_OFFERED, OPEN_CODE], NAMES) == [
        RecipeOption(
            "claude-code",
            "Claude Code",
            ("claude-sonnet-5",),
            ("low", "medium", "high"),
        ),
        RecipeOption("big", "Big model", (), ("low", "medium", "high")),
        RecipeOption("open", "OpenCode", ("glm-5",), ()),
    ]


def test_a_profile_takes_the_efforts_of_the_provider_that_names_it_or_its_program():
    names = ProfileNames(
        {"claude": "claude-code"}, {"claude": ("high",), "codex": ("low",)}
    )

    assert names.efforts_of(CLAUDE_CODE) == ("high",)  # the map names it
    assert names.efforts_of(NOT_OFFERED) == (
        "high",
    )  # its program is the mapped profile's id
    assert names.efforts_of(ProfileChoice("codex", "Codex", "m", True, True)) == (
        "low",
    )
    assert names.efforts_of(OPEN_CODE) == ()
    assert names.profile_of(" claude ") == "claude-code"
    assert names.profile_of("open") == "open"
