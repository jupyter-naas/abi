"""The triple store passes the authorization contract.

A caller cannot read a graph it may not read through ``FROM``, ``FROM NAMED``,
``GRAPH <iri>``, ``GRAPH ?g``, the default graph, a stream or an export, in
process or over NATS; a SPARQL Update touches only graphs it may write.
"""

from __future__ import annotations

import pytest
from naas_abi_core.engine.call_context import use_call_context
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    RemoteTripleStoreService,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.data_service_contract import (
    ANY_OK,
    DENY,
    HIDDEN,
    NOT_FOUND,
    SECRET,
    Case,
    DataServiceContract,
    Expect,
    ok,
)
from naas_abi_core.services.triple_store.adapters.primary.triple_store__primary_adapter__NATS import (
    TripleStorePrimaryAdapterNATS,
)
from naas_abi_core.services.triple_store.adapters.secondary.TripleStoreSecondaryAdapterNATSClient import (
    TripleStoreSecondaryAdapterNATSClient,
)
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded as OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.iam_catalog import CATALOG, USER_GRAPHS
from naas_abi_core.services.triple_store.TripleStorePorts import Exceptions
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from rdflib import Graph, Literal, URIRef

P = URIRef("http://p")
SHARED, PRIVATE, FROZEN = (
    URIRef(f"http://g/{n}") for n in ("shared", "private", "frozen")
)
INVALID = Expect("invalid")


class _Bus:
    """The bus a wired triple store notifies; nobody listens here."""

    def publish_many(self, *_args, **_kwargs) -> None:
        return None


def _triple(value: str) -> Graph:
    graph = Graph()
    graph.add((URIRef(f"http://s/{value.replace(' ', '-')}"), P, Literal(value)))
    return graph


def _objects(result) -> list[str]:
    return sorted(str(row[0]) for row in result)


def _streamed(store, query: str) -> list[str]:
    with store.query_stream(query) as result:
        return sorted(str(next(iter(row.values()))) for row in result.rows)


def _exported(store, graph=None) -> list[str]:
    with store.export(graph) as triples:
        return sorted(str(o) for _, p, o in triples if p == P)


def _name(iri: URIRef) -> str:
    from naas_abi_core.services.iam.names import encode_segment

    return f"abi:triple_store:graph/{encode_segment(str(iri))}"


