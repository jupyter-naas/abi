"""Which branches a task can land on, and how the work service names the branches it makes for tasks.

Shared by the board (a task's target, a family's branch, a new branch), runs and projects (the branches a repository
offers), so that they never disagree. `branch_cases.json` holds the cases that a client's New task dialog agrees on.

A task is named by its number, which counts up in its project: `work/<number>-<slug>`.
"""

import re
import unicodedata
from collections.abc import Iterable

MAX_BRANCH = 200
# Plain names only (whole names: `fullmatch`, as `$` also matches before a final newline): they reach git as
# arguments, and the landing agent's allowed commands, as they are.
PLAIN = re.compile(
    r"^(?!.*(?:\.\.|//|/\.|\.lock/))[A-Za-z0-9_][A-Za-z0-9_./-]*(?<![./])$"
)
# The branches the work service makes for tasks: they go when their task lands.
TASK_BRANCHES = "work/"
# Remotes known without asking a repository which it has: a repository's listing names its own.
KNOWN_REMOTES = ("origin", "upstream")
# The git config key, in the section of a branch the work service made (a task's, a family's, a new one), naming the
# branch it was cut or made from: `branch.<branch>.work-base`. Deleting the branch deletes it too.
CUT_FROM = "work-base"
# The key next to it naming the remote branch of that base it was cut from instead, `origin/main`:
# `branch.<branch>.work-base-remote`. None when it was cut from the local branch.
CUT_FROM_REMOTE = "work-base-remote"
# The key, in a new branch's section, keeping the pull request link its latest push printed, empty when it printed
# none: `branch.<branch>.work-pull-request`. A landing retried after the push went through unheard reads it.
PULL_REQUEST = "work-pull-request"


def plain_branch(name: str) -> bool:
    return (
        len(name) <= MAX_BRANCH
        and bool(PLAIN.fullmatch(name))
        and not name.endswith(".lock")
    )


def task_branch(name: str, remotes: Iterable[str] = KNOWN_REMOTES) -> bool:
    """A branch the work service made for a task, or the copy one of `remotes` has (`origin/work/…`). `team/work/infra`
    is no task's."""
    return name.startswith(TASK_BRANCHES) or any(
        name.startswith(f"{remote}/{TASK_BRANCHES}") for remote in remotes
    )


def choosable_branch(name: str, remotes: Iterable[str] = KNOWN_REMOTES) -> bool:
    """A branch a task can land on: a plain name, and not another task's own branch."""
    return plain_branch(name) and not task_branch(name, remotes)


def remote_of(name: str, remotes: Iterable[str] = KNOWN_REMOTES) -> str | None:
    """The remote `name` starts with, then a slash (`origin` for `origin/release`), the longest when several do; None
    when it starts with none."""
    return max(
        (remote for remote in remotes if name.startswith(f"{remote}/")),
        key=len,
        default=None,
    )


def target_refusal(name: str) -> str | None:
    """Why a task can't land on the branch `name` it is given (a chosen target, or a project's default branch); None
    when it can. The name reaches git as it is, and a task's branch goes when that task lands."""
    if not plain_branch(name):
        return f"{name!r} isn't a branch a task can land on: use letters, digits, '.', '_', '/' and '-'."
    if task_branch(name):
        return f"{name} belongs to a task, and goes when that task lands: choose another branch to land on."
    return None


def head_remote(remotes: Iterable[str]) -> str | None:
    """The remote whose default branch (`refs/remotes/<remote>/HEAD`) a task with no branch chosen lands on: `origin`,
    else the repository's only remote. None with no remote, or several and no `origin`."""
    named = tuple(remotes)
    if "origin" in named:
        return "origin"
    return named[0] if len(named) == 1 else None


def new_branch_refusal(name: str, remotes: Iterable[str] = KNOWN_REMOTES) -> str | None:
    """Why a task can't make a new branch named `name` to land on; None when it can. The name reaches git as it is, a
    task's branch goes when its task lands, and a name that starts with a remote's would read as that remote's
    branch."""
    remotes = tuple(remotes)
    if not plain_branch(name):
        return f"{name!r} isn't a branch name the work service can make: use letters, digits, '.', '_', '/' and '-'."
    if task_branch(name, remotes):
        return (
            f"{name} is named like the branches the work service makes for tasks, which go when their task lands: name "
            "the new branch otherwise."
        )
    if (remote := remote_of(name, remotes)) is not None:
        return (
            f"{name} starts with the remote {remote}: name the new branch without it, as the work service pushes it "
            "there itself."
        )
    return None


def slug(title: str, limit: int = 40) -> str:
    ascii_title = (
        unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    )
    words = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")
    return words[:limit].rstrip("-") or "task"


def branch_name(number: int, title: str) -> str:
    """The branch the work service makes for a task: its build's, or for a split task, its family branch."""
    return f"{TASK_BRANCHES}{number}-{slug(title)}"


def new_branch_name(number: int, title: str) -> str:
    """The new branch a task lands on when you leave its name empty: its number and its title's slug."""
    return f"{number}-{slug(title)}"


def named_for(name: str, number: int) -> bool:
    """Whether `name` is a branch the work service makes for task `number`, whatever its title was then: a subtask's
    family branch must be its parent's."""
    return plain_branch(name) and name.startswith(f"{TASK_BRANCHES}{number}-")
