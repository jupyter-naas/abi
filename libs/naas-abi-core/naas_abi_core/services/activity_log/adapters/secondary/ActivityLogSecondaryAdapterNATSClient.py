"""NATS RPC client adapter for the activity_log kernel domain.

Implements ``IActivityLogAdapter`` by calling out to a remote
``ActivityLogPrimaryAdapterNATS`` over NATS request/reply -- see
``naas_abi_core/proto/activity_log/v1/activity_log.proto`` for the wire
contract and ``naas_abi_core/proto/README.md`` for why it lives there.

Shared connection, token, timeout, and reply handling live in
``naas_abi_core.engine.nats_rpc.NatsRPCClient``. Calls are never replayed
by the transport after failure; a timeout may hide a completed operation.

Auth (see ``naas_abi_core.engine.nats_auth``): the client's credentials
(the engine's own tokens, or a service key's) put an ES256 engine token on
the ``Nats-Auth-Token`` header of every request, renewed at half its
life. ``ActivityLogPrimaryAdapterNATS`` must read the token
from that exact header -- both sides read ``AUTH_HEADER`` from
``activity_log_nats_contract``, a neutral module neither adapter owns, so
this file never has to import from the primary adapter's module (or vice
versa) just to agree on a header name.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import islice

from naas_abi_core.engine.nats_aggregation import (
    decode_aggregation,
    encode_groupings,
)
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_rpc import NatsRPCClient
from naas_abi_core.proto.activity_log.v1 import activity_log_pb2
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    IActivityLogAdapter,
    across_filters,
    event_groupings,
    pin_snapshot,
)
from naas_abi_core.services.activity_log.adapters.activity_log_nats_contract import (
    AUTH_HEADER,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
)
from naas_abi_core.services.activity_log.adapters.activity_log_stream_codec import (
    decode_events,
    event_to_pb,
    pb_to_event,
)
from naas_abi_core.services.iam.guard import raise_authorization_error
from naas_abi_core.utils.aggregation import Aggregation, Grouping

# A transfer's metadata is at most 16 KiB: past this, ``query_across`` asks for
# every actor and keeps the ones named here.
MAX_ACROSS_METADATA = 12 * 1024


def _query_to_pb(query: ActivityLogQuery) -> activity_log_pb2.ActivityLogQueryFilter:
    pb = activity_log_pb2.ActivityLogQueryFilter()
    if query.event_type is not None:
        pb.event_type = query.event_type
    if query.since is not None:
        pb.since.FromDatetime(query.since)
    if query.until is not None:
        pb.until.FromDatetime(query.until)
    if query.limit is not None:
        pb.limit = query.limit
    pb.newest_first = query.newest_first
    if query.before_seq is not None:
        pb.before_seq = query.before_seq
    if query.after_seq is not None:
        pb.after_seq = query.after_seq
    return pb


def _raise_for_error(error: common_pb2.CallError) -> None:
    """Raise the exception matching ``error.code``.

    Must stay exactly symmetric with how ``ActivityLogPrimaryAdapterNATS``
    encodes errors. ``PERMISSION_DENIED`` and ``NOT_FOUND`` map back to IAM's
    errors, ``DEADLINE_EXCEEDED`` to ``TimeoutError`` (what a reply that never
    came raises); ``IActivityLogAdapter`` declares no domain-specific exceptions,
    so every other code -- including "INTERNAL" -- surfaces as a plain
    ``RuntimeError``.
    """
    raise_authorization_error(error.code, error.message)
    if error.code == "DEADLINE_EXCEEDED":
        raise TimeoutError(f"activity_log NATS RPC failed: {error.message}")
    raise RuntimeError(f"activity_log NATS RPC failed ({error.code}): {error.message}")


class ActivityLogSecondaryAdapterNATSClient(NatsRPCClient, IActivityLogAdapter):
    """Calls a remote ``ActivityLogPrimaryAdapterNATS`` over NATS RPC."""

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
    ) -> None:
        super().__init__(
            nats_url,
            credentials,
            timeout_seconds,
            auth_header=AUTH_HEADER,
        )

    # ------------------------------------------------------------------
    # IActivityLogAdapter.
    # ------------------------------------------------------------------

    def record(self, event: ActivityEvent) -> None:
        request = activity_log_pb2.RecordRequest(
            context=self._context(), event=event_to_pb(event)
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.record", request, activity_log_pb2.RecordResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def record_many(self, events: list[ActivityEvent]) -> None:
        """One round trip for the batch. The engine checks it as this call's
        caller (its user, else the client's own identity), once per actor."""
        if not events:
            return
        request = activity_log_pb2.RecordManyRequest(
            context=self._context(), events=[event_to_pb(event) for event in events]
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.record_many",
            request,
            activity_log_pb2.RecordManyResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def query(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> list[ActivityEvent]:
        request = activity_log_pb2.QueryRequest(
            context=self._context(),
            actor_id=actor_id,
            filter=_query_to_pb(query) if query is not None else None,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.query", request, activity_log_pb2.QueryResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [pb_to_event(pb) for pb in response.events.events]

    @contextmanager
    def query_stream(
        self, actor_id: str, query: ActivityLogQuery | None = None
    ) -> Iterator[Iterator[ActivityEvent]]:
        """Events fetched as the caller iterates, over a transfer stream. The
        snapshot is pinned here, before the stream opens, so an event recorded
        after the block opened is never included. Leaving the block closes the session."""
        pinned = pin_snapshot(self.query, actor_id, query)
        if pinned is None:
            yield iter(())
            return
        request = activity_log_pb2.QueryRequest(
            actor_id=actor_id, filter=_query_to_pb(pinned)
        )
        with self._transfer_stream(
            TRANSFER_PREFIX, "query", request.SerializeToString(), _raise_for_error
        ) as frames:
            if frames is None:
                raise RuntimeError(
                    "activity_log NATS RPC failed (UNAVAILABLE): "
                    "no engine streams activity logs"
                )
            yield (event for frame in frames for event in decode_events(frame))

    @contextmanager
    def query_across(
        self,
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Iterator[Iterator[ActivityEvent]]:
        """Every actor's events (or ``actors``'), by time, over ONE transfer
        session: the engine reads them in its store's own order (one index
        scan for a document store) and checks the caller's ``QueryStream`` on
        each actor there. The snapshot is pinned at ``until`` = now when the
        query leaves it open. Leaving the block closes the session."""
        query = across_filters(query)
        wanted = None if actors is None else set(actors)
        if (query.limit is not None and query.limit <= 0) or wanted == set():
            yield iter(())
            return
        if query.until is None:
            query = query.model_copy(update={"until": datetime.now(UTC)})
        request = activity_log_pb2.QueryAcross(
            filter=_query_to_pb(query),
            some_actors=wanted is not None,
            actors=sorted(wanted or ()),
        )
        if request.ByteSize() > MAX_ACROSS_METADATA:
            # Too many actors to name: read them all, keep those named here.
            request.some_actors = False
            del request.actors[:]
            request.filter.ClearField("limit")
        else:
            wanted = None
        with self._transfer_stream(
            TRANSFER_PREFIX,
            "query_across",
            request.SerializeToString(),
            _raise_for_error,
        ) as frames:
            if frames is None:
                raise RuntimeError(
                    "activity_log NATS RPC failed (UNAVAILABLE): "
                    "no engine streams activity logs"
                )
            events: Iterator[ActivityEvent] = (
                event for frame in frames for event in decode_events(frame)
            )
            if wanted is not None:
                kept = (event for event in events if event.actor_id in wanted)
                events = islice(kept, query.limit) if query.limit else kept
            yield events

    def aggregate(
        self,
        groupings: Iterable[Grouping],
        query: ActivityLogQuery | None = None,
        actors: Collection[str] | None = None,
    ) -> Aggregation:
        """One round trip: the engine computes the figures and leaves out the
        actors the caller may not ``QueryStream``."""
        request = activity_log_pb2.AggregateRequest(
            context=self._context(),
            filter=_query_to_pb(across_filters(query)),
            some_actors=actors is not None,
            actors=sorted(set(actors or ())),
            groupings=encode_groupings(event_groupings(groupings)),
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.aggregate", request, activity_log_pb2.AggregateResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return decode_aggregation(response.aggregation)

    def list_actors(self) -> list[str]:
        request = activity_log_pb2.ListActorsRequest(context=self._context())
        response = self._call(
            f"{SUBJECT_PREFIX}.list_actors",
            request,
            activity_log_pb2.ListActorsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return list(response.actors.actors)

    def shutdown(self) -> None:
        request = activity_log_pb2.ShutdownRequest(context=self._context())
        response = self._call(
            f"{SUBJECT_PREFIX}.shutdown", request, activity_log_pb2.ShutdownResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
