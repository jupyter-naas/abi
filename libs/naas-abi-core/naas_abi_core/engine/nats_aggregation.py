"""``utils/aggregation`` on the wire (``common/v1/aggregation.proto``), shared by
the services that aggregate."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from naas_abi_core.utils.aggregation import (
    Aggregation,
    Group,
    Grouping,
    Key,
    Path,
    Scalar,
)
from naas_abi_proto.common.v1 import aggregation_pb2 as pb


def _path(path: Path | None) -> pb.FieldPath | None:
    return None if path is None else pb.FieldPath(keys=path)


def _date(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def encode_groupings(groupings: Sequence[Grouping]) -> list[pb.Grouping]:
    return [
        pb.Grouping(
            by=[
                pb.GroupKey(
                    path=_path(key.path),
                    since=_date(key.since),
                    step_seconds=key.step_seconds,
                )
                for key in grouping.by
            ],
            latest=_path(grouping.latest),
            quantile_of=_path(grouping.quantile_of),
            quantile=grouping.quantile,
        )
        for grouping in groupings
    ]


def decode_groupings(groupings: Iterable[pb.Grouping]) -> tuple[Grouping, ...]:
    return tuple(
        Grouping(
            by=tuple(
                Key(
                    tuple(key.path.keys),
                    datetime.fromisoformat(key.since)
                    if key.HasField("since")
                    else None,
                    key.step_seconds if key.HasField("step_seconds") else None,
                )
                for key in grouping.by
            ),
            latest=tuple(grouping.latest.keys) if grouping.HasField("latest") else None,
            quantile_of=tuple(grouping.quantile_of.keys)
            if grouping.HasField("quantile_of")
            else None,
            quantile=grouping.quantile,
        )
        for grouping in groupings
    )


def _encode_scalar(value: Scalar) -> pb.Scalar:
    if value is None:
        return pb.Scalar()
    if isinstance(value, bool):
        return pb.Scalar(bool_value=value)
    if isinstance(value, int):
        return pb.Scalar(int_value=value)
    if isinstance(value, float):
        return pb.Scalar(float_value=value)
    if isinstance(value, datetime):
        return pb.Scalar(datetime_value=value.isoformat())
    return pb.Scalar(string_value=value)


def _decode_scalar(value: pb.Scalar) -> Scalar:
    kind = value.WhichOneof("kind")
    if kind is None:
        return None
    if kind == "datetime_value":
        return datetime.fromisoformat(value.datetime_value)
    return getattr(value, kind)


def _decode_number(value: pb.Scalar) -> int | float | None:
    number = _decode_scalar(value)
    return number if isinstance(number, (int, float)) else None


def encode_aggregation(aggregation: Aggregation) -> pb.Aggregation:
    return pb.Aggregation(
        groupings=[
            pb.Groups(
                groups=[
                    pb.Group(
                        keys=[_encode_scalar(key) for key in group.keys],
                        count=group.count,
                        latest=_date(group.latest),
                        quantile=None
                        if group.quantile is None
                        else _encode_scalar(group.quantile),
                    )
                    for group in groups
                ]
            )
            for groups in aggregation.groupings
        ],
        truncated=aggregation.truncated,
    )


def decode_aggregation(aggregation: pb.Aggregation) -> Aggregation:
    return Aggregation(
        tuple(
            tuple(
                Group(
                    tuple(_decode_scalar(key) for key in group.keys),
                    group.count,
                    datetime.fromisoformat(group.latest)
                    if group.HasField("latest")
                    else None,
                    _decode_number(group.quantile),
                )
                for group in groups.groups
            )
            for groups in aggregation.groupings
        ),
        aggregation.truncated,
    )
