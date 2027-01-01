"""The rules for files attached to a task: their names, and how much a task holds.

Names reach the checkouts agents download to, so they are cleaned here, and cleaned again by `work task files`
before they become a path there."""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from naas_abi_core.services.work.board.domain.models import YOU, InvalidTask, TaskFile
from naas_abi_core.services.work.sizes import MB, human_size

MAX_FILE_SIZE = 25 * MB
MAX_TASK_SIZE = 100 * MB
MAX_NAME = 200
# The most of a file one message carries, either way: base64 makes it a third bigger, and a NATS message
# holds 1 MB.
MAX_CHUNK = 512 * 1024
FALLBACK_NAME = "file"
DEFAULT_CONTENT_TYPE = "application/octet-stream"

# Marks that reorder what follows them: `evil<U+202E>gnp.exe` shows as `evilexe.png`.
BIDI = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
CONTENT_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")


def split_extension(name: str) -> tuple[str, str]:
    """'spec.pdf' → ('spec', '.pdf'); a name without a dot, or starting with one, has no extension."""
    stem, dot, extension = name.rpartition(".")
    return (stem, f".{extension}") if dot and stem else (name, "")


def _shortened(stem: str, extension: str, limit: int) -> str:
    """The stem cut so stem + extension fit in `limit`; a very long extension is cut like the rest."""
    if len(extension) >= limit // 2:
        return (stem + extension)[:limit]
    return stem[: limit - len(extension)].rstrip() + extension


def clean_name(name: str) -> str:
    """The last part of a path, composed (NFC), without control characters, line breaks or direction marks, without leading dots or
    blanks, at most MAX_NAME characters with its extension kept. `file` when nothing is left."""
    name = unicodedata.normalize("NFC", name)
    name = re.split(r"[/\\]", name)[-1]
    name = "".join(
        c
        for c in name
        if unicodedata.category(c) not in ("Cc", "Zl", "Zp") and c not in BIDI
    )
    name = re.sub(r"^[\s.]+", "", name).rstrip()
    if len(name) > MAX_NAME:
        name = _shortened(*split_extension(name), MAX_NAME)
    return name or FALLBACK_NAME


def unique_name(name: str, taken: Iterable[str]) -> str:
    """`name`, or `name (2).ext`, `name (3).ext`…: the first one no name in `taken` has, whatever the case (macOS checkouts
    ignore it)."""
    used = {t.casefold() for t in taken}
    if name.casefold() not in used:
        return name
    stem, extension = split_extension(name)
    number = 2
    while True:
        suffix = f" ({number}){extension}"
        candidate = (
            _shortened(stem, suffix, MAX_NAME)
            if len(stem) + len(suffix) > MAX_NAME
            else stem + suffix
        )
        if candidate.casefold() not in used:
            return candidate
        number += 1


def clean_content_type(value: str) -> str:
    """The media type as sent, without its parameters; application/octet-stream when it doesn't look like one. Only
    shown and sent back as a hint: downloads are never rendered."""
    media = value.split(";", 1)[0].strip().lower()
    return (
        media
        if len(media) <= 100 and CONTENT_TYPE.match(media)
        else DEFAULT_CONTENT_TYPE
    )


def _over(size: int, limit: str) -> str:
    """A size over a limit: a few bytes over still read as the limit itself, so they say so."""
    return f"more than {limit}" if human_size(size) == limit else human_size(size)


class Sized(Protocol):
    """A file on its way in: yours with its bytes (`FileUpload`), or an agent's declared before they come (`StagedFile`)."""

    @property
    def name(self) -> str: ...

    @property
    def size(self) -> int: ...


def check_room(
    task_id: int | None, stored: Sequence[TaskFile], uploads: Sequence[Sized]
) -> None:
    """Refuses, with the reason, a file over MAX_FILE_SIZE, or files taking the task over MAX_TASK_SIZE. `task_id` is
    None for a task about to be created."""
    for upload in uploads:
        if upload.size > MAX_FILE_SIZE:
            limit = human_size(MAX_FILE_SIZE)
            raise InvalidTask(
                f"{clean_name(upload.name)} is {_over(upload.size, limit)}: a file can be at most {limit}."
            )
    held = sum(f.size for f in stored)
    total = held + sum(u.size for u in uploads)
    if total > MAX_TASK_SIZE:
        limit = human_size(MAX_TASK_SIZE)
        over = _over(total, limit)
        if task_id is None:
            raise InvalidTask(
                f"These files add up to {over}: a task holds at most {limit}."
            )
        raise InvalidTask(
            f"#{task_id} would hold {over} of files: a task holds at most {limit}. It has {human_size(held)} already."
        )


@dataclass(frozen=True)
class Placement:
    """Where a file an agent attaches goes: the name it is stored under, and the file of its own it replaces."""

    name: str
    replaces: TaskFile | None = None


def place(
    task_id: int, files: Sequence[Sized], stored: Sequence[TaskFile], by: str
) -> list[Placement]:
    """Where each of the files `by` attaches goes, in order. Its cleaned name, or the first numbered one that no file
    of yours or of another signer has, as `unique_name` gives. A file `by` attached before under that name is replaced,
    or else one it attached under a numbered copy of the cleaned name (`report (2).html` beside a `report.html` of yours
    since removed), so attaching a report again each round never piles up copies. Your files are never anyone else's
    own, whatever `by` is. Refuses them, as `check_room` does, when they don't fit, the files they replace not counted."""
    own = [file for file in stored if file.added_by == by and by != YOU]
    mine = {file.id for file in own}
    taken = [file.name for file in stored if file.id not in mine]
    placed = []
    for file in files:
        clean = clean_name(file.name)
        name = unique_name(clean, taken)
        taken.append(name)
        earlier = next(
            (f for f in own if f.name.casefold() == name.casefold()), None
        ) or _numbered(own, clean)
        if earlier is not None:
            own.remove(earlier)
        placed.append(Placement(name, earlier))
    replaced = {p.replaces.id for p in placed if p.replaces is not None}
    check_room(task_id, [file for file in stored if file.id not in replaced], files)
    return placed


def _numbered(files: Sequence[TaskFile], name: str) -> TaskFile | None:
    """The file with the lowest numbered copy of `name` (`report (2).html` for `report.html`), as `unique_name` makes them."""
    stem, extension = split_extension(name)
    copy = re.compile(
        rf"{re.escape(stem)} \((\d+)\){re.escape(extension)}", re.IGNORECASE
    )
    numbered = [
        (int(found.group(1)), file)
        for file in files
        if (found := copy.fullmatch(file.name))
    ]
    return min(numbered, key=lambda pair: pair[0])[1] if numbered else None
