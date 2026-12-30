"""The coordinators' and the Masters' ports that read the platform: the models a workspace offers, who may approve a
request (IAM), and the secrets a coordinator may name.

- `OfferCoordinatorModels`, `OfferMasterModels`: a recipe is checked against the offer of the organisation's
  workspaces (`runs.OfferedModels`, the agent profiles of each workspace, as agent_session's `OfferCheck` reads them).
  A coordinator's recipe passes when one workspace of its organisation offers its model; the `agent_session` service
  checks the offer of its place's workspace again when it starts.
- `IamRequestApprovers`: `may` asks IAM whether the person holds the right a step needs on the project's tasks, as a
  call of theirs would; `holders` gives who holds `work:ApproveRequest` on the project (None: in the organisation),
  among the members of the project, its workspace and the organisation.
- `NamedCoordinatorSecrets`: the secrets of a scope by name, level and description, never a value: the agents'
  accounts never hold a `secret` action, so no value is handed out, and a write holds none to mask.
- `IamCoordinatorSecretRights`: a coordinator may name a secret while its person may read it (`secret:Get`).

IAM decides with what it stores (`schedules/adapters/secondary/iam_owner_access.py`, "Limit"): a right given only by
the groups a live sign-in brings is not seen here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
)
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.work.approvers import LANDING_ROUTES
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Recipe,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    InvalidRequest as CoordinatorInvalid,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ScopeSecret,
    SecretMasks,
    SecretsScope,
)
from naas_abi_core.services.work.master.domain.models import (
    InvalidRequest as MasterInvalid,
)
from naas_abi_core.services.work.runs.domain.providers import (
    InvalidPreset,
    provider_label,
    validate_preset,
)
from naas_abi_core.services.work.runs.ports import OfferedModels
from naas_abi_core.services.work.schedules.adapters.secondary.iam_owner_access import (
    owner_principal,
)

NOT_OFFERED = "No workspace of the organisation offers {model!r} for {provider}."
NOT_IN_WORKSPACE = "The workspace offers no {model!r} for {provider}."
NO_VALUES = "A coordinator gets no secret's value: its agent session gets the secrets its place grants, by their names."


async def _offered(
    models: OfferedModels, workspaces: Iterable[str], provider: str, model: str
) -> bool:
    for workspace in workspaces:
        for offered in await models.models(workspace, provider) or ():
            if offered.provider == provider and offered.model == model:
                return True
    return False


class OfferCoordinatorModels:
    """`coordinators.CoordinatorModels` on the offers of the organisation's workspaces (`workspaces()`)."""

    def __init__(
        self, models: OfferedModels, workspaces: Callable[[], Awaitable[list[str]]]
    ) -> None:
        self._models = models
        self._workspaces = workspaces

    async def check_recipe(self, recipe: Recipe) -> Recipe:
        try:
            preset = validate_preset(
                recipe.provider.strip(), recipe.model, recipe.effort
            )
        except InvalidPreset as invalid:
            raise CoordinatorInvalid(str(invalid)) from invalid
        if preset.model is not None and not await _offered(
            self._models, await self._workspaces(), preset.provider, preset.model
        ):
            raise CoordinatorInvalid(
                NOT_OFFERED.format(
                    model=preset.model, provider=self.label(preset.provider)
                )
            )
        return Recipe(preset.provider, preset.model, preset.effort)

    def label(self, provider: str) -> str:
        return provider_label(provider)


class OfferMasterModels:
    """`master.MasterModels` on the offers: of the Master's workspace, or of any workspace of the organisation."""

    def __init__(
        self, models: OfferedModels, workspaces: Callable[[], Awaitable[list[str]]]
    ) -> None:
        self._models = models
        self._workspaces = workspaces

    async def check_recipe(
        self,
        provider: str,
        model: str | None,
        effort: str | None,
        workspace_id: str | None,
    ) -> tuple[str, str | None, str | None]:
        try:
            preset = validate_preset(provider.strip(), model, effort)
        except InvalidPreset as invalid:
            raise MasterInvalid(str(invalid)) from invalid
        if preset.model is not None:
            workspaces = (
                [workspace_id] if workspace_id is not None else await self._workspaces()
            )
            if not await _offered(
                self._models, workspaces, preset.provider, preset.model
            ):
                text = NOT_IN_WORKSPACE if workspace_id is not None else NOT_OFFERED
                raise MasterInvalid(
                    text.format(
                        model=preset.model, provider=self.label(preset.provider)
                    )
                )
        return preset.provider, preset.model, preset.effort

    def label(self, provider: str) -> str:
        return provider_label(provider)


