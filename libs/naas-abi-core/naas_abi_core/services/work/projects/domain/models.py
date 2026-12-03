"""Projects: work in one workspace, as a `work:project`. The sandbox and the repository of a project come from other
services: here a project holds what its agents get (instructions, the setup command), the workflow its new tasks
follow, and the forge its repository is on."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


@dataclass(frozen=True)
class ProjectForge:
    """Where a project's repository lives: the repository on a GitHub, GitLab or Gitea (Forgejo included) host. `host`
    has its port when it has one; `scheme` is http only when a self-hosted forge answered over nothing else."""

    kind: str  # github, gitlab or gitea
    host: str
    owner: str  # GitLab's subgroups included: `group/sub`
    repo: str
    scheme: str = "https"

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.host}"

    @property
    def web_url(self) -> str:
        return f"{self.origin}/{self.owner}/{self.repo}"


@dataclass(frozen=True)
class ForgeDetected:
    """What detecting a project's forge found: the forge, or why there is none. `unanswered`: the detector got no answer
    (it timed out, or its host is gone), so nothing was found and the project is detected again when it can."""

    forge: ProjectForge | None = None
    reason: str | None = None
    unanswered: bool = False


@dataclass(frozen=True)
class WorkspaceSettings:
    """What every project of a workspace gets."""

    workspace: str
    # Markdown for the agents started on every project of this workspace.
    instructions: str = ""
    # False: its projects never get the instructions of the organisation.
    use_organisation: bool = True
    # The stored version it was read at (0: none stored); an update of settings changed since is refused
    # (`SettingsChanged`). Equality ignores it.
    version: int = field(default=0, compare=False)


@dataclass(frozen=True)
class OrganisationSettings:
    """What every project of an organisation gets."""

    organisation: str
    # Markdown for the agents started on every project of this organisation.
    instructions: str = ""
    # The stored version it was read at (0: none stored), as for `WorkspaceSettings`.
    version: int = field(default=0, compare=False)


@dataclass(frozen=True)
class Project:
    """Work in one workspace."""

    id: int
    workspace: str
    name: str
    instructions: str = ""  # Markdown for the agents started on this project
    setup: str = (
        ""  # shell command run in each new task sandbox before its agent starts
    )
    use_workspace: bool = True  # whether its agents get its workspace's instructions
    use_organisation: bool = True  # whether they get the organisation's (unless the workspace turned them off)
    workflow_id: int | None = (
        None  # the workflow of its workspace its new tasks follow; None before one is seeded
    )
    # Its tasks get a pull request on the forge its repository is on (`forge`, as detected, or why none was found),
    # unless turned off. `forge_trusted` is the origin (`https://gitea.example.com`) the owner confirmed the forge's token
    # may go to; github.com and gitlab.com need none.
    pull_requests: bool = True
    forge: ProjectForge | None = None
    forge_reason: str | None = None
    forge_detected_at: datetime | None = None
    forge_trusted: str | None = None
    # Its forge's open issues assigned to the forge's user become its tasks, in Incoming.
    issues: bool = False
    # The branch its tasks with no branch chosen are built on and land on, a new branch with no From made from, and a
    # split task's family branch cut from. None: the remote's default.
    default_branch: str | None = None
    # The stored version it was read at: an update of a project changed since is refused (`ProjectChanged`). 0: never
    # stored. Equality ignores it.
    version: int = field(default=0, compare=False)


class InstructionLevel(StrEnum):
    ORGANISATION = "organisation"  # every project of the organisation
    WORKSPACE = "workspace"
    PROJECT = "project"


@dataclass(frozen=True)
class InstructionLayer:
    """Instructions an agent gets on a project, from one level: its organisation, its workspace, or the project."""

    level: InstructionLevel
    name: str  # the workspace's or the project's name; empty for the organisation
    text: str


@dataclass(frozen=True)
class Branch:
    """A branch a project's tasks can land on, as its repository has it."""

    name: str  # `main`, or `origin/release-2.3` for a branch only a remote has
    remote: str | None = (
        None  # the remote, when only it has the branch: a build on it first makes a local one tracking it
    )
    checked_out: bool = False  # the project's checkout has it checked out
    local_only: bool = (
        False  # a local branch that tracks no remote: landings on it aren't pushed
    )
    # For a local-only branch, the remote `git push -u` would put it on (`origin`); None when the repository has none.
    push_to: str | None = None
    # The remote's default branch, where `refs/remotes/<origin, else the only remote>/HEAD` points: the local branch of
    # its name, else the remote's.
    default: bool = False


@dataclass(frozen=True)
class BranchChoice:
    """The branches a project's tasks can land on, or why there are none to choose from."""

    branches: tuple[Branch, ...]
    reason: str | None = None


class ProjectError(Exception):
    pass


class InvalidProject(ProjectError, ValueError):
    pass


class ProjectNotFound(ProjectError, LookupError):
    pass


class ProjectChanged(ProjectError):
    """The project was saved by someone else since it was read: read it again, then change it."""


class SettingsChanged(ProjectError):
    """The settings were saved by someone else since they were read: read them again, then change them."""


class RepositoryUnreachable(ProjectError, ConnectionError):
    """What holds the project's repository did not answer."""


class BranchesUnavailable(ProjectError):
    """The repository's branches can't be listed: it is gone, or isn't a git repository."""
