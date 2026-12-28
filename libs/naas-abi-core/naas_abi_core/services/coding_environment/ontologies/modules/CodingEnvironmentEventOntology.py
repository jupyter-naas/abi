from __future__ import annotations

import datetime
from typing import Annotated, Any, ClassVar

from pydantic import Field

from naas_abi_core.services.event.ontologies.modules.EventOntology import (
    LogProcess,
    RDFEntity,
)

_NS = "http://ontology.naas.ai/abi/coding_environment/"


def _common_uris(extra: dict[str, str]) -> dict[str, str]:
    base = {
        "created": "http://purl.org/dc/terms/created",
        "created_at": "http://ontology.naas.ai/abi/createdAt",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
    }
    base.update(extra)
    return base


class _CodingEnvironmentEvent(LogProcess, RDFEntity):
    """Shared data properties for all coding-environment events."""

    created_at: Annotated[datetime.datetime, Field(description="ISO 8601 timestamp at which the event occurred. " "Populated by EventService.publish() if not set by the caller.")] | None = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[datetime.datetime, Field(description="Date of creation of the resource.")] | None = None
    creator: Annotated[Any, Field(description="An entity responsible for making the resource.")] | None = None


class WorkspaceProvisioned(_CodingEnvironmentEvent):
    """A workspace was created from a template."""

    _class_uri: ClassVar[str] = f"{_NS}WorkspaceProvisioned"
    _name: ClassVar[str] = "WorkspaceProvisioned"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "user": f"{_NS}user",
            "workspace_id": f"{_NS}workspaceId",
            "workspace_name": f"{_NS}workspaceName",
            "template_id": f"{_NS}templateId",
            "phase": f"{_NS}phase",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    user: Annotated[str, Field(description="Owner user id.")] | None = None
    workspace_id: Annotated[str, Field(description="Provisioned workspace id.")] | None = None
    workspace_name: Annotated[str, Field(description="Workspace name.")] | None = None
    template_id: Annotated[str, Field(description="Template the workspace was created from.")] | None = None
    phase: Annotated[str, Field(description="Normalized lifecycle phase.")] | None = None


class WorkspaceStarted(_CodingEnvironmentEvent):
    """A workspace build with transition=start was issued."""

    _class_uri: ClassVar[str] = f"{_NS}WorkspaceStarted"
    _name: ClassVar[str] = "WorkspaceStarted"
    _property_uris: ClassVar[dict] = _common_uris(
        {"workspace_id": f"{_NS}workspaceId", "phase": f"{_NS}phase"}
    )
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: Annotated[str, Field(description="Workspace id.")] | None = None
    phase: Annotated[str, Field(description="Normalized lifecycle phase.")] | None = None


class WorkspaceStopped(_CodingEnvironmentEvent):
    """A workspace build with transition=stop was issued."""

    _class_uri: ClassVar[str] = f"{_NS}WorkspaceStopped"
    _name: ClassVar[str] = "WorkspaceStopped"
    _property_uris: ClassVar[dict] = _common_uris(
        {"workspace_id": f"{_NS}workspaceId", "phase": f"{_NS}phase"}
    )
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: Annotated[str, Field(description="Workspace id.")] | None = None
    phase: Annotated[str, Field(description="Normalized lifecycle phase.")] | None = None


class WorkspaceDeleted(_CodingEnvironmentEvent):
    """A workspace build with transition=delete was issued."""

    _class_uri: ClassVar[str] = f"{_NS}WorkspaceDeleted"
    _name: ClassVar[str] = "WorkspaceDeleted"
    _property_uris: ClassVar[dict] = _common_uris(
        {"workspace_id": f"{_NS}workspaceId"}
    )
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: Annotated[str, Field(description="Workspace id.")] | None = None


class WorkspaceAccessGranted(_CodingEnvironmentEvent):
    """A scoped per-user token + embeddable app URL was minted."""

    _class_uri: ClassVar[str] = f"{_NS}WorkspaceAccessGranted"
    _name: ClassVar[str] = "WorkspaceAccessGranted"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "user": f"{_NS}user",
            "workspace_id": f"{_NS}workspaceId",
            "app_slug": f"{_NS}appSlug",
            "token_expires_at": f"{_NS}tokenExpiresAt",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    user: Annotated[str, Field(description="User access was granted to.")] | None = None
    workspace_id: Annotated[str, Field(description="Workspace id.")] | None = None
    app_slug: Annotated[str, Field(description="App slug the access targets.")] | None = None
    token_expires_at: Annotated[str, Field(description="Token expiry, if known.")] | None = None


