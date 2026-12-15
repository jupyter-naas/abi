"""A dataset created in its namespace (``dataset:Create``)."""

from typing import ClassVar

from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess


class DatasetCreated(LogProcess):
    _class_uri: ClassVar[str] = "http://ontology.naas.ai/abi/dataset/DatasetCreated"
    _property_uris: ClassVar[dict] = {
        **LogProcess._property_uris,
        "dataset_name": "http://ontology.naas.ai/abi/dataset/datasetName",
        "namespace": "http://ontology.naas.ai/abi/dataset/namespace",
        "snapshot_id": "http://ontology.naas.ai/abi/dataset/snapshotId",
    }

    dataset_name: str
    namespace: str
    snapshot_id: int | None = None
