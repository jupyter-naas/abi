"""Paused schedules written where job hosts read them."""

import asyncio
from dataclasses import replace

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.document_job_pauses import (  # noqa: E501
    DocumentJobPauses,
)
from naas_abi_core.engine.call_context import current_call_context, use_call_context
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


WORKSPACE = "abi:nexus:organization/org-1/nexus:workspace/ws-1"


class _Seen:
    """A document root that records the call container of each call it serves."""

    def __init__(self, root):
        self.root = root
        self.containers = []

    def for_namespace(self, namespace):
        self.containers.append(current_call_context().container)
        return self.root.for_namespace(namespace)


def test_pauses_are_read_and_written_at_the_platform_whatever_the_workspace_open(tmp_path):
    # A module's namespace is the platform's: made from the request's workspace,
    # creating the pauses collection is refused (container_mismatch).
    root = _Seen(
        DocumentService._for_engine(DocumentSecondaryAdapterSQLite(str(tmp_path / "d.sqlite")))
    )
    store = DocumentJobPauses(lambda: root, PROJECT)

    async def from_the_workspace():
        with use_call_context(replace(current_call_context(), container=WORKSPACE)):
            await store.set_paused("acme.jobs", "nightly", True, by="u1")
            paused = await store.paused("acme.jobs")
            await store.set_paused("acme.jobs", "nightly", False, by="u1")
            assert current_call_context().container == WORKSPACE
        return paused

    assert asyncio.run(from_the_workspace()) == {"nightly"}
    assert root.containers == [None, None, None]
