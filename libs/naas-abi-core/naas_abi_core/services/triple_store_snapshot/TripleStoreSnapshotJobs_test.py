from types import SimpleNamespace

import pytest
from naas_abi_core.module.jobs import JobContext
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotJobs import (
    RESTORE_JOB,
    SNAPSHOT_JOB,
    InvalidRestoreRequest,
    TripleStoreSnapshotJobs,
    restore_target,
)
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotPorts import (
    RestoreResult,
    SnapshotManifest,
)

SNAP = "20261202T010000Z"
GRAPH = "https://ontology.example.org/graph/sales"


class FakeSnapshots:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def take_snapshot(self, *, progress, cancelled):
        self.calls.append(("take",))
        return SnapshotManifest(id=SNAP, status="complete", created_at="", codec="c")

    def apply_retention(self, keep):
        self.calls.append(("retention", keep))
        return ["20261101T010000Z"]

    def restore(self, snapshot_id, graph, *, progress, cancelled):
        self.calls.append(("restore", snapshot_id, graph))
        return RestoreResult(snapshot_id=snapshot_id)


def context(name: str, payload: dict) -> JobContext:
    return JobContext(
        run_id="r1", job=name, attempt=1, trigger={"kind": "manual"}, payload=payload
    )


def test_the_snapshot_job_runs_daily_by_default_and_restore_only_on_demand():
    jobs = {j.name: j for j in TripleStoreSnapshotJobs(FakeSnapshots()).jobs}  # type: ignore[arg-type]
    (cron,) = jobs[SNAPSHOT_JOB].triggers
    assert cron.expression == "0 0 1 * * *"
    assert jobs[RESTORE_JOB].triggers == ()
    # A backup keeps trying: a failing snapshot is never paused automatically.
    assert jobs[SNAPSHOT_JOB].auto_pause is False


def test_the_schedule_comes_from_config_and_can_be_off():
    scheduled = TripleStoreSnapshotJobs(
        FakeSnapshots(),  # type: ignore[arg-type]
        schedule="0 30 3 * * *",
        time_zone="Europe/Paris",
    )
    (cron,) = next(j for j in scheduled.jobs if j.name == SNAPSHOT_JOB).triggers
    assert (cron.expression, cron.time_zone) == ("0 30 3 * * *", "Europe/Paris")
    manual = TripleStoreSnapshotJobs(FakeSnapshots(), schedule=None)  # type: ignore[arg-type]
    assert next(j for j in manual.jobs if j.name == SNAPSHOT_JOB).triggers == ()


def test_a_snapshot_run_applies_retention():
    snapshots = FakeSnapshots()
    jobs = TripleStoreSnapshotJobs(snapshots, retention=3)  # type: ignore[arg-type]
    result = jobs.snapshot(context(SNAPSHOT_JOB, {}))
    assert snapshots.calls == [("take",), ("retention", 3)]
    assert result["snapshot_id"] == SNAP
    assert result["deleted"] == ["20261101T010000Z"]


def test_a_restore_run_restores_one_graph_or_all():
    snapshots = FakeSnapshots()
    jobs = TripleStoreSnapshotJobs(snapshots)  # type: ignore[arg-type]
    jobs.restore(
        context(RESTORE_JOB, {"snapshot_id": SNAP, "graph": GRAPH, "confirm": SNAP})
    )
    jobs.restore(
        context(RESTORE_JOB, {"snapshot_id": SNAP, "all": True, "confirm": SNAP})
    )
    assert snapshots.calls == [("restore", SNAP, GRAPH), ("restore", SNAP, None)]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"snapshot_id": SNAP, "graph": GRAPH},
        {"snapshot_id": SNAP, "graph": GRAPH, "confirm": "yes"},
        {"snapshot_id": SNAP, "confirm": SNAP},
        {"snapshot_id": SNAP, "graph": GRAPH, "all": True, "confirm": SNAP},
        {"snapshot_id": SNAP, "all": "true", "confirm": SNAP},
    ],
)
def test_a_restore_payload_names_one_target_and_confirms_the_snapshot(payload):
    with pytest.raises(InvalidRestoreRequest):
        restore_target(payload)


def test_the_engine_hosts_the_jobs_when_it_has_a_snapshot_service():
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_TripleStoreService import (
        TripleStoreSnapshotsConfiguration,
    )

    config = TripleStoreSnapshotsConfiguration()
    assert (config.enabled, config.schedule, config.retention) == (
        True,
        "0 0 1 * * *",
        7,
    )
    with pytest.raises(ValueError):
        TripleStoreSnapshotsConfiguration(schedule="0 1 * * *")
    with pytest.raises(ValueError):
        TripleStoreSnapshotsConfiguration(prefix="../elsewhere")
    assert TripleStoreSnapshotsConfiguration(schedule="").schedule is None
    service = config.load(SimpleNamespace(), SimpleNamespace())
    assert service.prefix == "triple_store/snapshots"
    assert service.batch_size == 10_000
