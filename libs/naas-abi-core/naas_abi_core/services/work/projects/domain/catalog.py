import dataclasses
import logging
from collections.abc import Callable

from naas_abi_core.services.work.branches import (
    KNOWN_REMOTES,
    choosable_branch,
    target_refusal,
)
from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    BranchChoice,
    BranchesUnavailable,
    InstructionLayer,
    InstructionLevel,
    InvalidProject,
    Project,
    ProjectNotFound,
    RepositoryUnreachable,
    WorkspaceSettings,
    repository_ok,
)
from naas_abi_core.services.work.projects.ports import (
    BranchLister,
    ProjectRepository,
    WorkflowDefaults,
)

log = logging.getLogger(__name__)

MAX_NAME = 80
MAX_INSTRUCTIONS = 20_000  # per level: the organisation, a workspace, a project
MAX_SETUP = 4_000


def _name(value: str) -> str:
    name = value.strip()
    if not name or len(name) > MAX_NAME:
        raise InvalidProject(f"A project name needs 1 to {MAX_NAME} characters.")
    return name


def _instructions(value: str) -> str:
    if len(value) > MAX_INSTRUCTIONS:
        raise InvalidProject(
            f"Instructions are limited to {MAX_INSTRUCTIONS} characters."
        )
    return value


def _setup(value: str) -> str:
    if len(value) > MAX_SETUP:
        raise InvalidProject(
            f"The sandbox setup command is limited to {MAX_SETUP} characters."
        )
    return value.strip()


def _default_branch(value: str | None) -> str | None:
    """A project's default branch, checked as a task's chosen branch is; empty: none, the remote's. It isn't looked
    for in the repository, which may be out of reach."""
    if value is None or not value.strip():
        return None
    if refusal := target_refusal(branch := value.strip()):
        raise InvalidProject(refusal)
    return branch


def _repository(value: str | None) -> str | None:
    """A project's repository, by its `source_control` id; empty: none. Only its shape is checked here: the service
    layer checks that the caller may read it."""
    if value is None or not (repository := value.strip()):
        return None
    if not repository_ok(repository):
        raise InvalidProject(
            f"{repository!r} isn't a repository id: `owner/name` on the default forge, `forge:owner/name` on a named "
            "forge."
        )
    return repository


def _choosable(branch: Branch) -> bool:
    """What the board takes as a task's target: plain names, and no other task's own branch, nor a remote's copy of one."""
    remotes = (*KNOWN_REMOTES, branch.remote) if branch.remote else KNOWN_REMOTES
    return choosable_branch(branch.name, remotes)


def _branch_order(branch: Branch) -> tuple[bool, bool, str]:
    return not branch.checked_out, branch.remote is not None, branch.name


def instruction_layers(
    project: Project,
    workspace: WorkspaceSettings,
    workspace_name: str,
    organisation_text: str,
) -> list[InstructionLayer]:
    """The levels of instructions the project's agents get, most general first; empty or turned-off ones are left out.
    A project gets the organisation's level only if neither it nor its workspace turned it off."""
    layers = []
    if project.use_organisation and workspace.use_organisation:
        layers.append(
            InstructionLayer(InstructionLevel.ORGANISATION, "", organisation_text)
        )
    if project.use_workspace:
        layers.append(
            InstructionLayer(
                InstructionLevel.WORKSPACE, workspace_name, workspace.instructions
            )
        )
    layers.append(
        InstructionLayer(InstructionLevel.PROJECT, project.name, project.instructions)
    )
    return [layer for layer in layers if layer.text.strip()]


