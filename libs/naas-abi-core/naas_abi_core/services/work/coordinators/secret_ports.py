"""Ports of the secrets coordinators use, beside `ports.py`: only the API runs them. Adapters in `adapters/`, shared
tests in `adapters/contracts/`."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey
from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ScopeSecret,
    SecretMasks,
    SecretsScope,
)


@runtime_checkable
class CoordinatorSecrets(Protocol):
    """The secrets coordinators use, as the secrets domain resolves them for a scope, through an adapter: no
    message holds a value. Shared tests in `adapters/contracts/coordinator_secrets_contract.py`."""

    async def available(self, scope: SecretsScope) -> list[ScopeSecret]:
        """One secret per name, by name, without values: none for a scope the secrets domain doesn't know."""
        ...

    async def values(self, scope: SecretsScope, names: Sequence[str]) -> dict[str, str]:
        """The values of the named secrets, in the order asked, and no others. Raises InvalidRequest naming the names the
        scope doesn't have and those it has, or why a value can't be handed out."""
        ...

    async def record_use(
        self,
        scope: SecretsScope,
        names: Sequence[str],
        coordinator: str,
        session_id: str,
    ) -> None:
        """One use of each named secret by `coordinator` (its label), from that agent session, with no task or stage. Raises
        InvalidRequest."""
        ...

    async def masks(self, scopes: Sequence[SecretsScope] | None) -> list[SecretMasks]:
        """The strings that count as each value the scopes get, each secret once, read at once: what a coordinator's
        writes are checked against. None: every secret of every level and scope. A secret the API can't open is left
        out, as no one can get it now."""
        ...


@runtime_checkable
class CoordinatorSecretRights(Protocol):
    """Whether a coordinator may use secrets at their level and scope: the access port, bound to IAM later, by the
    `secret` rules of the owners of the coordinator's place. Shared tests in
    `adapters/contracts/coordinator_secret_rights_contract.py`."""

    async def usable(
        self, key: CoordinatorKey, secrets: Sequence[ScopeSecret]
    ) -> list[bool]:
        """For each of `secrets`, in order, whether the coordinator may use it: all of one command's or listing's at
        once, so what decides is read once."""
        ...
