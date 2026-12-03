from collections.abc import Sequence

from naas_abi_core.services.work.board.domain.models import AgentSecret, InvalidTask


class InMemoryTaskSecrets:
    """Secrets for tests and previews: each project's, already resolved, with their values."""

    def __init__(
        self, projects: dict[int, dict[AgentSecret, str]] | None = None
    ) -> None:
        self._projects = projects or {}
        self.used: list[
            tuple[int, str, int, str, str]
        ] = []  # project, name, task, stage, agent session; oldest first

    async def available(self, project_id: int) -> list[AgentSecret]:
        return sorted(
            self._projects.get(project_id, {}), key=lambda secret: secret.name
        )

    async def values(self, project_id: int, names: Sequence[str]) -> dict[str, str]:
        by_name = {
            secret.name: value
            for secret, value in self._projects.get(project_id, {}).items()
        }
        self._check(project_id, names)
        return {name: by_name[name] for name in dict.fromkeys(names)}

    async def record_use(
        self,
        project_id: int,
        names: Sequence[str],
        task_id: int,
        stage: str,
        session_id: str,
    ) -> None:
        self._check(project_id, names)
        self.used += [
            (project_id, name, task_id, stage, session_id)
            for name in dict.fromkeys(names)
        ]

    def _check(self, project_id: int, names: Sequence[str]) -> None:
        has = sorted(secret.name for secret in self._projects.get(project_id, {}))
        if unknown := [name for name in names if name not in has]:
            listed = f"It has {', '.join(has)}." if has else "It has none."
            raise InvalidTask(
                f"This project has no secret {', '.join(unknown)}. {listed}"
            )
