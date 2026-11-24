"""#904 A5: a failed ontology request answers a generic message; the exception,
its traceback and its text (paths, hosts) stay in the server log."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.services.exceptions import _resolve_exception_mapping
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
    ontology__primary_adapter__FastAPI as ontology_api,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyServiceUnavailableError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import OntologyService
from naas_abi_core import logger

INTERNAL = "/srv/internal/ontologies at triplestore.internal:7878"


def _failing_service() -> OntologyService:
    service = OntologyService(abi_module_getter=lambda: None)

    async def list_ontology_files(catalog_refs=None):
        raise RuntimeError(INTERNAL)

    service.list_ontology_files = list_ontology_files  # type: ignore[method-assign]
    return service


@pytest.mark.asyncio
@pytest.mark.parametrize("ontology_path", [None, "workspace/a.ttl"])
async def test_the_overview_graph_error_carries_no_traceback(ontology_path) -> None:
    logged: list[str] = []
    sink = logger.add(logged.append, level="ERROR", format="{message}\n{exception}")
    try:
        with pytest.raises(OntologyServiceUnavailableError) as raised:
            await _failing_service().get_overview_graph(ontology_path=ontology_path)
    finally:
        logger.remove(sink)

    message = str(raised.value)
    assert "Traceback" not in message
    assert INTERNAL not in message
    # The server keeps what happened.
    assert INTERNAL in "".join(logged)


@pytest.mark.asyncio
@pytest.mark.parametrize("ontology_path", [None, "workspace/a.ttl"])
async def test_the_overview_graph_route_answers_a_generic_body(ontology_path) -> None:
    with pytest.raises(HTTPException) as raised:
        await ontology_api.get_ontology_overview_graph(
            ontology_path=ontology_path,
            ontology_service=_failing_service(),
            catalog_refs=[],
        )

    assert raised.value.status_code == 500
    body = repr(raised.value.detail)
    assert "Traceback" not in body
    assert INTERNAL not in body
    assert "internal" not in body


def test_an_unavailable_ontology_service_maps_to_a_generic_detail() -> None:
    mapping = _resolve_exception_mapping(
        OntologyServiceUnavailableError(f"Traceback (most recent call last): {INTERNAL}")
    )

    assert mapping is not None
    status, detail = mapping
    assert status == 500
    assert "Traceback" not in detail and INTERNAL not in detail
