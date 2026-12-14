"""IAM's action log (#1865): every action enforcement let run, and every refusal.

Decision: docs/adr/20261209_activity_permissions_bridge.md, points 6 and 7.

What is recorded, as ``LogProcess`` events of ``ActionEventOntology``:

* ``abi:ActionPerformed``: an action IAM allowed, of a logged level (``write``
  and ``admin`` by default), once the call it authorized returned without
  error. The run is an instance of its action class (``action_class``).
* ``abi:ActionDenied``: a call IAM refused (``require`` raising
  ``PermissionDeniedError``, or the not-found that hides the resource), reads
  included. The action never ran: it is named as data.

Not recorded: permission probes (``authorize``, ``allowed``, ``decide``,
``explain``), the items a listing filters out, allowed reads and lists (they
stay in the activity log's requests; ``read_sample_rate`` samples them), the
log's own writes (``event:Append``, ``activity_log:Record``), the runs of a
heartbeat (``ActionSpec.heartbeat``: a lease renewal every few seconds per module
instance, ~2 M a day; its refusals are recorded), and the actions of the service
accounts in ``skip_service_accounts`` (the engine's own bookkeeping under an
action already recorded, its boot).

Where:

* the enforcement points call ``allowed`` and ``denied``: ``IIAMService.require``
  and ``require_declared`` (every guard's check goes through them), the guards'
  own refusals, Nexus's ``authz``;
* a denial is queued where it is refused;
* an allowed action is noted in the call's ``action_scope``; the boundary of
  the call (a NATS dispatch, an HTTP request) closes it, and queues what it
  noted only when the call succeeded. A nested scope hands what it noted to
  its parent on success. An action noted with no scope open (an in-process
  call outside any boundary: a job, the boot) is queued at once.

Never on the request's path: noting costs a context variable and a dict lookup
for a read, and a small record for a logged action. A ``Batcher`` thread turns
the records into events and sends them through ``send`` (the event log's
``publish_many``: one call, one transaction per batch).

``configure`` (the engine's start) turns it on; until then, and after
``close``, nothing is noted. ``stats()`` counts what was noted, skipped and
recorded, to measure the volume before and after enabling it.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from naas_abi_core.engine.call_context import CallContext, current_call_context
from naas_abi_core.engine.correlation import current_trace
from naas_abi_core.utils.Batcher import Batcher

if TYPE_CHECKING:
    from naas_abi_core.services.iam.catalog import ActionCatalog
    from naas_abi_core.services.iam.IAMPorts import DecidingStatement, Decision

# The log's own writes: recording them would record the recording, without end.
NEVER_LOGGED = frozenset({"event:Append", "activity_log:Record"})

PERFORMED = "performed"
DENIED = "denied"
NOT_FOUND = "not_found"

_READ_LEVELS = frozenset({"list", "read"})


@dataclass(frozen=True)
class ActionLogPolicy:
    """What is logged (``services.iam.action_log``)."""

    enabled: bool = True
    # The levels whose allowed actions are logged once they ran.
    levels: frozenset[str] = frozenset({"write", "admin"})
    # Every refusal, reads included.
    denials: bool = True
    # The share of allowed list and read actions logged too (0: none).
    read_sample_rate: float = 0.0
    # Service accounts (by name) whose allowed actions are not logged.
    skip_service_accounts: frozenset[str] = frozenset({"engine"})
    max_batch: int = 200
    interval_seconds: float = 2.0
    max_queue: int = 10_000


@dataclass(slots=True)
class ActionRecord:
    """One action as enforcement saw it, before it becomes an event."""

    action: str
    level: str | None
    resource: str
    outcome: str
    reason: str
    statement: DecidingStatement | None
    principal_id: str
    actor_id: str
    actor_user_id: str | None
    container: str | None
    triggered_via: str | None
    trace_id: str | None
    span_id: str | None
    at: float  # wall clock, seconds
    started: float  # perf_counter, seconds
    duration_ms: float | None = None

    @property
    def performed(self) -> bool:
        return self.outcome == PERFORMED


@dataclass(slots=True)
class ActionScope:
    """The allowed actions noted during one call, recorded once it succeeded."""

    parent: ActionScope | None = None
    records: list[ActionRecord] = field(default_factory=list)
    seen: set[tuple[str, str]] = field(default_factory=set)
    closed: bool = False
    failed: bool = False

    def fail(self) -> None:
        """The call did not succeed (an HTTP error status): drop what it noted."""
        self.failed = True


_scope: ContextVar[ActionScope | None] = ContextVar("abi_action_scope", default=None)

# Action → level, from every catalog this process knows.
_levels: dict[str, str] = {}
# The heartbeats among them (``ActionSpec.heartbeat``): their runs are not recorded.
_heartbeats: set[str] = set()
_levels_lock = threading.Lock()
_seeded = False


def know(catalogs: ActionCatalog | Iterable[ActionCatalog]) -> None:
    """Learn the levels of a catalog's actions (a module's, Nexus's): an action
    of an unknown catalog is never logged as performed."""
    from naas_abi_core.services.iam.catalog import ActionCatalog

    found = [catalogs] if isinstance(catalogs, ActionCatalog) else list(catalogs)
    with _levels_lock:
        for catalog in found:
            for spec in catalog.actions:
                action = catalog.qualified(spec.name)
                _levels[action] = spec.level
                if spec.heartbeat:
                    _heartbeats.add(action)
                else:
                    _heartbeats.discard(action)


def _seed() -> None:
    """The engine's catalogs (IAM's own and the kernel services'), once."""
    global _seeded
    if _seeded:
        return
    from naas_abi_core.services.iam.action_types import engine_catalogs

    know(engine_catalogs())
    _seeded = True


