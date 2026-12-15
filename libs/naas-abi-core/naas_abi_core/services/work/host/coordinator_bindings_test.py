"""The bindings of coordinators and Masters to the platform: the right each request step needs, the offer of the
organisation's workspaces, and secrets that never give a value."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    InvalidRequest,
    Recipe,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import SecretsScope
from naas_abi_core.services.work.host.coordinator_bindings import (
    NamedCoordinatorSecrets,
    OfferCoordinatorModels,
    OfferMasterModels,
    step_action,
)
from naas_abi_core.services.work.master.domain.models import (
    InvalidRequest as MasterInvalid,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_offered_models import (
    InMemoryOfferedModels,
)
from naas_abi_core.services.work.runs.domain.models import OfferedModel

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("step", "action"),
    [
        ("land", "work:LandTask"),
        ("move:review", "work:MoveTask"),
        ("lift-hold", "work:StartRun"),
        ("landing:on", "work:UpdateTask"),
        ("master", None),
        ("api:POST /api/work/tasks/4/notes", "work:AddNote"),
        ("api:POST /api/work/tasks/4/move", "work:MoveTask"),
        ("api:POST /api/work/projects/2/tasks", "work:CreateTask"),
        ("api:DELETE /api/work/tasks/4/links/5", "work:LinkTasks"),
        ("api:POST /api/work/tasks/4/runs/r1/stop", "work:StopRun"),
        ("api:PATCH /api/work/tasks/4", "work:UpdateTask"),
        ("git:push", "work:LandTask"),
    ],
)
def test_each_step_needs_its_right(step, action):
    assert step_action(step) == action


def offer() -> InMemoryOfferedModels:
    models = InMemoryOfferedModels()
    models.offer = {"ws-2": {"claude": (OfferedModel("claude", "opus"),)}}
    return models


async def workspaces() -> list[str]:
    return ["ws-1", "ws-2"]


async def test_a_recipe_takes_a_model_one_workspace_of_the_organisation_offers():
    models = OfferCoordinatorModels(offer(), workspaces)
    assert await models.check_recipe(Recipe("claude", "opus")) == Recipe(
        "claude", "opus", None
    )
    assert await models.check_recipe(Recipe("claude")) == Recipe("claude", None, None)
    with pytest.raises(InvalidRequest, match="No workspace of the organisation"):
        await models.check_recipe(Recipe("claude", "haiku"))


async def test_a_masters_recipe_takes_its_workspaces_offer():
    models = OfferMasterModels(offer(), workspaces)
    assert await models.check_recipe("claude", "opus", None, "ws-2") == (
        "claude",
        "opus",
        None,
    )
    assert await models.check_recipe("claude", "opus", None, None) == (
        "claude",
        "opus",
        None,
    )
    with pytest.raises(MasterInvalid, match="The workspace offers no"):
        await models.check_recipe("claude", "opus", None, "ws-1")


async def test_secrets_never_give_a_value():
    secrets = NamedCoordinatorSecrets()
    scope = SecretsScope("ws-1", 3, "acme/web")
    assert await secrets.available(scope) == []
    assert await secrets.masks(None) == []
    with pytest.raises(InvalidRequest, match="no secret's value"):
        await secrets.values(scope, ["TOKEN"])
