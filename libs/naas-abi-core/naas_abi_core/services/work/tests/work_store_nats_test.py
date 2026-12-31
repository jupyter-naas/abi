"""The work service's document adapters over the document client, with a real broker: each contract that passes on the
document databases passes when the store is another engine's, as `work` reaches its documents over NATS.

The contracts are found, not listed: each test class of the work service that builds its adapter on `work_store` runs
here once more, so a new document adapter is tested over NATS too. Needs ``nats-server``.
"""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.document.adapters.primary.document__primary_adapter__NATS import (
    DocumentPrimaryAdapterNATS,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterNATSClient import (
    DocumentSecondaryAdapterNATSClient,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.tests.authorization_contract import (
    PrimaryServer,
    nats_server,
)

pytestmark = pytest.mark.anyio

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "naas_abi_core.services.work"


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    with nats_server() as url:
        yield url


@pytest.fixture
def document_root(nats_url: str, tmp_path: Path) -> Iterator[DocumentService]:
    """The documents of another engine: `work_store` and each adapter of this module are on the client."""
    database = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    server = PrimaryServer(
        nats_url,
        DocumentPrimaryAdapterNATS(
            DocumentService._for_engine(database), TEST_TOKENS.verifier
        ),
    )
    server.start()
    client = DocumentSecondaryAdapterNATSClient(
        nats_url=nats_url, credentials=TEST_TOKENS.source("engine")
    )
    try:
        yield DocumentService._for_engine(client)
    finally:
        client.close()
        server.stop()
        database.close()


def _on_the_store(cls: type) -> bool:
    """Whether a fixture of the class builds its adapter on `work_store`."""
    for name, value in inspect.getmembers(cls):
        function = getattr(value, "__wrapped__", None) or getattr(
            value, "_fixture_function", None
        )
        if function is None or name.startswith("test_"):
            continue
        if "work_store" in inspect.signature(function).parameters:
            return True
    return False


def _contracts() -> dict[str, type]:
    found: dict[str, type] = {}
    for path in sorted(ROOT.glob("*/adapters/secondary/*_test.py")):
        if "work_store" not in path.read_text():
            continue
        name = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        module: Any = importlib.import_module(f"{PACKAGE}.{name}")
        for cls_name, cls in vars(module).items():
            if (
                cls_name.startswith("Test")
                and inspect.isclass(cls)
                and _on_the_store(cls)
            ):
                over = f"{cls_name}OverNATS"
                assert over not in found, over
                found[over] = type(over, (cls,), {"__module__": __name__})
    return found


CONTRACTS = _contracts()
globals().update(CONTRACTS)


def test_each_document_adapter_of_work_has_its_contract_here():
    """A `document_*_test.py` whose contract is not found would leave its adapter untested over NATS."""
    tested = {
        cls.__mro__[1].__module__.rpartition(".")[2] for cls in CONTRACTS.values()
    }
    adapters = {p.stem for p in ROOT.glob("*/adapters/secondary/document_*.py")}
    without = {
        a for a in adapters if not a.endswith("_test") and f"{a}_test" not in tested
    }
    assert without == set(WITHOUT_A_CONTRACT)


# A document adapter with no contract of its own, and what tests it.
WITHOUT_A_CONTRACT = {
    "document_keys": "helpers of the coordinators' adapters: no adapter",
}
