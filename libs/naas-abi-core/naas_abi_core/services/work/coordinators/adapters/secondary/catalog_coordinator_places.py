"""Projects and workspaces as coordinators cover them, read afresh from the project catalogs of one organisation each
time: a renamed project or edited instructions reach the next start. The organisation coordinator covers every project
of every workspace of its organisation where its person has a role, and no other: a name of a workspace or a project
tells a person about work that they may not see. Else a place is the same for every person: each person's coordinator of
it gets it with its own key."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from naas_abi_core.services.work.coordinators.domain.coordinators import ANYONE
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Kind,
    Place,
    ScopeProject,
    ScopeWorkspace,
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.projects.domain.catalog import instruction_layers
from naas_abi_core.services.work.projects.domain.models import (
    InstructionLayer,
    InstructionLevel,
    Project,
    WorkspaceSettings,
)
from naas_abi_core.services.work.runs.domain.briefs import instructions_text
from naas_abi_core.services.work.runs.domain.models import (
    InstructionLayer as RunsLayer,
)
from naas_abi_core.services.work.runs.domain.models import (
    InstructionLevel as RunsLevel,
)


class WorkspaceCatalog(Protocol):
    """The projects of one workspace and the instructions above them: `projects.domain.catalog.ProjectCatalog`."""

    async def projects(self) -> list[Project]: ...

    async def workspace_settings(self) -> WorkspaceSettings: ...

    async def organisation_instructions(self) -> str: ...


@dataclass(frozen=True)
class CatalogWorkspace:
    """A workspace of the organisation: its id, its name, and its project catalog."""

    id: str
    name: str
    catalog: WorkspaceCatalog


@dataclass(frozen=True)
class _Read:
    workspace: CatalogWorkspace
    settings: WorkspaceSettings
    projects: tuple[Project, ...]


class CatalogCoordinatorPlaces:
    def __init__(
        self,
        organisation_id: str,
        workspaces: Callable[[], Awaitable[Sequence[CatalogWorkspace]]],
        member: Callable[[str, str], Awaitable[bool]] | None = None,
    ) -> None:
        """`workspaces`: the organisation's workspaces, each with its catalog, read at each call. `member(person,
        workspace)`: whether the person has a role there; it raises on a read error, and so does the place (None: no
        IAM, each person sees every workspace)."""
        self._organisation_id = organisation_id
        self._workspaces = workspaces
        self._member = member

    @property
    def organisation_id(self) -> str:
        return self._organisation_id

    async def place(self, key: CoordinatorKey) -> Place:
        read, organisation_text = await self._read()
        person = key.person
        if key.kind is Kind.ORGANISATION:
            if key.id != self._organisation_id:
                raise LookupError(key)
            seen = await self._seen(read, person)
            return self._organisation_place(seen, organisation_text, person)
        for workspace in read:
            if key.kind is Kind.WORKSPACE and key.id == workspace.workspace.id:
                return self._workspace_place(workspace, organisation_text, person)
            if key.kind is Kind.PROJECT:
                for project in workspace.projects:
                    if project.id == key.id:
                        return self._project_place(
                            project, workspace, organisation_text, person
                        )
        raise LookupError(key)

    async def places(self, person: str) -> list[Place]:
        read, organisation_text = await self._read()
        read = await self._seen(read, person)
        projects = sorted(
            ((p, w) for w in read for p in w.projects), key=lambda pair: pair[0].id
        )
        return [
            # Its instructions only `place(organisation)` builds: only a start reads them.
            self._organisation_place(read, None, person),
            *(self._workspace_place(w, organisation_text, person) for w in read),
            *(
                self._project_place(p, w, organisation_text, person)
                for p, w in projects
            ),
        ]

    async def _seen(self, read: list[_Read], person: str) -> list[_Read]:
        """The workspaces where the person has a role; every one for `ANYONE`, which the work service alone asks."""
        if self._member is None or person == ANYONE:
            return read
        return [w for w in read if await self._member(person, w.workspace.id)]

    async def _read(self) -> tuple[list[_Read], str]:
        """Every workspace, by id, with its settings and projects, and the instructions for every project of the
        organisation."""
        read = []
        organisation_text = ""
        for workspace in sorted(await self._workspaces(), key=lambda w: w.id):
            catalog = workspace.catalog
            projects = sorted(await catalog.projects(), key=lambda p: p.id)
            read.append(
                _Read(workspace, await catalog.workspace_settings(), tuple(projects))
            )
            organisation_text = organisation_text or (
                await catalog.organisation_instructions()
            )
        return read, organisation_text

    def _project_place(
        self, project: Project, workspace: _Read, organisation_text: str, person: str
    ) -> Place:
        """Its project's instructions, as its project's agents get them."""
        layers = instruction_layers(
            project, workspace.settings, workspace.workspace.name, organisation_text
        )
        return Place(
            project_key(project.id, person),
            workspace.workspace.id,
            workspace.workspace.name,
            project.name,
            (_scope(project, workspace),),
            _text(layers),
            organisation_id=self._organisation_id,
        )

    def _workspace_place(
        self, workspace: _Read, organisation_text: str, person: str
    ) -> Place:
        """Every project of the workspace, first one first; the instructions for every project of the organisation
        (unless the workspace turned them off) and its own, none of one project's."""
        layers = []
        if workspace.settings.use_organisation:
            layers.append(
                InstructionLayer(InstructionLevel.ORGANISATION, "", organisation_text)
            )
        layers.append(
            InstructionLayer(
                InstructionLevel.WORKSPACE,
                workspace.workspace.name,
                workspace.settings.instructions,
            )
        )
        return Place(
            workspace_key(workspace.workspace.id, person),
            workspace.workspace.id,
            workspace.workspace.name,
            None,
            tuple(_scope(p, workspace) for p in workspace.projects),
            _text(layers),
            organisation_id=self._organisation_id,
        )

    def _organisation_place(
        self, read: list[_Read], organisation_text: str | None, person: str
    ) -> Place:
        """Every project of every workspace, by workspace then project; the instructions as each workspace's
        coordinator gets them, for every workspace: those for every project once (unless every workspace turned them
        off), then each workspace's own. None for `organisation_text`: none at all."""
        layers = []
        if organisation_text is not None:
            if not read or any(w.settings.use_organisation for w in read):
                layers.append(
                    InstructionLayer(
                        InstructionLevel.ORGANISATION, "", organisation_text
                    )
                )
            layers += [
                InstructionLayer(
                    InstructionLevel.WORKSPACE,
                    w.workspace.name,
                    w.settings.instructions,
                )
                for w in read
            ]
        return Place(
            organisation_key(self._organisation_id, person),
            None,
            "",
            None,
            tuple(_scope(p, w) for w in read for p in w.projects),
            _text(layers),
            tuple(ScopeWorkspace(w.workspace.id, w.workspace.name) for w in read),
            organisation_id=self._organisation_id,
        )


def _scope(project: Project, workspace: _Read) -> ScopeProject:
    return ScopeProject(
        project.id, project.name, workspace.workspace.name, workspace.workspace.id
    )


def _text(layers: Sequence[InstructionLayer]) -> str:
    return instructions_text(
        [
            RunsLayer(RunsLevel(layer.level.value), layer.name, layer.text)
            for layer in layers
            if layer.text.strip()
        ]
    )
