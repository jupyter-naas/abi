"""What a reader gets of a task's changes: each file the forge's diff lists, with its patch while it stays within the
limits. A file over a limit, or a binary one, has no patch; a list longer than `MAX_FILES` is cut."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

# The files of one answer; the forges cut their own lists too (GitHub at 300).
MAX_FILES = 300
# Bytes of one file's patch (UTF-8), and of every patch of one answer.
MAX_FILE_PATCH = 256 * 1024
MAX_PATCHES = 2 * 1024 * 1024


@dataclass(frozen=True)
class ChangeLimits:
    files: int = MAX_FILES
    file_patch: int = MAX_FILE_PATCH
    patches: int = MAX_PATCHES


class DiffEntry(Protocol):
    """A file as the forge's diff lists it (`source_control`'s `DiffFile`)."""

    @property
    def path(self) -> str: ...

    @property
    def status(self) -> str: ...

    @property
    def additions(self) -> int: ...

    @property
    def deletions(self) -> int: ...

    @property
    def patch(self) -> str | None: ...

    @property
    def old_path(self) -> str | None: ...


@dataclass(frozen=True)
class ShownFile:
    """A changed file as a reader gets it. `patch` is None for a binary file (`binary`), a file over a limit
    (`too_large`), and a file the forge gave no patch for."""

    path: str
    status: str
    additions: int
    deletions: int
    patch: str | None = None
    old_path: str | None = None
    binary: bool = False
    too_large: bool = False


@dataclass(frozen=True)
class Shown:
    files: tuple[ShownFile, ...]
    truncated: bool  # files are missing: the forge cut its list, or there were more than `ChangeLimits.files`


def is_binary(patch: str) -> bool:
    """A patch with no hunk that says the file is binary (git's "Binary files a/x and b/x differ")."""
    lines = patch.splitlines()
    return not any(line.startswith("@@") for line in lines) and any(
        line.startswith(("Binary files ", "GIT binary patch")) for line in lines
    )


def shown(
    entries: Iterable[DiffEntry],
    truncated: bool = False,
    limits: ChangeLimits = ChangeLimits(),
) -> Shown:
    """The files in the forge's order, with their patches while each stays under `limits.file_patch` and all of them
    under `limits.patches`: past that, a file has no patch and `too_large`. `truncated`: the forge cut its list."""
    files: list[ShownFile] = []
    total = 0
    for entry in entries:
        if len(files) == limits.files:
            return Shown(tuple(files), True)
        patch = entry.patch
        binary = patch is not None and is_binary(patch)
        too_large = False
        if patch is not None and not binary:
            size = len(patch.encode())
            if size > limits.file_patch or total + size > limits.patches:
                too_large = True
            else:
                total += size
        files.append(
            ShownFile(
                entry.path,
                entry.status,
                entry.additions,
                entry.deletions,
                None if binary or too_large else patch,
                entry.old_path,
                binary,
                too_large,
            )
        )
    return Shown(tuple(files), truncated)
