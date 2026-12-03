"""The simple adapters: no-op waits, static profiles, a fake clock and fake ids."""

from __future__ import annotations

import itertools
import threading
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Literal

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Clock,
    EventKind,
    Ids,
    Profile,
    ProfileNotFoundError,
    ProfileResolver,
    Session,
    WaitNotifier,
)


class WaitNotifierNoopAdapter(WaitNotifier):
    """Waits are not sent anywhere: the session's events show them."""

    def open(
        self, session: Session, request_id: str, kind: EventKind, title: str
    ) -> None:
        return None

    def close(self, session: Session, request_id: str) -> None:
        return None


class WaitNotifierRecordingAdapter(WaitNotifier):
    """Records the waits (tests): ``open`` holds the keys still open."""

    def __init__(self) -> None:
        self.open_keys: set[str] = set()
        self.history: list[tuple[str, str]] = []

    @staticmethod
    def key(session: Session, request_id: str) -> str:
        return f"agent_session/{session.id}/{request_id}"

    def open(
        self, session: Session, request_id: str, kind: EventKind, title: str
    ) -> None:
        self.open_keys.add(self.key(session, request_id))
        self.history.append(("open", self.key(session, request_id)))

    def close(self, session: Session, request_id: str) -> None:
        self.open_keys.discard(self.key(session, request_id))
        self.history.append(("close", self.key(session, request_id)))


class ProfileResolverStaticAdapter(ProfileResolver):
    """Profiles from the engine configuration, the same in every workspace."""

    def __init__(self, profiles: Iterable[Profile]) -> None:
        self._profiles = {profile.id: profile for profile in profiles}

    def resolve(self, profile_id: str, workspace_id: str) -> Profile:
        try:
            return self._profiles[profile_id]
        except KeyError:
            raise ProfileNotFoundError(f"Profile {profile_id!r} not found") from None


class FakeClock(Clock):
    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, tzinfo=UTC)
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += timedelta(seconds=seconds)


class SequentialIds(Ids):
    def __init__(self) -> None:
        self._counters = {
            kind: itertools.count(1)
            for kind in ("session", "turn", "request", "machine")
        }
        self._lock = threading.Lock()

    def new(self, kind: Literal["session", "turn", "request", "machine"]) -> str:
        with self._lock:
            return f"{kind}{next(self._counters[kind]):04d}"