def level_of(action: str) -> str | None:
    return _levels.get(action)


class ActionLog:
    """The process's action log: a policy, a queue and its counters."""

    def __init__(
        self,
        policy: ActionLogPolicy,
        send: Callable[[list[Any]], None],
        *,
        warn: Callable[[str], None] | None = None,
    ) -> None:
        self.policy = policy
        self._send = send
        self._logged = frozenset(policy.levels)
        self._sampled = policy.read_sample_rate > 0
        self._skipped = frozenset(policy.skip_service_accounts)
        kwargs: dict[str, Any] = {} if warn is None else {"warn": warn}
        self._batcher: Batcher[ActionRecord] = Batcher(
            self._flush,
            max_batch=policy.max_batch,
            interval_seconds=policy.interval_seconds,
            max_queue=policy.max_queue,
            noun="action log record",
            sink="the event log",
            name="action-log-flusher",
            **kwargs,
        )
        self._counts: dict[str, int] = {
            "noted": 0,
            "performed": 0,
            "denied": 0,
            "discarded": 0,
            "skipped_principal": 0,
            "heartbeat": 0,
            "unknown_level": 0,
            "sent": 0,
        }
        self._counts_lock = threading.Lock()

    # -- counters --------------------------------------------------------------

    def _count(self, name: str, by: int = 1) -> None:
        with self._counts_lock:
            self._counts[name] += by

    def stats(self) -> dict[str, int]:
        """What was noted, recorded, skipped and dropped since the start."""
        with self._counts_lock:
            counts = dict(self._counts)
        counts["queued"] = self._batcher.pending
        counts["dropped"] = self._batcher.dropped
        return counts

    # -- the hot path --------------------------------------------------------------

    def allowed(self, action: str, resource: str, decision: Decision | None) -> None:
        level = _levels.get(action)
        if level not in self._logged:
            if level is None:
                self._count("unknown_level")
                return
            if not (
                self._sampled
                and level in _READ_LEVELS
                and random.random() < self.policy.read_sample_rate  # nosec B311
            ):
                return
        if action in NEVER_LOGGED:
            return
        if action in _heartbeats:
            self._count("heartbeat")
            return
        context = current_call_context()
        principal = context.principal
        if (
            principal.kind == "service_account"
            and (principal.name or principal.id) in self._skipped
        ):
            self._count("skipped_principal")
            return
        scope = _scope.get()
        if scope is not None and not scope.closed:
            key = (action, resource)
            if key in scope.seen:
                return
            scope.seen.add(key)
        record = _record(
            context,
            action,
            level,
            resource,
            PERFORMED,
            decision.reason if decision is not None else "allow",
            decision.statement if decision is not None else None,
        )
        self._count("noted")
        if scope is None or scope.closed:
            # No boundary will close it: recorded as allowed now.
            self._queue([record])
        else:
            scope.records.append(record)

    def denied(
        self,
        action: str,
        resource: str,
        decision: Decision | None = None,
        *,
        visible: bool | None = None,
        reason: str | None = None,
        decided_in: float | None = None,
    ) -> None:
        if not self.policy.denials or action in NEVER_LOGGED:
            return
        shown = visible if visible is not None else bool(decision and decision.visible)
        record = _record(
            current_call_context(),
            action,
            _levels.get(action),
            resource,
            DENIED if shown else NOT_FOUND,
            reason or (decision.reason if decision is not None else "implicit_deny"),
            decision.statement if decision is not None else None,
        )
        record.duration_ms = None if decided_in is None else decided_in * 1000
        self._queue([record])

    # -- scopes ----------------------------------------------------------------------

    def settle(self, scope: ActionScope) -> None:
        """Close ``scope``: what it noted goes to its parent (still open), else
        is recorded; nothing when the call failed."""
        scope.closed = True
        if not scope.records:
            return
        if scope.failed:
            self._count("discarded", len(scope.records))
            scope.records.clear()
            return
        parent = scope.parent
        if parent is not None and not parent.closed:
            for record in scope.records:
                key = (record.action, record.resource)
                if key not in parent.seen:
                    parent.seen.add(key)
                    parent.records.append(record)
            return
        now = time.perf_counter()
        for record in scope.records:
            record.duration_ms = (now - record.started) * 1000
        self._queue(scope.records)

    # -- the queue -------------------------------------------------------------------

    def _queue(self, records: Sequence[ActionRecord]) -> None:
        for record in records:
            self._count("performed" if record.performed else "denied")
            self._batcher.add(record)

    def _flush(self, records: list[ActionRecord]) -> None:
        events = _events(records)
        self._send(events)
        self._count("sent", len(events))

    def flush(self) -> None:
        """Send what is queued now, in this thread (tests, shutdown)."""
        self._batcher.flush()

    def close(self, timeout: float = 10.0) -> None:
        self._batcher.close(timeout)


