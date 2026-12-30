"""The work models (``WorkPorts``) on the wire (``naas_abi_proto/work/v1/work.proto``), both ways.

A model and its message have the same field names, so one encoder and one decoder serve every model:

- a datetime is a ``Timestamp`` (UTC); an unset one is None;
- an ``optional`` scalar that is unset is None; a tuple is a repeated field; a dict of ints is a map;
- a workflow's ``definition``, a coordinator log entry's ``details`` and a Master request's ``action`` are one JSON
  object each (``JSON_OBJECT_FIELDS``): integers stay exact;
- a coordinator's and a Master's request are the messages ``CoordinatorRequestEntry`` and ``MasterRequestEntry``
  (the clients' generator takes a message named ``...Request`` for an operation's);
- ``TaskChanges.links``, ``TaskChanges.versions`` and ``ScheduleChanges.links`` are wrapped (``LinkList``,
  ``EditVersions``), so that "keep" (unset) and "clear" (an empty list) differ.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from typing import Any, TypeVar

from google.protobuf.message import Message
from naas_abi_proto.vector_store.values import (
    JSON_OBJECT_FIELDS,
    decode_object,
    encode_object,
)
from naas_abi_proto.work.v1 import work_pb2 as pb

from naas_abi_core.services.work.WorkPorts import (
    ChangedFile,
    Coordinator,
    CoordinatorLog,
    CoordinatorLogEntry,
    CoordinatorProposal,
    CoordinatorRecipe,
    CoordinatorRequest,
    CoordinatorSettings,
    CoordinatorThread,
    Event,
    File,
    KeptSandbox,
    Landing,
    LineComment,
    Link,
    MasterRequest,
    MasterState,
    NewProject,
    NewSchedule,
    NewTask,
    Note,
    Project,
    ProjectChanges,
    PullRequest,
    PullRequestCheck,
    ReviewRound,
    Run,
    Schedule,
    ScheduleChanges,
    ScheduleChoice,
    ScheduleFile,
    ScheduleRun,
    SendBack,
    TakeOver,
    Task,
    TaskChanges,
    TaskDetail,
    TaskDiff,
    TaskLanding,
    TaskState,
    Workflow,
)

M = TypeVar("M", bound=Message)

# The model of each message.
MODELS: dict[str, type] = {
    "Project": Project,
    "NewProject": NewProject,
    "ProjectChanges": ProjectChanges,
    "Task": Task,
    "NewTask": NewTask,
    "TaskChanges": TaskChanges,
    "TaskNote": Note,
    "LineComment": LineComment,
    "ChangedFile": ChangedFile,
    "TaskDiff": TaskDiff,
    "ReviewRound": ReviewRound,
    "SendBack": SendBack,
    "TaskFile": File,
    "TaskLink": Link,
    "TaskEvent": Event,
    "TaskRun": Run,
    "TaskDetail": TaskDetail,
    "KeptSandbox": KeptSandbox,
    "TakeOver": TakeOver,
    "TaskState": TaskState,
    "Landing": Landing,
    "PullRequestCheck": PullRequestCheck,
    "PullRequestInfo": PullRequest,
    "TaskLanding": TaskLanding,
    "BoardWorkflow": Workflow,
    "Schedule": Schedule,
    "NewSchedule": NewSchedule,
    "ScheduleChanges": ScheduleChanges,
    "ScheduleChoice": ScheduleChoice,
    "ScheduleFile": ScheduleFile,
    "ScheduleRun": ScheduleRun,
    "CoordinatorRecipe": CoordinatorRecipe,
    "Coordinator": Coordinator,
    "CoordinatorLogEntry": CoordinatorLogEntry,
    "CoordinatorLog": CoordinatorLog,
    "CoordinatorThread": CoordinatorThread,
    "CoordinatorProposal": CoordinatorProposal,
    "CoordinatorRequestEntry": CoordinatorRequest,
    "MasterState": MasterState,
    "MasterRequestEntry": MasterRequest,
    "CoordinatorSettings": CoordinatorSettings,
}
_TIMESTAMP = "google.protobuf.Timestamp"
# Fields wrapped in a message of their own: (wrapper field, model value).
_WRAPPED = {"LinkList": "urls", "EditVersions": "fields"}


def to_pb(model: Any, cls: type[M]) -> M:
    """The message ``cls`` of a work model."""
    message = cls()
    _fill(message, model)
    return message


def _fill(message: Message, model: Any) -> None:
    descriptor: Any = message.DESCRIPTOR
    json_fields = JSON_OBJECT_FIELDS.get(descriptor.full_name, ())
    for field in dataclasses.fields(model):
        value = getattr(model, field.name)
        spec = descriptor.fields_by_name.get(field.name)
        if spec is None:
            raise TypeError(f"{descriptor.name} has no field {field.name}")
        if value is None:
            continue
        if field.name in json_fields:
            setattr(message, field.name, encode_object(value))
        elif spec.message_type is None:
            if spec.is_repeated:
                getattr(message, field.name).extend(value)
            else:
                setattr(message, field.name, value)
        elif spec.message_type.full_name == _TIMESTAMP:
            getattr(message, field.name).FromDatetime(value)
        elif spec.message_type.GetOptions().map_entry:
            getattr(message, field.name).update(value)
        elif spec.message_type.name in _WRAPPED:
            child = getattr(message, field.name)
            child.SetInParent()  # set, even when empty: "clear", not "keep"
            inner = getattr(child, _WRAPPED[spec.message_type.name])
            (inner.update if isinstance(value, dict) else inner.extend)(value)
        elif spec.is_repeated:
            for item in value:
                _fill(getattr(message, field.name).add(), item)
        else:
            child = getattr(message, field.name)
            child.SetInParent()
            _fill(child, value)


def from_pb(message: Message) -> Any:
    """The work model of a message (its type by the message's name)."""
    descriptor: Any = message.DESCRIPTOR
    model = MODELS[descriptor.name]
    json_fields = JSON_OBJECT_FIELDS.get(descriptor.full_name, ())
    values: dict[str, Any] = {}
    for field in dataclasses.fields(model):
        spec = descriptor.fields_by_name[field.name]
        raw = getattr(message, field.name)
        if field.name in json_fields:
            values[field.name] = decode_object(raw)
        elif spec.message_type is None:
            if spec.is_repeated:
                values[field.name] = tuple(raw)
            elif spec.has_presence and not message.HasField(field.name):
                values[field.name] = None
            else:
                values[field.name] = raw
        elif spec.message_type.GetOptions().map_entry:
            values[field.name] = dict(raw)
        elif spec.is_repeated:
            values[field.name] = tuple(from_pb(item) for item in raw)
        elif not message.HasField(field.name):
            values[field.name] = None
        elif spec.message_type.full_name == _TIMESTAMP:
            values[field.name] = timestamp(raw)
        elif spec.message_type.name in _WRAPPED:
            inner = getattr(raw, _WRAPPED[spec.message_type.name])
            values[field.name] = (
                dict(inner)
                if spec.message_type.name == "EditVersions"
                else tuple(inner)
            )
        else:
            values[field.name] = from_pb(raw)
    return model(**values)


def timestamp(value: Any) -> datetime:
    return value.ToDatetime(tzinfo=UTC)


def file_from_pb(message: pb.TaskFile) -> File:
    model: File = from_pb(message)
    return model


def schedule_file_from_pb(message: pb.ScheduleFile) -> ScheduleFile:
    model: ScheduleFile = from_pb(message)
    return model


def workflow_definition(data: bytes) -> dict[str, Any]:
    """An ``UpdateWorkflowRequest.definition``: one JSON object."""
    return decode_object(data)


def definition_bytes(definition: dict[str, Any]) -> bytes:
    return encode_object(definition)