class TestTripleStoreAuthorization(DataServiceContract):
    catalog = CATALOG

    def build_owner(self, tmp_path):
        return TripleStoreService(OxigraphEmbedded(str(tmp_path / "oxigraph")))

    def other_services(self, iam):
        return {"bus": _Bus()}

    def seed(self, owner):
        from pyoxigraph import DefaultGraph, NamedNode, Quad
        from pyoxigraph import Literal as OxLiteral

        for graph in (SHARED, PRIVATE, FROZEN):
            owner.insert(_triple(f"in {graph.rsplit('/', 1)[-1]}"), graph)
        # The store's own default graph holds data too.
        owner.adapter._store.add(
            Quad(
                NamedNode("http://s/default"),
                NamedNode(str(P)),
                OxLiteral("in default"),
                DefaultGraph(),
            )
        )

    def build_primary(self, owner):
        return TripleStorePrimaryAdapterNATS(owner, SECRET)

    def build_remote(self, url, identity):
        return RemoteTripleStoreService(
            TripleStoreSecondaryAdapterNATSClient(url, TEST_TOKENS.source(identity))
        )

    def close_remote(self, remote):
        remote.adapter.close()

    # Prefix patterns (`graph/<encoded iri>*`), as a role scoped to a graph
    # family has: they match any name that starts like the graph.
    def granted_resources(self):
        return [_name(SHARED) + "*"]

    def denied_resources(self):
        return [_name(PRIVATE) + "*"]

    def read_only_resources(self):
        return [_name(FROZEN) + "*"]

    def outcome_of(self, exc):
        if isinstance(exc, Exceptions.GraphNotFoundError):
            return NOT_FOUND
        if isinstance(exc, ValueError):
            return "invalid"
        return None

    def cases(self):
        return [
            *self.hostile_name_cases(),
            *self.escaped_name_cases(),
            *self.graph_cases(),
        ]

    @staticmethod
    def escaped_name_cases():
        """A prefixed name may escape characters of its local part (``g:\\/x``).
        The grammar drops the backslash and some stores do; rdflib keeps it, so
        IAM would check ``http://g\\/private`` while the store runs
        ``http://g/private``, a graph a Deny names. The escaped forms are no
        IRI: refused before any check, for everyone, queries and updates."""
        requests = {
            "drop": "PREFIX g: <http://g> DROP GRAPH g:\\/private",
            "copy into a readable graph": (
                "PREFIX h: <http:> INSERT { GRAPH <http://g/shared> { ?s ?p ?o } } "
                "WHERE { GRAPH h:\\/\\/g\\/private { ?s ?p ?o } }"
            ),
            "dot escape": "PREFIX g: <http://g/> CLEAR GRAPH g:private\\.x",
            "dash escape": "PREFIX g: <http://g/> CREATE GRAPH g:private\\-x",
            "add": (
                "PREFIX g: <http://g/> ADD GRAPH g:private\\~x TO <http://g/shared>"
            ),
            "query": (
                "PREFIX g: <http://g> SELECT ?o WHERE { GRAPH g:\\/private { ?s ?p ?o } }"
            ),
        }
        invalid = {"nobody": INVALID, "granted": INVALID, "denied": INVALID}
        return [
            Case(f"escaped name: {name}", lambda t, r=request: t.query(r), **invalid)
            for name, request in requests.items()
        ]

    @staticmethod
    def hostile_name_cases():
        """A graph name IAM would match under ``shared*`` but that is not an
        IRI: it would be checked as text and run as SPARQL (``>``, ``{``, a
        space, a newline close the IRI or the block). Refused before the check
        for everyone, so the checked name is the executed one and there is no
        denied or not-found oracle."""
        hostile = [
            f"{SHARED}> {{ ?s ?p ?o }} }} ; DROP ALL ; INSERT DATA {{ GRAPH <{SHARED}",
            f"{SHARED}{{x",
            f"{SHARED} x",
            f"{SHARED}\nx",
            f"{SHARED}>",
            f"{PRIVATE}>",
        ]
        invalid = {"nobody": INVALID, "granted": INVALID, "denied": INVALID}
        cases = []
        for number, name in enumerate(hostile):
            graph = URIRef(name)
            operations = {
                "insert": lambda t, g=graph: t.insert(_triple("x"), g),
                "remove": lambda t, g=graph: t.remove(_triple("x"), g),
                "create_graph": lambda t, g=graph: t.create_graph(g),
                "clear_graph": lambda t, g=graph: t.clear_graph(g),
                "drop_graph": lambda t, g=graph: t.drop_graph(g),
                "get_subject_graph in": lambda t, g=graph: t.get_subject_graph(
                    "http://s/in-shared", str(g)
                ),
                "get_subject_graph of": lambda t, n=name: t.get_subject_graph(
                    n, str(SHARED)
                ),
                "get_subject_graph across": lambda t, n=name: t.get_subject_graph(n),
            }
            for operation, call in operations.items():
                cases.append(
                    Case(f"{operation}, hostile name {number}", call, **invalid)
                )
        return cases

    def graph_cases(self):
        any_graph = f"SELECT ?o WHERE {{ GRAPH ?g {{ ?s <{P}> ?o }} }}"
        default = f"SELECT ?o WHERE {{ ?s <{P}> ?o }}"
        visible = ["in frozen", "in shared"]
        return [
            Case(
                "list graphs",
                lambda t: [
                    g for g in t.list_graphs() if str(g).startswith("http://g/")
                ],
                nobody=ok([]),
                granted=ok([str(SHARED)]),
                denied=ok([str(FROZEN), str(SHARED)]),
                view=lambda graphs: sorted(str(g) for g in graphs),
            ),
            Case(
                "GRAPH ?g sees only readable graphs",
                lambda t: t.query(any_graph),
                nobody=ok([]),
                granted=ok(["in shared"]),
                denied=ok(visible),
                view=_objects,
            ),
            Case(
                "the default graph is a graph like any other",
                lambda t: t.query(default),
                nobody=ok([]),
                granted=ok([]),
                denied=ok(["in default"]),
                view=_objects,
            ),
            Case(
                "FROM a forbidden graph",
                lambda t: t.query(
                    f"SELECT ?o FROM <{PRIVATE}> WHERE {{ ?s <{P}> ?o }}"
                ),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "FROM NAMED a forbidden graph",
                lambda t: t.query(
                    f"SELECT ?o FROM NAMED <{PRIVATE}> WHERE {{ GRAPH ?g {{ ?s ?p ?o }} }}"
                ),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "GRAPH <forbidden>",
                lambda t: t.query(
                    f"SELECT ?o WHERE {{ GRAPH <{PRIVATE}> {{ ?s ?p ?o }} }}"
                ),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "GRAPH <forbidden> inside FILTER EXISTS",
                lambda t: t.query(
                    f"ASK {{ FILTER EXISTS {{ GRAPH <{PRIVATE}> {{ ?s ?p ?o }} }} }}"
                ),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "FROM a readable graph",
                lambda t: t.query(f"SELECT ?o FROM <{SHARED}> WHERE {{ ?s <{P}> ?o }}"),
                nobody=HIDDEN,
                granted=ok(["in shared"]),
                denied=ok(["in shared"]),
                view=_objects,
            ),
            Case(
                "stream GRAPH ?g",
                lambda t: _streamed(t, any_graph),
                nobody=ok([]),
                granted=ok(["in shared"]),
                denied=ok(visible),
            ),
            Case(
                "stream FROM a forbidden graph",
                lambda t: _streamed(
                    t, f"SELECT ?o FROM <{PRIVATE}> WHERE {{ ?s <{P}> ?o }}"
                ),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "export a forbidden graph",
                lambda t: _exported(t, PRIVATE),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "export a readable graph",
                lambda t: _exported(t, SHARED),
                nobody=HIDDEN,
                granted=ok(["in shared"]),
                denied=ok(["in shared"]),
            ),
            Case(
                "export the default graph",
                lambda t: _exported(t),
                nobody=ok([]),
                granted=ok([]),
                denied=ok(["in default"]),
            ),
            Case(
                "SERVICE needs every graph",
                lambda t: t.query(
                    "SELECT * WHERE { SERVICE <http://elsewhere/sparql> { ?s ?p ?o } }"
                ),
                nobody=DENY,
                granted=DENY,
                denied=DENY,
            ),
            Case(
                "an unparsable request",
                lambda t: t.query("SELEKT nothing"),
                nobody=INVALID,
                granted=INVALID,
                denied=INVALID,
            ),
            Case(
                "insert into a read-only graph",
                lambda t: t.insert(_triple("x"), FROZEN),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "INSERT DATA into a read-only graph",
                lambda t: t.query(
                    f'INSERT DATA {{ GRAPH <{FROZEN}> {{ <http://s/x> <{P}> "x" }} }}'
                ),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=DENY,
            ),
            Case(
                "DROP a forbidden graph",
                lambda t: t.query(f"DROP GRAPH <{PRIVATE}>"),
                nobody=HIDDEN,
                granted=HIDDEN,
                denied=HIDDEN,
            ),
            Case(
                "an update reaching out through SERVICE, USING its own graph",
                lambda t: t.query(
                    f"INSERT {{ GRAPH <{SHARED}> {{ ?s ?p ?o }} }} USING <{SHARED}> "
                    "WHERE { SERVICE <http://127.0.0.1:1/query> "
                    f"{{ GRAPH <{PRIVATE}> {{ ?s ?p ?o }} }} }}"
                ),
                nobody=HIDDEN,
                granted=DENY,
                denied=DENY,
            ),
            Case(
                "LOAD a forbidden graph of the store into a readable one",
                lambda t: t.query(f"LOAD <{PRIVATE}> INTO GRAPH <{SHARED}>"),
                nobody=HIDDEN,
                granted=DENY,
                denied=DENY,
            ),
            Case(
                "CLEAR ALL",
                lambda t: t.query("CLEAR ALL"),
                nobody=DENY,
                granted=DENY,
                denied=DENY,
            ),
            Case(
                "a subject across graphs",
                lambda t: t.get_subject_graph("http://s/in-private"),
                nobody=ok([]),
                granted=ok([]),
                denied=ok([]),
                view=lambda graph: sorted(str(o) for o in graph.objects()),
            ),
            Case(
                "a readable subject across graphs",
                lambda t: t.get_subject_graph("http://s/in-shared"),
                nobody=ok([]),
                granted=ok(["in shared"]),
                denied=ok(["in shared"]),
                view=lambda graph: sorted(str(o) for o in graph.objects()),
            ),
            Case(
                "insert into a readable graph",
                lambda t: t.insert(_triple("new"), SHARED),
                nobody=HIDDEN,
                granted=ANY_OK,
                denied=ANY_OK,
            ),
        ]


