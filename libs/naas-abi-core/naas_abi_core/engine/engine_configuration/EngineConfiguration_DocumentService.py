from typing import Any, Literal

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
    config_model,
)
from naas_abi_core.engine.engine_configuration.utils.PydanticModelValidator import (
    pydantic_model_validator,
)
from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
from naas_abi_core.services.document.DocumentService import DocumentService
from pydantic import BaseModel, ConfigDict, Field, model_validator


class DocumentAdapterSQLiteConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    path: str = Field(default="storage/documents.sqlite", min_length=1)
    timeout: float = Field(default=5.0, gt=0, allow_inf_nan=False)


class DocumentAdapterPostgreSQLConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    dsn: str = Field(min_length=1, repr=False)
    schema_name: str = Field(
        default="abi_document", alias="schema", pattern=r"^[a-z_][a-z0-9_]{0,62}$"
    )
    connect_timeout: int = Field(default=5, gt=0)
    statement_timeout: int = Field(default=30000, gt=0)
    pool_max_size: int = Field(default=10, ge=1)
    pool_timeout: float = Field(default=5.0, gt=0, allow_inf_nan=False)


class DocumentAdapterNATSConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    nats_url: str = "nats://127.0.0.1:4222"
    # A key of the upstream engine (abi_sk_...), exchanged for its tokens.
    service_key: str = Field(min_length=1, repr=False)
    timeout_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)


class DocumentAdapterConfiguration(GenericLoader):
    model_config = ConfigDict(extra="forbid")
    adapter: Literal["sqlite", "postgresql", "nats_rpc", "custom"]
    config: dict[str, Any] = Field(default_factory=dict, repr=False)

    @model_validator(mode="after")
    def validate_adapter(self) -> "DocumentAdapterConfiguration":
        if self.adapter == "sqlite":
            pydantic_model_validator(
                DocumentAdapterSQLiteConfiguration,
                self.config,
                "Invalid configuration for services.document.document_adapter 'sqlite' adapter",
            )
        elif self.adapter == "postgresql":
            pydantic_model_validator(
                DocumentAdapterPostgreSQLConfiguration,
                self.config,
                "Invalid configuration for services.document.document_adapter 'postgresql' adapter",
            )
        elif self.adapter == "nats_rpc":
            DocumentAdapterNATSConfiguration.model_validate(self.config)
        elif (
            not self.python_module
            or not self.module_callable
            or self.custom_config is None
        ):
            raise ValueError(
                "custom adapters require python_module, module_callable and custom_config"
            )
        return self

    def load(self) -> IDocumentAdapter:
        if self.adapter == "sqlite":
            from naas_abi_core.services.document.DocumentFactory import (
                DocumentFactory,
            )

            return DocumentFactory.DocumentAdapterSQLite(
                **DocumentAdapterSQLiteConfiguration.model_validate(
                    self.config
                ).model_dump()
            )
        if self.adapter == "postgresql":
            from naas_abi_core.services.document.DocumentFactory import (
                DocumentFactory,
            )

            return DocumentFactory.DocumentAdapterPostgreSQL(
                **DocumentAdapterPostgreSQLConfiguration.model_validate(
                    self.config
                ).model_dump(by_alias=True)
            )
        if self.adapter == "nats_rpc":
            from naas_abi_core.engine.nats_credentials import rpc_client
            from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterNATSClient import (
                DocumentSecondaryAdapterNATSClient,
            )

            return rpc_client(
                DocumentSecondaryAdapterNATSClient,
                **DocumentAdapterNATSConfiguration.model_validate(
                    self.config
                ).model_dump(),
            )
        adapter = super().load()
        if not isinstance(adapter, IDocumentAdapter):
            from naas_abi_core.services.document.DocumentPort import (
                missing_adapter_methods,
            )

            missing = ", ".join(missing_adapter_methods(adapter)) or "unknown"
            raise TypeError(
                "Custom document adapter must implement IDocumentAdapter; "
                f"missing: {missing}"
            )
        return adapter

    def local_storage(self) -> str | None:
        """Where the documents live (single-serving-engine ADR)."""
        if self.adapter == "sqlite":
            path = config_model(DocumentAdapterSQLiteConfiguration, self.config).path
            return f"SQLite at {path}"
        if self.adapter == "custom":
            return self.custom_local_storage()
        return None  # postgresql; nats_rpc is another engine's


class DocumentServiceConfiguration(BaseModel):
    document_adapter: DocumentAdapterConfiguration = Field(
        default_factory=lambda: DocumentAdapterConfiguration(adapter="sqlite")
    )
    # Seconds between two reads of the outbox by the relay, for batches that
    # other processes commit (a local batch wakes it at once).
    outbox_poll_interval: float = Field(default=1.0, gt=0, le=60, allow_inf_nan=False)

    def load(self) -> DocumentService:
        # Module proxies bind the module's full dotted name at the composition root.
        return DocumentService._for_engine(self.document_adapter.load())
