from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from naas_abi.apps.nexus.apps.api.app.services.datasets.row_counts import count_rows


class FakeDatasets:
    """Counts its queries; ``version`` is the namespace's version."""

    def __init__(self, *, delay: float = 0.0) -> None:
        self.version = 1
        self.queries: list[str] = []
        self.delay = delay
        self.fail = False

    def namespace_version(self, namespace: str) -> int:
        return self.version

    def query(self, sql: str, *, namespace: str):
        self.queries.append(sql)
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("busy")
        names = [part.split("'")[1] for part in sql.split(" UNION ALL ")]
        return SimpleNamespace(rows=[{"t": name, "n": len(name)} for name in names])


def test_counts_are_kept_until_the_namespace_changes() -> None:
    datasets = FakeDatasets()

    assert count_rows(datasets, "ns", ["ab", "abc"]) == {"ab": 2, "abc": 3}
    assert count_rows(datasets, "ns", ["ab"]) == {"ab": 2}
    assert len(datasets.queries) == 1

    datasets.version = 2
    assert count_rows(datasets, "ns", ["ab"]) == {"ab": 2}
    assert len(datasets.queries) == 2


def test_only_the_tables_not_counted_yet_are_counted() -> None:
    datasets = FakeDatasets()

    count_rows(datasets, "ns", ["ab"])
    assert count_rows(datasets, "ns", ["ab", "abcd"]) == {"ab": 2, "abcd": 4}
    assert "'ab'" not in datasets.queries[1]


def test_callers_asking_at_once_share_one_count() -> None:
    datasets = FakeDatasets(delay=0.2)
    results: list[dict[str, int] | None] = []
    threads = [
        threading.Thread(target=lambda: results.append(count_rows(datasets, "ns", ["ab"])))
        for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results == [{"ab": 2}] * 3
    assert len(datasets.queries) == 1


def test_a_failing_count_is_none_and_not_kept() -> None:
    datasets = FakeDatasets()
    datasets.fail = True
    assert count_rows(datasets, "ns", ["ab"]) is None

    datasets.fail = False
    assert count_rows(datasets, "ns", ["ab"]) == {"ab": 2}


def test_a_service_without_versions_counts_every_time() -> None:
    class NoVersion(FakeDatasets):
        def namespace_version(self, namespace: str) -> int:
            raise NotImplementedError

    datasets = NoVersion()
    count_rows(datasets, "ns", ["ab"])
    count_rows(datasets, "ns", ["ab"])
    assert len(datasets.queries) == 2
