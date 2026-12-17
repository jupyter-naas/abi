"""A dataset's storage maintained (``dataset:Flush``, ``dataset:Compact``): ``operation`` is ``flush`` or ``compact``."""

from typing import ClassVar

from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess


class DatasetMaintained(LogProcess):
    _class_uri: ClassVar[str] = "http://ontology.naas.ai/abi/dataset/DatasetMaintained"
    _property_uris: ClassVar[dict] = {
        **LogProcess._property_uris,
        "dataset_name": "http://ontology.naas.ai/abi/dataset/datasetName",
        "namespace": "http://ontology.naas.ai/abi/dataset/namespace",
        "operation": "http://ontology.naas.ai/abi/dataset/operation",
    }

    dataset_name: str
    namespace: str
    operation: str
