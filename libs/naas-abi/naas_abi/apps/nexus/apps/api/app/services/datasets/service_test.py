from __future__ import annotations

from datetime import timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.datasets.datasets__schema import (
    DatasetQueryError,
    DatasetServiceUnavailableError,
    InvalidDatasetIdentifierError,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
from naas_abi_core.services.dataset.DatasetFactory import DatasetFactory
from naas_abi_core.services.dataset.DatasetPort import (
    ColumnSpec,
    DatasetNotFoundError,
    DatasetSpec,
)


def _service(tmp_path) -> DatasetsService:
    warehouse = DatasetFactory.DatasetServiceDuckLake(
        f"sqlite:{tmp_path / 'datasets.sqlite'}", str(tmp_path / "warehouse")
    )
    warehouse.create(
        DatasetSpec(
            name="hours",
            namespace="clockify",
            columns=(
                ColumnSpec(name="person", type="string"),
                ColumnSpec(name="hours", type="double"),
            ),
        )
    )
    warehouse.write(
        "hours",
        [{"person": "maxime", "hours": 2.5}, {"person": "jeremy", "hours": 1.0}],
        namespace="clockify",
    )
    return DatasetsService(warehouse)


def test_list_and_describe(tmp_path) -> None:
    service = _service(tmp_path)
    listed = service.list()
    assert len(listed) == 1
    assert listed[0].namespace == "clockify"
    assert listed[0].name == "hours"
    info = service.describe("hours", namespace="clockify")
    assert [col.name for col in info.columns] == ["person", "hours"]


def test_list_filters_namespace(tmp_path) -> None:
    service = _service(tmp_path)
    assert service.list(namespace="clockify")[0].name == "hours"
    assert service.list(namespace="github") == []


def test_preview_and_query(tmp_path) -> None:
    service = _service(tmp_path)
    preview = service.preview("hours", namespace="clockify", limit=10)
    assert preview.columns == ["person", "hours"]
    assert len(preview.rows) == 2
    result = service.query(
        "SELECT SUM(hours) AS total FROM hours",
        namespace="clockify",
        limit=10,
    )
    assert result.rows[0]["total"] == 3.5
    assert result.truncated is False


def test_query_rejects_write(tmp_path) -> None:
    service = _service(tmp_path)
    with pytest.raises(DatasetQueryError):
        service.query("DELETE FROM hours", namespace="clockify")


def test_query_caps_rows(tmp_path) -> None:
    service = _service(tmp_path)
    result = service.query("SELECT * FROM hours", namespace="clockify", limit=1)
    assert len(result.rows) == 1
    assert result.truncated is True
    assert result.limit == 1


def test_unavailable_and_bad_identifier(tmp_path) -> None:
    service = DatasetsService(None)
    with pytest.raises(DatasetServiceUnavailableError):
        service.list()
    empty = DatasetsService(
        DatasetFactory.DatasetServiceDuckLake(
            f"sqlite:{tmp_path / 'empty.sqlite'}", str(tmp_path / "empty")
        )
    )
    with pytest.raises(InvalidDatasetIdentifierError):
        empty.describe("bad-name", namespace="clockify")


def test_describe_missing(tmp_path) -> None:
    service = _service(tmp_path)
    with pytest.raises(DatasetNotFoundError):
        service.describe("missing", namespace="clockify")


def test_list_and_describe_carry_the_last_change_and_the_size(tmp_path) -> None:
    service = _service(tmp_path)
    (bare,) = service.list()
    # The list reads no stats: the route adds them once it holds the caller's tables.
    assert bare.updated_at is None and bare.size_bytes is None
    (listed,) = service.with_stats([bare])
    described = service.describe("hours", namespace="clockify")
    (last,) = service.history("hours", namespace="clockify")[-1:]

    for info in (listed, described):
        assert info.updated_at == last.created_at
        assert info.updated_at.utcoffset() == timedelta(0)
        # Two rows are inlined in the catalog, in no file yet.
        assert info.size_bytes == 0


class _NoStats:
    """A dataset service whose backend has no stats, or whose stats fail."""

    def __init__(self, inner, error: Exception) -> None:
        self._inner = inner
        self._error = error

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def stats(self, *, namespace=None):
        raise self._error


@pytest.mark.parametrize("error", [NotImplementedError(), RuntimeError("down")])
def test_a_backend_without_stats_leaves_them_null(tmp_path, error) -> None:
    warehouse = _service(tmp_path)._dataset
    service = DatasetsService(_NoStats(warehouse, error))  # type: ignore[arg-type]

    (listed,) = service.with_stats(service.list())
    described = service.describe("hours", namespace="clockify")

    for info in (listed, described):
        assert (info.name, info.updated_at, info.size_bytes) == ("hours", None, None)


def test_history_is_oldest_first_and_each_snapshot_time_travels(tmp_path) -> None:
    service = _service(tmp_path)
    service._dataset.write("hours", [{"person": "ann", "hours": 4.0}], namespace="clockify")

    history = service.history("hours", namespace="clockify")

    ids = [item.snapshot_id for item in history]
    assert ids == sorted(ids) and len(ids) == 3  # create, write, write
    before = service.preview("hours", namespace="clockify", snapshot_id=ids[1])
    now = service.preview("hours", namespace="clockify")
    assert (len(before.rows), len(now.rows)) == (2, 3)
    queried = service.query(
        "SELECT count(*) AS n FROM hours", namespace="clockify", snapshot_id=ids[0]
    )
    assert queried.rows == [{"n": 0}]
    with pytest.raises(DatasetNotFoundError):
        service.history("missing", namespace="clockify")
