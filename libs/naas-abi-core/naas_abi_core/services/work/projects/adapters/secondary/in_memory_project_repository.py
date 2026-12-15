import itertools
from dataclasses import replace

from naas_abi_core.services.work.projects.domain.models import (
    InvalidProject,
    OrganisationSettings,
    Project,
    ProjectChanged,
    ProjectNotFound,
    SettingsChanged,
    WorkspaceSettings,
)


class InMemoryProjectStorage:
    """What the projects of every workspace share in one process: project ids are unique on the platform."""

    def __init__(self) -> None:
        self.ids = itertools.count(1)
        self.projects: dict[int, Project] = {}
        self.settings: dict[str, WorkspaceSettings] = {}
        self.organisations: dict[str, OrganisationSettings] = {}


class InMemoryProjectRepository:
    """The projects of one workspace, in memory, with versions as the document adapter keeps them."""

    def __init__(
        self,
        workspace: str = "w1",
        organisation: str = "o1",
        storage: InMemoryProjectStorage | None = None,
    ) -> None:
        self._workspace = workspace
        self._organisation = organisation
        self._storage = storage or InMemoryProjectStorage()

    async def workspace_settings(self) -> WorkspaceSettings:
        return self._storage.settings.get(
            self._workspace, WorkspaceSettings(self._workspace)
        )

    async def update_workspace_settings(
        self, settings: WorkspaceSettings
    ) -> WorkspaceSettings:
        there = await self.workspace_settings()
        if settings.version != there.version:
            raise SettingsChanged(
                "The workspace's settings were saved since they were read."
            )
        stored = replace(settings, workspace=self._workspace, version=there.version + 1)
        self._storage.settings[self._workspace] = stored
        return stored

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
        self._check_name(name, None)
        project = Project(
            next(self._storage.ids),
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
            version=1,
        )
        self._storage.projects[project.id] = project
        return project

    async def update_project(self, project: Project) -> Project:
        there = self._storage.projects.get(project.id)
        if (
            there is None
            or there.workspace != self._workspace
            or project.workspace != self._workspace
        ):
            raise ProjectNotFound(project.id)
        if project.version and project.version != there.version:
            raise ProjectChanged(
                f"{project.name} was saved since it was read: read it again."
            )
        self._check_name(project.name, project.id)
        stored = replace(project, version=there.version + 1)
        self._storage.projects[project.id] = stored
        return stored

    async def delete_project(self, project: Project) -> None:
        there = self._storage.projects.get(project.id)
        if there is None or there.workspace != self._workspace:
            raise ProjectNotFound(project.id)
        if project.version and project.version != there.version:
            raise ProjectChanged(
                f"{project.name} was saved since it was read: read it again."
            )
        del self._storage.projects[project.id]

    async def project(self, project_id: int) -> Project | None:
        project = self._storage.projects.get(project_id)
        return (
            project
            if project is not None and project.workspace == self._workspace
            else None
        )

    async def projects(self) -> list[Project]:
        return sorted(
            (
                p
                for p in self._storage.projects.values()
                if p.workspace == self._workspace
            ),
            key=lambda p: p.id,
        )

    async def organisation_settings(self) -> OrganisationSettings:
        return self._storage.organisations.get(
            self._organisation, OrganisationSettings(self._organisation)
        )

    async def update_organisation_settings(
        self, settings: OrganisationSettings
    ) -> OrganisationSettings:
        there = await self.organisation_settings()
        if settings.version != there.version:
            raise SettingsChanged(
                "The organisation's settings were saved since they were read."
            )
        stored = replace(
            settings, organisation=self._organisation, version=there.version + 1
        )
        self._storage.organisations[self._organisation] = stored
        return stored

    def _check_name(self, name: str, project_id: int | None) -> None:
        if any(
            p.name.lower() == name.lower() and p.id != project_id
            for p in self._storage.projects.values()
            if p.workspace == self._workspace
        ):
            raise InvalidProject(
                f"A project named {name} already exists in this workspace."
            )
