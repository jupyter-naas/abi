"""Projects: work in one workspace, as a `work:project`. The sandbox and the repository of a project come from other
services: here a project holds what its agents get (instructions, the setup command), the workflow its new tasks
follow, and the repository its tasks land in, by its `source_control` id."""

import re
from dataclasses import dataclass, field
from enum import StrEnum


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
    # Its tasks get a pull request at QA, unless turned off (then Done opens one and merges it at once).
    pull_requests: bool = True
    # The repository its tasks land in, by its `source_control` id: `acme/app` on the default forge, `github:acme/app`
    # on a named forge. None: it names none, and nothing of it lands.
    repository: str | None = None
    # Its forge's open issues assigned to the forge's user become its tasks, in Incoming.
    issues: bool = False
    # The branch its tasks with no branch chosen are built on and land on, a new branch with no From made from, and a
    # split task's family branch cut from. None: the remote's default.
    default_branch: str | None = None
    # The stored version it was read at: an update of a project changed since is refused (`ProjectChanged`). 0: never
    # stored. Equality ignores it.
    version: int = field(default=0, compare=False)


# A `source_control` repository id: an optional forge name and a colon, then `<owner>/<name>`, where the owner may hold
# GitLab's subgroups (`gitlab:group/sub/app`). `source_control` checks it again, and says whether it exists.
REPOSITORY_ID = re.compile(
    r"(?:[a-z][a-z0-9-]{0,31}:)?[A-Za-z0-9_.][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_.][A-Za-z0-9_.-]*)+"
)
MAX_REPOSITORY_ID = 300


def repository_ok(value: str) -> bool:
    """Whether `value` has the shape of a `source_control` repository id; no segment is `.` or `..`."""
    if len(value) > MAX_REPOSITORY_ID or not REPOSITORY_ID.fullmatch(value):
        return False
    path = value.split(":", 1)[-1]
    return all(segment not in (".", "..") for segment in path.split("/"))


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
