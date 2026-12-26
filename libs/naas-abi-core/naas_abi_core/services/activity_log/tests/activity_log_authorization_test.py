"""The activity log authorizes every operation, in process and over NATS alike;
a recorded event's actor is the call's."""

from __future__ import annotations

import pytest
from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    CallContext,
    as_service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.activity_log.adapters.primary.activity_log__primary_adapter__NATS import (
    ActivityLogPrimaryAdapterNATS,
)
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSecondaryAdapterNATSClient import (
    ActivityLogSecondaryAdapterNATSClient,
)
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteAdapter import (
    ActivityLogSqliteAdapter,
)
from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    AuthorizationContract,
    PrimaryServer,
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.utils.aggregation import Grouping, Key

ACTOR = "someone"


def actor(actor_id: str) -> str:
    return f"abi:activity_log:actor/{actor_id}"


class ActivityLogContract(AuthorizationContract):
    @pytest.fixture
    def owner(self, contract_iam, tmp_path):
        return wire(
            ActivityLogService(ActivityLogSqliteAdapter(str(tmp_path))), contract_iam
        )

    def primary(self, owner):
        return ActivityLogPrimaryAdapterNATS(owner, JWT_SECRET)

    def facade(self, nats_url, identity):
        return ActivityLogService(
            ActivityLogSecondaryAdapterNATSClient(
                nats_url, TEST_TOKENS.source(identity)
            )
        )

    def close_facade(self, facade):
        facade.adapter.close()

    def prepare(self, owner):
        with use_call_context(CallContext(principal=user(ACTOR))):
            owner.record(ActivityEvent(actor_id="ignored", event_type="x"))

    def resource(self, owner):
        return actor(ACTOR)


class TestQuery(ActivityLogContract):
    ACTION = "activity_log:Query"

    def call(self, service):
        assert len(service.query(ACTOR)) == 1


class TestQueryStream(ActivityLogContract):
    """Over NATS the client pins the stream's snapshot with ``query`` first, so
    a remote streamed read also needs Query (``builtin.self`` grants both)."""

    ACTION = "activity_log:QueryStream"

    def call(self, service):
        with service.query_stream(ACTOR) as events:
            assert len(list(events)) == 1

    def _grant(self, h, caller, *statements):
        h.grant(
            caller.id,
            *statements,
            statement("Allow", ["activity_log:Query"], [actor(ACTOR)]),
        )


# -- in process -----------------------------------------------------------------------


@pytest.fixture
def h():
    return IAMHarness(contract_iam())


@pytest.fixture
def log(h, tmp_path):
    return wire(ActivityLogService(ActivityLogSqliteAdapter(str(tmp_path))), h.iam)


def test_the_actor_is_the_calls_user_never_the_events_field(h, log):
    bob = h.user()
    with h.as_(actor="api", on_behalf_of=bob):
        log.record(ActivityEvent(actor_id="alice", event_type="http.request"))
    with as_service_account("engine"):
        assert log.list_actors() == [bob.id]
        assert log.query("alice") == []


def test_a_service_account_records_under_its_own_name(h, log):
    with as_service_account("api"):
        log.record(ActivityEvent(actor_id="anonymous", event_type="http.request"))
    with as_service_account("engine"):
        assert log.list_actors() == ["api"]


def test_an_anonymous_call_records_nothing(h, log):
    with use_call_context(ANONYMOUS):
        log.record(ActivityEvent(actor_id="alice", event_type="x"))
    with as_service_account("engine"):
        assert log.list_actors() == []


def test_a_denied_record_is_dropped_without_breaking_the_caller(h, log):
    """A recorded service account with no policy may not record."""
    h.service_account("quiet")
    with h.as_(actor="quiet"):
        log.record(ActivityEvent(actor_id="quiet", event_type="x"))
    with as_service_account("engine"):
        assert log.list_actors() == []


def test_a_user_reads_their_own_log_and_no_one_elses(h, log):
    bob, carol = h.user("bob"), h.user("carol")
    for who in (bob, carol):
        with h.as_(actor="api", on_behalf_of=who):
            log.record(ActivityEvent(actor_id="x", event_type="x"))
    with h.as_(actor="api", on_behalf_of=bob):
        assert [e.actor_id for e in log.query(bob.id)] == [bob.id]
        with log.query_stream(bob.id) as events:
            assert len(list(events)) == 1
        with pytest.raises(ResourceNotFoundError):
            log.query(carol.id)


def test_list_actors_returns_only_the_actors_the_caller_may_list(h, log):
    bob, carol = h.user("bob"), h.user("carol")
    for who in (bob, carol):
        with h.as_(actor="api", on_behalf_of=who):
            log.record(ActivityEvent(actor_id="x", event_type="x"))
    admin = h.user("admin")
    h.grant(
        admin.id, statement("Allow", ["activity_log:ListActors"], [actor(carol.id)])
    )
    with h.as_(actor="api", on_behalf_of=admin):
        assert log.list_actors() == [carol.id]
    with h.as_(actor="api", on_behalf_of=bob):
        assert log.list_actors() == []


