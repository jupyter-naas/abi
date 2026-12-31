"""Composition root for network-only dependencies between engine domains.

Owners keep local persistence adapters. Only their injected dependency container
contains remote clients. Proxies are never passed to the endpoint exposer.
"""

from collections.abc import Callable, Sequence
from typing import Any

from naas_abi_core import logger
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_credentials import WorkAccountSource
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSecondaryAdapterNATSClient import (
    ActivityLogSecondaryAdapterNATSClient,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter import (
    NATSJetStreamAdapter,
)
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.cache.adapters.secondary.CacheSecondaryAdapterNATSClient import (
    CacheSecondaryAdapterNATSClient,
)
from naas_abi_core.services.cache.CacheService import CacheService
from naas_abi_core.services.coding_environment.adapters.secondary.CodingEnvironmentSecondaryAdapterNATSClient import (
    CodingEnvironmentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    ISandboxAdapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterNATSClient import (
    DatasetSecondaryAdapterNATSClient,
)
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterNATSClient import (
    DocumentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.email.adapters.secondary.EmailSecondaryAdapterNATSClient import (
    EmailSecondaryAdapterNATSClient,
)
from naas_abi_core.services.email.EmailService import EmailService
from naas_abi_core.services.event.adapters.secondary.EventSecondaryAdapterNATSClient import (
    EventSecondaryAdapterNATSClient,
)
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.iam.adapters.secondary.IAMSecondaryAdapterNATSClient import (
    IAMSecondaryAdapterNATSClient,
)
from naas_abi_core.services.identity.adapters.secondary.IdentitySecondaryAdapterNATSClient import (
    IdentitySecondaryAdapterNATSClient,
)
from naas_abi_core.services.keyvalue.adapters.secondary.KeyValueSecondaryAdapterNATSClient import (
    KeyValueSecondaryAdapterNATSClient,
)
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService
from naas_abi_core.services.notification.adapters.secondary.NotificationSecondaryAdapterNATSClient import (
    NotificationSecondaryAdapterNATSClient,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterNATSClient import (
    ObjectStorageSecondaryAdapterNATSClient,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.secret.adaptors.secondary.SecretSecondaryAdapterNATSClient import (
    SecretSecondaryAdapterNATSClient,
)
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.SecretPorts import ISecretAdapter
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.triple_store.adapters.secondary.TripleStoreSecondaryAdapterNATSClient import (
    TripleStoreSecondaryAdapterNATSClient,
)
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from naas_abi_core.services.vector_store.adapters.secondary.VectorStoreSecondaryAdapterNATSClient import (
    VectorStoreSecondaryAdapterNATSClient,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService
from rdflib import Graph, URIRef


class RemoteTripleStoreService(TripleStoreService):
    """The owning service publishes mutation events and triple notifications once."""

    def _bootstrap_schema_graph(self) -> None:
        # Only the owning domain bootstraps schema state.
        pass

    def insert(
        self,
        triples: Graph,
        graph_name: URIRef,
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        return self.adapter.insert(
            triples, graph_name, **self._deadline(self.adapter.insert, timeout_seconds)
        )

    def remove(
        self,
        triples: Graph,
        graph_name: URIRef,
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        return self.adapter.remove(
            triples, graph_name, **self._deadline(self.adapter.remove, timeout_seconds)
        )


class EngineNATSDependencies:
    """``credentials``: the engine's own tokens (``nats_credentials``): signed
    in process by a serving engine, exchanged from the engine's key by a
    client-role one. ``for_account``: the tokens of another of the engine's own
    accounts, by its name, in an engine that signs them (``build``'s)."""

    def __init__(
        self,
        config: NATSConfiguration,
        credentials: TokenSource,
        *,
        for_account: Callable[[str], TokenSource] | None = None,
    ):
        self.config = config
        self.credentials = credentials
        self.for_account = for_account
        self.clients: list[Any] = []

    def _client(self, cls, credentials: Any = None, **kwargs):
        client = cls(
            self.config.nats_url,
            credentials if credentials is not None else self.credentials,
            timeout_seconds=self.config.client_timeout_seconds,
            **kwargs,
        )
        self.clients.append(client)
        return client

    def _notification_client(self) -> NotificationSecondaryAdapterNATSClient:
        """A notification facade; its transport is closed with the others."""
        client = NotificationSecondaryAdapterNATSClient(
            self.config.nats_url,
            self.credentials,
            timeout_seconds=self.config.client_timeout_seconds,
        )
        self.clients.append(client.transport)
        return client

    def _adapter(self, owner, cls, credentials: Any = None):
        if isinstance(owner.adapter, cls):
            self.clients.append(owner.adapter)
            return owner.adapter
        return self._client(cls, credentials)

    def _forge_credentials(self) -> Any:
        """The engine's, but for the work service's own reads of the forge,
        which carry that account's token (``WorkAccountSource``)."""
        if self.for_account is None:
            return self.credentials
        return WorkAccountSource(self.credentials, self.for_account)

    def build(self, owners: IEngine.Services) -> IEngine.Services:
        values: dict[str, Any] = {}
        if owners.iam_available():
            # The owner itself, never a NATS facade: a check reads the caller's
            # CallContext in this process, which a hop would replace with "engine".
            values["iam"] = owners.iam
        if owners.identity_available():
            # The owner too: it authorizes the caller of this process's context.
            values["identity"] = owners.identity
        if owners.bus_available():
            if isinstance(owners.bus.adapter, NATSJetStreamAdapter):
                self.clients.append(owners.bus.adapter)
            bus_adapter = NATSJetStreamAdapter(self.config.nats_url)
            self.clients.append(bus_adapter)
            values["bus"] = BusService(
                bus_adapter, emit_message_events=owners.bus.emit_message_events
            )
        if owners.object_storage_available():
            values["object_storage"] = ObjectStorageService(
                self._adapter(
                    owners.object_storage, ObjectStorageSecondaryAdapterNATSClient
                )
            )
        if owners.document_available():
            values["document"] = DocumentService._for_engine(
                self._adapter(owners.document, DocumentSecondaryAdapterNATSClient)
            )
        if owners.dataset_available():
            values["dataset"] = DatasetService(
                self._adapter(owners.dataset, DatasetSecondaryAdapterNATSClient)
            )
        if owners.kv_available():
            values["kv"] = KeyValueService(
                self._adapter(owners.kv, KeyValueSecondaryAdapterNATSClient)
            )
        if owners.email_available():
            values["email"] = EmailService(
                self._adapter(owners.email, EmailSecondaryAdapterNATSClient)
            )
        if owners.activity_log_available():
            values["activity_log"] = ActivityLogService(
                self._adapter(
                    owners.activity_log, ActivityLogSecondaryAdapterNATSClient
                )
            )
        if owners.coding_environment_available():
            if isinstance(owners.coding_environment.adapter, ISandboxAdapter):
                # The owner itself when it runs sandboxes (OpenShell): its
                # in-process calls (a clone or a purpose at provision,
                # open_process, grant_secret, grant_credential,
                # use_mcp_endpoint, sandbox_policy_writer) have no NATS
                # subject, and agent_session needs them in this engine. As for
                # IAM, its checks read the caller's CallContext in this process.
                values["coding_environment"] = owners.coding_environment
            else:
                values["coding_environment"] = CodingEnvironmentService(
                    self._adapter(
                        owners.coding_environment,
                        CodingEnvironmentSecondaryAdapterNATSClient,
                    )
                )
        if owners.agent_session_available():
            # The owner itself, as IAM: it checks the caller's CallContext in
            # this process, and its runner is this engine's.
            values["agent_session"] = owners.agent_session
        if owners.work_available():
            # The owner itself too: it checks the caller's CallContext in this
            # process.
            values["work"] = owners.work
        if owners.source_control_available():
            values["source_control"] = SourceControlService(
                self._adapter(
                    owners.source_control,
                    SourceControlSecondaryAdapterNATSClient,
                    self._forge_credentials(),
                )
            )
        if owners.vector_store_available():
            values["vector_store"] = VectorStoreService(
                self._adapter(
                    owners.vector_store, VectorStoreSecondaryAdapterNATSClient
                )
            )
        if owners.events_available():
            values["events"] = EventService(
                self._adapter(owners.events, EventSecondaryAdapterNATSClient),
                bus=values.get("bus"),
            )
        if owners.secret_available():
            # In the configured order: remote adapters keep reading upstream;
            # the local ones, which this engine exposes, are read through one
            # client to its own endpoint, where the first of them stood.
            routes: list[ISecretAdapter] = []
            local_route = False
            for adapter in owners.secret.adapters:
                if isinstance(adapter, SecretSecondaryAdapterNATSClient):
                    self.clients.append(adapter)
                    routes.append(adapter)
                elif not local_route:
                    local_route = True
                    routes.append(self._client(SecretSecondaryAdapterNATSClient))
            # ``use`` (a credential of one sandbox) stays in this engine: the
            # owner checks the caller's ``secret:Use`` and reads its adapters,
            # so a user who may use a key without reading it can.
            values["secret"] = Secret(routes, use_in=owners.secret)
        if owners.triple_store_available():
            values["triple_store"] = RemoteTripleStoreService(
                self._adapter(
                    owners.triple_store, TripleStoreSecondaryAdapterNATSClient
                )
            )
        if owners.cache_available():
            self.clients.extend(
                adapter
                for _, adapter in owners.cache.adapters
                if isinstance(adapter, CacheSecondaryAdapterNATSClient)
            )
            values["cache"] = CacheService(
                adapters=[
                    (
                        tier,
                        adapter
                        if isinstance(adapter, CacheSecondaryAdapterNATSClient)
                        else self._client(
                            CacheSecondaryAdapterNATSClient,
                            subject_prefix=f"abi.svc.cache.v1.tier.{index}",
                        ),
                    )
                    for index, (tier, adapter) in enumerate(owners.cache.adapters)
                ]
            )
        if owners.notification_available():
            # A facade: modules notify as their own identity (a manifest
            # grants notification:Notify), never as the engine.
            values["notification"] = self._notification_client()
        if owners.model_registry_available():
            from naas_abi_core.services.model_registry.adapters.secondary.model_registry_client import (
                ModelRegistryNATSClient,
            )

            models = ModelRegistryNATSClient(
                owners.model_registry, self.config.nats_url, self.credentials
            )
            self.clients.append(models)
            values["model_registry"] = models
        dependencies = IEngine.Services(**values)
        if dependencies.triple_store_available():
            dependencies.triple_store.set_services(
                IEngine.Services(bus=values.get("bus"))
            )
        # Mutation audit events belong to domain owners. Bus has no RPC owner.
        for key in ("bus",):
            if key in values:
                values[key].set_services(IEngine.Services(events=values.get("events")))
        self.services = dependencies
        self.module_services = dependencies
        return dependencies

    def _secret_routes(
        self, routes: Sequence[ISecretAdapter | None]
    ) -> list[ISecretAdapter]:
        """A client engine's secret view, as ``build`` gives the serving engine's
        modules: upstream adapters keep their place; the exposed ones are read
        through one client to the serving engine, where the first of them stood."""
        view: list[ISecretAdapter] = []
        endpoint = False
        for route in routes:
            if route is not None:
                self.clients.append(route)
                view.append(route)
            elif not endpoint:
                endpoint = True
                view.append(self._client(SecretSecondaryAdapterNATSClient))
        return view

    def build_clients(
        self,
        model_registry: Any,
        *,
        cache_tiers: list[str],
        emit_message_events: bool,
        secret_routes: Sequence[ISecretAdapter | None] = (None,),
        agent_session: bool = False,
        work: bool = False,
        iam: Any = None,
        identity: Any = None,
    ) -> IEngine.Services:
        """A client engine's services: the serving engine's, through NATS.

        Every service is a NATS client: nothing opens a backend on this host or
        subscribes. They are the facades ``build`` gives a serving engine's
        modules. ``model_registry`` is this process's in-memory registry: modules
        register their models with it; lookups and inference go over NATS.
        ``secret_routes`` is the configured secret fanout in order: an upstream
        ``nats_rpc`` adapter, or None for one the serving engine exposes.
        ``agent_session``: ``services.agent_session`` is configured; the client
        then reaches the serving engine's sessions. ``work``: ``services.work`` is
        configured; the client then reaches the serving engine's work service.
        ``iam``, ``identity``: owners this process holds itself (an engine of
        role ``api``, on the store the serving engine shares), used instead of
        their NATS clients, as ``build`` hands a serving engine's modules its own.
        """
        from naas_abi_core.services.model_registry.adapters.secondary.model_registry_client import (
            ModelRegistryNATSClient,
        )

        bus_adapter = NATSJetStreamAdapter(self.config.nats_url)
        self.clients.append(bus_adapter)
        bus = BusService(bus_adapter, emit_message_events=emit_message_events)
        models = ModelRegistryNATSClient(
            model_registry, self.config.nats_url, self.credentials
        )
        self.clients.append(models)
        values: dict[str, Any] = {
            "iam": iam
            if iam is not None
            else self._client(IAMSecondaryAdapterNATSClient),
            "identity": identity
            if identity is not None
            else self._client(IdentitySecondaryAdapterNATSClient),
            "bus": bus,
            "object_storage": ObjectStorageService(
                self._client(ObjectStorageSecondaryAdapterNATSClient)
            ),
            "document": DocumentService._for_engine(
                self._client(DocumentSecondaryAdapterNATSClient)
            ),
            "dataset": DatasetService(self._client(DatasetSecondaryAdapterNATSClient)),
            "kv": KeyValueService(self._client(KeyValueSecondaryAdapterNATSClient)),
            "email": EmailService(self._client(EmailSecondaryAdapterNATSClient)),
            "activity_log": ActivityLogService(
                self._client(ActivityLogSecondaryAdapterNATSClient)
            ),
            "coding_environment": CodingEnvironmentService(
                self._client(CodingEnvironmentSecondaryAdapterNATSClient)
            ),
            "source_control": SourceControlService(
                self._client(SourceControlSecondaryAdapterNATSClient)
            ),
            "vector_store": VectorStoreService(
                self._client(VectorStoreSecondaryAdapterNATSClient)
            ),
            "events": EventService(
                self._client(EventSecondaryAdapterNATSClient), bus=bus
            ),
            "secret": Secret(self._secret_routes(secret_routes)),
            "triple_store": RemoteTripleStoreService(
                self._client(TripleStoreSecondaryAdapterNATSClient)
            ),
            "model_registry": models,
            "notification": self._notification_client(),
        }
        if agent_session:
            values["agent_session"] = self._client(
                AgentSessionSecondaryAdapterNATSClient
            )
        if work:
            from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
                WorkSecondaryAdapterNATSClient,
            )

            values["work"] = self._client(WorkSecondaryAdapterNATSClient)
        if cache_tiers:
            values["cache"] = CacheService(
                adapters=[
                    (
                        tier,
                        self._client(
                            CacheSecondaryAdapterNATSClient,
                            subject_prefix=f"abi.svc.cache.v1.tier.{index}",
                        ),
                    )
                    for index, tier in enumerate(cache_tiers)
                ]
            )
        services = IEngine.Services(**values)
        # Wired as ``build`` wires its facades: domain owners publish the events.
        services.triple_store.set_services(IEngine.Services(bus=bus))
        bus.set_services(IEngine.Services(events=services.events))
        self.services = services
        self.module_services = services
        return services

    def close(self) -> None:
        clients, self.clients = self.clients, []
        for client in reversed(clients):
            try:
                # A client whose ``close`` is a domain operation (agent sessions)
                # names its connection teardown ``close_connection``; a client
                # with no ``close`` at all (work) too.
                teardown = getattr(client, "close_connection", None) or client.close
                teardown()
            except Exception as exc:  # noqa: BLE001 - close every owned transport
                logger.warning(
                    f"Error closing domain transport {type(client).__name__}: {exc}"
                )