def _record(
    context: CallContext,
    action: str,
    level: str | None,
    resource: str,
    outcome: str,
    reason: str,
    statement: DecidingStatement | None,
) -> ActionRecord:
    principal = context.principal
    served = context.user
    trace_id, span_id = current_trace()
    return ActionRecord(
        action=action,
        level=level,
        resource=resource,
        outcome=outcome,
        reason=reason,
        statement=statement,
        principal_id=principal.id,
        # Whom the call acted for (``call_subject``); an anonymous call is named.
        actor_id=served.id if served is not None else principal.id,
        actor_user_id=served.id if served is not None else None,
        container=context.container,
        triggered_via=context.triggered_via,
        trace_id=trace_id,
        span_id=span_id,
        at=time.time(),
        started=time.perf_counter(),
    )


def _events(records: Sequence[ActionRecord]) -> list[Any]:
    """The records as ``ActionPerformed`` / ``ActionDenied`` events, every field
    set from the call they were noted in (none left for the flusher's stamp)."""
    from naas_abi_core.services.iam.action_types import action_iri
    from naas_abi_core.services.iam.ontologies.modules.ActionEventOntology import (
        ActionDenied,
        ActionPerformed,
    )

    events: list[Any] = []
    for record in records:
        service, _, name = record.action.partition(":")
        statement = record.statement
        kind = ActionPerformed if record.performed else ActionDenied
        events.append(
            kind(
                created_at=datetime.fromtimestamp(record.at, UTC),
                action_name=record.action,
                action_class=action_iri(service, name),
                access_level=record.level,
                resource_name=record.resource,
                outcome=record.outcome,
                decision_reason=record.reason,
                policy_id=statement.policy_id if statement is not None else None,
                statement_index=(
                    statement.statement_index if statement is not None else None
                ),
                statement_sid=statement.sid if statement is not None else None,
                decided_by=statement.side if statement is not None else None,
                policy_scope=statement.scope if statement is not None else None,
                principal_id=record.principal_id,
                actor_id=record.actor_id,
                actor_user_id=record.actor_user_id or "",
                actor_container=record.container or "",
                triggered_via=record.triggered_via or "",
                trace_id=record.trace_id or "",
                span_id=record.span_id or "",
                duration_ms=record.duration_ms,
            )
        )
    return events


