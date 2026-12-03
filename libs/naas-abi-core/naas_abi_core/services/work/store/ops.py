"""Op ids for the stage-change protocol, until the stage change is one batch of the document port.

A stage change writes a task event, then a run, then the task's card (with CAS), then marks the event and the run real.
Each change gets an op id when it starts, and keeps its chosen change with it: a repeat after a stop uses the same op
id and the same target stage, and never chooses again.

- The card keeps the last `STAGE_OPS_KEPT` entries `<op>@<version>` in `stage_ops`: the op, and the card version it
  was written on.
- The event and the run of an op have ids made from the task, that version and the op (`op_document_id`), written
  create-only: a repeat finds them.
- A reader takes an event or a run of a stage change as real only when it is marked real, or when its
  `<op>@<version>` is in its card's `stage_ops`. Else it is an orphan (its version is below the card's) or in flight
  (equal), which a sweep removes after a lease.
- Before a writer drops the oldest entry from `stage_ops`, it marks that entry's event and run real
  (`kept_stage_ops` gives the entries that leave).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from uuid import uuid4

STAGE_OPS_KEPT = 16
# Whole values only: `fullmatch`, as `$` also matches before a final newline.
_OP = re.compile(r"[0-9a-f]{32}")
_VERSION = re.compile(r"[0-9]+")


def new_op_id() -> str:
    """A new op id: 32 hex digits, safe in document ids."""
    return uuid4().hex


def stage_op(op: str, version: int) -> str:
    """The `stage_ops` entry of an op written on card version `version`: `<op>@<version>`."""
    if not _OP.fullmatch(op):
        raise ValueError(f"{op!r} is not an op id.")
    if version < 0:
        raise ValueError("A card version is 0 or more.")
    return f"{op}@{version}"


def stage_op_parts(entry: str) -> tuple[str, int]:
    """The op and the card version of a `stage_ops` entry."""
    op, separator, version = entry.partition("@")
    if not separator or not _OP.fullmatch(op) or not _VERSION.fullmatch(version):
        raise ValueError(f"{entry!r} is not a stage op entry.")
    return op, int(version)


def op_document_id(task: int | str, version: int, op: str, suffix: str = "") -> str:
    """The id of a document an op writes for a task at card version `version`: `<task>:<version>:<op>`, then
    `:<suffix>` (`run` for its run)."""
    stage_op(op, version)  # checks both
    return f"{task}:{version}:{op}" + (f":{suffix}" if suffix else "")


def kept_stage_ops(
    entries: Sequence[str], entry: str
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """`stage_ops` with `entry` added, the last `STAGE_OPS_KEPT` only, and the entries that leave it, oldest first:
    mark their events and runs real before the card is written."""
    added = (*entries, entry) if entry not in entries else tuple(entries)
    cut = max(len(added) - STAGE_OPS_KEPT, 0)
    return added[cut:], added[:cut]


def is_real(entry: str, stage_ops: Sequence[str], marked_real: bool) -> bool:
    """The rule for readers: an event or a run of a stage change is real when it is marked real, or when its entry is
    in its task card's `stage_ops`."""
    return marked_real or entry in stage_ops
