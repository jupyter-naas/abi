from typing import Literal

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
    config_model,
)
from naas_abi_core.engine.engine_configuration.utils.PydanticModelValidator import (
    pydantic_model_validator,
)
from naas_abi_core.engine.nats_credentials import rpc_client
from naas_abi_core.services.dataset.DatasetPort import IDatasetPort
from naas_abi_core.services.dataset.DatasetService import DatasetService
from pydantic import BaseModel, ConfigDict, Field, model_validator


class DatasetAdapterDuckLakeConfiguration(BaseModel):
    """DuckLake dataset adapter: versioned tables backed by a shared catalog.

    dataset_adapter:
      adapter: "ducklake"
      config:
        catalog: "sqlite:storage/datasets.sqlite"
        data_path: "storage/datasets/"

    ``data_path`` may be an S3-compatible object store URI, in which case the table
    data lives outside the object-storage service namespace and container disk.
    S3-compatible stores such as MinIO need the endpoint and credentials given
    here: DuckDB has no way to guess them, and a write with none of them set
    fails with HTTP 403 (or, for a batch small enough to be inlined in the
    catalog, silently never reaches the store):

    Include ``http://`` or ``https://`` in the endpoint so TLS is inferred. A
    scheme-less endpoint must set ``s3_use_ssl`` explicitly.

    dataset_adapter:
      adapter: "ducklake"
      config:
        catalog: "postgres:postgresql://user:password@postgres:5432/ducklake"
        data_path: "s3://abi/abi/datasets/"
        s3_endpoint: "http://minio:9000"
        s3_access_key_id: "{{ secret.MINIO_ROOT_USER }}"
        s3_secret_access_key: "{{ secret.MINIO_ROOT_PASSWORD }}"
    """

    model_config = ConfigDict(extra="forbid")

    catalog: str = "sqlite:storage/datasets.sqlite"
    data_path: str = "storage/datasets/"
    data_inlining_row_limit: int = Field(default=1000, ge=0)
    max_retries: int = Field(default=10, ge=0)
    # DuckLake's own retries of a commit that raced an unrelated one.
    commit_retries: int = Field(default=10, ge=0)
    # Compaction rewrites a file once this share of its rows is deleted (0: any).
    compaction_delete_threshold: float = Field(default=0.0, ge=0, le=1)
    # Days of snapshot history the nightly dataset_cleanup job keeps (time
    # travel reaches that far back); older snapshots expire and the files only
    # they used are deleted. Unset: snapshots never expire. Files no snapshot
    # uses (replaced by compaction) are deleted either way.
    snapshot_retention_days: float | None = Field(default=None, ge=0)
    retry_base_delay_seconds: float = Field(default=0.05, ge=0)
    retry_max_delay_seconds: float = Field(default=1.0, ge=0)
    # How old the dataset list may be: the engine reads the lake's current
    # snapshot again at most this often (0: on every list), and at once after
    # a write through it. Another process's commit shows within this bound.
    list_cache_seconds: float = Field(default=1.0, ge=0)
    s3_endpoint: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = ""
    s3_url_style: str = ""
    s3_use_ssl: bool | None = None

    @model_validator(mode="after")
    def validate_s3_endpoint_transport(self) -> "DatasetAdapterDuckLakeConfiguration":
        data_path = self.data_path.strip().lower()
        if "://" in data_path and not data_path.startswith(("s3://", "s3a://")):
            scheme = data_path.split("://", 1)[0]
            raise ValueError(
                f"Unsupported dataset data_path scheme {scheme!r}; "
                "supported object-store schemes are s3:// and s3a://"
            )
        endpoint = self.s3_endpoint.strip().lower()
        has_http_scheme = endpoint.startswith(("http://", "https://"))
        if "://" in endpoint and not has_http_scheme:
            raise ValueError("s3_endpoint scheme must be http:// or https://")
        if endpoint and not has_http_scheme and self.s3_use_ssl is None:
            raise ValueError(
                "s3_endpoint must include an http:// or https:// scheme or set "
                "s3_use_ssl explicitly"
            )
        return self


class DatasetAdapterNATSConfiguration(BaseModel):
    """Dataset adapter NATS RPC client configuration.

    Talks to a remote ``DatasetPrimaryAdapterNATS`` over NATS request/reply --
    see naas_abi_core/proto/dataset/v1/dataset.proto.

    dataset_adapter:
      adapter: "nats_rpc"
      config:
        nats_url: "nats://127.0.0.1:4222"
        service_key: "{{ secret.ABI_UPSTREAM_SERVICE_KEY }}"
    """

    model_config = ConfigDict(extra="forbid")

    nats_url: str = "nats://127.0.0.1:4222"
    # A key of the upstream engine (abi_sk_...), exchanged for its tokens.
    service_key: str = Field(repr=False)


class DatasetAdapterConfiguration(GenericLoader):
    adapter: Literal["ducklake", "nats_rpc", "custom"]
    config: dict | None = None

    @model_validator(mode="after")
    def validate_adapter(self) -> "DatasetAdapterConfiguration":
        if self.adapter != "custom":
            assert self.config is not None, (
                "config is required if adapter is not custom"
            )

        if self.adapter == "ducklake":
            pydantic_model_validator(
                DatasetAdapterDuckLakeConfiguration,
                self.config,
                "Invalid configuration for services.dataset.dataset_adapter 'ducklake' adapter",
            )
        if self.adapter == "nats_rpc":
            pydantic_model_validator(
                DatasetAdapterNATSConfiguration,
                self.config,
                "Invalid configuration for services.dataset.dataset_adapter 'nats_rpc' adapter",
            )

        return self

    def load(self) -> IDatasetPort:
        if self.adapter != "custom":
            assert self.config is not None, (
                "config is required if adapter is not custom"
            )
            if self.adapter == "ducklake":
                from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterDuckLake import (
                    DatasetSecondaryAdapterDuckLake,
                )

                return DatasetSecondaryAdapterDuckLake(**self.config)
            elif self.adapter == "nats_rpc":
                from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterNATSClient import (
                    DatasetSecondaryAdapterNATSClient,
                )

                return rpc_client(DatasetSecondaryAdapterNATSClient, **self.config)
            raise ValueError(f"Unknown adapter: {self.adapter}")
        return super().load()

    def local_storage(self) -> str | None:
        """Where the catalog and table data live (single-serving-engine ADR)."""
        if self.adapter == "custom":
            return self.custom_local_storage()
        if self.adapter != "ducklake":
            return None  # nats_rpc is another engine's
        ducklake = config_model(DatasetAdapterDuckLakeConfiguration, self.config)
        reasons = []
        if not ducklake.catalog.startswith(("postgres:", "mysql:")):
            reasons.append(f"DuckLake catalog {ducklake.catalog}")
        if not ducklake.data_path.lower().startswith(("s3://", "s3a://")):
            reasons.append(f"DuckLake data under {ducklake.data_path}")
        return "; ".join(reasons) or None


class DatasetServiceConfiguration(BaseModel):
    dataset_adapter: DatasetAdapterConfiguration

    def load(self) -> DatasetService:
        return DatasetService(adapter=self.dataset_adapter.load())