class WorkspaceProvisionFailed(_CodingEnvironmentEvent):
    """A provision attempt failed."""

    _class_uri: ClassVar[str] = f"{_NS}WorkspaceProvisionFailed"
    _name: ClassVar[str] = "WorkspaceProvisionFailed"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "user": f"{_NS}user",
            "workspace_id": f"{_NS}workspaceId",
            "message": f"{_NS}message",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    user: Annotated[str, Field(description="Owner user id.")] | None = None
    workspace_id: Annotated[str, Field(description="Workspace id if known, else the requested workspace name.")] | None = None
    message: Annotated[str, Field(description="String representation of the error.")] | None = None


class SandboxProcessOpened(_CodingEnvironmentEvent):
    """A process was started in a sandbox, with its input and output streamed
    to the caller. The record names the program and counts its arguments,
    never the arguments or the environment."""

    _class_uri: ClassVar[str] = f"{_NS}SandboxProcessOpened"
    _name: ClassVar[str] = "SandboxProcessOpened"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "workspace_id": f"{_NS}workspaceId",
            "program": f"{_NS}program",
            "argument_count": f"{_NS}argumentCount",
            "tty": f"{_NS}tty",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: Annotated[str, Field(description="Workspace id.")] | None = None
    program: Annotated[str, Field(description="The program run: the base name of the first argument.")] | None = None
    argument_count: Annotated[int, Field(description="How many arguments followed the program.")] | None = None
    tty: Annotated[bool, Field(description="Whether the process got a terminal.")] | None = None


class _CredentialEvent(_CodingEnvironmentEvent):
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "workspace_id": f"{_NS}workspaceId",
            "provider": f"{_NS}provider",
        }
    )
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: Annotated[str, Field(description="Workspace id.")] | None = None
    provider: Annotated[str, Field(description="The sandbox's credential provider.")] | None = None


class CredentialGranted(_CredentialEvent):
    """A credential was given to one sandbox: a secret of the secret service, a
    credential of the caller's own, or a person's own login. Its processes see
    a placeholder. The record names where the value comes from, never the
    value."""

    _class_uri: ClassVar[str] = f"{_NS}CredentialGranted"
    _name: ClassVar[str] = "CredentialGranted"
    _property_uris: ClassVar[dict] = _common_uris(
        {
            "workspace_id": f"{_NS}workspaceId",
            "provider": f"{_NS}provider",
            "profile": f"{_NS}profile",
            "kind": f"{_NS}credentialKind",
            "source": f"{_NS}source",
        }
    )

    profile: Annotated[str, Field(description="The provider profile of the credential.")] | None = None
    kind: Annotated[str, Field(description="secret, credential or login.")] | None = None
    source: Annotated[str, Field(description="Where the value comes from: the secret's key, or the caller's label; never the value.")] | None = None


class CredentialRotated(_CredentialEvent):
    """A credential a sandbox holds got a new value (never the value)."""

    _class_uri: ClassVar[str] = f"{_NS}CredentialRotated"
    _name: ClassVar[str] = "CredentialRotated"


class CredentialRevoked(_CredentialEvent):
    """A credential was detached from a sandbox and deleted."""

    _class_uri: ClassVar[str] = f"{_NS}CredentialRevoked"
    _name: ClassVar[str] = "CredentialRevoked"


# Rebuild models to resolve forward references
WorkspaceProvisioned.model_rebuild()
WorkspaceStarted.model_rebuild()
WorkspaceStopped.model_rebuild()
WorkspaceDeleted.model_rebuild()
WorkspaceAccessGranted.model_rebuild()
WorkspaceProvisionFailed.model_rebuild()
SandboxProcessOpened.model_rebuild()
CredentialGranted.model_rebuild()
CredentialRotated.model_rebuild()
CredentialRevoked.model_rebuild()