def test_on_a_union_store_an_update_reading_the_default_graph_needs_every_graph(
    tmp_path,
):
    """Fuseki's default graph is the union of the named graphs: copying it into
    a readable graph would copy the forbidden ones too."""
    from naas_abi_core.engine.call_context import (
        CallContext,
        service_account,
        use_call_context,
    )
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    contract = TestTripleStoreAuthorization()
    owner, _ = contract._owner(tmp_path)
    owner.adapter.union_default_graph = True  # as Fuseki declares
    copy = f"INSERT {{ GRAPH <{SHARED}> {{ ?s ?p ?o }} }} WHERE {{ ?s ?p ?o }}"
    for principal in ("granted", "denied"):
        with use_call_context(CallContext(principal=service_account(principal))):
            with pytest.raises(PermissionDeniedError):
                owner.query(copy)
            with pytest.raises((PermissionDeniedError, Exceptions.GraphNotFoundError)):
                owner.query("DELETE WHERE { ?s ?p ?o }")


def test_a_view_never_runs_an_update_even_for_a_caller_allowed_every_graph(
    tmp_path,
):
    """``query_view`` is a read: the shortcut for broad callers must not let an
    update through it."""
    from naas_abi_core.services.iam.enforcement import internal_call

    contract = TestTripleStoreAuthorization()
    owner, _ = contract._owner(tmp_path)
    with internal_call():
        with pytest.raises(ValueError, match="not a query"):
            owner.query_view("any", f"DROP GRAPH <{SHARED}>")
        assert SHARED in owner.list_graphs()


class _RecordingBus(_Bus):
    def __init__(self) -> None:
        self.subscriptions: list[str] = []

    def subscribe(self, _topic, routing_key, _callback) -> None:
        self.subscriptions.append(routing_key)


