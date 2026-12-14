from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.work.master.domain.models import (
    InvalidRequest,
    MasterError,
    MasterSession,
)

COUNTS = (
    "unread",
    "escalations",
    "open_items",
    "proposals",
    "requests",
    "thread_unread",
)


class InMemoryMasterCoordinators:
    """Coordinators by name (`organisation`, `workspace:acme`, `acme/web`), each `(label, enabled)`; a bare project or
    workspace name finds one too. `sent` records the Master's instructions and `by` which Master sent each; `counts`
    sets a coordinator's, by name, and `masters` its running Master. They are all `person`'s (None: anyone's): another
    person sees none of them. The coordinators' join adapter binds the port to the conversations of the coordinators."""

    def __init__(
        self,
        coordinators: dict[str, tuple[str, bool]] | None = None,
        person: str | None = None,
    ) -> None:
        self.coordinators = dict(coordinators or {})
        self.person = person
        self.entries: dict[str, list[dict[str, Any]]] = {
            name: [] for name in self.coordinators
        }
        self.sent: list[tuple[str, str]] = []
        self.by: list[MasterSession] = []
        self.counts: dict[str, dict[str, int]] = {}
        self.masters: dict[str, dict[str, Any]] = {}
        self._next = 1

    async def overview(self, person: str) -> list[dict[str, Any]]:
        if not self._theirs(person):
            return []
        return [
            {
                "name": name,
                "label": label,
                "enabled": enabled,
                "live": False,
                "starting": False,
                "queued": 0,
                "error": None,
                "counts": self.counts.get(name, dict.fromkeys(COUNTS, 0)),
                "master": self.masters.get(name),
            }
            for name, (label, enabled) in self.coordinators.items()
        ]

    async def log(
        self, target: str, before: int | None, limit: int, person: str
    ) -> dict[str, Any]:
        name = self._find(target, person)
        entries = [e for e in self.entries[name] if before is None or e["id"] < before]
        return {
            "coordinator": self.coordinators[name][0],
            "entries": entries[-limit:],
            "more": len(entries) > limit,
        }

    async def send(self, target: str, text: str, by: MasterSession) -> dict[str, Any]:
        name = self._find(target, by.key.person)
        label, enabled = self.coordinators[name]
        if not text.strip():
            raise InvalidRequest("Say something: the message is empty.")
        if not enabled:
            raise MasterError("Its coordinator is off: switch it on first.")
        entry = {
            "id": self._next,
            "kind": "message",
            "text": text.strip(),
            "author": "the Master",
            "recipient": None,
            "task_id": None,
            "at": datetime.now(UTC).isoformat(),
        }
        self._next += 1
        self.entries[name].append(entry)
        self.sent.append((name, text.strip()))
        self.by.append(by)
        return {"coordinator": label, "entry": entry}

    def _theirs(self, person: str) -> bool:
        return self.person is None or person == self.person

    def _find(self, target: str, person: str) -> str:
        if not self._theirs(person):
            raise InvalidRequest(f"No coordinator {target!r}.")
        found = [
            n
            for n in self.coordinators
            if target in (n, n.rpartition("/")[2], n.partition(":")[2])
        ]
        if len(found) != 1:
            raise InvalidRequest(f"No coordinator {target!r}.")
        return found[0]
