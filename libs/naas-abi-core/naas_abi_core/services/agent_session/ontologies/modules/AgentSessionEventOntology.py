"""The audit events of ``agent_session`` (``EventService.emit``): start, prompt,
answer, cancel and close of a session, a start directly as the user on an
enrolled machine, the enrolment and removal of a machine, the create, update
and delete of a workspace profile, an offer refusal, the mint and revocation
of a session's MCP key (its id, never its value), and a file added to a
session's sandbox (its name and size, never its content). The session's own
events are in its store. No event holds a secret value."""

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
        "actor": f"{_NS}actor",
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
        "program": "program",
        "model": "model",
        "version": "version",
        "reason": "reason",
        "at": "refusedAt",
        "key_id": "keyId",
        "expires_at": "expiresAt",
        "by": "by",
        "turn_cancelled": "turnCancelled",
        "writer": "writer",
        "previous_writer": "previousWriter",
        "file_name": "fileName",
        "size": "size",
        "choice_count": "choiceCount",
        "outcome": "outcome",
        "scope": "scope",
        "host": "host",
        "port": "port",
        "login_id": "loginId",
        "login_kind": "loginKind",
        "change": "change",
        "container": "container",
        "previous_version": "previousVersion",
        "sandboxes_updated": "sandboxesUpdated",
        "sandboxes_failed": "sandboxesFailed",
        "sandboxes_pending": "sandboxesPending",
        "count": "count",
        "state": "state",
        "include_removed": "includeRemoved",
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
    actor: (
        Annotated[
            str,
            Field(
                description="The service account that acted on behalf of the user "
                "(a work agent's account), by id; none when the user acted."
            ),
        ]
        | None
    ) = None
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
    """A person cancelled the running turn: its owner, or an administrator of its
    workspace (``owner`` says whose it is)."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionCancelled"
    _name: ClassVar[str] = "AgentSessionCancelled"
    _property_uris: ClassVar[dict] = _uris("owner")
    _object_properties: ClassVar[set[str]] = set()

    owner: (
        Annotated[
            str,
            Field(
                description="The session's owner, when another person ended it (an "
                "administrator); none when its owner did."
            ),
        ]
        | None
    ) = None


class AgentSessionClosed(_AgentSessionEvent):
    """A person closed the session: its owner, or an administrator of its
    workspace (``owner`` says whose it is)."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionClosed"
    _name: ClassVar[str] = "AgentSessionClosed"
    _property_uris: ClassVar[dict] = _uris("owner")
    _object_properties: ClassVar[set[str]] = set()

    owner: (
        Annotated[
            str,
            Field(
                description="The session's owner, when another person ended it (an "
                "administrator); none when its owner did."
            ),
        ]
        | None
    ) = None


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


class _ProfileEvent(_AgentSessionEvent):
    _property_uris: ClassVar[dict] = _uris(
        "workspace_id", "profile_id", "program", "model", "version"
    )
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: (
        Annotated[str, Field(description="The workspace of the profile.")] | None
    ) = None
    profile_id: Annotated[str, Field(description="The agent profile.")] | None = None
    program: Annotated[str, Field(description="The profile's program.")] | None = None
    model: (
        Annotated[str, Field(description="The profile's model (canonical id).")] | None
    ) = None
    version: (
        Annotated[int, Field(description="The profile's stored version.")] | None
    ) = None


class AgentSessionProfileCreated(_ProfileEvent):
    """A Workspace Admin created a workspace profile."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionProfileCreated"
    _name: ClassVar[str] = "AgentSessionProfileCreated"


class AgentSessionProfileUpdated(_ProfileEvent):
    """A Workspace Admin changed a workspace profile."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionProfileUpdated"
    _name: ClassVar[str] = "AgentSessionProfileUpdated"


