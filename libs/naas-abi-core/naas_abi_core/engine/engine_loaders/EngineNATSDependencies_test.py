from typing import Any
from unittest.mock import MagicMock, create_autospec, patch

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_rpc import NatsRPCClient
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.cache.adapters.secondary.CacheFSAdapter import (
    CacheFSAdapter,
)
from naas_abi_core.services.cache.CacheService import CacheService
from naas_abi_core.services.iam.adapters.secondary.IAMSecondaryAdapterNATSClient import (
    IAMSecondaryAdapterNATSClient,
)
from naas_abi_core.services.identity.adapters.secondary.IdentitySecondaryAdapterNATSClient import (
    IdentitySecondaryAdapterNATSClient,
)
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.secret.adaptors.secondary.SecretSecondaryAdapterNATSClient import (
    SecretSecondaryAdapterNATSClient,
)
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.SecretPorts import ISecretAdapter
from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
    WorkSecondaryAdapterNATSClient,
)


def test_domains_receive_only_network_dependencies_and_no_local_model_objects(tmp_path):
    local_storage = ObjectStorageService(MagicMock())
    local_kv = KeyValueService(MagicMock())
    owners = IEngine.Services(
        object_storage=local_storage,
        kv=local_kv,
        cache=CacheService(
            [
                ("hot", CacheFSAdapter(str(tmp_path / "hot"))),
                ("cold", CacheFSAdapter(str(tmp_path / "cold"))),
            ]
        ),
        model_registry=MagicMock(),
    )
    wiring = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    dependencies = wiring.build(owners)
    try:
        owners.wire_services(dependencies)
        assert local_storage.services is dependencies
        assert local_kv.services is dependencies
        assert dependencies.object_storage is not local_storage
        assert dependencies.kv is not local_kv
        assert isinstance(dependencies.object_storage.adapter, NatsRPCClient)
        assert isinstance(dependencies.kv.adapter, NatsRPCClient)
        assert dependencies.model_registry_available()
        assert wiring.module_services.model_registry is not owners.model_registry
        assert wiring.module_services.model_registry.owner is owners.model_registry
        assert [tier for tier, _ in dependencies.cache.adapters] == ["hot", "cold"]
        assert all(
            isinstance(adapter, NatsRPCClient)
            for _, adapter in dependencies.cache.adapters
        )
        # Proxies for service-level endpoints must not emit the owner's events twice.
        assert not dependencies.object_storage.services_wired
        assert not dependencies.kv.services_wired
        assert not dependencies.cache.services_wired
    finally:
        wiring.close()
    assert not wiring.clients


def test_without_remote_view_local_wiring_is_unchanged():
    owners = IEngine.Services(kv=KeyValueService(MagicMock()))
    owners.wire_services()
    assert owners.kv.services is owners


def test_dependency_failure_has_no_local_fallback():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import pytest

    local_backend = MagicMock()
    owner = ObjectStorageService(local_backend)
    wiring = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    dependencies = wiring.build(IEngine.Services(object_storage=owner))
    try:
        adapter = dependencies.object_storage.adapter
        adapter._ensure_connection_async = AsyncMock(
            return_value=SimpleNamespace(max_payload=1024 * 1024)
        )
        adapter._call = MagicMock(side_effect=ConnectionError("unavailable"))
        adapter._open_transfer = MagicMock(side_effect=ConnectionError("unavailable"))
        for content in (b"value", b"x" * (64 * 1024 + 1)):
            with pytest.raises(ConnectionError):
                dependencies.object_storage.put_object("prefix", "key", content)
        adapter._call.assert_called_once()
        adapter._open_transfer.assert_called_once()
        local_backend.put_object.assert_not_called()
    finally:
        wiring.close()


def test_existing_remote_route_is_retained():
    from naas_abi_core.services.keyvalue.adapters.secondary.KeyValueSecondaryAdapterNATSClient import (
        KeyValueSecondaryAdapterNATSClient,
    )

    remote = KeyValueSecondaryAdapterNATSClient(
        "nats://upstream:4222", TEST_TOKENS.source("engine")
    )
    wiring = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    try:
        dependencies = wiring.build(IEngine.Services(kv=KeyValueService(remote)))
        assert dependencies.kv.adapter is remote
    finally:
        wiring.close()