def test_a_subscription_is_a_read_of_the_graph_it_names(tmp_path):
    """Its messages are the graph's triples: a graph the caller cannot read
    cannot be followed, and ``*`` follows every graph, so it needs them all."""
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.iam.tests.data_service_contract import caller

    contract = TestTripleStoreAuthorization()
    owner, iam = contract._owner(tmp_path)
    bus = _RecordingBus()
    owner.set_services(IEngine.Services(iam=iam, bus=bus))
    anything = (None, None, None)

    def follow(principal: str, graph: URIRef | str) -> None:
        with use_call_context(caller(principal)):
            owner.subscribe(anything, lambda _data: None, graph_name=graph)

    # Allowed nothing: the graphs do not exist for it.
    with pytest.raises(Exceptions.GraphNotFoundError):
        follow("nobody", SHARED)
    # Allowed `shared` only: that graph, not the others, not every graph.
    follow("granted", SHARED)
    assert len(bus.subscriptions) == 1
    with pytest.raises(Exceptions.GraphNotFoundError):
        follow("granted", PRIVATE)
    with pytest.raises(PermissionDeniedError):
        follow("granted", "*")
    # Allowed everything but `private`: Deny beats Allow, for `*` too.
    follow("denied", SHARED)
    with pytest.raises(Exceptions.GraphNotFoundError):
        follow("denied", PRIVATE)
    with pytest.raises(PermissionDeniedError):
        follow("denied", "*")
    assert len(bus.subscriptions) == 2
    # A caller allowed every graph follows every graph.
    with internal_call():
        owner.subscribe(anything, lambda _data: None)
    assert bus.subscriptions[-1].startswith("ts.*.g.*.")


# --- a module's ontology into the schema graph (LoadSchema) ---------------------

SCHEMA_GRAPH = URIRef("http://ontology.naas.ai/graph/schema")
MODULE_ACCOUNT = "module/acme/foo"


def _ontology(name: str) -> str:
    return f"@prefix ex: <http://example.org/> .\nex:{name} a ex:Class .\n"


def _schema_owner(tmp_path):
    """A wired store, a module account allowed its own ontologies (as its
    default manifest asks) and an account allowed nothing."""
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
        IAMStoreMemory,
    )
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMService import IAMService
    from naas_abi_core.services.iam.tests.iam_harness import document, statement

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    with internal_call():
        iam.register_catalog(CATALOG)
        module = iam.create_service_account(MODULE_ACCOUNT)
        own = iam.create_policy(
            "foo-ontologies",
            document(
                statement(
                    "Allow",
                    ["triple_store:LoadSchema"],
                    ["abi:triple_store:schema/module/foo/*"],
                )
            ),
        )
        iam.attach_policy(own.id, module.id)
        iam.create_service_account("nobody")
    owner = TripleStoreService(OxigraphEmbedded(str(tmp_path / "schema-store")))
    owner.set_services(IEngine.Services(iam=iam, bus=_Bus()))
    return owner


def _schema_classes(owner) -> set[str]:
    from naas_abi_core.services.iam.enforcement import internal_call

    with internal_call():
        rows = owner.query(
            f"SELECT ?s WHERE {{ GRAPH <{SCHEMA_GRAPH}> "
            "{ ?s a <http://example.org/Class> } }"
        )
        return {str(row[0]).removeprefix("http://example.org/") for row in rows}


def test_a_module_loads_its_own_ontologies_and_no_one_elses(tmp_path):
    from naas_abi_core.engine.call_context import as_service_account, use_call_context
    from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError
    from naas_abi_core.services.iam.tests.data_service_contract import caller

    owner = _schema_owner(tmp_path)
    with use_call_context(caller(MODULE_ACCOUNT)):
        # The bookkeeping writes the shared schema graph, which the module was
        # not granted: its LoadSchema on the source is what it needs.
        assert owner.load_schema_content("module/foo/A.ttl", _ontology("Own")) is True
        assert owner.load_schema_content("module/foo/A.ttl", _ontology("Own")) is False
        # Another module's source does not exist for it: nothing is written.
        with pytest.raises(ResourceNotFoundError):
            owner.load_schema_content("module/bar/B.ttl", _ontology("Stolen"))
    with use_call_context(caller("nobody")), pytest.raises(ResourceNotFoundError):
        owner.load_schema_content("module/foo/A.ttl", _ontology("Nobody"))
    # The engine loads any source.
    with as_service_account("engine"):
        assert owner.load_schema_content("module/bar/B.ttl", _ontology("Bar")) is True
    assert _schema_classes(owner) == {"Own", "Bar"}


