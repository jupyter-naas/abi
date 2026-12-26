"""What earlier reviews learned about a package: ``knowledge/packages.yaml``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from naas_abi_apps.dependabot.triage.bumps import Bump

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "knowledge" / "packages.yaml"
DECISIONS = ("close", "hold", "check")


@dataclass(frozen=True)
class Note:
    """``close``: the bump brings nothing or cannot land. ``hold``: useful, but the
    code must be migrated with it. ``check``: verify this before merging."""

    package: str
    decision: str
    reason: str
    # The major version the note is about; None: every bump of the package.
    major: int | None = None

    def covers(self, bump: Bump) -> bool:
        if bump.package != self.package:
            return False
        if self.major is None:
            return True
        return bump.level == "major" and _major(bump.to_version) == self.major


def _major(version: str) -> int | None:
    head = version.lstrip("v").split(".", 1)[0]
    return int(head) if head.isdigit() else None


def parse_notes(data: Any) -> tuple[Note, ...]:
    notes = tuple(Note(**entry) for entry in (data or {}).get("packages", []))
    for note in notes:
        if note.decision not in DECISIONS:
            raise ValueError(f"{note.package}: unknown decision {note.decision!r}")
    return notes


def load_notes(path: Path = DEFAULT_PATH) -> tuple[Note, ...]:
    return parse_notes(yaml.safe_load(path.read_text(encoding="utf-8")))
