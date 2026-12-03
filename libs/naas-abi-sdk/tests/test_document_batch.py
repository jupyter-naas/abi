"""Document batches: one partition, all or none, with outbox events."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from naas_abi_proto.common.v1 import common_pb2
from naas_abi_proto.document.v1 import document_pb2 as pb
from naas_abi_proto.document.values import decode_data, encode_data

from naas_abi_sdk.services import DocumentService
from naas_abi_sdk.services.errors import PartitionMismatch, VersionConflict
from naas_abi_sdk.services.models import (
    CollectionSpec,
    Delete,
    Event,
    FieldSpec,
    IndexSpec,
    Put,
)
from naas_abi_sdk.transport import RPCError

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc).isoformat()


def test_batch_sends_operations_and_events_and_reads_results_in_order():
    client = AsyncMock()
    client.batch.return_value = pb.BatchResponse(
        results=[
            pb.BatchResult(
                document=pb.Document(
                    id="t1",
                    data=encode_data({"project": "a"}),
                    created_at=NOW,
                    updated_at=NOW,
                    version=1,
                )
            ),
            pb.BatchResult(),
        ]
    )
    service = DocumentService(client)

    result = asyncio.run(
        service.batch(
            "a",
            [Put("tasks", "t1", {"project": "a"}, 0), Delete("notes", "n1")],
            events=[Event("task.created", {"id": "t1"}, "enqueue")],
        )
    )

    assert result[0] is not None and result[0].id == "t1" and result[1] is None
    request = client.batch.call_args.args[0]
    assert request.partition == "a"
    assert request.operations[0].put.if_version == 0
    assert request.operations[0].put.HasField("if_version")
    assert not request.operations[1].delete.HasField("if_version")
    assert request.events[0].type == "task.created"
    assert request.events[0].delivery == "enqueue"
    assert decode_data(request.events[0].payload) == {"id": "t1"}


@pytest.mark.parametrize(
    "code, error",
    [("VERSION_CONFLICT", VersionConflict), ("PARTITION_MISMATCH", PartitionMismatch)],
)
def test_a_failed_batch_names_the_failed_operation(code, error):
    client = AsyncMock()
    response = pb.BatchResponse(
        error=common_pb2.CallError(code=code, message=code), failed_index=3
    )
    client.batch.side_effect = RPCError(code, code, response=response)
    service = DocumentService(client)

    with pytest.raises(error) as raised:
        asyncio.run(service.batch("a", [Put("tasks", "t1", {"project": "a"})]))

    assert raised.value.index == 3


def test_ensure_collection_sends_the_partition_key():
    client = AsyncMock()
    service = DocumentService(client)

    asyncio.run(
        service.ensure_collection(CollectionSpec("tasks", partition_key="project"))
    )
    asyncio.run(service.ensure_collection(CollectionSpec("notes")))

    first, second = (call.args[0] for call in client.ensure_collection.call_args_list)
    assert first.spec.partition_key == "project"
    assert not second.spec.HasField("partition_key")


def test_ensure_collection_sends_compound_indexes():
    client = AsyncMock()
    service = DocumentService(client)

    asyncio.run(
        service.ensure_collection(
            CollectionSpec(
                "cards",
                fields=(
                    FieldSpec("project", "string"),
                    FieldSpec("stage", "string"),
                    FieldSpec("rank", "float"),
                ),
                partition_key="project",
                indexes=(IndexSpec(("project", "stage"), "rank"),),
            )
        )
    )
    asyncio.run(service.ensure_collection(CollectionSpec("notes")))

    first, second = (call.args[0] for call in client.ensure_collection.call_args_list)
    [index] = first.spec.indexes
    assert (list(index.equal), index.sort) == (["project", "stage"], "rank")
    assert not second.spec.indexes