class AgentSessionProfileDeleted(_ProfileEvent):
    """A Workspace Admin deleted a workspace profile."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionProfileDeleted"
    _name: ClassVar[str] = "AgentSessionProfileDeleted"


class AgentSessionOfferRefused(_AgentSessionEvent):
    """A start, a prompt or a resume refused, or a live agent ended by the
    periodic check: the workspace does not offer agent sessions, or the profile's
    model, or the session's person may not use them any more."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionOfferRefused"
    _name: ClassVar[str] = "AgentSessionOfferRefused"
    _property_uris: ClassVar[dict] = _uris(
        "workspace_id", "profile_id", "model", "reason", "at"
    )
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: (
        Annotated[str, Field(description="The workspace of the session.")] | None
    ) = None
    profile_id: Annotated[str, Field(description="The agent profile.")] | None = None
    model: (
        Annotated[str, Field(description="The profile's model (canonical id).")] | None
    ) = None
    reason: (
        Annotated[
            str,
            Field(
                description="model_not_offered, feature_not_offered, or "
                "person_not_allowed (its person is suspended or lost the right)."
            ),
        ]
        | None
    ) = None
    at: (
        Annotated[
            str,
            Field(
                description="What was refused: start, prompt or resume; or check, the "
                "periodic check that ended a live agent."
            ),
        ]
        | None
    ) = None


class AgentSessionMcpKeyMinted(_AgentSessionEvent):
    """The runner minted a session key for an agent's ABI tools (MCP)."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionMcpKeyMinted"
    _name: ClassVar[str] = "AgentSessionMcpKeyMinted"
    _property_uris: ClassVar[dict] = _uris("key_id", "expires_at")
    _object_properties: ClassVar[set[str]] = set()

    key_id: (
        Annotated[str, Field(description="The key's id (never its value).")] | None
    ) = None
    expires_at: (
        Annotated[datetime.datetime, Field(description="When the key expires.")] | None
    ) = None


class AgentSessionMcpKeyRevoked(_AgentSessionEvent):
    """The runner revoked a session key: its agent stopped, or it was renewed."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionMcpKeyRevoked"
    _name: ClassVar[str] = "AgentSessionMcpKeyRevoked"
    _property_uris: ClassVar[dict] = _uris("key_id", "reason")
    _object_properties: ClassVar[set[str]] = set()

    key_id: (
        Annotated[str, Field(description="The key's id (never its value).")] | None
    ) = None
    reason: (
        Annotated[
            str,
            Field(
                description=(
                    "agent stopped, renewed, rotation failed or engine restart."
                )
            ),
        ]
        | None
    ) = None


class AgentSessionTakenOver(_AgentSessionEvent):
    """The owner took the agent over in its own terminal screen (TUI)."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionTakenOver"
    _name: ClassVar[str] = "AgentSessionTakenOver"
    _property_uris: ClassVar[dict] = _uris("turn_cancelled")
    _object_properties: ClassVar[set[str]] = set()

    turn_cancelled: (
        Annotated[bool, Field(description="Whether a running turn was cancelled.")]
        | None
    ) = None


class AgentSessionGivenBack(_AgentSessionEvent):
    """A terminal lease ended: the agent goes back to the session."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionGivenBack"
    _name: ClassVar[str] = "AgentSessionGivenBack"
    _property_uris: ClassVar[dict] = _uris("reason", "by")
    _object_properties: ClassVar[set[str]] = set()

    reason: (
        Annotated[
            str,
            Field(
                description=(
                    "button, tui_exit, no_browser, engine_stop, close or error."
                )
            ),
        ]
        | None
    ) = None
    by: Annotated[str, Field(description="Who ended it, or service.")] | None = None


class AgentSessionTerminalWriterChanged(_AgentSessionEvent):
    """The tab that has the keyboard of a taken-over session changed: tab ids
    only, never a terminal byte."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionTerminalWriterChanged"
    _name: ClassVar[str] = "AgentSessionTerminalWriterChanged"
    _property_uris: ClassVar[dict] = _uris("writer", "previous_writer")
    _object_properties: ClassVar[set[str]] = set()

    writer: (
        Annotated[str, Field(description="The tab that has the keyboard now.")] | None
    ) = None
    previous_writer: (
        Annotated[str, Field(description="The tab that had it.")] | None
    ) = None


class AgentSessionFileRead(_AgentSessionEvent):
    """ABI read a file of the sandbox of an agent session, at a path its agent
    gave: the file's name and its size, never its content."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionFileRead"
    _name: ClassVar[str] = "AgentSessionFileRead"
    _property_uris: ClassVar[dict] = _uris("file_name", "size")
    _object_properties: ClassVar[set[str]] = set()

    file_name: (
        Annotated[str, Field(description="The file's name in the sandbox.")] | None
    ) = None
    size: Annotated[int, Field(description="The file's size in bytes.")] | None = None


