"""The plan a scoping agent gives `work task split`: one section per subtask.

    === <title>
    after: 1, 3
    <description, in Markdown>

A section starts at a line `=== <title>`. Its first other line may be `after:` with the positions in the plan of the
subtasks it comes after, from 1, and the `#` task numbers of kept subtasks, when a split replaces a plan that has started
subtasks: `after: 1, #N`. A capitalised `After:` counts only when only positions and `#` numbers follow it. The rest is its description. Lines inside fenced code never start a section, nor does
a longer rule of `=`."""

import re

from naas_abi_core.services.work.board.domain.models import (
    MAX_DESCRIPTION,
    MAX_TITLE,
    InvalidTask,
    SubtaskDraft,
)
from naas_abi_core.services.work.board.domain.subtasks import MAX_SUBTASKS, loop

MAX_PLAN = 200_000
SECTION = re.compile(r"^===(?:[ \t]+(?P<title>.*))?$")
# `after:` as written starts the links line, checked position by position. Any other case only with positions after it:
# "After: the model lands, …" is a description.
AFTER = re.compile(
    r"^[ \t]*(?:after:(?P<positions>.*)|[Aa][Ff][Tt][Ee][Rr]:(?P<listed>[#\d,\s]*))$"
)
# The links line of a late subtask names siblings by task number, `#` optional; capitalised, only numbers may follow it.
LATE_AFTER = re.compile(
    r"^[ \t]*(?:after:(?P<ids>.*)|[Aa][Ff][Tt][Ee][Rr]:(?P<listed>[#\d,\s]*))$"
)
# A links line in a new task, whatever its case: only task numbers after it. "after: upgrading libfoo, …" is prose.
NEW_AFTER = re.compile(r"^[ \t]*[Aa][Ff][Tt][Ee][Rr]:[#\d,\s]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HOW = "start each subtask with a line `=== <title>`"


def _sections(
    text: str, outside: str = f"The plan starts with text outside any subtask: {HOW}."
) -> list[tuple[str, list[str]]]:
    """The sections of `text`, each its title and its lines; `outside` is the refusal of text before the first one."""
    sections: list[tuple[str, list[str]]] = []
    fence: str | None = None
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.rstrip()
        if fence:
            if re.match(rf"^ {{0,3}}{fence[0]}{{{len(fence)},}}[ \t]*$", line):
                fence = None
        elif opening := FENCE.match(line):
            fence = opening.group(1)
        elif heading := SECTION.match(line):
            sections.append(((heading["title"] or "").strip(), []))
            continue
        if not sections:
            if line.strip():
                raise InvalidTask(outside)
            continue
        sections[-1][1].append(line)
    return sections


def _positions(
    number: int, value: str, count: int
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """The kept subtasks' task numbers and the plan positions (from 0) a links line lists."""
    ids: set[int] = set()
    positions: set[int] = set()
    for item in filter(None, re.split(r"[\s,]+", value.strip())):
        kept = item.startswith("#")
        digits = item.removeprefix("#")
        if not (digits.isascii() and digits.isdecimal()):
            raise InvalidTask(
                f"Subtask {number}'s `after:` line lists {item}: list plan positions, like `1`, "
                "or `#` task numbers of kept subtasks, like `#283`."
            )
        if kept:
            ids.add(int(digits))
            continue
        position = int(digits)
        if position == number:
            raise InvalidTask(f"Subtask {number} can't come after itself.")
        if not 1 <= position <= count:
            raise InvalidTask(
                f"Subtask {number} comes after {position}, but the plan has {count} subtask{'s' * (count != 1)}."
            )
        positions.add(position - 1)
    return tuple(sorted(ids)), tuple(sorted(positions))


def _trimmed(lines: list[str]) -> str:
    return "\n".join(lines).strip("\n")


def _siblings(value: str) -> tuple[int, ...]:
    ids: list[int] = []
    for item in filter(None, re.split(r"[\s,]+", value.strip())):
        number = item.removeprefix("#")
        if not (number.isascii() and number.isdecimal()):
            raise InvalidTask(
                f"The `after:` line lists {item}: list the siblings' task numbers, like `after: #32, #34`."
            )
        ids.append(int(number))
    return tuple(sorted(set(ids)))


def _single(
    text: str, what: str, many: str, outside: str
) -> tuple[str, list[str], int | None]:
    """The one section a late subtask or a new task is (`what`): its title, its lines and where the first that isn't
    blank is. `many` follows the refusal of several sections, `outside` refuses text before the first."""
    if len(text) > MAX_PLAN:
        raise InvalidTask(f"The {what} is limited to {MAX_PLAN} characters.")
    sections = _sections(text, outside)
    if not sections:
        raise InvalidTask(f"There is no {what}: start it with a line `=== <title>`.")
    if len(sections) > 1:
        raise InvalidTask(many.format(len(sections)))
    title, lines = sections[0]
    if not title:
        raise InvalidTask(f"The {what} has no title: write it after `=== `.")
    if len(title) > MAX_TITLE:
        raise InvalidTask(f"The {what}'s title needs 1 to {MAX_TITLE} characters.")
    return title, lines, next((i for i, line in enumerate(lines) if line.strip()), None)


def _described(what: str, lines: list[str]) -> str:
    description = _trimmed(lines)
    if len(description) > MAX_DESCRIPTION:
        raise InvalidTask(
            f"The {what}'s description is limited to {MAX_DESCRIPTION} characters."
        )
    return description


def parse_subtask(text: str) -> tuple[str, str, tuple[int, ...]]:
    """The one subtask `work task subtask` adds late: its title, description and the siblings it comes
    after, by task number (`after: #N, #M`, the `#` is optional), read like a plan's links line. Raises InvalidTask
    saying what to fix."""
    title, lines, first = _single(
        text,
        "subtask",
        "`work task subtask` adds one subtask at a time and this has {}: run it once for each. In Scoping, give the "
        "whole plan to `work task split`.",
        f"The plan starts with text outside any subtask: {HOW}.",
    )
    after: tuple[int, ...] = ()
    if first is not None and (link := LATE_AFTER.match(lines[first])):
        after = _siblings(link["ids"] if link["ids"] is not None else link["listed"])
        lines = lines[first + 1 :]
    return title, _described("subtask", lines), after


def parse_new_task(text: str, command: str = "work task new") -> tuple[str, str]:
    """The task `work task new` adds to the project's Incoming, or `work coordinator new` creates
    (`command`): its title and description, written as a late subtask is but without an `after:` line, since it waits for
    nothing but me. Raises InvalidTask saying what to fix."""
    title, lines, first = _single(
        text,
        "task",
        f"`{command}` adds one task at a time and this has {{}}: run it once for each.",
        "The task starts with text before its title: start it with a line `=== <title>`.",
    )
    if first is not None and NEW_AFTER.match(lines[first]):
        raise InvalidTask(
            "A new task comes after no other: drop the `after:` line. It waits in Incoming until I move it on."
        )
    return title, _described("task", lines)


def parse_plan(text: str) -> list[SubtaskDraft]:
    """The plan's subtasks, in order. Raises InvalidTask saying what to fix."""
    if len(text) > MAX_PLAN:
        raise InvalidTask(f"The plan is limited to {MAX_PLAN} characters.")
    sections = _sections(text)
    if not sections:
        raise InvalidTask(
            "The plan has no subtasks: start each one with a line `=== <title>`."
        )
    if len(sections) > MAX_SUBTASKS:
        raise InvalidTask(
            f"A task splits into at most {MAX_SUBTASKS} subtasks; this plan has {len(sections)}."
        )
    drafts: list[SubtaskDraft] = []
    for number, (title, lines) in enumerate(sections, start=1):
        if not title:
            raise InvalidTask(f"Subtask {number} has no title: write it after `=== `.")
        if len(title) > MAX_TITLE:
            raise InvalidTask(
                f"Subtask {number}'s title needs 1 to {MAX_TITLE} characters."
            )
        first = next((i for i, line in enumerate(lines) if line.strip()), None)
        after: tuple[int, ...] = ()
        after_drafts: tuple[int, ...] = ()
        if first is not None and (link := AFTER.match(lines[first])):
            after, after_drafts = _positions(
                number,
                link["positions"] if link["positions"] is not None else link["listed"],
                len(sections),
            )
            lines = lines[first + 1 :]
        description = _trimmed(lines)
        if len(description) > MAX_DESCRIPTION:
            raise InvalidTask(
                f"Subtask {number}'s description is limited to {MAX_DESCRIPTION} characters."
            )
        drafts.append(
            SubtaskDraft(title, description, after=after, after_drafts=after_drafts)
        )
    if way := loop(
        {i + 1: [p + 1 for p in d.after_drafts] for i, d in enumerate(drafts)}
    ):
        first, *rest = way
        round_ = f"subtask {first} comes after " + ", which comes after ".join(
            str(p) for p in rest
        )
        raise InvalidTask(
            f"The plan's `after:` lines go round in a loop: {round_}. Drop one of these links."
        )
    return drafts
