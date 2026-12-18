"""Paused schedules written where job hosts read them."""

import asyncio

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.document_job_pauses import (  # noqa: E501
    DocumentJobPauses,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_sdk.jobs import job_pauses_collection

PROJECT = "zen"


def test_a_pause_is_a_document_of_the_module_and_a_resume_removes_it(tmp_path):
    root = DocumentService._for_engine(DocumentSecondaryAdapterSQLite(str(tmp_path / "d.sqlite")))
    store = DocumentJobPauses(lambda: root, PROJECT)

    assert asyncio.run(store.paused("acme.jobs")) == set()
    asyncio.run(store.set_paused("acme.jobs", "nightly", True, by="u1"))
    assert asyncio.run(store.paused("acme.jobs")) == {"nightly"}
    written = root.for_namespace("acme.jobs").get(job_pauses_collection(PROJECT), "nightly")
    assert written.data["paused"] is True and written.data["by"] == "u1"
    assert asyncio.run(store.paused("acme.other")) == set()

    asyncio.run(store.set_paused("acme.jobs", "nightly", False, by="u1"))
    assert asyncio.run(store.paused("acme.jobs")) == set()
    # Resuming what is not paused changes nothing.
    asyncio.run(store.set_paused("acme.jobs", "nightly", False, by="u1"))
