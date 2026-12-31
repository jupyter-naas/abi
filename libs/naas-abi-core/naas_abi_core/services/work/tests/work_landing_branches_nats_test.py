"""A write on a branch where tasks land, in an engine wired as the NATS mode wires it: each service gets the others as
NATS facades, and the owner of `source_control` still asks the engine's work service. Needs ``nats-server``."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.document.adapters.primary.document__primary_adapter__NATS import (
    DocumentPrimaryAdapterNATS,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import (
    PrimaryServer,
    contract_iam,
    nats_server,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.work.protection.adapters.secondary.document_landing_branches import (
    DocumentLandingBranches,
)
from naas_abi_core.services.work.protection.domain.models import LandingBranch
from naas_abi_core.services.work.store.documents import WorkStore
from naas_abi_core.services.work.WorkService import WorkService


@pytest.fixture
def engine(document_root) -> Iterator[tuple[IEngine.Services, IAMHarness]]:
    """What the modules of a serving engine get. Its work service has not started, as before the work lease."""
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    owners = IEngine.Services(
        iam=iam,
        document=document_root,
        source_control=SourceControlService(InMemoryAdapter()),
        work=WorkService(),
    )
    with nats_server() as url:
        wiring = EngineNATSDependencies(
            NATSConfiguration(nats_url=url), TEST_TOKENS.source("engine")
        )
        facades = wiring.build(owners)
        owners.wire_services(facades)
        servers = [
            PrimaryServer(
                url, DocumentPrimaryAdapterNATS(owners.document, TEST_TOKENS.verifier)
            ),
            PrimaryServer(
                url,
                SourceControlPrimaryAdapterNATS(
                    owners.source_control, TEST_TOKENS.verifier
                ),
            ),
        ]
        for server in servers:
            server.start()
        try:
            yield facades, IAMHarness(iam)
        finally:
            wiring.close()
            for server in servers:
                server.stop()


def test_a_write_where_tasks_land_needs_the_right_to_merge(engine):
    services, h = engine
    sc = services.source_control
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="web")
        sc.create_branch(repo_id="acme/web", name="free", from_ref="main")
    asyncio.run(
        DocumentLandingBranches(WorkStore.on(services.document), "ws-1").save(
            LandingBranch(1, "acme/web", None, "main")
        )
    )
    writer, merger = h.user("writer"), h.user("merger")
    every = statement("Allow", ["source_control:*"], ["*"])
    h.grant(writer.id, every, statement("Deny", ["source_control:Merge"], ["*"]))
    h.grant(merger.id, every)

    def write(branch: str) -> None:
        sc.upsert_file(
            repo_id="acme/web", path="x", content="x", message="m", branch=branch
        )

    with h.as_(actor="api", on_behalf_of=writer):
        with pytest.raises(PermissionDeniedError) as refused:
            write("main")
        write("free")
    assert "source_control:Merge" in str(refused.value)
    with h.as_(actor="api", on_behalf_of=merger):
        write("main")
