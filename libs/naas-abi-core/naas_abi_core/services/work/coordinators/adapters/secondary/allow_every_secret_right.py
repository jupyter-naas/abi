"""Every coordinator may use every secret of its scope, until the owners of its place and their `secret` rules say
otherwise. The scope itself is the operations' to check."""

from collections.abc import Sequence

from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey
from naas_abi_core.services.work.coordinators.domain.secret_models import ScopeSecret


class AllowEverySecretRight:
    async def usable(
        self, key: CoordinatorKey, secrets: Sequence[ScopeSecret]
    ) -> list[bool]:
        return [True] * len(secrets)
