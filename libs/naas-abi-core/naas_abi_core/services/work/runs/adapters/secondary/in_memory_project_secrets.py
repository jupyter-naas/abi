from naas_abi_core.services.work.runs.domain.models import SecretMasks, SecretsUnopened


class InMemoryProjectSecrets:
    """Each project's secrets, set by hand with the strings that count as their values: for tests."""

    def __init__(self) -> None:
        self._secrets: dict[int, list[SecretMasks]] = {}
        self._unopened: dict[int, SecretsUnopened] = {}

    def set(self, project_id: int, name: str, *masks: str) -> None:
        self._secrets.setdefault(project_id, []).append(SecretMasks(name, masks))

    def set_unopened(self, project_id: int, *names: str) -> None:
        """Secrets of the project the secret service can't open."""
        self._unopened[project_id] = SecretsUnopened(names)

    def clear(self, project_id: int) -> None:
        self._secrets.pop(project_id, None)
        self._unopened.pop(project_id, None)

    async def masks(self, project_id: int) -> tuple[SecretMasks, ...]:
        if (unopened := self._unopened.get(project_id)) is not None:
            raise unopened
        return tuple(self._secrets.get(project_id, ()))

    async def has_secrets(self, project_id: int) -> bool:
        return bool(self._secrets.get(project_id)) or project_id in self._unopened
