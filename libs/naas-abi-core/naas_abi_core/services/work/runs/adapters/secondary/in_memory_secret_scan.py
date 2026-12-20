from collections.abc import Mapping, Sequence

from naas_abi_core.services.work.board.domain.leaks import masking_strings
from naas_abi_core.services.work.runs.domain.models import SecretsUnopened


class InMemorySecretScan:
    """The secrets each project's agents are given, with their values, for tests: the secret service's scan, in
    memory. A value counts as found by the masking rule the secret service uses (`masking_strings`). `unreadable`
    names the secrets it can't scan. `scanned` keeps each call's project and texts."""

    def __init__(
        self,
        secrets: Mapping[int, Mapping[str, str]] | None = None,
        unreadable: Sequence[str] = (),
    ) -> None:
        self._secrets = {
            project: dict(values) for project, values in (secrets or {}).items()
        }
        self._unreadable = tuple(unreadable)
        self.scanned: list[tuple[int, tuple[str, ...]]] = []

    def give(self, project_id: int, name: str, value: str) -> None:
        self._secrets.setdefault(project_id, {})[name] = value

    async def held(
        self, project_id: int, texts: Sequence[str], branch: str | None = None
    ) -> tuple[str, ...]:
        self.scanned.append((project_id, tuple(texts)))
        secrets = self._secrets.get(project_id, {})
        if unopened := tuple(name for name in secrets if name in self._unreadable):
            raise SecretsUnopened(unopened)
        return tuple(
            name
            for name, value in secrets.items()
            if any(mask in text for mask in masking_strings(value) for text in texts)
        )
