"""What a Dependabot pull request bumps, read from its title and body."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

_TITLE = re.compile(r"\bbump (\S+) from (\S+) to (\S+)", re.IGNORECASE)
# | [pkg](https://...) | `1.0` | `1.1` |   (a grouped pull request's table)
_ROW = re.compile(
    r"^\|\s*(?:\[([^\]]+)\]\([^)]*\)|([^|\s]+))\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|",
    re.MULTILINE,
)
# Updates `pkg` from 1.0 to 1.1   (one per package, whatever the introduction)
_LINE = re.compile(r"^Updates `([^`]+)` from (\S+) to (\S+)", re.MULTILINE)
_COUNT = re.compile(r"\bwith (\d+) updates?\b")
_NUMBERS = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_SECURITY = re.compile(
    r"\bCVE-\d{4}-\d+\b|\bGHSA(?:-[a-z0-9]{4}){3}\b|\bsecurity (?:release|fix)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Bump:
    package: str
    from_version: str
    to_version: str

    @property
    def level(self) -> str:
        """``major``, ``minor`` or ``patch``; ``unknown`` when a version is not
        a number (an action pinned by commit)."""
        old = _NUMBERS.match(self.from_version)
        new = _NUMBERS.match(self.to_version)
        # A commit such as 0123abc starts like a number: it holds no dot.
        if not old or not new or _is_commit(self.from_version):
            return "unknown"
        for level, before, after in zip(
            ("major", "minor", "patch"), old.groups("0"), new.groups("0"), strict=True
        ):
            if before != after:
                return level
        return "patch"


def _is_commit(version: str) -> bool:
    return re.fullmatch(r"[0-9a-f]{7,40}", version) is not None and "." not in version


def parse_bumps(title: str, body: str | None) -> list[Bump]:
    """The bumps of one pull request: its tables and its "Updates" lines when it
    groups several, else its title. Both are needed: a directory with few updates
    has no table, and GitHub cuts a long body before its last lines. A package
    bumped in two directories to the same version counts once."""
    rows = [
        Bump(linked or plain, old, new)
        for linked, plain, old, new in _ROW.findall(body or "")
    ]
    rows += [Bump(*line) for line in _LINE.findall(body or "")]
    if not rows and (match := _TITLE.search(title)):
        rows = [Bump(*match.groups())]
    return list(dict.fromkeys(rows))


def unread_count(title: str, bumps: Sequence[Bump]) -> int:
    """How many packages the title announces ("with 17 updates") and ``bumps``
    lacks."""
    announced = _COUNT.search(title)
    read = len({bump.package for bump in bumps})
    return max(0, int(announced[1]) - read) if announced else 0


def mentions_security(body: str | None) -> bool:
    """The release notes Dependabot quotes name an advisory or a security release.
    Images quote none: ``False`` means "not said", not "no fix"."""
    return _SECURITY.search(body or "") is not None