LAND = "work:LandTask"
# The right each step of a request needs, on the project's tasks. A step that needs `LAND` needs the right to merge into
# the repository the task lands in too (`IamRequestApprovers.may`).
STEP_ACTIONS = {
    "land": LAND,
    "move": "work:MoveTask",
    "lift-hold": "work:StartRun",
    # Landing on or off decides whether the task lands, and off keeps a failed landing's work: a person's own choice of
    # it is a landing's (no direct operation turns it, and a discard needs `work:LandTask`).
    "landing": LAND,
    "git": LAND,
    "approve": "work:ApproveStage",  # `approve:<column>`: a move over a gate (`approvers.APPROVE`)
}
API_ACTIONS = (
    # A Master's call of the work API, by its route, from the most precise.
    *(("POST", route, LAND) for route in LANDING_ROUTES),
    ("POST", "/notes", "work:AddNote"),
    ("POST", "/move", "work:MoveTask"),
    ("POST", "/approve", "work:ApproveStage"),
    ("POST", "/archive", "work:ArchiveTask"),
    ("POST", "/unarchive", "work:ArchiveTask"),
    ("POST", "/links", "work:LinkTasks"),
    ("DELETE", "/links", "work:LinkTasks"),
    ("POST", "/stop", "work:StopRun"),
    ("POST", "/runs", "work:StartRun"),
    ("POST", "/tasks", "work:CreateTask"),
    ("PATCH", "", "work:UpdateTask"),
    ("DELETE", "", "work:DeleteTask"),
    ("GET", "", "work:GetTask"),
)


def step_action(step: str) -> str | None:
    """The work action `step` needs; None for a step that is the person's own by nature (their own Master)."""
    head, _, rest = step.partition(":")
    if head == "master":
        return None
    if head == "api":
        method, _, path = rest.strip().partition(" ")
        route = path.partition("?")[0].rstrip("/")
        for verb, ending, action in API_ACTIONS:
            if method.upper() == verb and (
                not ending or route.endswith(ending) or f"{ending}/" in route
            ):
                return action
        return "work:UpdateTask"
    return STEP_ACTIONS.get(head, "work:UpdateTask")


class IamActionRights:
    """`coordinators.ActionRights` on IAM: a work action on a task's own resource (`work:task/<id>`), or on a new task
    of the project (`work:task/-`, a create), asked for the call's own context, as the work service asks it for a
    person's direct action. A coordinator's call runs as its account for its person: IAM checks the account's narrow
    policy and the person's own rights. `authorize(action, resource)`: IAM's answer for the current call.
    `project_container(project_id)`: the project's container, None for one IAM does not know (refused)."""

    def __init__(
        self,
        authorize: Callable[[str, str], bool],
        project_container: Callable[[int], str | None],
    ) -> None:
        self._authorize = authorize
        self._project_container = project_container

    async def may(
        self, action: str, project_id: int, task_id: int | None = None
    ) -> bool:
        def check() -> bool:
            container = self._project_container(project_id)
            if container is None:
                return False
            name = str(task_id) if task_id is not None else "-"
            resource = resource_name("work", "task", name, container=container)
            return self._authorize(f"work:{action}", resource)

        # The worker thread runs in a copy of this call's context: IAM reads who calls from it.
        return await asyncio.to_thread(check)


