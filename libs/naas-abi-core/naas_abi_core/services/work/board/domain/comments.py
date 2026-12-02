"""Comments pinned to code lines: what makes one valid, how `--at` names one, and how they are printed."""

import re
from collections.abc import Iterable, Mapping
from typing import Any

from naas_abi_core.services.work.board.domain.models import (
    CommentSide,
    InvalidTask,
    LineComment,
)

MAX_COMMENTS = 100  # to one note
MAX_LINES = 500  # one comment covers
MAX_LINE_NUMBER = 10_000_000  # no file has more; SQLite integers are 64 bits
MAX_TEXT = 20_000  # characters of the lines it quotes
MAX_BODY = 20_000
MAX_PATH = 1_000
COMMIT = re.compile(r"^[0-9a-f]{7,64}$", re.IGNORECASE)
ANCHOR = re.compile(r"^(?P<path>.+):(?P<line>\d+)(?:-(?P<end>\d+))?$")


def parse_anchor(spec: str) -> tuple[str, int, int]:
    """'src/a.py:12-14' → ('src/a.py', 12, 14); 'src/a.py:12' → ('src/a.py', 12, 12). InvalidTask says what to fix."""
    found = ANCHOR.match(spec.strip())
    if found is None:
        raise InvalidTask(
            f"{spec!r} isn't <path>:<line> or <path>:<line>-<end>, like src/a.py:12 or src/a.py:12-14."
        )
    line = int(found["line"])
    end = int(found["end"]) if found["end"] is not None else line
    if line < 1:
        raise InvalidTask(f"Lines start at 1: {spec!r} starts at {line}.")
    if end < line:
        raise InvalidTask(
            f"{spec!r} ends before it starts: write the first line first, like {found['path']}:{end}-{line}."
        )
    return found["path"], line, end


def clean_path(path: str) -> str:
    """The path as the diff names it: relative to the repository's root, with `/`, without `.` or `..` parts. InvalidTask
    when it isn't one (absolute, climbing out, empty, or holding control characters)."""
    if not isinstance(path, str):
        raise InvalidTask(
            "A comment needs the path of the file it is on, as text, like src/a.py."
        )
    shown = path[:80]
    if (
        not path
        or len(path) > MAX_PATH
        or any(ord(c) < 32 or ord(c) == 127 for c in path)
    ):
        raise InvalidTask(f"{shown!r} isn't a path inside the repository.")
    parts = path.replace("\\", "/").split("/")
    if path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", path) or ".." in parts:
        raise InvalidTask(
            f"{shown} is outside the repository: use a path relative to its root, like src/a.py."
        )
    return "/".join(part for part in parts if part not in ("", "."))


def line_comment(
    path: str, side: str, line: int, end_line: int, commit: str, text: str, body: str
) -> LineComment:
    """A valid comment, or InvalidTask saying what is wrong with it."""
    path = clean_path(path)
    if not path:
        raise InvalidTask("A comment needs the path of the file it is on.")
    try:
        chosen = CommentSide(side)
    except ValueError:
        raise InvalidTask(
            f"A comment's side is {CommentSide.NEW.value} or {CommentSide.OLD.value}, not {side!r}."
        ) from None
    numbers = (line, end_line)
    if (
        not all(isinstance(n, int) and not isinstance(n, bool) for n in numbers)
        or not 1 <= line <= end_line
    ):
        raise InvalidTask(
            f"{path}: a comment covers lines from 1, the first no later than the last."
        )
    if end_line > MAX_LINE_NUMBER:
        raise InvalidTask(f"{path}: a comment's lines go up to {MAX_LINE_NUMBER:,}.")
    if end_line - line + 1 > MAX_LINES:
        raise InvalidTask(f"{path}: a comment covers at most {MAX_LINES} lines.")
    if not isinstance(commit, str) or not COMMIT.match(commit):
        raise InvalidTask(
            f"{path}:{line}: a comment names the commit it was made on, in hexadecimal."
        )
    if (
        not isinstance(text, str)
        or len(text) > MAX_TEXT
        or len(text.split("\n")) != end_line - line + 1
    ):
        raise InvalidTask(
            f"{path}:{line}: a comment quotes its lines, one text line for each, at most {MAX_TEXT} characters in all."
        )
    body = body.strip() if isinstance(body, str) else ""
    if not body or len(body) > MAX_BODY:
        raise InvalidTask(
            f"{path}:{line}: a comment needs 1 to {MAX_BODY} characters of text."
        )
    return LineComment(path, chosen, line, end_line, commit.lower(), text, body)


def line_comments(items: Iterable[Mapping[str, Any]]) -> tuple[LineComment, ...]:
    """`line_comment` for each of the dicts the service and the agent's client send (`path`, `side`, `line`, `end_line`, `commit`,
    `text`, `body`)."""
    comments = []
    for item in items:
        if not isinstance(item, Mapping):
            raise InvalidTask(
                "Each comment is an object with its path, side, lines, commit, text and body."
            )
        comments.append(
            line_comment(
                item.get("path", ""),
                item.get("side", CommentSide.NEW.value),
                item.get("line", 0),
                item.get("end_line", item.get("line", 0)),
                item.get("commit", ""),
                item.get("text", ""),
                item.get("body", ""),
            )
        )
    if len(comments) > MAX_COMMENTS:
        raise InvalidTask(f"A note holds at most {MAX_COMMENTS} comments.")
    return tuple(comments)


def place(path: str, side: str, line: int, end_line: int) -> str:
    """'src/a.py:12-14 (old)': where a comment is, as agents read it."""
    lines = str(line) if end_line == line else f"{line}-{end_line}"
    return f"{path}:{lines}" + (" (old)" if side == CommentSide.OLD.value else "")


def written(comment: Mapping[str, Any]) -> str:
    """A comment as `work task show` prints it: where it is, the code it quotes and what it says."""
    quoted = "\n".join(f"    > {line}" for line in comment["text"].split("\n"))
    return f"{place(comment['path'], comment['side'], comment['line'], comment['end_line'])}\n{quoted}\n{comment['body'].strip()}"