def test_over_nats_the_caller_of_a_load_is_the_verified_token(tmp_path):
    import asyncio

    from naas_abi_core.proto.triple_store.v1 import triple_store_pb2

    owner = _schema_owner(tmp_path)
    primary = TripleStorePrimaryAdapterNATS(owner, SECRET)

    class Request:
        def __init__(self, token: str, source: str, text: str) -> None:
            self.subject = "abi.svc.triple_store.v1.load_schema"
            self.headers = {"Nats-Auth-Token": token}
            self.data = triple_store_pb2.LoadSchemaRequest(
                source=source, content_ttl=text.encode()
            ).SerializeToString()
            self.responses: list[bytes] = []

        async def respond(self, data: bytes = b"", headers=None) -> None:
            self.responses.append(data)

    def load(identity: str, source: str, text: str):
        request = Request(TEST_TOKENS.token(identity), source, text)
        asyncio.run(primary._handle_load_schema(request))  # type: ignore[arg-type]
        response = triple_store_pb2.LoadSchemaResponse()
        response.ParseFromString(request.responses[0])
        return response

    assert load(MODULE_ACCOUNT, "module/foo/A.ttl", _ontology("Own")).changed is True
    refused = load(MODULE_ACCOUNT, "module/bar/B.ttl", _ontology("Stolen"))
    assert (refused.error.code, refused.changed) == ("NOT_FOUND", False)
    assert load("nobody", "module/foo/A.ttl", _ontology("Nobody")).error.code == (
        "NOT_FOUND"
    )
    assert _schema_classes(owner) == {"Own"}


# --- removing a schema (RemoveSchema, #1868) ---------------------------------------

SCHEMA_ADMIN = "schema-admin"


class _Events:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


def _schema_remover(tmp_path):
    """The schema owner of ``_schema_owner``, with an event log, and an account
    allowed to remove the schemas of module ``foo`` (and nothing else)."""
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.tests.iam_harness import document, statement

    owner = _schema_owner(tmp_path)
    iam = owner.services.iam
    events = _Events()
    owner.set_services(IEngine.Services(iam=iam, bus=_Bus(), events=events))  # type: ignore[arg-type]
    with internal_call():
        admin = iam.create_service_account(SCHEMA_ADMIN)
        remove = iam.create_policy(
            "foo-schema-removal",
            document(
                statement(
                    "Allow",
                    ["triple_store:RemoveSchema"],
                    ["abi:triple_store:schema/module/foo/*"],
                )
            ),
        )
        iam.attach_policy(remove.id, admin.id)
    with as_service_account("engine"):
        owner.load_schema_content("module/foo/A.ttl", _ontology("Own"))
        owner.load_schema_content("module/bar/B.ttl", _ontology("Bar"))
    events.published.clear()
    return owner, events


def test_removing_a_schema_needs_remove_schema_on_its_source(tmp_path):
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.IAMPorts import (
        PermissionDeniedError,
        ResourceNotFoundError,
    )
    from naas_abi_core.services.iam.tests.data_service_contract import caller
    from naas_abi_core.services.triple_store.ontologies.modules.TripleStoreEventOntology import (
        SchemaRemoved,
    )

    owner, events = _schema_remover(tmp_path)
    # Loading a source is not removing it; nobody may do either.
    for account in (MODULE_ACCOUNT, "nobody"):
        with (
            use_call_context(caller(account)),
            pytest.raises((PermissionDeniedError, ResourceNotFoundError)),
        ):
            owner.remove_schema("module/foo/A.ttl")
    # RemoveSchema on module foo's sources does not reach module bar's.
    with (
        use_call_context(caller(SCHEMA_ADMIN)),
        pytest.raises((PermissionDeniedError, ResourceNotFoundError)),
    ):
        owner.remove_schema("module/bar/B.ttl")
    assert _schema_classes(owner) == {"Own", "Bar"}
    assert events.published == []

    # Granted, it removes the source though it may not write the schema graph.
    with use_call_context(caller(SCHEMA_ADMIN)):
        owner.remove_schema("module/foo/A.ttl")

    assert _schema_classes(owner) == {"Bar"}
    (removed,) = [e for e in events.published if isinstance(e, SchemaRemoved)]
    assert removed.filepath == "module/foo/A.ttl"


def test_a_removed_source_is_matched_as_a_literal_never_as_sparql(tmp_path):
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.tests.data_service_contract import caller

    owner, _ = _schema_remover(tmp_path)
    # Under module foo's sources by its path, but it would close the SPARQL
    # string and name module bar's schema.
    forged = (
        'module/foo/x" ; internal:content ?content . } UNION '
        '{ ?s a internal:Schema ; internal:filePath "module/bar/B.ttl'
    )
    with use_call_context(caller(SCHEMA_ADMIN)):
        owner.remove_schema(forged)

    assert _schema_classes(owner) == {"Own", "Bar"}


# --- the schema graph is written only through LoadSchema ------------------------


def _default_manifest_module(tmp_path):
    """A wired store and a module whose approved manifest is the SDK's default
    for a module declaring ``triple_store``: every action on its own graphs and
    views, reading the schema graph, LoadSchema on its own sources."""
    from naas_abi_core.engine.call_context import (
        CallContext,
        Principal,
        as_service_account,
        use_call_context,
    )
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
    from naas_abi_sdk.module import ModuleDependencies
    from naas_abi_sdk.permissions import default_manifest

    iam = contract_iam()
    with as_service_account("engine"):
        account = iam.create_service_account("module/acme/foo")
    module = CallContext(
        principal=Principal(id=account.id, kind="service_account", name=account.name)
    )
    with use_call_context(module):
        iam.submit_manifest(
            "foo",
            "acme",
            default_manifest(ModuleDependencies(services=("triple_store",))),
        )
    with as_service_account("engine"):
        iam.approve_manifest(account.id)
    owner = TripleStoreService(OxigraphEmbedded(str(tmp_path / "manifest-store")))
    owner.set_services(IEngine.Services(iam=iam, bus=_Bus()))
    with as_service_account("engine"):
        owner.load_schema_content("module/bar/B.ttl", _ontology("Bar"))
    return owner, module


