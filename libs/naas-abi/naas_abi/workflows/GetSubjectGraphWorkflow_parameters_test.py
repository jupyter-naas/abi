"""The tool's ``uri`` is one whole ontology IRI (finding F3 of #904)."""

import pytest
from naas_abi.workflows.GetSubjectGraphWorkflow import GetSubjectGraphWorkflowParameters
from pydantic import ValidationError

UUID = "a25ef0cc-56cf-458a-88c0-fabccb69e9b7"
PAYLOAD = (
    "http://x> ?p0 ?o0 } WHERE { { SERVICE <http://169.254.169.254/latest> "
    '{ ?x ?p0 ?o0 } FILTER(STR(?x) != """) #http://ontology.naas.ai/a/' + UUID
)


def test_the_payload_is_no_uri():
    with pytest.raises(ValidationError):
        GetSubjectGraphWorkflowParameters(uri=PAYLOAD)


def test_an_individual_is_a_uri():
    uri = f"http://ontology.naas.ai/abi/{UUID}"
    assert GetSubjectGraphWorkflowParameters(uri=uri).uri == uri
