from typing import Any, Literal, Self

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
    config_model,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration_KeyValueService import (
    KeyValueServiceConfiguration,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration_ObjectStorageService import (
    ObjectStorageServiceConfiguration,
)
from naas_abi_core.engine.engine_configuration.utils.PydanticModelValidator import (
    pydantic_model_validator,
)
from naas_abi_core.engine.nats_credentials import rpc_client
from naas_abi_core.services.triple_store.TripleStorePorts import ITripleStorePort
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from pydantic import BaseModel, ConfigDict, Field, model_validator

# Only import for type checking, not at runtime


class OxigraphAdapterConfiguration(BaseModel):
    """Oxigraph adapter configuration.

    triple_store_adapter:
      adapter: "oxigraph"
      config:
        oxigraph_url: "http://localhost:7878"
        timeout: 60
    """

    model_config = ConfigDict(extra="forbid")

    oxigraph_url: str = "http://localhost:7878"
    timeout: int = 60


class ApacheJenaTDB2AdapterConfiguration(BaseModel):
    """Apache Jena Fuseki (TDB2) adapter configuration.

    triple_store_adapter:
      adapter: "apache_jena_tdb2"
      config:
        jena_tdb2_url: "http://localhost:3030/ds"
        timeout: 60
        # Optional: promote the intra-process threading.Lock to a distributed
        # write lock so concurrent writers across different processes/instances
        # are serialised via the key-value store.
        key_value_service:
          kv_adapter:
            adapter: "redis"
            config:
              redis_url: "redis://localhost:6379"
    """

    model_config = ConfigDict(extra="forbid")

    jena_tdb2_url: str = "http://localhost:3030/ds"
    timeout: int = 60
    key_value_service: KeyValueServiceConfiguration | None = None


class AWSNeptuneAdapterConfiguration(BaseModel):
    """AWS Neptune adapter configuration.

    triple_store_adapter:
      adapter: "aws_neptune"
      config:
        aws_region_name: "{{ secret.AWS_REGION }}"
        aws_access_key_id: "{{ secret.AWS_ACCESS_KEY_ID }}"
        aws_secret_access_key: "{{ secret.AWS_SECRET_ACCESS_KEY }}"
        db_instance_identifier: "{{ secret.AWS_NEPTUNE_DB_INSTANCE_IDENTIFIER }}"
    """

    model_config = ConfigDict(extra="forbid")

    aws_region_name: str
    aws_access_key_id: str
    aws_secret_access_key: str
    db_instance_identifier: str


class AWSNeptuneSSHTunnelAdapterConfiguration(AWSNeptuneAdapterConfiguration):
    """AWS Neptune SSH tunnel adapter configuration.

    triple_store_adapter:
      adapter: "aws_neptune_sshtunnel"
      config:
        aws_region_name: "{{ secret.AWS_REGION }}"
        aws_access_key_id: "{{ secret.AWS_ACCESS_KEY_ID }}"
        aws_secret_access_key: "{{ secret.AWS_SECRET_ACCESS_KEY }}"
        db_instance_identifier: "{{ secret.AWS_NEPTUNE_DB_INSTANCE_IDENTIFIER }}"
        bastion_host: "{{ secret.AWS_BASTION_HOST }}"
        bastion_port: "{{ secret.AWS_BASTION_PORT }}"
        bastion_user: "{{ secret.AWS_BASTION_USER }}"
        bastion_private_key: "{{ secret.AWS_BASTION_PRIVATE_KEY }}"
    """

    model_config = ConfigDict(extra="forbid")

    bastion_host: str
    bastion_port: int
    bastion_user: str
    bastion_private_key: str


class TripleStoreAdapterFilesystemConfiguration(BaseModel):
    """Filesystem adapter configuration.

    triple_store_adapter:
      adapter: "fs"
      config:
        store_path: "storage/triplestore"
        triples_path: "triples"
    """

    model_config = ConfigDict(extra="forbid")

    store_path: str
    triples_path: str = "triples"


class TripleStoreAdapterOxigraphEmbeddedConfiguration(BaseModel):
    """Embedded Oxigraph adapter configuration.

    triple_store_adapter:
      adapter: "oxigraph_embedded"
      config:
        store_path: "storage/triplestore/oxigraph"
        graph_base_iri: "http://ontology.naas.ai/graph/default"
    """

    model_config = ConfigDict(extra="forbid")

    store_path: str
    graph_base_iri: str = "http://ontology.naas.ai/graph/default"


class TripleStoreAdapterObjectStorageConfiguration(BaseModel):
    """Object storage adapter configuration.

    triple_store_adapter:
      adapter: "object_storage"
      config:
        object_storage_service: *object_storage_service
        triples_prefix: "triples"
    """

    model_config = ConfigDict(extra="forbid")

    object_storage_service: ObjectStorageServiceConfiguration
    triples_prefix: str = "triples"


class TripleStoreAdapterNATSConfiguration(BaseModel):
    """Triple store adapter NATS RPC client configuration.

    Talks to a remote ``TripleStorePrimaryAdapterNATS`` over NATS
    request/reply -- see naas_abi_core/proto/triple_store/v1/triple_store.proto.

    triple_store_adapter:
      adapter: "nats_rpc"
      config:
        nats_url: "nats://127.0.0.1:4222"
        service_key: "{{ secret.ABI_UPSTREAM_SERVICE_KEY }}"
    """

    model_config = ConfigDict(extra="forbid")

    nats_url: str = "nats://127.0.0.1:4222"
    # A key of the upstream engine (abi_sk_...), exchanged for its tokens.
    service_key: str = Field(repr=False)


class TripleStoreAdapterConfiguration(GenericLoader):
    adapter: Literal[
        "oxigraph",
        "apache_jena_tdb2",
        "aws_neptune_sshtunnel",
        "aws_neptune",
        "fs",
        "oxigraph_embedded",
        "object_storage",
        "nats_rpc",
        "custom",
    ]
    config: (
        OxigraphAdapterConfiguration
        | ApacheJenaTDB2AdapterConfiguration
        | AWSNeptuneAdapterConfiguration
        | AWSNeptuneSSHTunnelAdapterConfiguration
        | TripleStoreAdapterFilesystemConfiguration
        | TripleStoreAdapterOxigraphEmbeddedConfiguration
        | TripleStoreAdapterObjectStorageConfiguration
        | TripleStoreAdapterNATSConfiguration
        | dict
        | None
    ) = None

    @model_validator(mode="after")
    def validate_adapter(self) -> Self:
        config_value = self.config
        payload: dict[str, Any] | None
        if isinstance(config_value, BaseModel):
            payload = config_value.model_dump()
        elif isinstance(config_value, dict):
            payload = config_value
        else:
            payload = None

        def _payload_for(model: type[BaseModel]) -> dict | None:
            if payload is None:
                return None
            if not isinstance(payload, dict):
                return payload
            allowed_fields = set(model.model_fields.keys())
            return {
                key: value for key, value in payload.items() if key in allowed_fields
            }

        if self.adapter != "custom":
            assert payload is not None, "config is required if adapter is not custom"

        if self.adapter == "fs":
            self.config = TripleStoreAdapterFilesystemConfiguration.model_validate(
                _payload_for(TripleStoreAdapterFilesystemConfiguration)
            )
            pydantic_model_validator(
                TripleStoreAdapterFilesystemConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'fs' adapter",
            )
        if self.adapter == "object_storage":
            self.config = TripleStoreAdapterObjectStorageConfiguration.model_validate(
                _payload_for(TripleStoreAdapterObjectStorageConfiguration)
            )
            pydantic_model_validator(
                TripleStoreAdapterObjectStorageConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'object_storage' adapter",
            )
        if self.adapter == "oxigraph_embedded":
            self.config = (
                TripleStoreAdapterOxigraphEmbeddedConfiguration.model_validate(
                    _payload_for(TripleStoreAdapterOxigraphEmbeddedConfiguration)
                )
            )
            pydantic_model_validator(
                TripleStoreAdapterOxigraphEmbeddedConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'oxigraph_embedded' adapter",
            )
        if self.adapter == "oxigraph":
            self.config = OxigraphAdapterConfiguration.model_validate(
                _payload_for(OxigraphAdapterConfiguration)
            )
            pydantic_model_validator(
                OxigraphAdapterConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'oxigraph' adapter",
            )
        if self.adapter == "apache_jena_tdb2":
            self.config = ApacheJenaTDB2AdapterConfiguration.model_validate(
                _payload_for(ApacheJenaTDB2AdapterConfiguration)
            )
            pydantic_model_validator(
                ApacheJenaTDB2AdapterConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'apache_jena_tdb2' adapter",
            )
        if self.adapter == "aws_neptune":
            self.config = AWSNeptuneAdapterConfiguration.model_validate(
                _payload_for(AWSNeptuneAdapterConfiguration)
            )
            pydantic_model_validator(
                AWSNeptuneAdapterConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'aws_neptune' adapter",
            )
        if self.adapter == "aws_neptune_sshtunnel":
            self.config = AWSNeptuneSSHTunnelAdapterConfiguration.model_validate(
                _payload_for(AWSNeptuneSSHTunnelAdapterConfiguration)
            )
            pydantic_model_validator(
                AWSNeptuneSSHTunnelAdapterConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'aws_neptune_sshtunnel' adapter",
            )
        if self.adapter == "nats_rpc":
            self.config = TripleStoreAdapterNATSConfiguration.model_validate(
                _payload_for(TripleStoreAdapterNATSConfiguration)
            )
            pydantic_model_validator(
                TripleStoreAdapterNATSConfiguration,
                self.config,
                "Invalid configuration for services.triple_store.triple_store_adapter 'nats_rpc' adapter",
            )

        return self

    def load(self) -> ITripleStorePort:
        if self.adapter != "custom":
            assert self.config is not None, "config is required"

            arguments = (
                self.config.model_dump()
                if not isinstance(self.config, dict)
                else self.config
            )

            # Lazy import: only import the adapter that's actually configured
            if self.adapter == "oxigraph":
                from naas_abi_core.services.triple_store.adaptors.secondary.Oxigraph import (
                    Oxigraph,
                )

                OxigraphAdapterConfiguration.model_validate(arguments)

                return Oxigraph(**arguments)
            elif self.adapter == "apache_jena_tdb2":
                from naas_abi_core.services.triple_store.adaptors.secondary.ApacheJenaTDB2 import (
                    ApacheJenaTDB2,
                )

                assert isinstance(self.config, ApacheJenaTDB2AdapterConfiguration)

                kv_service = (
                    self.config.key_value_service.load()
                    if self.config.key_value_service is not None
                    else None
                )

                return ApacheJenaTDB2(
                    jena_tdb2_url=self.config.jena_tdb2_url,
                    timeout=self.config.timeout,
                    key_value_service=kv_service,
                )
            elif self.adapter == "aws_neptune":
                from naas_abi_core.services.triple_store.adaptors.secondary.AWSNeptune import (
                    AWSNeptune,
                )

                AWSNeptuneAdapterConfiguration.model_validate(arguments)

                return AWSNeptune(**arguments)
            elif self.adapter == "aws_neptune_sshtunnel":
                from naas_abi_core.services.triple_store.adaptors.secondary.AWSNeptune import (
                    AWSNeptuneSSHTunnel,
                )

                AWSNeptuneSSHTunnelAdapterConfiguration.model_validate(arguments)

                return AWSNeptuneSSHTunnel(**arguments)
            elif self.adapter == "fs":
                from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__Filesystem import (
                    TripleStoreService__SecondaryAdaptor__Filesystem,
                )

                TripleStoreAdapterFilesystemConfiguration.model_validate(arguments)

                return TripleStoreService__SecondaryAdaptor__Filesystem(**arguments)
            elif self.adapter == "oxigraph_embedded":
                from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (
                    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded,
                )

                TripleStoreAdapterOxigraphEmbeddedConfiguration.model_validate(
                    arguments
                )

                return TripleStoreService__SecondaryAdaptor__OxigraphEmbedded(
                    **arguments
                )
            elif self.adapter == "object_storage":
                from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__ObjectStorage import (
                    TripleStoreService__SecondaryAdaptor__ObjectStorage,
                )

                return TripleStoreService__SecondaryAdaptor__ObjectStorage(**arguments)
            elif self.adapter == "nats_rpc":
                from naas_abi_core.services.triple_store.adapters.secondary.TripleStoreSecondaryAdapterNATSClient import (
                    TripleStoreSecondaryAdapterNATSClient,
                )

                TripleStoreAdapterNATSConfiguration.model_validate(arguments)

                return rpc_client(TripleStoreSecondaryAdapterNATSClient, **arguments)
            else:
                raise ValueError(f"Adapter {self.adapter} not supported")
        else:
            return super().load()

    def local_storage(self) -> str | None:
        """Where the triples live (single-serving-engine ADR)."""
        if self.adapter == "fs":
            files = config_model(TripleStoreAdapterFilesystemConfiguration, self.config)
            return f"files under {files.store_path}"
        if self.adapter == "oxigraph_embedded":
            embedded = config_model(
                TripleStoreAdapterOxigraphEmbeddedConfiguration, self.config
            )
            return f"embedded Oxigraph at {embedded.store_path}"
        if self.adapter == "object_storage":
            storage = config_model(
                TripleStoreAdapterObjectStorageConfiguration, self.config
            ).object_storage_service.object_storage_adapter.local_storage()
            return f"object storage: {storage}" if storage else None
        if self.adapter == "custom":
            return self.custom_local_storage()
        return None  # oxigraph, apache_jena_tdb2, aws_neptune*; nats_rpc is another engine's


class TripleStoreSnapshotsConfiguration(BaseModel):
    """Snapshots of the triple store to object storage (ADR 20261202).

    Every named graph, system graphs included, is written as gzip N-Quads under
    ``<prefix>/<UTC timestamp>/`` of the engine's object storage, with a
    ``manifest.json`` (IRI, triple count, sha256 and size of each graph). The
    Orchestrations job ``naas_abi_core.triple_store_snapshots/triple_store_snapshot``
    takes one on ``schedule`` (6-field cron, seconds first; ``null`` for manual
    runs only), then keeps the ``retention`` newest complete snapshots. Platform
    admins take one now and restore from Platform Settings › Knowledge graph.

    services:
      triple_store:
        triple_store_adapter: ...
        snapshots:
          enabled: true
          schedule: "0 0 1 * * *"     # daily at 01:00
          time_zone: "UTC"
          retention: 7                # snapshots kept
          prefix: "triple_store/snapshots"
          batch_size: 10000           # triples per insert when restoring
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    schedule: str | None = "0 0 1 * * *"
    time_zone: str = "UTC"
    retention: int = Field(default=7, ge=1, le=1000)
    prefix: str = Field(
        default="triple_store/snapshots", pattern=r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$"
    )
    batch_size: int = Field(default=10_000, ge=1, le=100_000)

    @model_validator(mode="after")
    def validate_schedule(self) -> Self:
        if self.schedule is not None and not self.schedule.strip():
            self.schedule = None
        if self.schedule is not None:
            expression = self.schedule.strip()
            if not expression.startswith("@") and len(expression.split()) != 6:
                raise ValueError(
                    "services.triple_store.snapshots.schedule needs 6 cron fields "
                    "(seconds first), e.g. '0 0 1 * * *'"
                )
        return self

    def load(self, triple_store: Any, object_storage: Any) -> Any:
        """The snapshot service over the engine's triple store and object storage."""
        from naas_abi_core.services.triple_store_snapshot.adapters.secondary.SnapshotCodecNQuadsGzip import (
            SnapshotCodecNQuadsGzip,
        )
        from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotService import (
            TripleStoreSnapshotService,
        )

        return TripleStoreSnapshotService(
            triple_store,
            object_storage,
            SnapshotCodecNQuadsGzip(),
            prefix=self.prefix,
            batch_size=self.batch_size,
        )


class TripleStoreServiceConfiguration(BaseModel):
    triple_store_adapter: TripleStoreAdapterConfiguration
    snapshots: TripleStoreSnapshotsConfiguration = Field(
        default_factory=TripleStoreSnapshotsConfiguration
    )

    def load(self) -> TripleStoreService:
        return TripleStoreService(triple_store_adapter=self.triple_store_adapter.load())
