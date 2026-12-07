import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration_DatasetService import (
    DatasetAdapterConfiguration,
    DatasetAdapterDuckLakeConfiguration,
    DatasetAdapterNATSConfiguration,
    DatasetServiceConfiguration,
)
from naas_abi_core.engine.nats_test_tokens import TEST_SERVICE_KEY
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterDuckLake import (
    DatasetSecondaryAdapterDuckLake,
)
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterNATSClient import (
    DatasetSecondaryAdapterNATSClient,
)
from naas_abi_core.services.dataset.DatasetPort import IDatasetPort
from naas_abi_core.services.dataset.DatasetService import DatasetService


def test_dataset_service_configuration(tmp_path):
    configuration = DatasetServiceConfiguration(
        dataset_adapter=DatasetAdapterConfiguration(
            adapter="ducklake",
            config=DatasetAdapterDuckLakeConfiguration(
                catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
                data_path=str(tmp_path / "datasets"),
            ).model_dump(),
        )
    )
    adapter = configuration.dataset_adapter.load()
    assert isinstance(adapter, IDatasetPort)
    assert isinstance(adapter, DatasetSecondaryAdapterDuckLake)
    assert adapter._data_inlining_row_limit == 1000

    service = configuration.load()
    assert isinstance(service, DatasetService)


def test_dataset_service_configuration_nats_rpc_is_lazy():
    """Loading the "nats_rpc" adapter must construct the client without any
    network I/O -- DatasetSecondaryAdapterNATSClient connects lazily on first
    use, so this must succeed with no live NATS server."""
    configuration = DatasetServiceConfiguration(
        dataset_adapter=DatasetAdapterConfiguration(
            adapter="nats_rpc",
            config=DatasetAdapterNATSConfiguration(
                nats_url="nats://127.0.0.1:4222",
                service_key=TEST_SERVICE_KEY,
            ).model_dump(),
        )
    )

    dataset_adapter = configuration.dataset_adapter.load()

    assert isinstance(dataset_adapter, IDatasetPort)
    assert isinstance(dataset_adapter, DatasetSecondaryAdapterNATSClient)


def test_dataset_configuration_rejects_ambiguous_scheme_less_s3_endpoint():
    with pytest.raises(ValueError, match="scheme or set s3_use_ssl"):
        DatasetAdapterDuckLakeConfiguration(
            catalog="postgres:postgresql://user:password@postgres:5432/ducklake",
            data_path="s3://abi/datasets/",
            s3_endpoint="minio:9000",
        )

    configuration = DatasetAdapterDuckLakeConfiguration(
        catalog="postgres:postgresql://user:password@postgres:5432/ducklake",
        data_path="s3://abi/datasets/",
        s3_endpoint="minio:9000",
        s3_use_ssl=False,
    )
    assert configuration.s3_use_ssl is False


@pytest.mark.parametrize(
    "data_path",
    (
        "gs://bucket/datasets/",
        "gcs://bucket/datasets/",
        "r2://bucket/datasets/",
        "azure://container/datasets/",
        "abfss://container/datasets/",
    ),
)
def test_dataset_configuration_rejects_unsupported_data_path_schemes(data_path):
    with pytest.raises(ValueError, match="Unsupported dataset data_path scheme"):
        DatasetAdapterDuckLakeConfiguration(data_path=data_path)


def test_dataset_defaults_do_not_overlap_object_storage_namespace():
    configuration = DatasetAdapterDuckLakeConfiguration()

    assert configuration.catalog == "sqlite:storage/datasets.sqlite"
    assert configuration.data_path == "storage/datasets/"
    assert configuration.data_inlining_row_limit == 1000


def test_dataset_inlining_configuration(tmp_path):
    with pytest.raises(ValueError):
        DatasetAdapterDuckLakeConfiguration(data_inlining_row_limit=-1)
    configuration = DatasetAdapterConfiguration(
        adapter="ducklake",
        config={
            "catalog": f"sqlite:{tmp_path / 'catalog.sqlite'}",
            "data_path": str(tmp_path / "data"),
            "data_inlining_row_limit": 2000,
        },
    )
    assert configuration.load()._data_inlining_row_limit == 2000


def test_dataset_list_cache_configuration(tmp_path):
    assert DatasetAdapterDuckLakeConfiguration().list_cache_seconds == 1.0
    with pytest.raises(ValueError):
        DatasetAdapterDuckLakeConfiguration(list_cache_seconds=-1)
    configuration = DatasetAdapterConfiguration(
        adapter="ducklake",
        config={
            "catalog": f"sqlite:{tmp_path / 'catalog.sqlite'}",
            "data_path": str(tmp_path / "data"),
            "list_cache_seconds": 0.25,
        },
    )
    assert configuration.load()._list_cache_seconds == 0.25
