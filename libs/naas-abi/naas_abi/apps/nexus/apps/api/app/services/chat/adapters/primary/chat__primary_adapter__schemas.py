from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from naas_abi.apps.nexus.apps.api.app.services.providers.model_catalog import (
    list_catalog_providers,
)
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr


def _valid_provider_types() -> list[str]:
    """Provider types accepted by chat: every marketplace AI provider id,
    plus platform-internal aliases. ``remote`` is only ever resolved server-side
    from an agent row; ChatService ignores it in a client-supplied payload."""
    return [p.provider_id for p in list_catalog_providers()] + ["custom", "abi", "remote"]


VALID_PROVIDER_TYPES = _valid_provider_types()


class MessageStep(BaseModel):
    tool_name: str
    prefix: str
    status: str
    input: str | None = None
    output: str | None = None


class MessageMetadataUpdate(BaseModel):
    execution_time: float | None = None
    steps: list[MessageStep] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    llm_model: str | None = None


class MessageFeedbackUpdate(BaseModel):
    """The owner's like or dislike of an answer; ``feedback=None`` clears it. The
    details are kept with a dislike only."""

    feedback: Literal["like", "dislike"] | None = None
    feedback_type: str | None = None
    feedback_detail: str | None = None
    feedback_severity: int | None = None


class ExportMessageMetadata(BaseModel):
    message_id: str
    execution_time: float | None = None
    steps: list[MessageStep] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


class ExportRequest(BaseModel):
    format: str = Field(default="txt", pattern="^(txt|json|md)$")
    messages_metadata: list[ExportMessageMetadata] = Field(default_factory=list)


class Message(BaseModel):
    id: str
    conversation_id: str | None = None
    role: Literal["user", "assistant", "system"]
    content: str
    agent: str | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime | None = None


class Conversation(BaseModel):
    id: str
    workspace_id: str
    user_id: str
    title: str = "New Conversation"
    agent: str = "aia"
    pinned: bool = False
    archived: bool = False
    messages: list[Message] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ConversationCreate(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    title: str = Field(default="New Conversation", min_length=1, max_length=200)
    agent: str = Field(default="aia", min_length=1, max_length=50)


class ProviderSelectionRequest(BaseModel):
    """What a chat request may say about its provider: which type and model.

    Endpoints, keys and account ids are never taken from a request: the server
    resolves them from the workspace's configuration (``resolve_provider``).
    A client that still sends them has them ignored.
    """

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default="", max_length=200)
    name: str = Field(default="", max_length=200)
    type: str
    enabled: bool = True
    model: str = Field(default="", max_length=200)
    llm_model: str | None = Field(default=None, max_length=200)

    def model_post_init(self, __context: Any) -> None:
        if self.type not in VALID_PROVIDER_TYPES:
            raise ValueError(
                f"Invalid provider type '{self.type}'. "
                f"Must be one of: {', '.join(sorted(VALID_PROVIDER_TYPES))}"
            )


class ProviderConfigRequest(BaseModel):
    """A provider as the server resolved it, endpoint and key included."""

    id: str
    name: str
    type: str
    enabled: bool
    endpoint: str | None = None
    api_key: str | None = None
    account_id: str | None = None
    model: str
    llm_model: str | None = None
    # Set by ``resolve_provider`` from a remote agent's row, never read from a
    # request: the workspace its run is placed in.
    _run_workspace_id: str | None = PrivateAttr(default=None)

    @property
    def run_workspace_id(self) -> str | None:
        return self._run_workspace_id

    def placed_in(self, workspace_id: str | None) -> ProviderConfigRequest:
        self._run_workspace_id = workspace_id
        return self

    def model_post_init(self, __context: Any) -> None:
        if self.type not in VALID_PROVIDER_TYPES:
            raise ValueError(
                f"Invalid provider type '{self.type}'. "
                f"Must be one of: {', '.join(sorted(VALID_PROVIDER_TYPES))}"
            )


class MessageRequest(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str = Field(..., max_length=100_000)
    images: list[str] | None = Field(None, max_length=10)
    agent: str | None = None


class DesktopResearchSource(BaseModel):
    url: str = Field(max_length=2048)
    title: str = Field(max_length=300)
    text: str = Field(min_length=1, max_length=6000)


class ChatRequest(BaseModel):
    conversation_id: str | None = Field(None, max_length=100)
    workspace_id: str | None = Field(None, max_length=100)
    message: str = Field(..., min_length=1, max_length=100_000)
    images: list[str] | None = Field(None, max_length=10)
    messages: list[MessageRequest] = Field(default_factory=list, max_length=200)
    agent: str = Field(default="aia", min_length=1, max_length=50)
    provider: ProviderSelectionRequest | None = None
    llm_model: str | None = Field(None, max_length=200)
    context: dict[str, Any] | None = None
    system_prompt: str | None = Field(None, max_length=50_000)
    search_enabled: bool = False
    desktop_research: list[DesktopResearchSource] | None = Field(None, max_length=2)
    # Assistant message id being re-run (chat "refresh" action). The prompt is
    # replayed as a brand new turn; nothing is deleted.
    regenerate_of: str | None = Field(None, max_length=100)


class ChatResponse(BaseModel):
    conversation_id: str
    message: Message
    context_used: list[str] = Field(default_factory=list)
    provider_used: str | None = None


class ChatIngestMyDriveFileRequest(BaseModel):
    source_path: str = Field(..., min_length=1, max_length=1000)
    workspace_id: str | None = Field(default=None, max_length=100)
    embedding_model: str = Field(default="text-embedding-3-small", min_length=1, max_length=200)
    embedding_dimension: int = Field(default=1536, ge=8, le=4096)


class ChatFileIngestionResponse(BaseModel):
    job_id: str | None = None
    status: str | None = None
    conversation_id: str
    source_path: str
    collection_name: str
    file_sha256: str
    cache_hit: bool
    chunks_count: int
    statuses: list[str] = Field(default_factory=list)
    embedding_model: str
    embedding_dimension: int


class ChatIngestionJobStatusResponse(BaseModel):
    job_id: str
    conversation_id: str
    workspace_id: str
    source_path: str
    status: str
    progress: int | None = None
    cache_hit: bool | None = None
    file_sha256: str | None = None
    collection_name: str | None = None
    chunks_count: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    attempt: int
    max_attempts: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


def to_conversation(row: Any, messages: list[Message] | None = None) -> Conversation:
    return Conversation(
        id=row.id,
        workspace_id=row.workspace_id,
        user_id=row.user_id,
        title=row.title,
        agent=row.agent,
        pinned=bool(getattr(row, "pinned", False)),
        archived=bool(getattr(row, "archived", False)),
        messages=messages or [],
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def to_message(row: Any) -> Message:
    return Message(
        id=row.id,
        conversation_id=row.conversation_id,
        role=row.role,
        content=row.content,
        agent=row.agent,
        metadata=json.loads(row.metadata_) if row.metadata_ else None,
        created_at=row.created_at,
    )