# -- the process's log -------------------------------------------------------------

_log: ActionLog | None = None
_log_lock = threading.Lock()


def configure(
    policy: ActionLogPolicy,
    send: Callable[[list[Any]], None],
    *,
    warn: Callable[[str], None] | None = None,
) -> ActionLog | None:
    """Turn the process's action log on (``policy.enabled``), sending through
    ``send``; a previous one is closed first. Returns it, or None when off."""
    global _log
    _seed()
    with _log_lock:
        previous, _log = _log, None
        if previous is not None:
            previous.close()
        if policy.enabled:
            _log = ActionLog(policy, send, warn=warn)
        return _log


def current() -> ActionLog | None:
    return _log


def close(timeout: float = 10.0) -> None:
    """Send what is queued, for ``timeout`` seconds at most, and stop logging."""
    global _log
    with _log_lock:
        log, _log = _log, None
    if log is not None:
        log.close(timeout)


def allowed(action: str, resource: str, decision: Decision | None = None) -> None:
    """IAM allowed ``action`` on ``resource`` for the current call."""
    log = _log
    if log is not None:
        log.allowed(action, resource, decision)


def denied(
    action: str,
    resource: str,
    decision: Decision | None = None,
    *,
    visible: bool | None = None,
    reason: str | None = None,
    decided_in: float | None = None,
) -> None:
    """IAM refused ``action`` on ``resource`` to the current call: ``visible``
    (else the decision's) tells a denial from a hiding not-found."""
    log = _log
    if log is not None:
        log.denied(
            action,
            resource,
            decision,
            visible=visible,
            reason=reason,
            decided_in=decided_in,
        )


@contextmanager
def action_scope() -> Iterator[ActionScope]:
    """The boundary of a call: what IAM allows inside is recorded when the block
    returns, dropped when it raises (or ``fail()`` was called)."""
    scope = ActionScope(parent=_scope.get())
    token = _scope.set(scope)
    try:
        yield scope
    except BaseException:
        scope.failed = True
        raise
    finally:
        _scope.reset(token)
        log = _log
        if log is not None:
            log.settle(scope)
        else:
            scope.closed = True


def in_scope(function: Callable[..., Any]) -> Callable[..., Any]:
    """``function`` run inside an ``action_scope`` (a NATS dispatch's worker call)."""

    def scoped(*args: Any, **kwargs: Any) -> Any:
        if _log is None:
            return function(*args, **kwargs)
        with action_scope():
            return function(*args, **kwargs)

    return scoped


__all__ = [
    "DENIED",
    "NEVER_LOGGED",
    "NOT_FOUND",
    "PERFORMED",
    "ActionLog",
    "ActionLogPolicy",
    "ActionRecord",
    "ActionScope",
    "action_scope",
    "allowed",
    "close",
    "configure",
    "current",
    "denied",
    "in_scope",
    "know",
    "level_of",
]