class ProjectCatalog:
    """The projects of one workspace.

    Agents on a project get instructions from up to three levels, most general first: for every project of the
    organisation, for every project of the workspace, for the project. A workspace can turn the organisation's level
    off for all its projects, and a project can turn off either level above it. Nothing is copied: editing a level
    reaches every project below it on the next brief.
    """

    def __init__(
        self,
        repository: ProjectRepository,
        branches: BranchLister | None = None,
        workflows: WorkflowDefaults | None = None,
        workspace_name: str = "",
    ) -> None:
        """`branches` lists the branches of a project's repository; without it, none. New projects follow the default
        of `workflows`; without it, none until one is assigned. `workspace_name` names the workspace's level of
        instructions."""
        self._repository = repository
        self._branches = branches
        self._workflows = workflows
        self._workspace_name = workspace_name
        self._listeners: list[Callable[[], None]] = []
        self._update_listeners: list[Callable[[Project, Project], None]] = []

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def on_update(self, listener: Callable[[Project, Project], None]) -> None:
        """`listener(project, before)` after a project changed (turning Issues become tasks on checks it)."""
        self._update_listeners.append(listener)

    def _updated(self, project: Project, before: Project) -> None:
        for listener in self._update_listeners:
            listener(project, before)

    async def projects(self) -> list[Project]:
        return await self._repository.projects()

    async def project(self, project_id: int) -> Project:
        if (project := await self._repository.project(project_id)) is None:
            raise ProjectNotFound(project_id)
        return project

    async def workspace_settings(self) -> WorkspaceSettings:
        return await self._repository.workspace_settings()

    async def update_workspace(
        self, *, instructions: str | None = None, use_organisation: bool | None = None
    ) -> WorkspaceSettings:
        current = await self._repository.workspace_settings()
        updated = WorkspaceSettings(
            current.workspace,
            instructions=current.instructions
            if instructions is None
            else _instructions(instructions),
            use_organisation=current.use_organisation
            if use_organisation is None
            else use_organisation,
            version=current.version,
        )
        if updated == current:
            return current
        # Written with the version read above: SettingsChanged when another editor saved in between.
        updated = await self._repository.update_workspace_settings(updated)
        self._changed()
        return updated

    async def organisation_instructions(self) -> str:
        return (await self._repository.organisation_settings()).instructions

    async def set_organisation_instructions(self, text: str) -> str:
        """The instructions for every project of the organisation, under its workspace's and its own. Raises
        SettingsChanged when another editor saved them between the read and the write."""
        text = _instructions(text)
        current = await self._repository.organisation_settings()
        if text == current.instructions:
            return text
        await self._repository.update_organisation_settings(
            dataclasses.replace(current, instructions=text)
        )
        self._changed()
        return text

    async def instructions_for(self, project_id: int) -> list[InstructionLayer]:
        """The levels of instructions the project's agents get, most general first. Empty or turned-off ones are left
        out."""
        project = await self.project(project_id)
        return instruction_layers(
            project,
            await self._repository.workspace_settings(),
            self._workspace_name,
            (await self._repository.organisation_settings()).instructions,
        )

    async def add_project(
        self,
        name: str,
        instructions: str = "",
        setup: str = "",
        use_workspace: bool = True,
        use_organisation: bool = True,
        pull_requests: bool = True,
        default_branch: str | None = None,
        repository: str | None = None,
    ) -> Project:
        """`default_branch`: where its tasks with no branch chosen land; none, the remote's default. `repository`: the
        `source_control` id of the repository its tasks land in; none, nothing lands."""
        name, instructions, setup = (
            _name(name),
            _instructions(instructions),
            _setup(setup),
        )
        default_branch = _default_branch(default_branch)
        repository = _repository(repository)
        await self._ensure_unique(name)
        workflow_id = (
            await self._workflows.default_workflow() if self._workflows else None
        )
        project = await self._repository.add_project(
            name,
            instructions,
            setup=setup,
            use_workspace=use_workspace,
            use_organisation=use_organisation,
            workflow_id=workflow_id,
            pull_requests=pull_requests,
            default_branch=default_branch,
            repository=repository,
        )
        self._changed()
        return project

    async def update_project(
        self,
        project_id: int,
        *,
        name: str | None = None,
        instructions: str | None = None,
        setup: str | None = None,
        use_workspace: bool | None = None,
        use_organisation: bool | None = None,
        workflow_id: int | None = None,
        pull_requests: bool | None = None,
        issues: bool | None = None,
        default_branch: str | None = None,
        repository: str | None = None,
    ) -> Project:
        """`workflow_id` is the workflows domain's to choose: it checks the workflow first. `default_branch`: None keeps
        it, empty clears it (the remote's default). `repository`: None keeps it, empty clears it; the service layer
        checks first that the caller may read the repository in `source_control`."""
        current = await self.project(project_id)
        updated = dataclasses.replace(
            current,
            name=current.name if name is None else _name(name),
            instructions=current.instructions
            if instructions is None
            else _instructions(instructions),
            setup=current.setup if setup is None else _setup(setup),
            use_workspace=current.use_workspace
            if use_workspace is None
            else use_workspace,
            use_organisation=current.use_organisation
            if use_organisation is None
            else use_organisation,
            workflow_id=current.workflow_id if workflow_id is None else workflow_id,
            pull_requests=current.pull_requests
            if pull_requests is None
            else pull_requests,
            issues=current.issues if issues is None else issues,
            default_branch=current.default_branch
            if default_branch is None
            else _default_branch(default_branch),
            repository=current.repository
            if repository is None
            else _repository(repository),
        )
        if updated == current:
            return current
        if updated.name.lower() != current.name.lower():
            await self._ensure_unique(updated.name, ignore=project_id)
        updated = await self._repository.update_project(updated)
        self._changed()
        self._updated(updated, current)
        return updated

    async def delete_project(self, project_id: int) -> Project:
        """Deletes the project as it is now: what it was. Its caller checks first that nothing of it is left (its
        tasks, its schedules). Raises ProjectNotFound, or ProjectChanged when it was saved in between."""
        project = await self.project(project_id)
        await self._repository.delete_project(project)
        self._changed()
        return project

    async def _listed(self, project: Project) -> BranchChoice:
        assert self._branches is not None
        try:
            listed = await self._branches.branches(project)
        except RepositoryUnreachable:
            return BranchChoice((), f"The repository of {project.name} did not answer.")
        except BranchesUnavailable as unavailable:
            return BranchChoice((), str(unavailable))
        return BranchChoice(
            tuple(sorted(filter(_choosable, listed), key=_branch_order))
        )

    async def branches(self, project_id: int) -> BranchChoice:
        """The branches the project's tasks can land on, as its repository has them: the one its checkout has checked
        out first, then its local branches, then those only a remote has. None, with the reason, when the repository
        can't say."""
        project = await self.project(project_id)
        if self._branches is None:
            return BranchChoice((), "Branches aren't listed here.")
        return await self._listed(project)

    async def fetch_branches(self, project_id: int) -> BranchChoice:
        """Fetches the remotes of the project's repository, then lists the branches again as `branches` does. The
        reason, with no branches, when the repository can't be asked. A fetch that fails (a remote can't be reached)
        lists the branches all the same, with the reason: git fetches and prunes the remotes it reaches before it fails
        on the others. No local branch moves."""
        project = await self.project(project_id)
        if self._branches is None:
            return BranchChoice((), "Branches aren't listed here.")
        try:
            await self._branches.fetch(project)
        except RepositoryUnreachable:
            return BranchChoice((), f"The repository of {project.name} did not answer.")
        except BranchesUnavailable as failed:
            return BranchChoice((await self._listed(project)).branches, str(failed))
        return await self._listed(project)

    async def _ensure_unique(self, name: str, ignore: int | None = None) -> None:
        for project in await self._repository.projects():
            if project.name.lower() == name.lower() and project.id != ignore:
                raise InvalidProject(
                    f"A project named {name} already exists in this workspace."
                )

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()
