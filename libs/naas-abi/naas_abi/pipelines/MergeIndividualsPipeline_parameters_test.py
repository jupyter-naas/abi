"""Merge and update take whole ontology IRIs, and build no query from any other
name (finding F3 of #904)."""

import pytest
from naas_abi.pipelines.MergeIndividualsPipeline import (
    MergeIndividualsPipeline,
    MergeIndividualsPipelineConfiguration,
    MergeIndividualsPipelineParameters,
)
from naas_abi.pipelines.UpdateDataPropertyPipeline import (
    UpdateDataPropertyPipelineParameters,
)
from naas_abi_core.services.triple_store.TripleStorePorts import Exceptions
from pydantic import ValidationError

UUID = "a25ef0cc-56cf-458a-88c0-fabccb69e9b7"
VALID = f"http://ontology.naas.ai/abi/{UUID}"
PAYLOAD = (
    "http://x> ?p ?o } WHERE { { SERVICE <http://169.254.169.254/latest> "
    '{ ?x ?p ?o } FILTER(STR(?x) != """) #http://ontology.naas.ai/a/' + UUID
)


def test_merge_takes_no_payload():
    with pytest.raises(ValidationError):
        MergeIndividualsPipelineParameters(uri_to_keep=VALID, uri_to_merge=PAYLOAD)
    with pytest.raises(ValidationError):
        MergeIndividualsPipelineParameters(uri_to_keep=PAYLOAD, uri_to_merge=VALID)


def test_update_takes_no_payload():
    with pytest.raises(ValidationError):
        UpdateDataPropertyPipelineParameters(
            subject_uri=PAYLOAD,
            predicate_uri="http://www.w3.org/2000/01/rdf-schema#label",
            object_new_value="x",
        )


def test_merge_runs_no_query_for_a_name_that_is_no_iri():
    queries: list[str] = []

    class Store:
        def query(self, query):
            queries.append(query)
            return []

    pipeline = object.__new__(MergeIndividualsPipeline)
    pipeline._MergeIndividualsPipeline__configuration = (  # type: ignore[attr-defined]
        MergeIndividualsPipelineConfiguration(triple_store=Store())  # type: ignore[arg-type]
    )
    with pytest.raises(Exceptions.InvalidRequest):
        pipeline.get_all_triples_for_uri(PAYLOAD)
    assert queries == []
    pipeline.get_all_triples_for_uri(VALID)
    assert f"<{VALID}> ?p ?o ." in queries[0]
