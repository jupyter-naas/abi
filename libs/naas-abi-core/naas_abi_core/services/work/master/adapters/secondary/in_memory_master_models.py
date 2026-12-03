from collections.abc import Iterable

from naas_abi_core.services.work.master.domain.models import InvalidRequest
from naas_abi_core.services.work.runs.domain.providers import (
    InvalidPreset,
    provider_label,
    validate_preset,
)


class InMemoryMasterModels:
    """Recipes checked against an offer held in memory: each `(provider, model)` a workspace offers, by workspace id
    (None: any workspace's). A recipe that names no model takes the agent's default, which every offer has."""

    def __init__(
        self,
        offered: Iterable[tuple[str, str]] = (),
        by_workspace: dict[str, set[tuple[str, str]]] | None = None,
    ) -> None:
        self.offered = set(offered)
        self.by_workspace = dict(by_workspace or {})
        self.checked: list[str | None] = []  # the workspace of each check

    async def check_recipe(
        self,
        provider: str,
        model: str | None,
        effort: str | None,
        workspace_id: str | None,
    ) -> tuple[str, str | None, str | None]:
        self.checked.append(workspace_id)
        try:
            preset = validate_preset(provider.strip(), model, effort)
        except InvalidPreset as invalid:
            raise InvalidRequest(str(invalid)) from invalid
        if workspace_id is None:
            offer = self.offered.union(*self.by_workspace.values())
        else:
            offer = self.by_workspace.get(workspace_id, self.offered)
        if preset.model is not None and (preset.provider, preset.model) not in offer:
            raise InvalidRequest(
                f"The workspace offers no {preset.model!r} for {self.label(preset.provider)}."
            )
        return preset.provider, preset.model, preset.effort

    def label(self, provider: str) -> str:
        return provider_label(provider)