def test_a_modules_graph_grant_does_not_reach_the_schema_graph(tmp_path):
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.IAMPorts import (
        PermissionDeniedError,
        ResourceNotFoundError,
    )
    from naas_abi_sdk.permissions import module_graph

    owner, module = _default_manifest_module(tmp_path)
    own_graph = URIRef(module_graph("foo", "data"))
    forged = Graph()
    forged.add(
        (
            URIRef("http://example.org/Bar"),
            URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
            URIRef("http://example.org/Stolen"),
        )
    )
    with use_call_context(module):
        # Its own graphs and its own ontology: allowed.
        owner.insert(_triple("mine"), own_graph)
        assert owner.load_schema_content("module/foo/A.ttl", _ontology("Own"))
        # The schema graph, directly: refused, whatever the statement.
        for write in (
            lambda: owner.insert(forged, SCHEMA_GRAPH),
            lambda: owner.remove(forged, SCHEMA_GRAPH),
            lambda: owner.clear_graph(SCHEMA_GRAPH),
            lambda: owner.drop_graph(SCHEMA_GRAPH),
            lambda: owner.query(
                f"INSERT DATA {{ GRAPH <{SCHEMA_GRAPH}> {{ <urn:x> <urn:p> <urn:o> }} }}"
            ),
            lambda: owner.query(
                f"DELETE WHERE {{ GRAPH <{SCHEMA_GRAPH}> {{ ?s ?p ?o }} }}"
            ),
            lambda: owner.query("CLEAR ALL"),
            lambda: owner.query(
                "INSERT { GRAPH ?g { <urn:x> <urn:p> <urn:o> } } WHERE { GRAPH ?g { ?s ?p ?o } }"
            ),
        ):
            with pytest.raises(PermissionDeniedError):
                write()
        # Another module's source does not exist for it.
        with pytest.raises(ResourceNotFoundError):
            owner.load_schema_content("module/bar/B.ttl", _ontology("Stolen"))
        # Reading the schema graph stays open to it.
        assert "Bar" in {
            str(row[0]).removeprefix("http://example.org/")
            for row in owner.query(
                f"SELECT ?s WHERE {{ GRAPH <{SCHEMA_GRAPH}> {{ ?s a <http://example.org/Class> }} }}"
            )
        }
    assert _schema_classes(owner) == {"Own", "Bar"}


# -- the platform's own graphs (#2235): anyone's to read through IAM, Nexus's to write --

PLATFORM_GRAPHS = (
    URIRef("http://ontology.naas.ai/graph/platform"),
    URIRef("http://ontology.naas.ai/graph/platform/organization/org-1"),
)


def _platform_owner(tmp_path):
    from naas_abi_core.engine.call_context import (
        CallContext,
        as_service_account,
        service_account,
        user,
    )
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.iam import roles
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
        IAMStoreMemory,
    )
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMService import IAMService

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    with internal_call():
        iam.register_catalog(CATALOG)
        admin = iam.ensure_user("https://idp.test", "root")
        iam.attach_policy(roles.PLATFORM_ADMIN, admin.id)
    owner = TripleStoreService(OxigraphEmbedded(str(tmp_path / "platform-store")))
    owner.set_services(IEngine.Services(iam=iam, bus=_Bus()))
    with as_service_account("api"):
        for iri in PLATFORM_GRAPHS:
            owner.insert(_triple("derived"), iri)
    # A platform admin, as Nexus calls for them.
    return owner, CallContext(
        principal=service_account("api"), on_behalf_of=user(admin.id)
    )


def _writes(owner, iri):
    more = _triple("forged")
    return {
        "insert": lambda: owner.insert(more, iri),
        "remove": lambda: owner.remove(_triple("derived"), iri),
        "create": lambda: owner.create_graph(iri),
        "clear": lambda: owner.clear_graph(iri),
        "drop": lambda: owner.drop_graph(iri),
        "sparql insert": lambda: owner.query(
            f"INSERT DATA {{ GRAPH <{iri}> {{ <urn:x> <urn:p> <urn:o> }} }}"
        ),
        "sparql drop": lambda: owner.query(f"DROP SILENT GRAPH <{iri}>"),
        "sparql drop all": lambda: owner.query("DROP ALL"),
        "sparql any graph": lambda: owner.query(
            "DELETE { GRAPH ?g { ?s ?p ?o } } WHERE { GRAPH ?g { ?s ?p ?o } }"
        ),
    }


