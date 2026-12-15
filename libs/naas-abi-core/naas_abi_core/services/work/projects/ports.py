"""Ports of the projects domain. Adapters in `adapters/`, shared tests in `adapters/contracts/`."""

from typing import Protocol

from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    OrganisationSettings,
    Project,
    WorkspaceSettings,
)


class ProjectRepository(Protocol):
    """The projects of one workspace, the workspace's settings, and the instructions of its organisation."""

    async def workspace_settings(self) -> WorkspaceSettings:
        """The defaults until set."""
        ...

    async def update_workspace_settings(
        self, settings: WorkspaceSettings
    ) -> WorkspaceSettings:
        """Replaces them: the settings as stored, with their new version. Raises SettingsChanged when settings read at
        a version (0: read when none were stored) were saved since."""
        ...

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
        """Stores it under a new id, unique on the platform. Raises InvalidProject when the workspace has a project of
        that name, ignoring case."""
        ...

    async def update_project(self, project: Project) -> Project:
        """Replaces it: the project as stored, with its new version. Raises ProjectNotFound for a project of no workspace
        or of another, ProjectChanged when a project read at a version was saved since, and InvalidProject for a name
        taken in the workspace."""
        ...

    async def delete_project(self, project: Project) -> None:
        """Deletes it, as read: raises ProjectNotFound for a project of no workspace or of another, ProjectChanged
        when a project read at a version was saved since. Its name is free again."""
        ...

    async def project(self, project_id: int) -> Project | None:
        """None for a project of another workspace."""
        ...

    async def projects(self) -> list[Project]:
        """By id."""
        ...

    async def organisation_settings(self) -> OrganisationSettings:
        """The settings of the workspace's organisation: the instructions for every project; empty until set."""
        ...

    async def update_organisation_settings(
        self, settings: OrganisationSettings
    ) -> OrganisationSettings:
        """Replaces them, as `update_workspace_settings` does. Raises SettingsChanged."""
        ...


class BranchLister(Protocol):
    """The branches of a project's repository (`Project.repository`). Bound on `source_control`
    (`SourceControlBranchLister`, as the caller); `InMemoryBranchLister` is for tests. Raises RepositoryUnreachable, or
    BranchesUnavailable with the reason (no repository named, one the caller may not read)."""

    async def branches(self, project: Project) -> tuple[Branch, ...]: ...

    async def fetch(self, project: Project) -> None:
        """Brings the branches up to date with the repository: nothing to do on a forge, which `branches` reads now.
        Raises RepositoryUnreachable, or BranchesUnavailable with the reason."""
        ...


class WorkflowDefaults(Protocol):
    async def default_workflow(self) -> int | None:
        """The workflow new projects of the workspace follow; None before there is one."""
        ...
