"""The projects of one workspace, in the work service's documents.

- `projects`: one document per project, id `<project id>`, in its workspace's partition: a unique key applies per
  partition, and `name_lower` keeps names unique in a workspace ignoring case (unique together with `workspace`).
  `workspace` says whose it is and never changes; `project` is its id. Ids come from the platform's counter
  `projects`, so a project id is unique on the platform. Shape 2: `repository`, the `source_control` id its tasks land
  in; a shape 1 project, with a forge detected from its git remote, reads as one with no repository.
- `workspace_settings`: one document per workspace, id `<workspace>`.
- `organisation_settings`: one document per organisation, id `<organisation>`: the instructions of every project.
"""

from dataclasses import replace
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    FieldSpec,
    UniqueViolation,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.projects.domain.models import (
    InvalidProject,
    OrganisationSettings,
    Project,
    ProjectChanged,
    ProjectNotFound,
    SettingsChanged,
    WorkspaceSettings,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

PROJECTS = Collection(
    "projects",
    "workspace",
    (
        FieldSpec(name="project", type="int", indexed=True),
        FieldSpec(name="workspace", type="string", indexed=True),
        FieldSpec(name="name_lower", type="string"),
    ),
    unique_together=(("workspace", "name_lower"),),
    schema=2,
    upcasts={1: lambda data: _no_forge(data)},
)


def _no_forge(data: dict[str, Any]) -> dict[str, Any]:
    """Shape 1 to 2: the host-based forge (detected from the git remote, its reason, when, and the host confirmed for
    its token) goes; a project names its repository by its `source_control` id now, and an old one names none."""
    kept = {
        key: value
        for key, value in data.items()
        if key not in ("forge", "forge_reason", "forge_detected_at", "forge_trusted")
    }
    return {**kept, "repository": None}


WORKSPACE_SETTINGS = Collection("workspace_settings", "workspace")
ORGANISATION_SETTINGS = Collection("organisation_settings", "organisation")
COUNTER = "projects"


class DocumentProjectRepository:
    def __init__(self, store: WorkStore, workspace: str, organisation: str) -> None:
        self._store = store
        self._workspace = workspace
        self._organisation = organisation

    async def workspace_settings(self) -> WorkspaceSettings:
        stored = await self._store.get(WORKSPACE_SETTINGS, self._workspace)
        if stored is None:
            return WorkspaceSettings(self._workspace)
        return WorkspaceSettings(
            self._workspace,
            stored.data["instructions"],
            stored.data["use_organisation"],
            version=stored.version,
        )

    async def update_workspace_settings(
        self, settings: WorkspaceSettings
    ) -> WorkspaceSettings:
        data: dict[str, Value] = {
            "instructions": settings.instructions,
            "use_organisation": settings.use_organisation,
        }
        try:
            version = await self._store.put(
                WORKSPACE_SETTINGS,
                self._workspace,
                Partition.workspace(self._workspace),
                data,
                if_version=settings.version,
            )
        except VersionConflict as conflict:
            raise SettingsChanged(
                "The workspace's settings were saved since they were read."
            ) from conflict
        return replace(settings, workspace=self._workspace, version=version)

    async def add_project(
        self,
        name: str,
        instructions: str = "",
        setup: str = "",
        use_workspace: bool = True,
        use_organisation: bool = True,
        workflow_id: int | None = None,
        pull_requests: bool = True,
        default_branch: str | None = None,
        repository: str | None = None,
    ) -> Project:
        project_id = await self._store.next_number(Partition.platform(), COUNTER)
        project = Project(
            project_id,
            self._workspace,
            name,
            instructions,
            setup,
            use_workspace,
            use_organisation,
            workflow_id,
            pull_requests,
            default_branch=default_branch,
            repository=repository,
        )
        return await self._put(project, if_version=0)

    async def update_project(self, project: Project) -> Project:
        there = await self._store.get(PROJECTS, str(project.id))
        if (
            there is None
            or there.data["workspace"] != self._workspace
            or project.workspace != self._workspace
        ):
            raise ProjectNotFound(project.id)
        if project.version and project.version != there.version:
            raise ProjectChanged(
                f"{project.name} was saved since it was read: read it again."
            )
        return await self._put(project, if_version=project.version or there.version)

    async def delete_project(self, project: Project) -> None:
        there = await self._store.get(PROJECTS, str(project.id))
        if there is None or there.data["workspace"] != self._workspace:
            raise ProjectNotFound(project.id)
        try:
            await self._store.delete(
                PROJECTS, str(project.id), if_version=project.version or there.version
            )
        except VersionConflict as conflict:
            raise ProjectChanged(
                f"{project.name} was saved since it was read: read it again."
            ) from conflict

    async def project(self, project_id: int) -> Project | None:
        stored = await self._store.get(PROJECTS, str(project_id))
        return (
            _project(stored)
            if stored is not None and stored.data["workspace"] == self._workspace
            else None
        )

    async def projects(self) -> list[Project]:
        stored = await self._store.all(
            PROJECTS,
            [("workspace", "eq", self._workspace)],
            order_by=("project", "asc"),
        )
        return [_project(document) for document in stored]

    async def organisation_settings(self) -> OrganisationSettings:
        stored = await self._store.get(ORGANISATION_SETTINGS, self._organisation)
        if stored is None:
            return OrganisationSettings(self._organisation)
        return OrganisationSettings(
            self._organisation, stored.data["instructions"], version=stored.version
        )

    async def update_organisation_settings(
        self, settings: OrganisationSettings
    ) -> OrganisationSettings:
        partition = Partition.organisation(self._organisation)
        try:
            version = await self._store.put(
                ORGANISATION_SETTINGS,
                self._organisation,
                partition,
                {"instructions": settings.instructions},
                if_version=settings.version,
            )
        except VersionConflict as conflict:
            raise SettingsChanged(
                "The organisation's settings were saved since they were read."
            ) from conflict
        return replace(settings, organisation=self._organisation, version=version)

    async def _put(self, project: Project, if_version: int) -> Project:
        try:
            version = await self._store.put(
                PROJECTS,
                str(project.id),
                Partition.workspace(project.workspace),
                {**_data(project), "project": project.id},
                if_version=if_version,
            )
        except VersionConflict as conflict:
            raise ProjectChanged(
                f"{project.name} was saved since it was read: read it again."
            ) from conflict
        except UniqueViolation as taken:
            raise InvalidProject(
                f"A project named {project.name} already exists in this workspace."
            ) from taken
        return replace(project, version=version)


def _data(project: Project) -> dict[str, Any]:
    return {
        "workspace": project.workspace,
        "name": project.name,
        "name_lower": project.name.lower(),
        "instructions": project.instructions,
        "setup": project.setup,
        "use_workspace": project.use_workspace,
        "use_organisation": project.use_organisation,
        "workflow_id": project.workflow_id,
        "pull_requests": project.pull_requests,
        "repository": project.repository,
        "issues": project.issues,
        "default_branch": project.default_branch,
    }


def _project(stored: Stored) -> Project:
    data = stored.data
    return Project(
        data["project"],
        data["workspace"],
        data["name"],
        instructions=data["instructions"],
        setup=data["setup"],
        use_workspace=data["use_workspace"],
        use_organisation=data["use_organisation"],
        workflow_id=data.get("workflow_id"),
        pull_requests=data["pull_requests"],
        repository=data["repository"],
        issues=data.get("issues", False),
        default_branch=data.get("default_branch"),
        version=stored.version,
    )
