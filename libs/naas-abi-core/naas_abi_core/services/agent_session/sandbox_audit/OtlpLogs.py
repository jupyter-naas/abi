"""OTLP/HTTP logs in binary protobuf (``application/x-protobuf``): the
request that the OpenShell gateway and its supervisors post to
``<endpoint>/v1/logs``, and the answers.

The messages are ``opentelemetry-proto``'s (``ExportLogsServiceRequest``,
``ExportLogsServiceResponse``), imported on first use. An error answer is a
``google.rpc.Status`` (code and message), written here: it is two fields.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

#: OpenShell's record of the records it lost (``openshell.ocsf.gap``).
GAP_EVENT = "openshell.ocsf.gap"
GAP_DROPPED = "openshell.ocsf.gap.dropped"
GAP_SINCE = "openshell.ocsf.gap.since_unix_ms"


class InvalidPayloadError(ValueError):
    """The body is not an ``ExportLogsServiceRequest``."""


@dataclass(frozen=True)
class LogRecord:
    """One OTLP log record: its body as text (an OCSF record's JSON), its
    event name, its attributes with those of its resource under them, and its
    time (or the time it was seen), in ns since the epoch (0: none)."""

    body: str | None
    event_name: str = ""
    attributes: dict[str, Any] = field(default_factory=dict)
    time_unix_nano: int = 0


def _value(value: Any) -> Any:
    """An ``AnyValue`` as Python; a list or a map as None (not used here)."""
    kind = value.WhichOneof("value")
    if kind in ("string_value", "bool_value", "int_value", "double_value"):
        return getattr(value, kind)
    if kind == "bytes_value":
        return bytes(value.bytes_value)
    return None


def _attributes(pairs: Any) -> dict[str, Any]:
    return {pair.key: _value(pair.value) for pair in pairs}


def decode(payload: bytes) -> list[LogRecord]:
    """The log records of an ``ExportLogsServiceRequest``."""
    from google.protobuf.message import DecodeError
    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
        ExportLogsServiceRequest,
    )

    request = ExportLogsServiceRequest()
    try:
        request.ParseFromString(payload)
    except (DecodeError, ValueError) as exc:
        raise InvalidPayloadError("The body is not an OTLP logs request") from exc
    return list(_records(request))


def _records(request: Any) -> Iterator[LogRecord]:
    for resource_logs in request.resource_logs:
        resource = _attributes(resource_logs.resource.attributes)
        for scope_logs in resource_logs.scope_logs:
            for record in scope_logs.log_records:
                body = _value(record.body) if record.HasField("body") else None
                if isinstance(body, bytes):
                    try:
                        body = body.decode("utf-8")
                    except UnicodeDecodeError:
                        body = None
                elif body is not None and not isinstance(body, str):
                    body = None
                yield LogRecord(
                    body=body,
                    # ``event_name`` is in the OTLP protos since 1.5.0.
                    event_name=getattr(record, "event_name", "") or "",
                    attributes={**resource, **_attributes(record.attributes)},
                    time_unix_nano=record.time_unix_nano
                    or record.observed_time_unix_nano,
                )


def encode_request(records: list[tuple[str, dict[str, Any]]], **resource: Any) -> bytes:
    """An ``ExportLogsServiceRequest`` of ``(body, attributes)`` records
    (string attributes), under one resource: for the tests. The keys
    ``event_name`` and ``time_unix_nano`` also set those fields."""
    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
        ExportLogsServiceRequest,
    )
    from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
    from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord as LogRecordPb
    from opentelemetry.proto.logs.v1.logs_pb2 import ResourceLogs, ScopeLogs
    from opentelemetry.proto.resource.v1.resource_pb2 import Resource

    def pairs(values: dict[str, Any]) -> list[Any]:
        out = []
        for key, value in values.items():
            if isinstance(value, bool):
                any_value = AnyValue(bool_value=value)
            elif isinstance(value, int):
                any_value = AnyValue(int_value=value)
            else:
                any_value = AnyValue(string_value=str(value))
            out.append(KeyValue(key=key, value=any_value))
        return out

    def log(body: str, attributes: dict[str, Any]) -> Any:
        # ``event_name`` and ``time_unix_nano`` keys set those fields.
        attributes = dict(attributes)
        fields: dict[str, Any] = {}
        if "event_name" in attributes:
            fields["event_name"] = str(attributes["event_name"])
        if "time_unix_nano" in attributes:
            fields["time_unix_nano"] = int(attributes.pop("time_unix_nano"))
        return LogRecordPb(
            body=AnyValue(string_value=body), attributes=pairs(attributes), **fields
        )

    logs = [log(body, attributes) for body, attributes in records]
    request = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(attributes=pairs(resource)),
                scope_logs=[ScopeLogs(log_records=logs)],
            )
        ]
    )
    return request.SerializeToString()


def encode_response(rejected: int = 0, message: str = "") -> bytes:
    """An ``ExportLogsServiceResponse``: a partial success when records were
    refused."""
    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
        ExportLogsPartialSuccess,
        ExportLogsServiceResponse,
    )

    response = ExportLogsServiceResponse()
    if rejected or message:
        response.partial_success.CopyFrom(
            ExportLogsPartialSuccess(
                rejected_log_records=rejected, error_message=message
            )
        )
    return response.SerializeToString()


def decode_response(payload: bytes) -> tuple[int, str]:
    """The rejected records and the message of a response: for the tests."""
    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
        ExportLogsServiceResponse,
    )

    response = ExportLogsServiceResponse()
    response.ParseFromString(payload)
    return (
        response.partial_success.rejected_log_records,
        response.partial_success.error_message,
    )


def _varint(number: int) -> bytes:
    out = bytearray()
    while True:
        byte = number & 0x7F
        number >>= 7
        if number:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def encode_status(code: int, message: str) -> bytes:
    """A ``google.rpc.Status`` (``code`` = 1, ``message`` = 2), the body of an
    OTLP/HTTP error answer."""
    text = message.encode("utf-8")
    return b"\x08" + _varint(code) + b"\x12" + _varint(len(text)) + text
