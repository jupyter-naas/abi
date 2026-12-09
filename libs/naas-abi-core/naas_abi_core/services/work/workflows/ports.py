"""Ports of the workflows domain. Adapters in `adapters/`, shared tests in `adapters/contracts/`.

Each adapter is bound to one workspace: workflows belong to a workspace, and so do the projects that follow them.
"""

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from naas_abi_core.services.work.workflows.domain.models import (
    PlacedSchedule,
    PlacedTask,
    ProfileChoice,
    Recipe,
    SeedData,
    Workflow,
)


class WorkflowRepository(Protocol):
    """The workflows of one workspace."""

    async def workflows(self) -> list[Workflow]:
        """Oldest first, each with the version it was read at."""
        ...

    async def workflow(self, workflow_id: int) -> Workflow | None: ...

    async def add(self, workflow: Workflow) -> Workflow:
        """Stores it under a new id (its own is ignored), after the ids seeded: the one it comes back with."""
        ...

    async def save(self, workflows: Sequence[Workflow]) -> None:
        """Replaces each saved workflow, and makes the one marked `default` the default (taking the default over changes
        one workspace document). Raises LookupError for an unknown workflow before it writes anything, and
        WorkflowChanged when a workflow read at a version was saved since."""
        ...

    async def delete(self, workflow_id: int) -> None: ...

    async def seeded(self) -> bool:
        """Whether the seed is done: its marker is written."""
        ...

    async def seed(self, workflows: Sequence[Workflow]) -> bool:
        """Stores these with their own ids, then the marker, unless the marker is there. Whether it stored them: seeding
        happens once. A repeat after a stop in between stores the same workflows again; an id that holds another
        workflow is refused with WorkflowError. Seed before the first `add`."""
        ...


class RecipeCheck(Protocol):
    async def check(self, recipe: Recipe, saved: Recipe | None = None) -> Recipe:
        """The recipe as it is saved, checked as a column's recipe is: its provider (an agent profile), model, effort
        and prompt, and a newly chosen model against the models offered. A model `saved` already chose is not checked
        again. Raises InvalidWorkflow with the reason, ProfilesUnavailable when the profiles cannot be read."""
        ...


class AgentProfiles(Protocol):
    """The `agent_session` profiles of the workspace, as the call's caller reads them: whether the caller may use
    each, and whether the workspace offers its model. The `agent_session` service binds it (`AgentSessionProfiles`);
    `InMemoryAgentProfiles` is for tests. Shared tests in `adapters/contracts/agent_profiles_contract.py`."""

    async def profile(self, profile_id: str) -> ProfileChoice | None:
        """None for a profile that does not exist, or that the caller may not read. Raises ProfilesUnavailable when
        it cannot tell."""
        ...

    async def profiles(self) -> list[ProfileChoice]:
        """Every profile the caller may list, in the service's order. Raises ProfilesUnavailable."""
        ...


class ProjectWorkflows(Protocol):
    """The projects of the workspace as workflows see them: the workflow each one follows."""

    async def workflow_ids(self) -> dict[int, int | None]:
        """Every project's workflow; None before it has one."""
        ...

    async def assign(self, project_id: int, workflow_id: int) -> None:
        """Raises LookupError for an unknown project."""
        ...


class TaskPlaces(Protocol):
    """Where the tasks of the workspace sit, as removing a column or deleting a workflow needs it: each task follows
    its own workflow."""

    async def tasks(self) -> list[PlacedTask]:
        """Every task, archived ones included."""
        ...

    def still(self) -> AbstractAsyncContextManager[None]:
        """Holds every change to where tasks sit (a move, a new task) while entered: a change that checks where they
        sit, then saves, can't have one slip in between. In one process only, until the board's adapter checks across
        processes."""
        ...


class SchedulePlaces(Protocol):
    """Where the schedules of the workspace make their tasks: the workflow each follows and the column it starts in."""

    async def schedules(self) -> list[PlacedSchedule]:
        """Every schedule, paused ones included."""
        ...

    def still(self) -> AbstractAsyncContextManager[None]:
        """Holds every change to schedules (a new one, an edit) while entered: a change that checks where they start,
        then saves, can't have one slip in between. In one process only, as `TaskPlaces.still`."""
        ...


class SeedSource(Protocol):
    async def seed_data(self) -> SeedData:
        """What the Standard workflows of a workspace start from: the recipes by column, the send-back limit, and the
        columns each project turned the agent off in."""
        ...
