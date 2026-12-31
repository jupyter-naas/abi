"""The branches where a workspace's tasks land, and whether the forge protects them."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class LandingBranch:
    """A branch of a project's repository where its tasks land, or landed since the project names that repository.

    `chosen`: the branch a project or a task names; None: the repository's default branch. `branch`: its name on the
    forge; None until the forge said which one is the default: then every branch may be the one. `protected_at`: when
    the forge last took its protection; `error`: why it does not have it now (empty: it does, or nobody tried yet)."""

    project_id: int
    repository: str  # its `source_control` id
    chosen: str | None = None
    branch: str | None = None
    protected_at: datetime | None = None
    checked_at: datetime | None = None
    error: str = ""
    # The stored version it was read at (0: none stored). Equality ignores it.
    version: int = field(default=0, compare=False)


@dataclass(frozen=True)
class ProjectProtection:
    """What the forge last said of the branches where a project's tasks land.

    `protected`: it protects each of them. `problem`: why one of them is not protected, or may not be. Neither: the
    first answer for one of them is not there yet."""

    protected: bool = False
    problem: str | None = None


class LandingBranchChanged(Exception):
    """The record changed since it was read."""


class ProtectionFailed(Exception):
    """The forge did not take the protection, or did not answer: its words say why."""


class NoBranchNamed(ProtectionFailed):
    """The forge answered, and the repository has no default branch."""


class BranchNotThere(ProtectionFailed):
    """The repository has no branch of that name (yet), so the forge has nothing to protect."""