class IamRequestApprovers:
    """`approvers.RequestApprovers` on IAM. `project_container(project_id)`: the project's container, None for one IAM
    does not know. `organisation_container`: the organisation's. `members(containers)`: the members of those
    containers, each by the id calls name them by (read as the engine). All sync: read in a worker thread.

    The right to merge is the right to land: a step that lands needs `work:LandTask`, and `source_control:Merge` where
    the task lands. `lands_in(project_id, task_id)`: that repository and the task's pull request there (awaited; no
    repository: `work:ApproveStage` decides, as for the person's own land). `merge_resource(repository, number)`: what
    that merge is checked on."""

    def __init__(
        self,
        authorizer: Any,
        project_container: Callable[[int], str | None],
        organisation_container: Callable[[], str | None],
        members: Callable[[Sequence[str]], set[str]],
        workspace_containers: Callable[[int | None], list[str]],
        service_accounts: frozenset[str] = frozenset(),
        *,
        lands_in: Callable[
            [int | None, int | None], Awaitable[tuple[str | None, int | None]]
        ],
        merge_resource: Callable[[str, int | None], str],
    ) -> None:
        self._authorizer = authorizer
        self._project_container = project_container
        self._organisation_container = organisation_container
        self._members = members
        self._workspace_containers = workspace_containers
        self._service_accounts = service_accounts
        self._lands_in = lands_in
        self._merge_resource = merge_resource

    def _allowed(self, person: str, action: str, resource: str) -> bool:
        context = CallContext(principal=owner_principal(person, self._service_accounts))
        return bool(self._authorizer.check(context, action, resource).allowed)

    def _task_resource(
        self, project_id: int | None, task_id: int | None = None
    ) -> str | None:
        """The task's own resource, as the person's action on it is checked (`WorkService._task_name`); the project's
        tasks (`work:task/-`) for a step that names no task. With no project, the organisation's tasks (`task/-`): no
        task lives in the organisation's own container, so never a task's id there."""
        container = (
            self._project_container(project_id)
            if project_id is not None
            else self._organisation_container()
        )
        if container is None:
            return None
        name = str(task_id) if task_id is not None and project_id is not None else "-"
        return resource_name("work", "task", name, container=container)

    async def may(
        self, person: str, project_id: int | None, step: str, task_id: int | None = None
    ) -> bool:
        action = step_action(step)
        if action is None:
            return True
        # A read that fails raises: it decides nothing.
        lands = await self._lands_in(project_id, task_id) if action == LAND else None

        def check() -> bool:
            resource = self._task_resource(project_id, task_id)
            return resource is not None and self._holds(person, action, resource, lands)

        return await asyncio.to_thread(check)

    def _holds(
        self,
        person: str,
        action: str,
        resource: str,
        lands: tuple[str | None, int | None] | None,
    ) -> bool:
        """Whether they hold `action` on the task; for a landing (`lands`: where), the right to merge there too."""
        if not self._allowed(person, action, resource):
            return False
        if action != LAND or lands is None:
            return True
        repository, number = lands
        if repository is None:
            return self._allowed(person, "work:ApproveStage", resource)
        return self._allowed(
            person, "source_control:Merge", self._merge_resource(repository, number)
        )

    def _candidates(self, project_id: int | None) -> set[str]:
        """The members of the project, of its workspace and of the organisation."""
        containers = [
            c
            for c in (
                self._project_container(project_id) if project_id is not None else None,
                *self._workspace_containers(project_id),
                self._organisation_container(),
            )
            if c is not None
        ]
        with as_service_account("engine"):
            return self._members(containers)

    async def holders(self, project_id: int | None) -> frozenset[str]:
        def read() -> frozenset[str]:
            organisation = self._organisation_container()
            if project_id is not None:
                resource = self._project_container(project_id)
            elif organisation is not None:
                resource = resource_name("work", "project", "-", container=organisation)
            else:
                resource = None
            if resource is None:
                return frozenset()
            return frozenset(
                person
                for person in self._candidates(project_id)
                if self._allowed(person, "work:ApproveRequest", resource)
            )

        return await asyncio.to_thread(read)

    async def able(
        self, project_id: int, steps: Iterable[str], task_id: int
    ) -> frozenset[str]:
        actions = [a for a in map(step_action, steps) if a is not None]
        lands = await self._lands_in(project_id, task_id) if LAND in actions else None

        def read() -> frozenset[str]:
            resource = self._task_resource(project_id, task_id)
            if resource is None:
                return frozenset()
            return frozenset(
                person
                for person in self._candidates(project_id)
                if all(
                    self._holds(person, action, resource, lands)
                    for action in ("work:GetTask", *actions)
                )
            )

        return await asyncio.to_thread(read)


class NamedCoordinatorSecrets:
    """`coordinators.CoordinatorSecrets`: the secrets of a scope by name, level and description (`listed(scope)`, sync,
    read in a worker thread), never a value."""

    def __init__(
        self, listed: Callable[[SecretsScope], list[ScopeSecret]] | None = None
    ) -> None:
        self._listed = listed

    async def available(self, scope: SecretsScope) -> list[ScopeSecret]:
        if self._listed is None:
            return []
        listed = self._listed
        found = await asyncio.to_thread(listed, scope)
        by_name: dict[str, ScopeSecret] = {}
        for secret in found:
            by_name.setdefault(secret.name, secret)
        return [by_name[name] for name in sorted(by_name)]

    async def values(self, scope: SecretsScope, names: Sequence[str]) -> dict[str, str]:
        raise CoordinatorInvalid(NO_VALUES)

    async def record_use(
        self,
        scope: SecretsScope,
        names: Sequence[str],
        coordinator: str,
        session_id: str,
    ) -> None:
        raise CoordinatorInvalid(NO_VALUES)

    async def masks(self, scopes: Sequence[SecretsScope] | None) -> list[SecretMasks]:
        return []


class IamCoordinatorSecretRights:
    """`coordinators.CoordinatorSecretRights` on IAM: the coordinator's person may read the secret (`secret:Get`)."""

    def __init__(
        self,
        authorizer: Any,
        secret_resource: Callable[[ScopeSecret], str],
        service_accounts: frozenset[str] = frozenset(),
    ) -> None:
        self._authorizer = authorizer
        self._secret_resource = secret_resource
        self._service_accounts = service_accounts

    async def usable(
        self, key: CoordinatorKey, secrets: Sequence[ScopeSecret]
    ) -> list[bool]:
        def check() -> list[bool]:
            context = CallContext(
                principal=owner_principal(key.person, self._service_accounts)
            )
            return [
                bool(
                    self._authorizer.check(
                        context, "secret:Get", self._secret_resource(secret)
                    ).allowed
                )
                for secret in secrets
            ]

        return await asyncio.to_thread(check)
