"""A dataset change the store failed: ``operation`` names it, ``error_type`` the exception's class (never its message, which may quote row values)."""

from typing import ClassVar

from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess


class DatasetError(LogProcess):
    _class_uri: ClassVar[str] = "http://ontology.naas.ai/abi/dataset/DatasetError"
    _property_uris: ClassVar[dict] = {
        **LogProcess._property_uris,
        "dataset_name": "http://ontology.naas.ai/abi/dataset/datasetName",
        "namespace": "http://ontology.naas.ai/abi/dataset/namespace",
        "operation": "http://ontology.naas.ai/abi/dataset/operation",
        "error_type": "http://ontology.naas.ai/abi/dataset/errorType",
    }

    dataset_name: str
    namespace: str
    operation: str
    error_type: str