def test_facades_wait_as_long_as_the_configuration_says(tmp_path):
    from naas_abi_core.services.dataset.DatasetService import DatasetService
    from naas_abi_core.services.keyvalue.adapters.secondary.KeyValueSecondaryAdapterNATSClient import (
        KeyValueSecondaryAdapterNATSClient,
    )

    upstream = KeyValueSecondaryAdapterNATSClient(
        "nats://upstream:4222", TEST_TOKENS.source("engine"), timeout_seconds=3.0
    )
    owners = IEngine.Services(
        object_storage=ObjectStorageService(MagicMock()),
        dataset=DatasetService(MagicMock()),
        kv=KeyValueService(upstream),
        secret=Secret([MagicMock(spec=ISecretAdapter)]),
        cache=CacheService([("hot", CacheFSAdapter(str(tmp_path / "hot")))]),
    )
    config = NATSConfiguration(client_timeout_seconds=120)
    wiring = EngineNATSDependencies(config, TEST_TOKENS.source("engine"))
    try:
        dependencies = wiring.build(owners)

        built = [
            dependencies.object_storage.adapter,
            dependencies.dataset.adapter,
            *dependencies.secret.adapters,
            *(adapter for _, adapter in dependencies.cache.adapters),
        ]
        assert all(isinstance(client, NatsRPCClient) for client in built)
        assert {client._timeout_seconds for client in built} == {120.0}
        # A route configured to another engine keeps its own setting.
        assert dependencies.kv.adapter is upstream
        assert upstream._timeout_seconds == 3.0
    finally:
        wiring.close()


# --- secret fanout: the local part is this engine's, the remote part upstream's


def _upstream_secret() -> SecretSecondaryAdapterNATSClient:
    return SecretSecondaryAdapterNATSClient(
        "nats://upstream:4222", TEST_TOKENS.source("engine")
    )


def _secret_view(*adapters) -> tuple[EngineNATSDependencies, list]:
    wiring = EngineNATSDependencies(
        NATSConfiguration(nats_url="nats://engine:4222"), TEST_TOKENS.source("engine")
    )
    dependencies = wiring.build(IEngine.Services(secret=Secret(list(adapters))))
    return wiring, dependencies.secret.adapters


def _is_own_endpoint(adapter) -> bool:
    return (
        isinstance(adapter, SecretSecondaryAdapterNATSClient)
        and adapter._nats_url == "nats://engine:4222"
    )


def test_a_local_secret_fanout_is_read_through_this_engines_endpoint():
    wiring, view = _secret_view(
        MagicMock(spec=ISecretAdapter), MagicMock(spec=ISecretAdapter)
    )
    try:
        assert len(view) == 1 and _is_own_endpoint(view[0])
    finally:
        wiring.close()


def test_a_remote_secret_fanout_keeps_its_upstream_routes():
    first, second = _upstream_secret(), _upstream_secret()
    wiring, view = _secret_view(first, second)
    try:
        assert view == [first, second]
    finally:
        wiring.close()


def test_a_mixed_secret_fanout_reads_locally_first_then_upstream():
    """Stage 1's ``[dotenv, nats_rpc]``: the local part is served by this engine,
    nats_rpc still reads upstream, in the configured order."""
    upstream = _upstream_secret()
    wiring, view = _secret_view(MagicMock(spec=ISecretAdapter), upstream)
    try:
        assert len(view) == 2
        assert _is_own_endpoint(view[0])
        assert view[1] is upstream
    finally:
        wiring.close()
    assert not wiring.clients


def test_a_mixed_secret_fanout_keeps_the_upstream_position():
    upstream = _upstream_secret()
    wiring, view = _secret_view(
        upstream, MagicMock(spec=ISecretAdapter), MagicMock(spec=ISecretAdapter)
    )
    try:
        assert len(view) == 2
        assert view[0] is upstream
        assert _is_own_endpoint(view[1])
    finally:
        wiring.close()