def test_query_across_reads_only_the_actors_the_caller_may_read(h, log):
    bob, carol = h.user("bob"), h.user("carol")
    for who in (bob, carol):
        with h.as_(actor="api", on_behalf_of=who):
            log.record(ActivityEvent(actor_id="x", event_type="x"))
    admin = h.user("admin")
    h.grant(
        admin.id, statement("Allow", ["activity_log:QueryStream"], [actor(carol.id)])
    )
    with h.as_(actor="api", on_behalf_of=admin):
        with log.query_across() as events:
            assert [e.actor_id for e in events] == [carol.id]
        with log.query_across(actors=[bob.id, carol.id]) as events:
            assert [e.actor_id for e in events] == [carol.id]
    with h.as_(actor="api", on_behalf_of=bob), log.query_across() as events:
        assert [e.actor_id for e in events] == [bob.id]


def summed(log, *actors: str) -> dict[str, int]:
    """The events per actor in the figures ``aggregate`` answers this caller."""
    by_actor = (Grouping(by=(Key(("actor_id",)),)), Grouping())
    people, everything = log.aggregate(
        by_actor, actors=list(actors) if actors else None
    ).groupings
    counts = {group.keys[0]: group.count for group in people}
    assert sum(counts.values()) == sum(group.count for group in everything)
    return counts


def test_aggregate_sums_only_the_actors_the_caller_may_read(h, log):
    bob, carol = h.user("bob"), h.user("carol")
    for who in (bob, carol):
        with h.as_(actor="api", on_behalf_of=who):
            log.record(ActivityEvent(actor_id="x", event_type="x"))
    admin, nobody = h.user("admin"), h.user("nobody")
    h.grant(
        admin.id, statement("Allow", ["activity_log:QueryStream"], [actor(carol.id)])
    )
    with h.as_(actor="api", on_behalf_of=admin):
        assert summed(log) == {carol.id: 1}
        assert summed(log, bob.id, carol.id) == {carol.id: 1}
        assert summed(log, bob.id) == {}
    with h.as_(actor="api", on_behalf_of=bob):
        assert summed(log) == {bob.id: 1}
    with h.as_(actor="api", on_behalf_of=nobody):
        assert summed(log) == {}


def test_query_across_over_nats_reads_only_the_actors_the_caller_may_read(h, log):
    """Over NATS the engine reads across actors in one stream and keeps those
    the caller its token names may ``QueryStream``, as in process."""
    bob, carol = h.user("bob"), h.user("carol")
    for who in (bob, carol):
        with h.as_(actor="api", on_behalf_of=who):
            log.record(ActivityEvent(actor_id="x", event_type="x"))
    admin = h.user("admin")
    h.grant(
        admin.id, statement("Allow", ["activity_log:QueryStream"], [actor(carol.id)])
    )
    with nats_server() as nats_url:
        server = PrimaryServer(nats_url, ActivityLogPrimaryAdapterNATS(log, JWT_SECRET))
        server.start()
        client = ActivityLogSecondaryAdapterNATSClient(
            nats_url, TEST_TOKENS.source("api")
        )
        try:
            with h.as_(actor="api", on_behalf_of=admin):
                with client.query_across() as events:
                    assert [e.actor_id for e in events] == [carol.id]
                with client.query_across(actors=[bob.id, carol.id]) as events:
                    assert [e.actor_id for e in events] == [carol.id]
                assert summed(client) == {carol.id: 1}
                assert summed(client, bob.id, carol.id) == {carol.id: 1}
            with (
                h.as_(actor="api", on_behalf_of=bob),
                client.query_across() as events,
            ):
                assert [e.actor_id for e in events] == [bob.id]
        finally:
            client.close()
            server.stop()


def test_shutdown_is_an_admin_action(h, log):
    bob = h.user()
    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(ResourceNotFoundError):
        log.shutdown()


# -- batches (record_many) --------------------------------------------------------------


def events_of(*actors: str) -> list[ActivityEvent]:
    return [
        ActivityEvent(actor_id=actor_id, event_type="http.request", attributes={"i": i})
        for i, actor_id in enumerate(actors)
    ]


def stored(log) -> dict[str, list[int]]:
    with as_service_account("engine"):
        return {
            actor_id: [e.attributes["i"] for e in log.query(actor_id)]
            for actor_id in sorted(log.list_actors())
        }


def test_a_batch_records_each_event_under_its_own_actor(h, log):
    """Nexus records its requests' events as itself, each under the actor
    the request was made for (``api`` holds Record on every actor)."""
    bob, carol = h.user("bob"), h.user("carol")
    with as_service_account("api"):
        log.record_many(events_of(bob.id, carol.id, bob.id))
    assert stored(log) == {bob.id: [0, 2], carol.id: [1]}


