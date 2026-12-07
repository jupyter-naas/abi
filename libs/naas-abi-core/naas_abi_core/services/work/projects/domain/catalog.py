import asyncio
import dataclasses
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from naas_abi_core.services.work.branches import (
    KNOWN_REMOTES,
    choosable_branch,
    target_refusal,
)
from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    BranchChoice,
    BranchesUnavailable,
    ForgeDetected,
    InstructionLayer,
    InstructionLevel,
    InvalidProject,
    Project,
    ProjectChanged,
    ProjectNotFound,
    RepositoryUnreachable,
    WorkspaceSettings,
)
from naas_abi_core.services.work.projects.ports import (
    BranchLister,
    ForgeDetector,
    ProjectRepository,
    WorkflowDefaults,
)

log = logging.getLogger(__name__)

MAX_NAME = 80
MAX_INSTRUCTIONS = 20_000  # per level: the organisation, a workspace, a project
MAX_SETUP = 4_000
MAX_DETECTION_WRITES = 5  # a detection saves its forge again on a project edited in between, at most this often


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
        forges: ForgeDetector | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        workspace_name: str = "",
    ) -> None:
        """`branches` lists the branches a project's tasks can land on; without it, none. New projects follow the
        default of `workflows`; without it, none until one is assigned. `forges` detects the forge a project's
        repository is on; without it, none is ever detected. `workspace_name` names the workspace's level of
        instructions."""
        self._repository = repository
        self._branches = branches
        self._workflows = workflows
        self._forges = forges
        self._clock = clock
        self._workspace_name = workspace_name
        self._listeners: list[Callable[[], None]] = []
        self._update_listeners: list[Callable[[Project, Project], None]] = []
        self._detecting: dict[
            int, asyncio.Task
        ] = {}  # the projects whose forge is being detected now
        self._again: dict[
            int, bool
        ] = {}  # projects to detect once more when their detection under way ends

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def on_update(self, listener: Callable[[Project, Project], None]) -> None:
        """`listener(project, before)` after a project changed: by you, or by a detection of its forge that found
        something else (turning Issues become tasks on, or a forge found for a project with it on, checks it)."""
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
    ) -> Project:
        """`default_branch`: where its tasks with no branch chosen land; none, the remote's default."""
        name, instructions, setup = (
            _name(name),
            _instructions(instructions),
            _setup(setup),
        )
        default_branch = _default_branch(default_branch)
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
        )
        self._changed()
        self._detect_later(project.id, trust=True)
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
        confirm_forge: bool | None = None,
        issues: bool | None = None,
        default_branch: str | None = None,
    ) -> Project:
        """`workflow_id` is the workflows domain's to choose: it checks the workflow first. `confirm_forge` confirms the
        host detected now, or, false, takes the confirmation back. `default_branch`: None keeps it, empty clears it (the
        remote's default)."""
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
        )
        if confirm_forge is True:
            if current.forge is None:
                raise InvalidProject(
                    "No forge was detected for this project: detect it, then confirm its host."
                )
            updated = dataclasses.replace(updated, forge_trusted=current.forge.origin)
        elif confirm_forge is False:
            updated = dataclasses.replace(updated, forge_trusted=None)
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

    async def detect_forge(self, project_id: int) -> Project:
        """Detects the forge the project's repository is on now, and keeps it, or why there is none. It never confirms
        the host: a forge found on another host than the one confirmed gets no token until you confirm it."""
        return await self._detect(project_id, trust=False)

    async def settled(self) -> None:
        """Waits for the detections under way (tests, shutdown)."""
        while pending := [task for task in self._detecting.values() if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    def _detect_later(self, project_id: int, trust: bool) -> None:
        """Detects in the background: a host may take a while to answer, and nobody waits for it."""
        if self._forges is None:
            return
        if project_id in self._detecting:
            self._again[project_id] = trust or self._again.get(
                project_id, False
            )  # once the one under way is done
            return
        task = asyncio.get_running_loop().create_task(
            self._detect_quietly(project_id, trust)
        )
        self._detecting[project_id] = task
        task.add_done_callback(
            lambda done: (
                self._detecting.pop(project_id, None)
                if self._detecting.get(project_id) is done
                else None
            )
        )

    async def _detect_quietly(self, project_id: int, trust: bool) -> None:
        while True:
            try:
                await self._detect(project_id, trust)
            except ProjectNotFound:
                self._again.pop(project_id, None)
            except Exception:
                log.exception("could not detect the forge of project %s", project_id)
            if project_id not in self._again:
                # Done in the same step as the check: a request that comes after this finds no detection under way.
                self._detecting.pop(project_id, None)
                return
            trust = self._again.pop(project_id)  # asked again meanwhile

    async def _detect(self, project_id: int, trust: bool) -> Project:
        project = await self.project(project_id)
        found, answered = await self._found(project)
        for _ in range(MAX_DETECTION_WRITES):
            latest = await self.project(project_id)  # edited meanwhile: kept
            updated = self._with_forge(latest, found, answered, trust)
            if updated == latest:
                return latest
            try:
                updated = await self._repository.update_project(updated)
            except ProjectChanged:
                continue  # edited between the read and the write: the forge fields go on the newer project
            self._changed()
            self._updated(updated, latest)
            return updated
        raise ProjectChanged(
            f"Project {project_id} changed {MAX_DETECTION_WRITES} times while its forge was saved: detect it again."
        )

    def _with_forge(
        self, latest: Project, found: ForgeDetected, answered: bool, trust: bool
    ) -> Project:
        """The project with what detecting found. Without an answer, what was known stays (the forge, when it was
        detected, the host confirmed): only the reason says why nothing new was found."""
        if not answered:
            return dataclasses.replace(latest, forge_reason=found.reason)
        return dataclasses.replace(
            latest,
            forge=found.forge,
            forge_reason=found.reason,
            forge_detected_at=self._clock(),
            forge_trusted=found.forge.origin
            if trust and found.forge is not None
            else latest.forge_trusted,
        )

    async def _found(self, project: Project) -> tuple[ForgeDetected, bool]:
        """What detecting found, and whether the detector answered: a project that got no answer is detected again
        when it can."""
        if self._forges is None:
            return ForgeDetected(reason="Forges aren't detected here."), False
        detected = await self._forges.detect(project)
        return detected, not detected.unanswered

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