def test_a_mixed_secret_fanout_falls_through_to_upstream(monkeypatch):
    upstream = _upstream_secret()
    wiring = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    try:
        dependencies = wiring.build(
            IEngine.Services(secret=Secret([MagicMock(spec=ISecretAdapter), upstream]))
        )
        own, _ = dependencies.secret.adapters
        monkeypatch.setattr(own, "get", lambda key, default=None: default)
        monkeypatch.setattr(upstream, "get", lambda key, default=None: f"up:{key}")

        assert dependencies.secret.get("TOKEN") == "up:TOKEN"
    finally:
        wiring.close()


def test_a_client_engine_gets_the_facades_a_serving_engine_gives_its_modules():
    owners = MagicMock()  # every service, none of them a NATS client yet
    owners.cache.adapters = [("hot", object()), ("cold", object())]
    # A local secret fanout: its modules read it through this engine's endpoint.
    owners.secret = Secret([MagicMock(spec=ISecretAdapter)])
    serving = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    client = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))

    def shape(services: IEngine.Services) -> list:
        return [
            (
                type(service),
                type(getattr(service, "adapter", None)),
                [
                    type(a[1] if isinstance(a, tuple) else a)
                    for a in getattr(service, "adapters", [])
                ],
                getattr(service, "services_wired", None),
            )
            for service in services.all
            # compared below
            if service is not services.iam
            and service is not services.identity
            and service is not services.agent_session
            and service is not services.work
        ]

    try:
        facades = client.build_clients(
            MagicMock(),
            cache_tiers=["hot", "cold"],
            emit_message_events=True,
            agent_session=True,
            work=True,
        )
        built = serving.build(owners)
        assert shape(facades) == shape(built)
        # IAM is the owner itself on a serving engine (checks read the caller's
        # context in process), the serving engine's over NATS on a client.
        assert built.iam is owners.iam
        assert isinstance(facades.iam, IAMSecondaryAdapterNATSClient)
        # Identity too: it authorizes the caller of this process's context.
        assert built.identity is owners.identity
        assert isinstance(facades.identity, IdentitySecondaryAdapterNATSClient)
        # Agent sessions: the service itself (its runner is this engine's), the
        # serving engine's over NATS on a client.
        assert built.agent_session is owners.agent_session
        assert isinstance(facades.agent_session, AgentSessionSecondaryAdapterNATSClient)
        # Work too: the owner checks the caller in process; a client engine
        # reaches the serving engine's.
        assert built.work is owners.work
        assert isinstance(facades.work, WorkSecondaryAdapterNATSClient)
        assert client.module_services is facades
        assert [tier for tier, _ in facades.cache.adapters] == ["hot", "cold"]
        assert facades.bus.emit_message_events
    finally:
        serving.close()
        client.close()
    assert not client.clients


def test_the_api_apart_from_the_engine_keeps_iam_and_identity_in_process():
    """Role api (#1796): every kernel service through its NATS client, as a
    client engine has them, but IAM and identity are the owners it is given:
    checks read the caller's context in this process."""
    from naas_abi_core.services.iam.adapters.secondary.IAMSecondaryAdapterNATSClient import (
        IAMSecondaryAdapterNATSClient,
    )
    from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterNATSClient import (
        ObjectStorageSecondaryAdapterNATSClient,
    )

    iam, identity = object(), object()
    wiring = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    try:
        services = wiring.build_clients(
            MagicMock(),
            cache_tiers=[],
            emit_message_events=False,
            iam=iam,
            identity=identity,
        )
        assert services.iam is iam
        assert services.identity is identity
        assert isinstance(
            services.object_storage.adapter, ObjectStorageSecondaryAdapterNATSClient
        )
        assert not any(
            isinstance(client, IAMSecondaryAdapterNATSClient)
            for client in wiring.clients
        )
        assert wiring.module_services is services
    finally:
        wiring.close()