def test_a_batch_is_authorized_once_per_actor(h, log, monkeypatch):
    bob, carol = h.user("bob"), h.user("carol")
    checked: list[tuple[str, str]] = []
    require = h.iam.require

    def counting(action, resource, **kwargs):
        checked.append((action, resource))
        return require(action, resource, **kwargs)

    monkeypatch.setattr(h.iam, "require", counting)
    with as_service_account("api"):
        log.record_many(events_of(bob.id, carol.id, bob.id, bob.id, carol.id))

    assert sorted(checked) == sorted(
        [
            ("activity_log:Record", actor(bob.id)),
            ("activity_log:Record", actor(carol.id)),
        ]
    )


def test_a_user_records_a_batch_only_under_their_own_actor(h, log):
    bob, carol = h.user("bob"), h.user("carol")
    with h.as_(actor="api", on_behalf_of=bob):
        log.record_many(events_of(bob.id, carol.id, bob.id))
    assert stored(log) == {bob.id: [0, 2]}


def test_an_anonymous_batch_records_nothing(h, log):
    with use_call_context(ANONYMOUS):
        log.record_many(events_of("alice"))
    assert stored(log) == {}


def test_a_denied_batch_is_dropped_without_breaking_the_caller(h, log):
    h.service_account("quiet")
    with h.as_(actor="quiet"):
        log.record_many(events_of("quiet", "alice"))
    assert stored(log) == {}


def test_a_batch_over_nats_is_authorized_as_its_caller(h, log):
    """Over NATS the engine checks the batch as the caller its token names:
    ``api`` for its own batch, the user for one made on their behalf."""
    bob, carol = h.user("bob"), h.user("carol")
    with nats_server() as nats_url:
        server = PrimaryServer(nats_url, ActivityLogPrimaryAdapterNATS(log, JWT_SECRET))
        server.start()
        facade = ActivityLogService(
            ActivityLogSecondaryAdapterNATSClient(nats_url, TEST_TOKENS.source("api"))
        )
        try:
            with as_service_account("api"):
                facade.record_many(events_of(bob.id, carol.id))
            with h.as_(actor="api", on_behalf_of=bob):
                facade.record_many(events_of(carol.id, bob.id))
        finally:
            facade.adapter.close()
            server.stop()
    assert stored(log) == {bob.id: [0, 1], carol.id: [1]}


# -- on the Document Service (#1847) --------------------------------------------


def test_on_documents_a_batch_is_stored_as_the_engine_in_one_put_batch(
    h, tmp_path, monkeypatch
):
    """The log's documents are its own storage, sealed to the engine: a batch
    recorded by ``api`` is authorized on the activity log (Record per actor),
    then stored as the engine in one ``put_batch``, whose Put on each document
    is one IAM filter, not one decision per event. No one else writes there."""
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogDocumentAdapter import (
        NAMESPACE,
        ActivityLogDocumentAdapter,
    )
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
        DocumentSecondaryAdapterSQLite,
    )
    from naas_abi_core.services.document.DocumentPort import (
        DocumentNotFound,
        DocumentWrite,
    )
    from naas_abi_core.services.document.DocumentService import DocumentService

    root = DocumentService._for_engine(
        DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    )
    root.set_services(IEngine.Services(iam=h.iam))
    log = wire(ActivityLogService(ActivityLogDocumentAdapter()), h.iam, document=root)
    bob, carol = h.user("bob"), h.user("carol")
    with as_service_account("api"):
        log.record_many(events_of(bob.id, carol.id))  # both actors known
    puts: list[str] = []
    batches: list[int] = []
    require, filter_ = h.iam.require, h.iam.filter

    def counting_require(action, resource, **kwargs):
        puts.append(action)
        return require(action, resource, **kwargs)

    def counting_filter(action, resources, *args, **kwargs):
        batches.append(len(list(resources)))
        return filter_(action, resources, *args, **kwargs)

    monkeypatch.setattr(h.iam, "require", counting_require)
    monkeypatch.setattr(h.iam, "filter", counting_filter)
    with as_service_account("api"):
        log.record_many(events_of(bob.id, carol.id, bob.id, carol.id, bob.id))
    monkeypatch.undo()

    assert [a for a in puts if a.startswith("document:")] == []
    assert len(batches) <= 1
    assert stored(log) == {bob.id: [0, 0, 2, 4], carol.id: [1, 1, 3]}
    with h.as_(bob), pytest.raises(DocumentNotFound):
        root.for_namespace(NAMESPACE).put_batch(
            [DocumentWrite("events", f"{bob.id}#x", {"actor_id": bob.id})]
        )