@pytest.mark.parametrize("iri", PLATFORM_GRAPHS)
def test_not_even_the_platform_admin_writes_the_platforms_graphs(tmp_path, iri):
    from naas_abi_core.engine.call_context import as_service_account, use_call_context
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    owner, admin = _platform_owner(tmp_path)
    query = f"SELECT ?o WHERE {{ GRAPH <{iri}> {{ ?s ?p ?o }} }}"
    with use_call_context(admin):
        for name, write in _writes(owner, iri).items():
            try:
                write()
            except PermissionDeniedError:
                continue
            pytest.fail(f"{name} was allowed")
        # They read it, and write every other graph as before.
        assert _objects(owner.query(query)) == ["derived"]
        owner.insert(_triple("mine"), SHARED)
        owner.drop_graph(SHARED)
    # Nexus rebuilds it; the engine puts it back from a snapshot.
    for account in ("api", "engine"):
        with as_service_account(account):
            owner.clear_graph(iri)
            owner.insert(_triple(account), iri)
            assert _objects(owner.query(query)) == [account]


def test_the_writers_of_the_platforms_graphs_keep_the_whole_store_shortcut(tmp_path):
    """``api`` and ``engine`` for no user still write every graph: their requests are
    not parsed one by one because two graphs are sealed."""
    from naas_abi_core.engine.call_context import as_service_account, use_call_context

    owner, admin = _platform_owner(tmp_path)

    def every(action: str) -> bool:
        return owner._guard.allows_every(action, "graph")

    for account in ("api", "engine"):
        with as_service_account(account):
            assert every("Insert") and every("DropGraph") and every("Query")
    with use_call_context(admin):
        # Every graph but the people's own, and none of the platform's to write.
        assert owner._guard.allows_every("Query", "graph", but_sealed=True)
        assert not every("Query")
        assert not every("Insert")


def test_a_platform_admins_reads_are_not_parsed(tmp_path, monkeypatch):
    """They read every graph but the people's own: a query that says its graphs first
    (as Nexus's do) leaves nothing to parse for, which took longer than the store's
    answer. Another is parsed once. Their updates still are, for the seals."""
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    from naas_abi_core.services.triple_store import sparql_access

    owner, admin = _platform_owner(tmp_path)
    parsed = []
    analyze = sparql_access.analyze
    monkeypatch.setattr(
        sparql_access, "analyze", lambda q, **k: parsed.append(q) or analyze(q, **k)
    )
    sparql_access._analyzed.cache_clear()
    said = f"SELECT ?o FROM <{PLATFORM_GRAPHS[0]}> WHERE {{ ?s ?p ?o }}"
    query = f"SELECT ?o WHERE {{ GRAPH <{PLATFORM_GRAPHS[0]}> {{ ?s ?p ?o }} }}"
    drop = f"DROP GRAPH <{PLATFORM_GRAPHS[0]}>"
    with use_call_context(admin):
        assert _objects(owner.query(said)) == ["derived"]
        assert parsed == []
        for _ in range(3):
            assert _objects(owner.query(query)) == ["derived"]
        assert parsed == [query]
        with pytest.raises(PermissionDeniedError):
            owner.query(drop)
    assert parsed == [query, drop]


# -- a person's own graph (#2236): theirs alone, the platform admin's included ---------


def _people(tmp_path):
    """The store, the calls Nexus makes for the platform admin and for ann, and the
    graph about each."""
    from naas_abi_core.engine.call_context import (
        CallContext,
        as_service_account,
        service_account,
        user,
    )
    from naas_abi_core.services.iam.enforcement import internal_call

    owner, admin = _platform_owner(tmp_path)
    iam = owner.services.iam
    with internal_call():
        ann = iam.ensure_user("https://idp.test", "ann")
    calls = {
        "admin": admin,
        "ann": CallContext(principal=service_account("api"), on_behalf_of=user(ann.id)),
    }
    graphs = {
        name: URIRef(f"{USER_GRAPHS}{call.on_behalf_of.id}")
        for name, call in calls.items()
    }
    with as_service_account("api"):
        owner.insert(_triple("shared"), SHARED)
        for name, iri in graphs.items():
            owner.insert(_triple(f"about {name}"), iri)
    return owner, calls, graphs


