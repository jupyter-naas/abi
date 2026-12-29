"""A task's changes on the forge, for `Work.get_changes`: the task's branch against the branch it was cut from, or
since a review round's head, through `source_control` as the caller.

- **Where.** The runs domain gives the branch (`changes_place`: a build's branch, or a parent's family branch) and the
  branches it was cut from, in the order of its sandbox (`builds.cut_from`). The base is the first of them that the
  forge has, as the brief of the Review agent says: for a subtask the family branch, else (no subtask landed yet) the
  branch that one is cut from; for a new branch the one it is made from. Never where the work lands: the forge has no
  new branch before QA, and then has it at the head of the task's own work. An `origin/` before a name is dropped: the
  forge has branches, not remotes.
- **A base that is not there.** One `list_branches` read decides: a read that fails is an error, and never selects the
  next branch. With none of the branches on the forge, `WorkInvalid` names them; a diff `since` a round needs none. The
  list hides a branch the caller may not list: the base is then the next one, and `TaskDiff.base` names it.
- **Which commits.** `list_branches` gives the head of the branch and of its base; `since` a round starts from that
  round's head instead. `get_diff` compares the two commits as the forge does (from their merge base). The base is
  the base branch's head now, not the commit the task was cut at: the merge base makes them the same diff until the
  task's branch merges the base again.
- **A rebase.** Since a round, the branch must still hold the round's head (`holds_commit`): forges keep the commits
  a rebase left, so a diff from the old head would succeed and show the base's changes as the round's. A branch that
  no longer holds it gives `WorkInvalid` ("read the whole diff").
- **The caller.** Each call has the `CallContext` of the work operation: `source_control` checks `GetDiff` (and
  `ListBranches`) itself. A repository the caller may not see gives `WorkInvalid`, an action it may not take IAM's
  `PermissionDeniedError`. No token passes.
- **Limits** (`runs/domain/changes.py`): `MAX_FILES` files, `MAX_FILE_PATCH` bytes of one patch and `MAX_PATCHES` of
  all of them; a file past a limit has no patch and `too_large`, a binary file no patch and `binary`.
"""

from __future__ import annotations

from typing import Protocol

from naas_abi_core.services.iam.IAMPorts import IAMError, PermissionDeniedError
from naas_abi_core.services.source_control.SourceControlPorts import (
    Branch,
    Diff,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.work.runs.adapters.secondary.source_control_heads import (
    holds_commit,
)
from naas_abi_core.services.work.runs.domain.changes import ChangeLimits, shown
from naas_abi_core.services.work.runs.domain.models import ChangesPlace
from naas_abi_core.services.work.WorkPorts import (
    ChangedFile,
    TaskDiff,
    WorkInvalid,
    WorkUnavailable,
)

REMOTE = "origin/"
_REBASED = (
    "The branch no longer holds round {round}'s head {head}: it was rebased or made again since. Read the whole "
    "diff instead."
)
# The limits of what one read shows.
LIMITS = ChangeLimits()


def _no_base(repository: str, points: tuple[str, ...]) -> str:
    """Why nothing is compared: the forge has none of the branches the work was cut from."""
    if not points:
        return "The project names no default branch, and the task's work was cut from that one: nothing to compare with."
    if len(points) == 1:
        return f"{repository} has no branch {points[0]}, which the task's work was cut from: nothing to compare with."
    return (
        f"{repository} has none of the branches the task's work was cut from ({', '.join(points)}): nothing to "
        "compare with."
    )


class SourceControlDiffs(Protocol):
    """The `source_control` service, as reading a task's changes uses it."""

    def list_branches(self, *, repo_id: str) -> list[Branch]: ...

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff: ...


def forge_changes(
    source_control: SourceControlDiffs,
    task_id: int,
    repository: str,
    place: ChangesPlace,
    since: tuple[int, str] | None = None,
    limits: ChangeLimits | None = None,
) -> TaskDiff:
    """`since`: the round's number and head. Raises `WorkInvalid` (a repository the caller may not see, a forge with none
    of the branches the work was cut from, or no longer with a round's head), `WorkUnavailable` (the forge did not
    answer) and `PermissionDeniedError`."""
    points = tuple(
        dict.fromkeys(point.removeprefix(REMOTE) for point in place.cut_from)
    )
    try:
        branches = {
            b.name: b.commit_sha
            for b in source_control.list_branches(repo_id=repository)
        }
        base = next((point for point in points if point in branches), None)
        head = branches.get(place.branch)
        if head is None:
            return TaskDiff(
                task_id,
                branch=place.branch,
                base=base,
                nothing="unpushed",
                reason=f"{repository} has no branch {place.branch} yet: its agent did not push it.",
            )
        if since is not None:
            start = since[1]
        elif base is not None:
            start = branches[base]
        else:
            raise WorkInvalid(_no_base(repository, points))
        if since is not None and not holds_commit(
            source_control, repository, head, start
        ):
            raise WorkInvalid(_REBASED.format(round=since[0], head=start[:12]))
        diff = source_control.get_diff(repo_id=repository, base=start, head=head)
    except (WorkInvalid, PermissionDeniedError):
        raise
    except RepoNotFoundError:
        raise WorkInvalid(
            f"{repository} isn't in source control, or you may not read it."
        ) from None
    except ValidationError as refused:
        if since is not None:
            raise WorkInvalid(
                _REBASED.format(round=since[0], head=since[1][:12])
            ) from refused
        raise WorkInvalid(str(refused)) from refused
    except IAMError:
        raise WorkInvalid(
            f"{repository} isn't in source control, or you may not read it."
        ) from None
    except (OSError, TimeoutError) as exc:
        raise WorkUnavailable(
            f"{repository} did not answer: try again shortly."
        ) from exc
    except SourceControlError as exc:
        if exc.status in (502, 503, 504):
            raise WorkUnavailable(
                f"{repository} did not answer: try again shortly."
            ) from exc
        raise WorkInvalid(f"{repository}'s changes can't be read: {exc}") from exc
    found = shown(diff.files, diff.truncated, limits or LIMITS)
    return TaskDiff(
        task_id,
        tuple(
            ChangedFile(
                f.path,
                f.status,
                f.additions,
                f.deletions,
                f.patch,
                f.old_path,
                f.binary,
                f.too_large,
            )
            for f in found.files
        ),
        branch=place.branch,
        base=base,
        head=head,
        base_commit=start,
        since=since[0] if since is not None else None,
        truncated=found.truncated,
    )
