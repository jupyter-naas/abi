"""`OfferedModels` on the agent profiles of each workspace: the offer that recipes are checked against
(`ProfileRecipeCheck`). An agent provider names a profile (the engine's map, `ProfileNames`); a profile runs one
model, so a provider's offered models are its profile's model when the workspace offers it, and none otherwise (none
too for a profile that is not there, or that the caller may not read). Every list is a closed one: no "any model"."""

from collections.abc import Callable

from naas_abi_core.services.work.runs.domain.models import OfferedModel
from naas_abi_core.services.work.workflows.domain.recipes import ProfileNames
from naas_abi_core.services.work.workflows.ports import AgentProfiles


class ProfileOfferedModels:
    """`profiles_of(workspace_id)`: the agent profiles of a workspace, as the caller reads them."""

    def __init__(
        self,
        profiles_of: Callable[[str], AgentProfiles],
        names: ProfileNames | None = None,
    ) -> None:
        self._profiles_of = profiles_of
        self._names = names or ProfileNames()

    async def models(
        self, workspace_id: str | None, provider: str
    ) -> tuple[OfferedModel, ...] | None:
        if workspace_id is None:
            return ()
        choice = await self._profiles_of(workspace_id).profile(
            self._names.profile_of(provider)
        )
        if choice is None or not choice.model_offered:
            return ()
        return (OfferedModel(provider, choice.model, choice.model),)
