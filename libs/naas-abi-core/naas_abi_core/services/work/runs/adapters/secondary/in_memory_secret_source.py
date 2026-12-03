from naas_abi_core.services.work.runs.domain.models import SecretInfo


class InMemorySecretSource:
    """Secrets for tests: each project's, already resolved by name."""

    def __init__(self, projects: dict[int, list[SecretInfo]] | None = None) -> None:
        self.projects = projects if projects is not None else {}

    async def secrets(self, project_id: int) -> list[SecretInfo]:
        return sorted(self.projects.get(project_id, []), key=lambda secret: secret.name)
