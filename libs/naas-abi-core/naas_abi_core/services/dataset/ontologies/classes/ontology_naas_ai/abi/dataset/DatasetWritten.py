"""Rows committed to a dataset (``dataset:Write``, ``dataset:WriteStream``)."""

from typing import ClassVar

from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess
from pydantic import Field


class DatasetWritten(LogProcess):
    _class_uri: ClassVar[str] = "http://ontology.naas.ai/abi/dataset/DatasetWritten"
    _property_uris: ClassVar[dict] = {
        **LogProcess._property_uris,
        "dataset_name": "http://ontology.naas.ai/abi/dataset/datasetName",
        "namespace": "http://ontology.naas.ai/abi/dataset/namespace",
        "snapshot_id": "http://ontology.naas.ai/abi/dataset/snapshotId",
        "write_mode": "http://ontology.naas.ai/abi/dataset/writeMode",
        "row_count": "http://ontology.naas.ai/abi/dataset/rowCount",
        "streamed": "http://ontology.naas.ai/abi/dataset/streamed",
    }

    dataset_name: str
    namespace: str
    snapshot_id: int | None = None
    write_mode: str
    row_count: int | None = Field(default=None, ge=0)
    streamed: bool = False