def test_a_client_engine_keeps_the_upstream_routes_of_its_secret_fanout():
    def secret_routes(routes):
        client = EngineNATSDependencies(
            NATSConfiguration(nats_url="nats://engine:4222"),
            TEST_TOKENS.source("engine"),
        )
        facades = client.build_clients(
            MagicMock(), cache_tiers=[], emit_message_events=False, secret_routes=routes
        )
        return client, facades.secret.adapters

    upstream = _upstream_secret()
    # [dotenv, nats_rpc]: the serving engine's endpoint, then upstream, as its modules see it.
    client, view = secret_routes([None, upstream])
    try:
        assert len(view) == 2 and _is_own_endpoint(view[0]) and view[1] is upstream
    finally:
        client.close()
    client, view = secret_routes([upstream])
    try:
        assert view == [upstream]
    finally:
        client.close()
    client, view = secret_routes([None, None])
    try:
        assert len(view) == 1 and _is_own_endpoint(view[0])
    finally:
        client.close()


def test_module_triple_store_writes_pass_their_deadline_to_the_client():
    from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
        RemoteTripleStoreService,
    )
    from naas_abi_core.services.triple_store.adapters.secondary.TripleStoreSecondaryAdapterNATSClient import (
        TripleStoreSecondaryAdapterNATSClient,
    )
    from rdflib import Graph, URIRef

    client = create_autospec(TripleStoreSecondaryAdapterNATSClient, instance=True)
    service = RemoteTripleStoreService(client)
    graph_name = URIRef("http://example.org/graph/chat")

    service.insert(Graph(), graph_name, timeout_seconds=900.0)
    service.remove(Graph(), graph_name)

    service.clear_graph(graph_name, timeout_seconds=900.0)

    assert client.insert.call_args.kwargs == {"timeout_seconds": 900.0}
    assert client.remove.call_args.kwargs == {}
    assert client.clear_graph.call_args.kwargs == {"timeout_seconds": 900.0}


def test_a_client_engine_reaches_agent_sessions_only_when_configured():
    client = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    try:
        facades = client.build_clients(
            MagicMock(), cache_tiers=[], emit_message_events=False
        )
        assert not facades.agent_session_available()
    finally:
        client.close()


def test_a_client_engine_reaches_the_work_service_only_when_configured():
    client = EngineNATSDependencies(NATSConfiguration(), TEST_TOKENS.source("engine"))
    try:
        assert not client.build_clients(
            MagicMock(), cache_tiers=[], emit_message_events=False
        ).work_available()
        facades = client.build_clients(
            MagicMock(), cache_tiers=[], emit_message_events=False, work=True
        )
        work = facades.work
        assert isinstance(work, WorkSecondaryAdapterNATSClient)
    finally:
        with (
            patch.object(work._rpc, "close") as closed,
            patch.object(logger, "warning") as warned,
        ):
            client.close()
    # Its connection is closed with the others, with no warning.
    closed.assert_called_once_with()
    warned.assert_not_called()
    assert not client.clients


def test_only_the_forge_s_client_carries_the_work_account_s_token():
    """What else ``work`` holds (``secret:Scan``, the agent sessions of runs, the
    accounts of its agents) is checked in this process, by the owners: no other
    client needs its token, and a call stays the engine's. Without the engine's
    signer, each call does."""
    owners = IEngine.Services(
        source_control=MagicMock(), kv=KeyValueService(MagicMock())
    )
    engine = TEST_TOKENS.source("engine")

    def identities(**signer: Any) -> list[str | None]:
        wiring = EngineNATSDependencies(NATSConfiguration(), engine, **signer)
        services = wiring.build(owners)
        clients: list[Any] = [services.source_control.adapter, services.kv.adapter]
        try:
            with as_service_account("work"):
                tokens = [client._credentials.token() for client in clients]
        finally:
            wiring.close()
        return [TEST_TOKENS.verifier.verify(token).name for token in tokens]

    assert identities(for_account=TEST_TOKENS.source) == ["work", "engine"]
    assert identities() == ["engine", "engine"]
