"""`RunSandboxes` for tests: what each session's sandbox holds is what the test says."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from naas_abi_core.services.work.runs.domain.models import (
    Look,
    PushUnsafe,
    SandboxUnread,
    Taken,
    TakeOverRefused,
    Taker,
)


class InMemoryRunSandboxes:
    def __init__(self) -> None:
        self.work: dict[str, tuple[str, ...]] = {}  # what is only in the sandbox
        self.without_clone: set[str] = set()
        self.unsafe: set[str] = set()  # no push may go from these
        self.on_forge: set[str] = set()  # the forge has all of the clone of these
        self.bundled: list[tuple[str, str, tuple[str, ...], datetime]] = []
        self.gone: set[str] = set()  # the sessions with no sandbox
        self.keys: dict[str, set[str]] = {}  # the credentials each one holds
        self.owners: dict[str, str] = {}
        self.unsaved: tuple[str, ...] = ()  # what a save leaves
        self.fails: dict[str, Exception] = {}  # by operation
        self.looks: list[str] = []
        self.saved: list[tuple[str, str, Taker]] = []

    def _raise(self, operation: str) -> None:
        if (error := self.fails.get(operation)) is not None:
            raise error

    async def owner(self, session_id: str) -> str:
        self._raise("owner")
        try:
            return self.owners[session_id]
        except KeyError:
            raise SandboxUnread("no such session") from None

    async def exists(self, session_id: str) -> bool:
        self._raise("exists")
        return session_id not in self.gone

    async def look(self, session_id: str) -> Look:
        self.looks.append(session_id)
        self._raise("look")
        if session_id in self.without_clone:
            return Look(("its work folder",), clone=False)
        return Look(self.work.get(session_id, ()))

    async def strip(self, session_id: str) -> None:
        self._raise("strip")
        self.keys.pop(session_id, None)

    async def save_on_branch(
        self, session_id: str, branch: str, taker: Taker, message: str
    ) -> Taken:
        self._raise("save")
        if session_id in self.unsafe:
            raise PushUnsafe("it starts files of its person")
        self.saved.append((session_id, branch, taker))
        self.work[session_id] = self.unsaved
        return Taken(commit="c0ffee" * 6 + "c0ff", left=self.unsaved)

    async def save_as_bundle(
        self,
        session_id: str,
        branch: str,
        bases: Sequence[str],
        taker: Taker,
        message: str,
        when: datetime,
        limit: int,
    ) -> Taken:
        self._raise("save")
        self.bundled.append((session_id, branch, tuple(bases), when))
        on_forge = session_id in self.on_forge
        return Taken(archive=None if on_forge else b"a bundle", left=self.unsaved)

    async def save_as_archive(self, session_id: str, limit: int) -> Taken:
        self._raise("save")
        archive = b"the work folder"
        if len(archive) > limit:
            raise TakeOverRefused("Its work folder is too large.")
        return Taken(archive=archive, left=self.unsaved)