def _reads(owner, iri):
    """Every way to read ``iri``, or all there is: what each says."""

    def got(graph) -> list[str]:
        return sorted(str(o) for _, p, o in graph if p == P)

    def subject(graph: str = "*") -> list[str]:
        said = []
        for name in ("ann", "admin"):
            try:
                found = owner.get_subject_graph(f"http://s/about-{name}", graph)
            except Exceptions.SubjectNotFoundError:
                continue
            said += got(found)
        return said

    queries = {
        "graph": f"SELECT ?o WHERE {{ GRAPH <{iri}> {{ ?s ?p ?o }} }}",
        "from": f"SELECT ?o FROM <{iri}> WHERE {{ ?s ?p ?o }}",
        "from after another": f"SELECT ?o FROM <{SHARED}> FROM <{iri}> {{ ?s ?p ?o }}",
        "from named": f"SELECT ?o FROM NAMED <{iri}> {{ GRAPH ?g {{ ?s ?p ?o }} }}",
        "prefix": f"PREFIX g: <{USER_GRAPHS}> SELECT ?o FROM g:{iri.rsplit('/', 1)[1]} "
        "WHERE { ?s ?p ?o }",
        "escaped": "SELECT ?o FROM <"
        + str(iri).replace("/user/", "/\\u0075ser/")
        + "> WHERE { ?s ?p ?o }",
        "comment": f"SELECT ?o # FROM <{SHARED}> {{\nFROM <{iri}> WHERE {{ ?s ?p ?o }}",
        "any graph": "SELECT ?o WHERE { GRAPH ?g { ?s ?p ?o } }",
        "any graph, another said": f"SELECT ?o WHERE {{ GRAPH <{SHARED}> {{ ?a ?b ?c }} "
        "GRAPH ?g { ?s ?p ?o } }",
        "default": "SELECT ?o WHERE { ?s ?p ?o }",
    }
    return {
        **{name: (lambda q=q: _objects(owner.query(q))) for name, q in queries.items()},
        **{
            f"stream, {name}": (lambda q=q: _streamed(owner, q))
            for name, q in queries.items()
        },
        "export": lambda: _exported(owner, iri),
        "export all": lambda: _exported(owner),
        "get": lambda: got(owner.get()),
        "subject": lambda: subject(str(iri)),
        "subject anywhere": subject,
        "listing": lambda: [
            "about it" for graph in owner.list_graphs() if str(graph) == str(iri)
        ],
    }


def _said(read) -> list[str]:
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    try:
        return [value for value in read() if value.startswith("about")]
    except (PermissionDeniedError, Exceptions.GraphNotFoundError):
        return []


def test_the_platform_admin_reads_no_ones_graph_but_their_own(tmp_path):
    owner, calls, graphs = _people(tmp_path)
    with use_call_context(calls["admin"]):
        for name, read in _reads(owner, graphs["ann"]).items():
            assert "about ann" not in _said(read), name
            assert "about it" not in _said(read), name
        assert _objects(
            owner.query(f"SELECT ?o FROM <{graphs['admin']}> {{ ?s ?p ?o }}")
        ) == ["about admin"]
        with pytest.raises(Exceptions.GraphNotFoundError):
            owner.subscribe(
                (None, None, None), lambda _: None, graph_name=graphs["ann"]
            )


def test_a_person_reads_the_graph_about_them(tmp_path):
    owner, calls, graphs = _people(tmp_path)
    with use_call_context(calls["ann"]):
        for name, read in _reads(owner, graphs["ann"]).items():
            if name.endswith(("default", "another", "another said", "all", "get")):
                continue  # not in the default graph, nor hers beside one she may not read
            assert _said(read) in (["about ann"], ["about it"]), name
        for name, read in _reads(owner, graphs["admin"]).items():
            assert "about admin" not in _said(read), name


@pytest.mark.parametrize("who", ["ann", "admin"])
def test_not_even_the_person_writes_their_graph(tmp_path, who):
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    owner, calls, graphs = _people(tmp_path)
    with use_call_context(calls[who]):
        for name, write in _writes(owner, graphs[who]).items():
            try:
                write()
            except (PermissionDeniedError, Exceptions.GraphNotFoundError):
                continue
            pytest.fail(f"{name} was allowed")


def test_a_deny_takes_ones_own_graph_away(tmp_path):
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.tests.iam_harness import document, statement

    owner, calls, graphs = _people(tmp_path)
    iam = owner.services.iam
    with internal_call():
        policy = iam.create_policy(
            "no graphs",
            document(
                statement("Deny", ["triple_store:*"], ["abi:triple_store:graph/*"])
            ),
        )
        iam.attach_policy(policy.id, calls["ann"].on_behalf_of.id)
    with use_call_context(calls["ann"]):
        for name, read in _reads(owner, graphs["ann"]).items():
            assert _said(read) == [], name


def test_what_a_persons_graph_says_is_not_broadcast(tmp_path, monkeypatch):
    from naas_abi_core.engine.call_context import as_service_account

    owner, _calls, graphs = _people(tmp_path)
    told: list = []
    monkeypatch.setattr(_Bus, "publish_many", lambda self, *a, **k: told.append(a))
    with as_service_account("api"):
        owner.insert(_triple("more"), graphs["ann"])
        assert told == []
        owner.insert(_triple("more"), SHARED)
    assert len(told) == 1


@pytest.mark.parametrize("who", ["ann", "admin"])
def test_listing_the_graphs_asks_iam_of_no_one_elses(tmp_path, monkeypatch, who):
    """There is one per person: a list would cost IAM a decision for each."""
    owner, calls, graphs = _people(tmp_path)
    asked: list[str] = []
    allowed = owner.services.iam.filter

    def spy(action, names, *args, **kwargs):
        names = list(names)
        asked.extend(names)
        return allowed(action, names, *args, **kwargs)

    monkeypatch.setattr(owner.services.iam, "filter", spy)
    with use_call_context(calls[who]):
        listed = set(owner.list_graphs())
    other = graphs["ann" if who == "admin" else "admin"]
    assert graphs[who] in listed and other not in listed
    assert (SHARED in listed) is (who == "admin")
    assert not [name for name in asked if name.endswith(str(other).rsplit("/", 1)[1])]
