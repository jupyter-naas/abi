from naas_abi_core.services.work.board.domain.models import SecretMasks


class InMemoryProjectSecrets:
    """Each project's secrets, set by hand: for tests and the in-process setup."""

    def __init__(self, secrets: dict[int, list[SecretMasks]] | None = None) -> None:
        self._secrets = {
            project_id: list(found) for project_id, found in (secrets or {}).items()
        }
        self._unopened: dict[int, list[str]] = {}

    def set(self, project_id: int, name: str, *masks: str) -> None:
        self._secrets.setdefault(project_id, []).append(SecretMasks(name, masks))

    def set_unopened(self, project_id: int, *names: str) -> None:
        """Secrets of the project the service can't open: the board leaves them out."""
        self._unopened.setdefault(project_id, []).extend(names)

    async def masks(self, project_id: int) -> list[SecretMasks]:
        return list(self._secrets.get(project_id, []))