class AgentSessionFileAdded(_AgentSessionEvent):
    """A person added a file to the sandbox of an agent session (pasted,
    dropped or picked): its clean name and its size, never its content."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionFileAdded"
    _name: ClassVar[str] = "AgentSessionFileAdded"
    _property_uris: ClassVar[dict] = _uris("file_name", "size")
    _object_properties: ClassVar[set[str]] = set()

    file_name: (
        Annotated[str, Field(description="The file's name in the sandbox.")] | None
    ) = None
    size: Annotated[int, Field(description="The file's size in bytes.")] | None = None


class AgentSessionResumed(_AgentSessionEvent):
    """A person resumed a stopped session: its agent starts and loads it again."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionResumed"
    _name: ClassVar[str] = "AgentSessionResumed"
    _property_uris: ClassVar[dict] = _uris("workspace_id", "profile_id")
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: (
        Annotated[str, Field(description="The workspace of the session.")] | None
    ) = None
    profile_id: Annotated[str, Field(description="The agent profile.")] | None = None


class _QuestionEvent(_AgentSessionEvent):
    _property_uris: ClassVar[dict] = _uris("request_id", "choice_count")
    _object_properties: ClassVar[set[str]] = set()

    request_id: Annotated[str, Field(description="The question's request.")] | None = (
        None
    )
    choice_count: (
        Annotated[int, Field(description="How many choices it offers (0: free text).")]
        | None
    ) = None


class AgentSessionQuestionAsked(_QuestionEvent):
    """A session's agent asked its owner a question (the MCP tool ``ask``): its
    request and how many choices, never the question's text."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionQuestionAsked"
    _name: ClassVar[str] = "AgentSessionQuestionAsked"


class AgentSessionQuestionWithdrawn(_QuestionEvent):
    """The asker withdrew its open question before an answer came."""

    _class_uri: ClassVar[str] = f"{_NS}AgentSessionQuestionWithdrawn"
    _name: ClassVar[str] = "AgentSessionQuestionWithdrawn"


class AccessRequestAnswered(_AgentSessionEvent):
    """An access request of a session's sandbox (a host it asked to reach) was
    approved or rejected: by an approver, or rejected by the session's owner."""

    _class_uri: ClassVar[str] = f"{_NS}AccessRequestAnswered"
    _name: ClassVar[str] = "AccessRequestAnswered"
    _property_uris: ClassVar[dict] = _uris(
        "request_id", "outcome", "scope", "host", "port"
    )
    _object_properties: ClassVar[set[str]] = set()

    request_id: Annotated[str, Field(description="The access request.")] | None = None
    outcome: Annotated[str, Field(description="approved or rejected.")] | None = None
    scope: (
        Annotated[str, Field(description="sandbox, workspace or project, if approved.")]
        | None
    ) = None
    host: Annotated[str, Field(description="The host asked for.")] | None = None
    port: Annotated[int, Field(description="The port asked for.")] | None = None


class _LoginEvent(_AgentSessionEvent):
    _property_uris: ClassVar[dict] = _uris("login_id", "login_kind", "change")
    _object_properties: ClassVar[set[str]] = set()

    login_id: (
        Annotated[str, Field(description="The login (never its token).")] | None
    ) = None
    login_kind: (
        Annotated[str, Field(description="The agent kind the login is for.")] | None
    ) = None
    change: (
        Annotated[
            str,
            Field(description="What changed: token, name, token,name (both) or order."),
        ]
        | None
    ) = None


class LoginCreated(_LoginEvent):
    """A person added their own login for an agent kind (stored sealed)."""

    _class_uri: ClassVar[str] = f"{_NS}LoginCreated"
    _name: ClassVar[str] = "LoginCreated"


