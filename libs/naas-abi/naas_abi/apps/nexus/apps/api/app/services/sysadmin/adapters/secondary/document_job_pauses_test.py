"""Paused schedules written where job hosts read them."""

import asyncio

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.document_job_pauses import (  # noqa: E501
    DocumentJobPauses,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentPort import CollectionSpec
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_sdk.jobs import job_pauses_collection

PROJECT = "zen"


def test_a_pause_is_a_document_of_the_module_and_a_resume_removes_it(tmp_path):
    root = DocumentService._for_engine(DocumentSecondaryAdapterSQLite(str(tmp_path / "d.sqlite")))
    store = DocumentJobPauses(lambda: root, PROJECT)

    assert asyncio.run(store.paused("acme.jobs")) == {}
    asyncio.run(store.set_paused("acme.jobs", "nightly", True, by="u1"))
    found = asyncio.run(store.paused("acme.jobs"))
    assert set(found) == {"nightly"}
    assert found["nightly"].by == "u1" and not found["nightly"].automatic
    written = root.for_namespace("acme.jobs").get(job_pauses_collection(PROJECT), "nightly")
    assert written.data["paused"] is True and written.data["by"] == "u1"
    assert asyncio.run(store.paused("acme.other")) == {}

    asyncio.run(store.set_paused("acme.jobs", "nightly", False, by="u1"))
    assert asyncio.run(store.paused("acme.jobs")) == {}
    # Resuming what is not paused changes nothing.
    asyncio.run(store.set_paused("acme.jobs", "nightly", False, by="u1"))


def test_a_pause_its_host_wrote_says_why(tmp_path):
    root = DocumentService._for_engine(DocumentSecondaryAdapterSQLite(str(tmp_path / "d.sqlite")))
    store = DocumentJobPauses(lambda: root, PROJECT)
    view = root.for_namespace("acme.jobs")
    view.ensure_collection(CollectionSpec(name=job_pauses_collection(PROJECT)))
    view.put(
        job_pauses_collection(PROJECT),
        "summarize",
        {
            "paused": True,
            "by": "auto",
            "at": "2026-12-11T10:00:00+00:00",
            "reason": "RuntimeError: 402 Payment Required",
            "failures": 5,
            "since": "2026-12-11T09:00:00+00:00",
            "run_id": "summarize:42",
        },
    )

    pause = asyncio.run(store.paused("acme.jobs"))["summarize"]

    assert pause.automatic and pause.failures == 5
    assert pause.reason == "RuntimeError: 402 Payment Required"
    assert pause.since == "2026-12-11T09:00:00+00:00" and pause.probe_at is None
    # Resume deletes it, as any pause.
    asyncio.run(store.set_paused("acme.jobs", "summarize", False, by="u1"))
    assert asyncio.run(store.paused("acme.jobs")) == {}
