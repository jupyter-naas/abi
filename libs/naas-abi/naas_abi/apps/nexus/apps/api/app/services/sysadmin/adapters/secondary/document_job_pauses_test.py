"""Paused schedules written where job hosts read them."""

import asyncio

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.document_job_pauses import (  # noqa: E501
    DocumentJobPauses,
)
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentPort import CollectionSpec
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.document.iam_catalog import CATALOG
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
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


class _Services:
    def __init__(self, iam):
        self.iam = iam

    def iam_available(self):
        return True

    def events_available(self):
        return False


def test_a_schedule_is_paused_and_resumed_from_a_workspace_request(tmp_path):
    # The module's namespace is the platform's (its job host made it); the request
    # carries the workspace open in Nexus. Made from that workspace, creating the
    # pauses collection was refused: "... is not in <workspace>".
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(CATALOG)
    iam._register_catalog(NEXUS)
    ws = IAMHarness(iam).register("ws-1", "org-1")
    root = DocumentService._for_engine(DocumentSecondaryAdapterSQLite(str(tmp_path / "d.sqlite")))
    root.set_services(_Services(iam))
    with as_service_account("engine"):
        module = root.for_namespace("acme.jobs")
        module.ensure_collection(CollectionSpec(name="runs"))
        module.put("runs", "r1", {"status": "succeeded"})
    store = DocumentJobPauses(lambda: root, PROJECT)
    api = Principal(id="api", kind="service_account", name="api")

    async def from_the_workspace():
        with use_call_context(CallContext(principal=api, container=ws)):
            await store.set_paused("acme.jobs", "nightly", True, by="u1")
            paused = await store.paused("acme.jobs")
            await store.set_paused("acme.jobs", "nightly", False, by="u1")
            return set(paused), await store.paused("acme.jobs")

    assert asyncio.run(from_the_workspace()) == ({"nightly"}, {})
