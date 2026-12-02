"""Coordinators' secrets held in memory, resolved by the same rules as the secrets domain: a project's own over its
workspace's, over its organisation's, by name."""

from collections.abc import Sequence
from dataclasses import dataclass

from naas_abi_core.services.work.coordinators.domain.models import InvalidRequest
from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ScopeSecret,
    SecretMasks,
    SecretsScope,
)

NARROWNESS = {"organisation": 0, "workspace": 1, "project": 2}


@dataclass(frozen=True)
class HeldSecret:
    secret: ScopeSecret
    value: str


@dataclass(frozen=True)
class RecordedUse:
    name: str
    level: str
    scope_id: int | str | None
    coordinator: str
    session_id: str


class InMemoryCoordinatorSecrets:
    def __init__(self, projects: dict[int, str] | None = None) -> None:
        """`projects`: each project's workspace, by project id."""
        self.projects = dict(projects or {})
        self.secrets: list[HeldSecret] = []
        self.uses: list[RecordedUse] = []

    def add(
        self,
        level: str,
        scope_id: int | str | None,
        name: str,
        value: str,
        description: str = "",
    ) -> None:
        self.secrets.append(
            HeldSecret(ScopeSecret(name, level, scope_id, description), value)
        )

    async def available(self, scope: SecretsScope) -> list[ScopeSecret]:
        return [held.secret for held in self._winners(scope)]

    async def values(self, scope: SecretsScope, names: Sequence[str]) -> dict[str, str]:
        return {held.secret.name: held.value for held in self._chosen(scope, names)}

    async def record_use(
        self,
        scope: SecretsScope,
        names: Sequence[str],
        coordinator: str,
        session_id: str,
    ) -> None:
        for held in self._chosen(scope, names):
            secret = held.secret
            self.uses.append(
                RecordedUse(
                    secret.name, secret.level, secret.scope_id, coordinator, session_id
                )
            )

    async def masks(self, scopes: Sequence[SecretsScope] | None) -> list[SecretMasks]:
        chosen = (
            self.secrets
            if scopes is None
            else [held for scope in scopes for held in self._winners(scope)]
        )
        unique = list({id(held): held for held in chosen}.values())
        return [SecretMasks(held.secret.name, (held.value,)) for held in unique]

    def _chosen(self, scope: SecretsScope, names: Sequence[str]) -> list[HeldSecret]:
        winners = {held.secret.name: held for held in self._winners(scope)}
        wanted = list(dict.fromkeys(names))
        if unknown := [name for name in wanted if name not in winners]:
            has = f"It has {', '.join(winners)}." if winners else "It has none."
            raise InvalidRequest(
                f"{scope.label} has no secret {', '.join(unknown)}. {has}"
            )
        return [winners[name] for name in wanted]

    def _winners(self, scope: SecretsScope) -> list[HeldSecret]:
        if (
            scope.project_id is not None
            and self.projects.get(scope.project_id) != scope.workspace_id
        ):
            return []
        applying = [
            held
            for held in self.secrets
            if held.secret.level == "organisation"
            or (
                held.secret.level == "workspace"
                and held.secret.scope_id == scope.workspace_id
            )
            or (
                held.secret.level == "project"
                and scope.project_id is not None
                and held.secret.scope_id == scope.project_id
            )
        ]
        best: dict[str, HeldSecret] = {}
        for held in applying:
            name = held.secret.name
            if (
                name not in best
                or NARROWNESS[held.secret.level] > NARROWNESS[best[name].secret.level]
            ):
                best[name] = held
        return [best[name] for name in sorted(best)]
