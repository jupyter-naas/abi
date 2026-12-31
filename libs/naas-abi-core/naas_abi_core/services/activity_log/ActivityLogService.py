from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

from naas_abi_core.engine.call_context import (
    CallContext,
    call_subject,
    current_call_context,
    use_call_context,
    vouched_by_first_party,
)
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    IActivityLogAdapter,
    IActivityLogDomain,
    across_filters,
    event_groupings,
)
from naas_abi_core.services.activity_log.iam_catalog import CATALOG
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.ServiceBase import ServiceBase
from naas_abi_core.utils.aggregation import Aggregation, Grouping

if TYPE_CHECKING:
    from naas_abi_core.engine.IEngine import IEngine


def call_actor(context: CallContext | None = None) -> str | None:
    """The actor of the call (``call_subject``), the current one by default."""
    return call_subject(context) if context is not None else call_subject()


def _engine_for_a_person(context: CallContext) -> bool:
    principal, person = context.principal, context.on_behalf_of
    return (
        vouched_by_first_party(context)
        and (principal.name or principal.id) == ENGINE
        and person is not None
    )


ENGINE = "engine"


class ActivityLogService(ServiceBase, IActivityLogDomain):
    """Thin domain wrapper delegating to a secondary adapter.

    Recording failures are swallowed and logged — activity logging must
    never break the call site that produced the event.

    Wired with IAM (an owner), every operation is authorized against the
    ``activity_log`` catalog on ``actor/<principal id>``. An event passed to
    ``record`` is recorded under the call's actor (``call_actor``), never the
    event's ``actor_id`` (what the engine does for a person is recorded under
    the person, by the engine's right); a batch (``record_many``) keeps each event's actor,
    which the caller must be allowed to record for. An anonymous call records
    nothing. A facade over NATS is not wired, and the owner it calls checks and
    names the actor.
    """

    __adapter: IActivityLogAdapter

    def __init__(self, adapter: IActivityLogAdapter) -> None:
        super().__init__()
        self.__adapter = adapter
        self._guard = ServiceGuard.of(CATALOG, self)

    def set_services(self, services: IEngine.Services) -> None:
        """Also hand the engine's services to an adapter built on one of them
        (the ``document`` adapter), as ``CacheService`` does."""
        super().set_services(services)
        if hasattr(self.__adapter, "wire_services"):
            self.__adapter.wire_services(services)

    @property
    def adapter(self) -> IActivityLogAdapter:
        """The wrapped secondary adapter -- public so callers (e.g.
        ``EngineNATSLoader``) can check what kind of adapter this service is
        backed by, mirroring ``ObjectStorageService.adapter``."""
        return self.__adapter

    def record(self, event: ActivityEvent) -> None:
        self.record_checked(event)

    def record_checked(self, event: ActivityEvent) -> bool:
        """``record``, fail-open too, but it says whether the event was
        written: False for an anonymous call, a refusal or a failed write
        (for a caller that must try again later)."""
        context = current_call_context()
        if _engine_for_a_person(context):
            with use_call_context(replace(context, on_behalf_of=None)):
                return self._record_about(event, call_actor(context))
        try:
            if self._guard.enforcing:
                actor = call_actor()
                if actor is None:
                    from naas_abi_core import logger

                    logger.debug("activity_log.record: anonymous call, not recorded")
                    return False
                event = event.model_copy(update={"actor_id": actor})
                self._guard.require("Record", "actor", actor)
            self.__adapter.record(event)
        except Exception as exc:  # noqa: BLE001
            from naas_abi_core import logger

            logger.warning(f"activity_log.record failed: {exc}")
            return False
        return True

    def _record_about(self, event: ActivityEvent, person: str | None) -> bool:
        """What the engine does for a person goes in the person's log by the
        engine's own right: the log says what happened to them also when they
        have no access any more (IAM gives a person who was removed no key, and
        their actor is not found to them)."""
        try:
            event = event.model_copy(update={"actor_id": person})
            if self._guard.enforcing:
                self._guard.require("Record", "actor", person)
            self.__adapter.record_many([event])
        except Exception as exc:  # noqa: BLE001
            from naas_abi_core import logger

            logger.warning(f"activity_log.record failed: {exc}")
            return False
        return True

    def record_many(self, events: list[ActivityEvent]) -> None:
        """Record a batch, each event under its own ``actor_id``, in order.

        Unlike ``record``, the actor is the event's: wired with IAM, the
        caller needs ``Record`` on each actor the batch names, checked once per
        actor. The events of an actor refused are dropped, the others kept; an
        anonymous call records nothing. Never raises, as ``record``.
        """
        from naas_abi_core import logger

        try:
            if not events:
                return
            if self._guard.enforcing:
                if call_actor() is None:
                    logger.debug(
                        "activity_log.record_many: anonymous call, not recorded"
                    )
                    return
                allowed: dict[str, bool] = {}
                for event in events:
                    if event.actor_id not in allowed:
                        allowed[event.actor_id] = self._may_record(event.actor_id)
                events = [event for event in events if allowed[event.actor_id]]
                if not events:
                    return
            self.__adapter.record_many(events)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"activity_log.record_many failed: {exc}")

    def _may_record(self, actor: str) -> bool:
        try:
            self._guard.require("Record", "actor", actor)
        except (PermissionDeniedError, ResourceNotFoundError) as exc:
            from naas_abi_core import logger

            logger.warning(
                f"activity_log.record_many: events of an actor dropped: {exc}"
            )
            return False
        return True

    def query(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> list[ActivityEvent]:
        self._guard.require("Query", "actor", actor_id)
        return self.__adapter.query(actor_id, query)

    @contextmanager
    def query_stream(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> Iterator[Iterator[ActivityEvent]]:
        self._guard.require("QueryStream", "actor", actor_id)
        with self.__adapter.query_stream(actor_id, query) as events:
            yield events

    @contextmanager
    def query_across(
        self,
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Iterator[Iterator[ActivityEvent]]:
        """The events of every actor (or of ``actors``) in one stream ordered
        by time (``IActivityLogAdapter.query_across``). Wired with IAM, only
        the actors the caller may ``QueryStream``: the others are left out,
        as ``list_actors`` leaves out those it may not list."""
        query = across_filters(query)
        with self.__adapter.query_across(query, self.__readable(actors)) as events:
            yield events

    def __readable(self, actors: Collection[str] | None) -> Collection[str] | None:
        """``actors`` (None: every actor), without those the caller may not
        ``QueryStream``."""
        if not self._guard.enforcing:
            return actors
        candidates = self.__adapter.list_actors() if actors is None else list(actors)
        allowed = self._guard.filter(
            "QueryStream", "actor", candidates, lambda actor: actor
        )
        if actors is None and len(allowed) == len(candidates):
            return None
        return allowed

    def aggregate(
        self,
        groupings: Iterable[Grouping],
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Aggregation:
        """The figures of the events ``query_across`` would stream to this
        caller (``IActivityLogAdapter.aggregate``): the actors it may not
        ``QueryStream`` are in no figure."""
        groupings = event_groupings(groupings)
        query = across_filters(query)
        return self.__adapter.aggregate(groupings, query, self.__readable(actors))

    def list_actors(self) -> list[str]:
        """The actors the caller may list."""
        return self._guard.filter(
            "ListActors", "actor", self.__adapter.list_actors(), lambda actor: actor
        )

    def shutdown(self) -> None:
        self._guard.require("Shutdown", "service")
        self.__adapter.shutdown()
