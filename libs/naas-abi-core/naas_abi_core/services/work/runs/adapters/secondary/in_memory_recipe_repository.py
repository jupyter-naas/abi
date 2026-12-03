from naas_abi_core.services.work.runs.domain.models import OverrideMode, StageOverride


class InMemoryRecipeRepository:
    def __init__(self) -> None:
        self._overrides: dict[int, dict[str, StageOverride]] = {}

    async def overrides(self, project_id: int) -> dict[str, StageOverride]:
        return dict(self._overrides.get(project_id, {}))

    async def save_override(
        self, project_id: int, agent: str, override: StageOverride
    ) -> None:
        agents = self._overrides.setdefault(project_id, {})
        if override.mode is OverrideMode.INHERIT:
            agents.pop(agent, None)
        else:
            agents[agent] = override
