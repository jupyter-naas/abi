"""The simple adapters: no-op waits, a static offer, a fake clock and fake
ids, and the machines' static direct-mode switch and network policy."""

from __future__ import annotations

import itertools
import threading
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Clock,
    EventKind,
    IdKind,
    Ids,
    LaunchSpec,
    Session,
    WaitNotifier,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    DirectModeSwitch,
    MachineNetworkPolicy,
)
from naas_abi_core.services.agent_session.ProfilePorts import OfferCheck


class WaitNotifierNoopAdapter(WaitNotifier):
    """Waits are not sent anywhere: the session's events show them."""

    def open(
        self, session: Session, request_id: str, kind: EventKind, title: str
    ) -> None:
        return None

    def close(self, session: Session, request_id: str) -> None:
        return None


class WaitNotifierRecordingAdapter(WaitNotifier):
    """Records the waits (tests): ``open`` holds the keys still open. A wait
    that another service took (``session.taken_requests``) is recorded as
    ``taken``, and opens no key, as the notification adapter opens no item for
    it."""

    def __init__(self) -> None:
        self.open_keys: set[str] = set()
        self.history: list[tuple[str, str]] = []

    @staticmethod
    def key(session: Session, request_id: str) -> str:
        return f"agent_session/{session.id}/{request_id}"

    def open(
        self, session: Session, request_id: str, kind: EventKind, title: str
    ) -> None:
        if request_id in session.taken_requests:
            self.history.append(("taken", self.key(session, request_id)))
            return
        self.open_keys.add(self.key(session, request_id))
        self.history.append(("open", self.key(session, request_id)))

    def close(self, session: Session, request_id: str) -> None:
        self.open_keys.discard(self.key(session, request_id))
        self.history.append(("close", self.key(session, request_id)))


class OfferCheckStaticAdapter(OfferCheck):
    """One offer for every workspace (tests, single-user development): the
    feature on or off, and the models offered (None: every model). Change it
    in a test to see the refusals."""

    def __init__(
        self,
        *,
        feature: bool = True,
        models: Iterable[str] | None = None,
        default: str | None = None,
        usable: bool = True,
        logins: bool = True,
    ) -> None:
        """``usable``: whether every caller may use the feature. ``logins``:
        whether people's own logins are offered (``agent_session_logins``)."""
        self.feature = feature
        self.logins = logins
        self.models = None if models is None else frozenset(models)
        self.default = default
        self.usable = usable
        self.asked: list[tuple[str, str | None]] = []  # (what, container)

    def feature_offered(self, container: str | None) -> bool:
        self.asked.append(("feature", container))
        return self.feature

    def model_offered(self, container: str | None, model: str) -> bool:
        self.asked.append(("model", container))
        return self.models is None or model in self.models

    def default_model(self, container: str | None) -> str | None:
        return self.default

    def caller_may_use(self, container: str | None) -> bool:
        return self.usable

    def logins_offered(self, container: str | None) -> bool:
        self.asked.append(("logins", container))
        return self.logins


class DirectModeSwitchStaticAdapter(DirectModeSwitch):
    """One answer for every organisation: off by default. The organisation's
    sandbox policy holds the real switch; until it is wired, no organisation
    allows direct mode."""

    def __init__(self, allowed: bool = False) -> None:
        self.allowed = allowed

    def allows_direct(self, *, workspace_id: str, container: str | None) -> bool:
        return self.allowed


class MachineNetworkPolicyStaticAdapter(MachineNetworkPolicy):
    """One policy for every sandbox on a machine: no egress by default (empty
    bytes). The organisation's sandbox policy composer replaces it."""

    def __init__(self, policy: bytes = b"") -> None:
        self.policy = policy

    def for_session(self, spec: LaunchSpec) -> bytes:
        return self.policy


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
            for kind in (
                "session",
                "turn",
                "request",
                "machine",
                "mcp_key",
                "tab",
                "login",
            )
        }
        self._lock = threading.Lock()

    def new(self, kind: IdKind) -> str:
        with self._lock:
            return f"{kind}{next(self._counters[kind]):04d}"
