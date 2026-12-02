"""Rights set by hand: every secret allowed but those denied to a coordinator by name."""

from collections.abc import Sequence

from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey
from naas_abi_core.services.work.coordinators.domain.secret_models import ScopeSecret


class InMemoryCoordinatorSecretRights:
    def __init__(self) -> None:
        self.denied: set[tuple[CoordinatorKey, str]] = set()

    def deny(self, key: CoordinatorKey, name: str) -> None:
        self.denied.add((key, name))

    async def usable(
        self, key: CoordinatorKey, secrets: Sequence[ScopeSecret]
    ) -> list[bool]:
        return [(key, secret.name) not in self.denied for secret in secrets]
