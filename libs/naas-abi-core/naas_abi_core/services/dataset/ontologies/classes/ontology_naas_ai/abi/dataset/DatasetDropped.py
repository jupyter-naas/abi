"""A dataset dropped from its namespace (``dataset:Drop``)."""

from typing import ClassVar

from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess


class DatasetDropped(LogProcess):
    _class_uri: ClassVar[str] = "http://ontology.naas.ai/abi/dataset/DatasetDropped"
    _property_uris: ClassVar[dict] = {
        **LogProcess._property_uris,
        "dataset_name": "http://ontology.naas.ai/abi/dataset/datasetName",
        "namespace": "http://ontology.naas.ai/abi/dataset/namespace",
    }

    dataset_name: str
    namespace: str