class LoginUpdated(_LoginEvent):
    """A person changed their own login: a new token, a new name, or the order
    of their logins of a kind."""

    _class_uri: ClassVar[str] = f"{_NS}LoginUpdated"
    _name: ClassVar[str] = "LoginUpdated"


class LoginDeleted(_LoginEvent):
    """A person removed their own login and its sealed token."""

    _class_uri: ClassVar[str] = f"{_NS}LoginDeleted"
    _name: ClassVar[str] = "LoginDeleted"


class SandboxPolicyUpdated(_AgentSessionEvent):
    """The sandbox policy of a container (the hosts its sandboxes may reach)
    was saved, and its sandboxes' policies written."""

    _class_uri: ClassVar[str] = f"{_NS}SandboxPolicyUpdated"
    _name: ClassVar[str] = "SandboxPolicyUpdated"
    _property_uris: ClassVar[dict] = _uris(
        "container",
        "version",
        "previous_version",
        "sandboxes_updated",
        "sandboxes_failed",
        "sandboxes_pending",
    )
    _object_properties: ClassVar[set[str]] = set()

    container: Annotated[str, Field(description="The container.")] | None = None
    version: Annotated[int, Field(description="The new version.")] | None = None
    previous_version: (
        Annotated[int, Field(description="The version before.")] | None
    ) = None
    sandboxes_updated: (
        Annotated[int, Field(description="Sandboxes written.")] | None
    ) = None
    sandboxes_failed: (
        Annotated[int, Field(description="Sandboxes whose write failed.")] | None
    ) = None
    sandboxes_pending: (
        Annotated[int, Field(description="Sandboxes still to write.")] | None
    ) = None


class AllSessionsListed(_AgentSessionEvent):
    """A platform administrator listed every user's sessions."""

    _class_uri: ClassVar[str] = f"{_NS}AllSessionsListed"
    _name: ClassVar[str] = "AllSessionsListed"
    _property_uris: ClassVar[dict] = _uris("workspace_id", "state", "count")
    _object_properties: ClassVar[set[str]] = set()

    workspace_id: (
        Annotated[str, Field(description="The workspace filter, if any.")] | None
    ) = None
    state: Annotated[str, Field(description="The state filter, if any.")] | None = None
    count: Annotated[int, Field(description="How many sessions it got.")] | None = None


class AllAgentsStopped(_AgentSessionEvent):
    """A platform administrator stopped all agents: every live agent ended, and
    none starts until they are allowed again."""

    _class_uri: ClassVar[str] = f"{_NS}AllAgentsStopped"
    _name: ClassVar[str] = "AllAgentsStopped"
    _property_uris: ClassVar[dict] = _uris("reason", "count")
    _object_properties: ClassVar[set[str]] = set()

    reason: Annotated[str, Field(description="Why, in their words.")] | None = None
    count: (
        Annotated[int, Field(description="How many live agents it ended.")] | None
    ) = None


class AllAgentsAllowedAgain(_AgentSessionEvent):
    """A platform administrator allowed the agents again after a stop of all."""

    _class_uri: ClassVar[str] = f"{_NS}AllAgentsAllowedAgain"
    _name: ClassVar[str] = "AllAgentsAllowedAgain"
    _property_uris: ClassVar[dict] = _uris("reason")
    _object_properties: ClassVar[set[str]] = set()

    reason: Annotated[str, Field(description="Why, in their words.")] | None = None


class AllMachinesListed(_AgentSessionEvent):
    """A platform administrator listed every user's enrolled machines."""

    _class_uri: ClassVar[str] = f"{_NS}AllMachinesListed"
    _name: ClassVar[str] = "AllMachinesListed"
    _property_uris: ClassVar[dict] = _uris("include_removed", "count")
    _object_properties: ClassVar[set[str]] = set()

    include_removed: (
        Annotated[bool, Field(description="Whether removed machines were listed.")]
        | None
    ) = None
    count: Annotated[int, Field(description="How many machines it got.")] | None = None
