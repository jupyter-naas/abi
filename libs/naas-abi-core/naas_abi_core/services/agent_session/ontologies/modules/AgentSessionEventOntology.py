"""The audit events of ``agent_session`` (``EventService.emit``): start, prompt,
answer, cancel and close of a session, a start directly as the user on an
enrolled machine, and the enrolment and removal of a machine. The session's own
events are in its store."""

from __future__ import annotations

import datetime
from typing import Annotated, Any, ClassVar

from pydantic import Field

from naas_abi_core.services.event.ontologies.modules.EventOntology import (
    LogProcess,
    RDFEntity,
)

_NS = "http://ontology.naas.ai/abi/agent_session/"


def _uris(*names: str) -> dict[str, str]:
    base = {
        "created": "http://purl.org/dc/terms/created",
        "created_at": "http://ontology.naas.ai/abi/createdAt",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "user": f"{_NS}user",
        "session_id": f"{_NS}sessionId",
    }
    camel = {
        "workspace_id": "workspaceId",
        "profile_id": "profileId",
        "turn_id": "turnId",
        "request_id": "requestId",
        "request_kind": "requestKind",
        "machine_id": "machineId",
        "owner": "owner",
        "account_name": "accountName",
    }
    base.update({name: f"{_NS}{camel[name]}" for name in names})
    return base


class _AgentSessionEvent(LogProcess, RDFEntity):
    created_at: (
        Annotated[datetime.datetime, Field(description="When the event occurred.")]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: (
        Annotated[
            datetime.datetime, Field(description="Date of creation of the resource.")
        ]
        | None
    ) = None
    creator: (
        Annotated[
            Any, Field(description="An entity responsible for making the resource.")
        ]
        | None
    ) = None
    user: Annotated[str, Field(description="The principal who acted.")] | None = None
    session_id: Annotated[str, Field(description="The agent session.")] | None = None


class AgentSessionStarted(_AgentSessionEvent):
    """A person started an agent session."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionStarted"
    _name: ClassVar[str] = "AgentSessionStarted"
    _property_uris: ClassVar[dict] = _uris("workspace_id", "profile_id")
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: (
        Annotated[str, Field(description="The workspace of the session.")] | None
    ) = None
    profile_id: Annotated[str, Field(description="The agent profile.")] | None = None


class AgentSessionPrompted(_AgentSessionEvent):
    """A person sent a prompt: a turn started."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionPrompted"
    _name: ClassVar[str] = "AgentSessionPrompted"
    _property_uris: ClassVar[dict] = _uris("turn_id")
    _object_properties: ClassVar[set[str]] = set()

    turn_id: Annotated[str, Field(description="The turn.")] | None = None


class AgentSessionAnswered(_AgentSessionEvent):
    """A person answered a permission request or a question."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionAnswered"
    _name: ClassVar[str] = "AgentSessionAnswered"
    _property_uris: ClassVar[dict] = _uris("request_id", "request_kind")
    _object_properties: ClassVar[set[str]] = set()

    request_id: Annotated[str, Field(description="The request answered.")] | None = None
    request_kind: (
        Annotated[str, Field(description="permission or question.")] | None
    ) = None


class AgentSessionCancelled(_AgentSessionEvent):
    """A person cancelled the running turn."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionCancelled"
    _name: ClassVar[str] = "AgentSessionCancelled"
    _property_uris: ClassVar[dict] = _uris()
    _object_properties: ClassVar[set[str]] = set()


class AgentSessionClosed(_AgentSessionEvent):
    """A person closed the session."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionClosed"
    _name: ClassVar[str] = "AgentSessionClosed"
    _property_uris: ClassVar[dict] = _uris()
    _object_properties: ClassVar[set[str]] = set()


class AgentSessionStartedDirectly(_AgentSessionEvent):
    """A person started a session that runs directly as them on their enrolled
    machine, with no sandbox (the organisation, the node and the call allowed
    it). Emitted with ``AgentSessionStarted``."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionStartedDirectly"
    _name: ClassVar[str] = "AgentSessionStartedDirectly"
    _property_uris: ClassVar[dict] = _uris("workspace_id", "profile_id", "machine_id")
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: (
        Annotated[str, Field(description="The workspace of the session.")] | None
    ) = None
    profile_id: Annotated[str, Field(description="The agent profile.")] | None = None
    machine_id: Annotated[str, Field(description="The machine.")] | None = None


class MachineEnrolled(_AgentSessionEvent):
    """A person enrolled a machine with a one-time code: its account and its
    first key were made."""

    _class_uri: ClassVar[str] = f"{_NS}MachineEnrolled"
    _name: ClassVar[str] = "MachineEnrolled"
    _property_uris: ClassVar[dict] = _uris("machine_id", "account_name")
    _object_properties: ClassVar[set[str]] = set()

    machine_id: Annotated[str, Field(description="The machine.")] | None = None
    account_name: (
        Annotated[str, Field(description="The machine's service account.")] | None
    ) = None


class MachineRemoved(_AgentSessionEvent):
    """A machine was removed: its keys revoked, its node cut off."""

    _class_uri: ClassVar[str] = f"{_NS}MachineRemoved"
    _name: ClassVar[str] = "MachineRemoved"
    _property_uris: ClassVar[dict] = _uris("machine_id", "owner", "account_name")
    _object_properties: ClassVar[set[str]] = set()

    machine_id: Annotated[str, Field(description="The machine.")] | None = None
    owner: Annotated[str, Field(description="The machine's owner.")] | None = None
    account_name: (
        Annotated[str, Field(description="The machine's service account.")] | None
    ) = None
