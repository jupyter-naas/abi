"""Kernel jobs offered by service adapters (Engine.job_owners)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from naas_abi_core.engine.Engine import Engine
from naas_abi_core.services.dataset.DatasetMaintenanceJobs import (
    DATASET_JOBS_OWNER,
    DatasetMaintenanceJobs,
)


class ArchivingAdapter:
    def job_owners(self, services):
        self.received = services
        return {"naas_abi_core.event_archive": "archive owner"}


def bare_engine(
    nats, *services, dataset=None, facades=None, snapshots=None, configuration=None
) -> Engine:
    """``dataset`` is the engine's own dataset service; ``facades`` the NATS
    view handed to modules and dependencies (``Engine.services``)."""
    engine = Engine.__new__(Engine)
    engine._Engine__modules = {"some.module": "module"}  # type: ignore[attr-defined]
    engine._Engine__configuration = SimpleNamespace(  # type: ignore[attr-defined]
        nats=nats, services=configuration
    )
    engine._Engine__nats_dependencies = (  # type: ignore[attr-defined]
        None if facades is None else SimpleNamespace(module_services=facades)
    )
    engine._Engine__services = SimpleNamespace(  # type: ignore[attr-defined]
        all=list(services),
        dataset_available=lambda: dataset is not None,
        dataset=dataset,
        triple_store_snapshot_available=lambda: snapshots is not None,
        triple_store_snapshot=snapshots,
    )
    return engine


def test_service_adapters_offer_kernel_jobs_in_nats_mode():
    adapter = ArchivingAdapter()
    engine = bare_engine(object(), SimpleNamespace(adapter=adapter), None)

    assert engine.job_owners() == {
        "some.module": "module",
        "naas_abi_core.event_archive": "archive owner",
    }
    assert adapter.received is engine.services


def test_adapters_without_jobs_offer_none():
    engine = bare_engine(object(), SimpleNamespace(adapter=MagicMock()), object())

    assert engine.job_owners() == {"some.module": "module"}


def test_without_nats_no_kernel_jobs_are_hosted():
    engine = bare_engine(None, SimpleNamespace(adapter=ArchivingAdapter()))

    assert engine.job_owners() == {"some.module": "module"}


def test_dataset_maintenance_runs_on_the_engines_own_dataset_service():
    """Compaction maintains the owner's data: no NATS hop, no RPC deadline."""
    owner, facade = object(), object()
    engine = bare_engine(
        object(), dataset=owner, facades=SimpleNamespace(dataset=facade)
    )

    jobs = engine.job_owners()[DATASET_JOBS_OWNER]

    assert isinstance(jobs, DatasetMaintenanceJobs)
    assert jobs.service is owner


def test_triple_store_snapshots_run_on_the_configured_schedule():
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_TripleStoreService import (
        TripleStoreSnapshotsConfiguration,
    )
    from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotJobs import (
        SNAPSHOT_JOB,
        TRIPLE_STORE_SNAPSHOT_JOBS_OWNER,
        TripleStoreSnapshotJobs,
    )

    service = object()
    settings = TripleStoreSnapshotsConfiguration(schedule="0 0 4 * * *", retention=3)
    engine = bare_engine(
        object(),
        snapshots=service,
        configuration=SimpleNamespace(triple_store=SimpleNamespace(snapshots=settings)),
    )

    jobs = engine.job_owners()[TRIPLE_STORE_SNAPSHOT_JOBS_OWNER]

    assert isinstance(jobs, TripleStoreSnapshotJobs)
    assert jobs.service is service
    assert jobs.retention == 3
    (cron,) = next(j for j in jobs.jobs if j.name == SNAPSHOT_JOB).triggers
    assert cron.expression == "0 0 4 * * *"


def test_cross_domain_jobs_offered_by_adapters_keep_the_network_facades():
    """The event archive writes to another domain (datasets): it goes over NATS."""
    adapter = ArchivingAdapter()
    facades = SimpleNamespace(dataset=object())
    engine = bare_engine(
        object(), SimpleNamespace(adapter=adapter), dataset=object(), facades=facades
    )

    engine.job_owners()

    assert adapter.received is facades


def memory_engine(nats, checkpointer) -> Engine:
    engine = bare_engine(nats)
    engine._Engine__agent_checkpointer = checkpointer  # type: ignore[attr-defined]
    engine._Engine__services.secret_available = lambda: False  # type: ignore[attr-defined]
    return engine


def test_agent_memory_jobs_are_hosted_when_documents_back_agent_memory(tmp_path):
    from naas_abi_core.services.agent.AgentMemoryJobs import (
        AGENT_MEMORY_JOBS_OWNER,
        AgentMemoryJobs,
    )
    from naas_abi_core.services.agent.DocumentCheckpointSaver import (
        DocumentCheckpointSaver,
    )
    from naas_abi_core.services.document.DocumentFactory import DocumentFactory
    from naas_abi_core.services.document.DocumentService import DocumentService

    root = DocumentService._for_engine(
        DocumentFactory.DocumentAdapterSQLite(str(tmp_path / "documents.sqlite"))
    )
    memory = DocumentCheckpointSaver.for_engine(root)

    owners = memory_engine(object(), memory).job_owners()

    assert isinstance(owners[AGENT_MEMORY_JOBS_OWNER], AgentMemoryJobs)
    assert owners[AGENT_MEMORY_JOBS_OWNER].memory is memory
    assert AGENT_MEMORY_JOBS_OWNER not in memory_engine(None, memory).job_owners()
    root.adapter.close()


def test_no_agent_memory_jobs_without_the_document_checkpointer():
    assert memory_engine(object(), None).job_owners() == {"some.module": "module"}


def test_the_work_schedules_tick_is_hosted_where_the_engine_owns_the_work_service():
    from naas_abi_core.services.work.WorkScheduleJobs import (
        WORK_JOBS_OWNER,
        WorkScheduleJobs,
    )
    from naas_abi_core.services.work.WorkService import WorkService

    service = WorkService()
    engine = bare_engine(object(), service)

    owner = engine.job_owners()[WORK_JOBS_OWNER]
    assert isinstance(owner, WorkScheduleJobs) and owner.service is service


def test_a_client_engine_s_work_client_hosts_no_schedules_tick():
    from naas_abi_core.services.work.WorkScheduleJobs import WORK_JOBS_OWNER

    client = MagicMock()  # the NATS client of a client engine: not the service
    assert WORK_JOBS_OWNER not in bare_engine(object(), client).job_owners()
    assert WORK_JOBS_OWNER not in bare_engine(None, client).job_owners()


def test_the_agent_session_owner_hosts_its_sandbox_policy_reconcile(tmp_path):
    from naas_abi_core.services.agent_session.AgentSessionJobs import (
        AGENT_SESSION_JOBS_OWNER,
        AgentSessionJobs,
    )
    from naas_abi_core.services.agent_session.tests.support import build

    service = build(tmp_path)
    assert AGENT_SESSION_JOBS_OWNER not in bare_engine(object(), service).job_owners()
    service.sandbox_policy_reconcile_seconds = 300
    owners = bare_engine(object(), service).job_owners()
    assert isinstance(owners[AGENT_SESSION_JOBS_OWNER], AgentSessionJobs)
    assert owners[AGENT_SESSION_JOBS_OWNER].service is service
    assert AGENT_SESSION_JOBS_OWNER not in bare_engine(None, service).job_owners()
