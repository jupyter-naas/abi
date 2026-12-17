from __future__ import annotations

# Standard library imports for type hints
import atexit
import concurrent.futures
import inspect
import json
import os
import re
import threading
import time as time_module
import uuid
from collections.abc import Callable, Generator, Sequence
from contextvars import copy_context

# Dataclass imports for configuration
from dataclasses import dataclass, field
from enum import Enum
from queue import Empty, Queue
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    ClassVar,
    Literal,
    Union,
    cast,
)
from urllib.parse import urlsplit

import pydash as pd
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool, Tool, ToolException, tool
from langgraph.prebuilt import InjectedState
from naas_abi_core.models.Model import ChatModel
from naas_abi_core.utils.Expose import Expose
from naas_abi_core.utils.Logger import logger

# Pydantic imports for schema validation (keep - it's already loaded by other modules)
from pydantic import BaseModel, Field

# Only import heavy modules for type checking
if TYPE_CHECKING:
    from fastapi import APIRouter
    from langchain_core.runnables import Runnable
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.graph.state import CompiledStateGraph

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import START, StateGraph
from langgraph.graph.message import MessagesState
from langgraph.types import Command
from naas_abi_core.engine.context import (
    get_default_agent_checkpointer,
    get_default_event_service,
)
from naas_abi_core.services.agent.confirmation import TurnTrust, agent_turn_trust
from naas_abi_core.services.agent.context import (
    DOCUMENTS_RECURSION_LIMIT,
    SLIDES_RECURSION_LIMIT,
    agent_chat_id,
    agent_container,
    agent_user_id,
    coder_workspace_base,
    documents_step_limit_message,
    documents_turn_active,
    slides_step_limit_message,
    slides_turn_active,
    tool_scope_refused,
)
from naas_abi_core.services.agent.ontologies.modules.AgentEventOntology import (
    AgentAIMessageEmitted,
    AgentInvocationCompleted,
    AgentModelCalled,
    AgentRouted,
    AgentToolCalled,
    AgentToolResponded,
    AgentUserMessageReceived,
)
from naas_abi_core.services.agent.OwnerBoundSaver import OwnerBoundSaver
from naas_abi_core.services.agent.thread_owner_stores import (
    InMemoryThreadOwners,
    PostgresThreadOwners,
)
from naas_abi_core.services.agent.thread_owners import (
    CLAIM_RACE_MESSAGE,
    FOREIGN_THREAD_MESSAGE,
    NO_CALLER_MESSAGE,
    NoMemoryCaller,
    ThreadClaimRace,
    ThreadNotOwned,
    memory_config,
)
from naas_abi_core.services.cache.CacheFactory import CacheFactory
from naas_abi_core.services.cache.CachePort import DataType
from sse_starlette.sse import EventSourceResponse

from .tools.default_tools import default_tools
from .tools.utils import can_bind_tools
from .tools.workspace_tools import REQUIRES_WORKSPACE_KEY

cache = CacheFactory.CacheFS_find_storage(subpath="agent")

_shared_checkpointer: BaseCheckpointSaver | None = None
_shared_checkpointer_url: str | None = None
_shared_postgres_connection: Any | None = None
_shared_checkpointer_lock = threading.Lock()
# The last time the shared POSTGRES_URL memory could not be built: (url, monotonic).
_shared_postgres_failure: tuple[str, float] | None = None
# How long adoption waits before connecting again after a failure.
SHARED_POSTGRES_RETRY_SECONDS = 30.0


def _close_shared_checkpointer() -> None:
    global _shared_checkpointer
    global _shared_checkpointer_url
    global _shared_postgres_connection

    global _shared_postgres_failure

    conn = _shared_postgres_connection
    _shared_postgres_failure = None
    _shared_checkpointer = None
    _shared_checkpointer_url = None
    _shared_postgres_connection = None

    if conn is None:
        return

    try:
        if getattr(conn, "closed", False) is False:
            conn.close()
            logger.debug("Closed shared PostgreSQL checkpointer connection")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Failed to close shared checkpointer connection: {e}")


def close_shared_checkpointer() -> None:
    with _shared_checkpointer_lock:
        _close_shared_checkpointer()


def _reset_shared_checkpointer_for_tests() -> None:
    close_shared_checkpointer()


atexit.register(_close_shared_checkpointer)


_REFUSAL_MESSAGE = (
    "The model declined this request (safety refusal). "
    "Rephrase it or switch to another model."
)


def _surface_refusal(response: AIMessage) -> AIMessage:
    """Turn an empty ``stop_reason: "refusal"`` answer into a visible message.

    Anthropic safety classifiers can stop a response with HTTP 200 and
    ``stop_reason: "refusal"``; without this the chat shows an empty bubble.
    Partial text, if any, is kept as-is.
    """
    metadata = getattr(response, "response_metadata", None) or {}
    if metadata.get("stop_reason") != "refusal":
        return response
    logger.warning(
        "Model refused the request (stop_reason=refusal, stop_details=%s)",
        metadata.get("stop_details"),
    )
    if response.text().strip() or response.tool_calls:
        return response
    return AIMessage(
        content=_REFUSAL_MESSAGE,
        id=response.id,
        response_metadata=dict(metadata),
    )


THREAD_NOT_OWNED_MESSAGE = FOREIGN_THREAD_MESSAGE


def tool_error_message(tool_name: str, exc: BaseException) -> str:
    """What the model, and so the chat, reads when ``tool_name`` fails.

    Kept: a ``ToolException`` (how a tool tells the model what went wrong) and
    IAM's refusal (it names the action refused). A pydantic ``ValidationError``
    (arguments the tool's schema refuses) is told by field and reason, never by
    value. Any other exception, ``ValueError`` and its library subclasses
    included (a URL with its credentials, an address, bytes), is named by its
    type only: its text stays in the server log (#904, Cn7)."""
    if isinstance(exc, ToolException) or _iam_refusal(exc):
        return f"Tool call {tool_name} failed: {exc!s}"
    reasons = _validation_reasons(exc)
    if reasons is not None:
        return f"Tool call {tool_name} failed: invalid arguments: {reasons}"
    return (
        f"Tool call {tool_name} failed ({type(exc).__name__}). "
        "The details are in the server log."
    )


def _iam_refusal(exc: BaseException) -> bool:
    """IAM's refusal names the action refused, which the model may report."""
    try:
        from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
    except ImportError:  # pragma: no cover - IAM ships with core
        return False
    return isinstance(exc, PermissionDeniedError)


def _validation_reasons(exc: BaseException) -> str | None:
    """``field: reason`` of each error of a pydantic ``ValidationError``, without
    the input values; None for any other exception."""
    try:
        from pydantic import ValidationError
    except ImportError:  # pragma: no cover - pydantic ships with core
        return None
    if not isinstance(exc, ValidationError):
        return None
    reasons = []
    for error in exc.errors(
        include_url=False, include_input=False, include_context=False
    ):
        where = ".".join(str(part) for part in error.get("loc", ())) or "arguments"
        reasons.append(f"{where}: {error.get('msg', 'invalid')}")
    return "; ".join(reasons) or "invalid"


def _friendly_model_invoke_error(exc: BaseException) -> str:
    """One-line human error. Never dump raw provider JSON into the chat bubble."""
    if isinstance(exc, NoMemoryCaller):
        return NO_CALLER_MESSAGE
    if isinstance(exc, ThreadClaimRace):
        return CLAIM_RACE_MESSAGE
    if isinstance(exc, ThreadNotOwned):
        return str(exc) or THREAD_NOT_OWNED_MESSAGE
    text = str(exc or "").strip()
    lowered = text.lower()
    if "recursion limit" in lowered:
        if slides_turn_active():
            return slides_step_limit_message()
        if documents_turn_active():
            return documents_step_limit_message()
        return (
            "The agent hit its step limit before finishing. "
            "Try a smaller request, or continue from what already landed."
        )
    if (
        "429" in text
        or "rate-limited" in lowered
        or "rate limited" in lowered
        or "temporarily rate-limited" in lowered
    ):
        return "This model is rate limited. Pick another model in the agent menu and try again."
    if (
        "contextwindowexceeded" in lowered.replace(" ", "")
        or "context window" in lowered
        or "maximum context length" in lowered
    ):
        if slides_turn_active():
            return (
                "This deck is too large to load in one read. "
                "Use list_slides_sections and write_slides_sections; "
                "do not read_file the whole deck.html."
            )
        if documents_turn_active():
            return (
                "This document is too large to load in one read. "
                "Use list_document_sections and write_document_sections; "
                "do not read_file the whole document.html."
            )
        return (
            "This request exceeded the model's context window. "
            "Do not load whole files with embedded images, then try again."
        )
    if "timed out" in lowered or "timeouterror" in lowered.replace(" ", ""):
        if documents_turn_active():
            return (
                "The model timed out on this step. Use apply_documents_template "
                "for a theme or template, or apply_document_commands to fill "
                "the open template. Do not read_file document.html."
            )
        if slides_turn_active():
            return (
                "The model timed out on this step. Write a few slides, then stop. "
                "Do not read_file the whole deck.html."
            )
        return "The model timed out. Try a smaller request."
    if (
        "error code:" in lowered
        or "provider returned error" in lowered
        or (len(text) > 160 and ("{" in text or "'error'" in text or '"error"' in text))
    ):
        return "The model provider failed. Pick another model and try again."
    return text or "The model provider failed. Pick another model and try again."


# Documents/Slides ChatOpenAI registrations often use timeout=120 and
# max_retries=3. Those retries stack to ~8 minutes on one hung generation.
_OFFICE_MODEL_INVOKE_TIMEOUT_S = 90.0


def _office_chat_model_bind_kwargs() -> dict[str, float]:
    """HTTP timeout only. Completions.create rejects max_retries."""
    return {"timeout": _OFFICE_MODEL_INVOKE_TIMEOUT_S}


def _invoke_office_chat_model(chat_model: Any, messages: list[Any]) -> BaseMessage:
    """One attempt, 90s cap. Do not let provider retries sit until the gateway dies."""
    bound = chat_model
    bind = getattr(chat_model, "bind", None)
    if callable(bind):
        try:
            bound = bind(**_office_chat_model_bind_kwargs())
        except Exception:  # noqa: BLE001
            bound = chat_model
    ctx = copy_context()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(ctx.run, bound.invoke, messages)
        try:
            return future.result(timeout=_OFFICE_MODEL_INVOKE_TIMEOUT_S)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise TimeoutError(
                f"Request timed out after {_OFFICE_MODEL_INVOKE_TIMEOUT_S:.0f}s"
            ) from exc
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


# View-only shrink of prior ToolMessages before invoke. Not Claude Code /compact
# (that is an LLM summary slash command). This is their microcompact idea:
# clear old tool dumps so the next API call is smaller. Does not mutate
# checkpointed state. stream_invoke also caps tool_response frames so the
# chat meter does not sum a 158K dump.
_MAX_TOOL_RESULT_CHARS = 8_000
_OLD_TOOL_RESULT_STUB = (
    "[Old tool result cleared. Call the tool again if you need the full content.]"
)


def _tool_message_name(message: ToolMessage) -> str:
    name = getattr(message, "name", None)
    return name if isinstance(name, str) else ""


def _tool_content_chars(content: Any) -> int:
    if content is None:
        return 0
    if isinstance(content, str):
        return len(content)
    if isinstance(content, (list, tuple)):
        return sum(_tool_content_chars(part) for part in content)
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return len(text)
        return len(json.dumps(content, default=str))
    return len(str(content))


def _truncate_tool_content(content: Any, max_chars: int) -> Any:
    if isinstance(content, str):
        if len(content) <= max_chars:
            return content
        return content[:max_chars] + "\n...[truncated]..."
    if _tool_content_chars(content) <= max_chars:
        return content
    return _OLD_TOOL_RESULT_STUB


def _copy_tool_message(message: ToolMessage, content: Any) -> ToolMessage:
    kwargs: dict[str, Any] = {
        "content": content,
        "tool_call_id": message.tool_call_id,
    }
    name = getattr(message, "name", None)
    if name is not None:
        kwargs["name"] = name
    mid = getattr(message, "id", None)
    if mid is not None:
        kwargs["id"] = mid
    extra = getattr(message, "additional_kwargs", None)
    if extra:
        kwargs["additional_kwargs"] = dict(extra)
    return ToolMessage(**kwargs)


_THINKING_BLOCK_TYPES = ("thinking", "redacted_thinking")


def _has_thinking_blocks(messages: list[AnyMessage]) -> bool:
    for message in messages:
        if not isinstance(message, AIMessage) or not isinstance(message.content, list):
            continue
        for block in message.content:
            if isinstance(block, dict) and block.get("type") in _THINKING_BLOCK_TYPES:
                return True
    return False


def _cap_tool_messages(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Cap each ToolMessage on its own content only, so its view never changes."""
    changed = False
    out: list[AnyMessage] = []
    for message in messages:
        if (
            isinstance(message, ToolMessage)
            and not _tool_message_name(message).startswith("transfer_to_")
            and _tool_content_chars(message.content) > _MAX_TOOL_RESULT_CHARS
        ):
            out.append(
                _copy_tool_message(
                    message,
                    _truncate_tool_content(message.content, _MAX_TOOL_RESULT_CHARS),
                )
            )
            changed = True
            continue
        out.append(message)
    return out if changed else messages


def compact_old_tool_messages(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Stub prior-turn ToolMessages; keep last list + last write; cap current-turn size.

    ``transfer_to_*`` results stay as-is (handoff pairing). The last ``list_*``
    and last ``write_*`` / ``replace_in_*`` stay so the model still sees the
    current outline and the last successful write. Those two, and any current-
    turn result, are truncated if they exceed ``_MAX_TOOL_RESULT_CHARS``.

    Preserved thinking: once the history carries thinking blocks (Claude Opus
    5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1), a block is valid only if every
    message before it is byte-identical to when it was produced; an edited
    prefix is a 400 on enforced accounts. Stubbing prior-turn results would
    rewrite that prefix on every new user turn, so in that case each result is
    only capped on its own content, which yields the same view on every request.
    """
    if not messages:
        return messages
    if _has_thinking_blocks(messages):
        return _cap_tool_messages(messages)

    last_human = -1
    last_list = -1
    last_write = -1
    for i, message in enumerate(messages):
        if isinstance(message, HumanMessage):
            last_human = i
        elif isinstance(message, ToolMessage):
            name = _tool_message_name(message)
            if name.startswith("transfer_to_"):
                continue
            if name.startswith("list_"):
                last_list = i
            elif name.startswith(("write_", "replace_in_")):
                last_write = i

    changed = False
    out: list[AnyMessage] = []
    for i, message in enumerate(messages):
        if not isinstance(message, ToolMessage):
            out.append(message)
            continue
        name = _tool_message_name(message)
        if name.startswith("transfer_to_"):
            out.append(message)
            continue
        keep_identity = i == last_list or i == last_write
        current_turn = i > last_human
        chars = _tool_content_chars(message.content)
        if keep_identity or current_turn:
            if chars <= _MAX_TOOL_RESULT_CHARS:
                out.append(message)
                continue
            out.append(
                _copy_tool_message(
                    message,
                    _truncate_tool_content(message.content, _MAX_TOOL_RESULT_CHARS),
                )
            )
            changed = True
            continue
        if chars == 0 or message.content == _OLD_TOOL_RESULT_STUB:
            out.append(message)
            continue
        out.append(_copy_tool_message(message, _OLD_TOOL_RESULT_STUB))
        changed = True
    return out if changed else messages


def create_checkpointer() -> BaseCheckpointSaver:
    """Create a checkpointer based on environment configuration.

    Inside a loaded engine, returns the engine's agent checkpointer (the
    Document Service, shared by every agent). Outside one, returns a
    PostgreSQL-backed checkpointer if POSTGRES_URL is set, otherwise an
    in-memory checkpointer. Each binds every thread to its owner
    (``OwnerBoundSaver``). Only the in-memory one, which serves this process
    alone, keeps memory for a call for nobody, so a script still remembers; a
    script on ``POSTGRES_URL`` runs as a principal (``use_call_context``).
    """
    engine_checkpointer = get_default_agent_checkpointer()
    if engine_checkpointer is not None:
        return engine_checkpointer

    postgres_url = os.getenv("POSTGRES_URL")

    if postgres_url:
        with _shared_checkpointer_lock:
            shared = _shared_postgres(postgres_url, attempts=3)
        if shared is not None:
            return shared

        # Fallback to in-memory checkpointer. POSTGRES_URL names memory every
        # caller of this process shares: none for a call for nobody here either.
        return _in_memory_checkpointer(anonymous=False)
    else:
        # logger.debug(
        #     "Using in-memory checkpointer (set POSTGRES_URL for persistent memory)"
        # )
        return _in_memory_checkpointer(anonymous=True)


def _shared_postgres(postgres_url: str, *, attempts: int) -> BaseCheckpointSaver | None:
    """The shared ``POSTGRES_URL`` memory, built on first use (``attempts``
    connections, 2 s apart); None when it cannot be built, the failure recorded
    (``shared_postgres_checkpointer`` waits before trying again). Hold
    ``_shared_checkpointer_lock``."""
    global _shared_checkpointer
    global _shared_checkpointer_url
    global _shared_postgres_connection
    global _shared_postgres_failure

    if _shared_checkpointer is not None and _shared_checkpointer_url == postgres_url:
        return _shared_checkpointer
    if _shared_checkpointer is not None and _shared_checkpointer_url is not None:
        logger.warning(
            "POSTGRES_URL changed at runtime, recreating shared checkpointer"
        )
        _close_shared_checkpointer()

    try:
        import time

        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg import Connection
        from psycopg.rows import dict_row

        # Try connection with retries (PostgreSQL might still be starting)
        for attempt in range(attempts):
            try:
                # Create connection with proper configuration (matching from_conn_string)
                conn = Connection.connect(
                    postgres_url,
                    autocommit=True,
                    prepare_threshold=0,
                    row_factory=dict_row,
                )
                postgres = PostgresSaver(conn)

                # Setup tables if they don't exist
                postgres.setup()
                owners = PostgresThreadOwners(
                    conn, lock=getattr(postgres, "lock", None)
                )
                owners.setup()
                # Shared by every caller of this process (a legacy engine
                # without NATS too): no memory for a call for nobody.
                checkpointer = OwnerBoundSaver(postgres, owners)

                _shared_checkpointer = checkpointer
                _shared_checkpointer_url = postgres_url
                _shared_postgres_connection = conn
                _shared_postgres_failure = None
                return checkpointer

            except Exception:
                if attempt < attempts - 1:
                    logger.warning(
                        f"PostgreSQL connection attempt {attempt + 1} failed, retrying in 2 seconds..."
                    )
                    time.sleep(2)
                else:
                    raise

    except ImportError:
        logger.error(
            "PostgreSQL checkpointer requested but langgraph.checkpoint.postgres not available. Falling back to in-memory."
        )
    except Exception as e:  # noqa: BLE001
        # The URL carries the password: log its host only, and take
        # the URL out of the driver's message (a DSN error echoes it).
        error_msg = str(e).replace(postgres_url, "[POSTGRES_URL]")
        if "nodename nor servname provided" in error_msg:
            logger.error(
                "PostgreSQL connection failed - cannot resolve hostname. Check if PostgreSQL is running and hostname is correct in POSTGRES_URL "
                f"(host: {urlsplit(postgres_url).hostname})"
            )
            logger.error(
                "Hint: If running outside Docker, use 'localhost' instead of 'postgres' in POSTGRES_URL"
            )
        else:
            logger.error(f"Failed to initialize PostgreSQL checkpointer: {error_msg}")
        logger.error("Falling back to in-memory checkpointer")
    _shared_postgres_failure = (postgres_url, time_module.monotonic())
    return None


def _in_memory_checkpointer(*, anonymous: bool) -> BaseCheckpointSaver:
    """This process's own memory, each thread bound to its owner. ``anonymous``:
    keep memory for a call for nobody (a standalone script's)."""
    return OwnerBoundSaver(MemorySaver(), InMemoryThreadOwners(), anonymous=anonymous)


def shared_postgres_checkpointer() -> BaseCheckpointSaver | None:
    """The agents' shared ``POSTGRES_URL`` memory, built here when no agent has
    built it yet (agents are built lazily, after a turn binds its memory). One
    connection attempt, no sleep; a failure is recorded, and none is tried
    again for ``SHARED_POSTGRES_RETRY_SECONDS``. None when ``POSTGRES_URL`` is
    unset or the memory cannot be reached."""
    postgres_url = os.getenv("POSTGRES_URL")
    if not postgres_url:
        return None
    with _shared_checkpointer_lock:
        if (
            _shared_checkpointer is not None
            and _shared_checkpointer_url == postgres_url
        ):
            return _shared_checkpointer
        failure = _shared_postgres_failure
        if (
            failure is not None
            and failure[0] == postgres_url
            and time_module.monotonic() - failure[1] < SHARED_POSTGRES_RETRY_SECONDS
        ):
            return None
        return _shared_postgres(postgres_url, attempts=1)


class AgentSharedState:
    _thread_id: str
    _current_active_agent: str | None
    _supervisor_agent: str | None
    _requesting_help: bool
    _active_agent_by_thread: dict[str, str | None]

    def __init__(
        self,
        thread_id: str | None = None,
        current_active_agent: str | None = None,
        supervisor_agent: str | None = None,
    ):
        # No thread given: a fresh one, never a shared default, whose memory
        # another caller without a thread would read.
        if thread_id is None:
            thread_id = str(uuid.uuid4())
        assert isinstance(thread_id, str)

        self._thread_id = thread_id
        self._current_active_agent = current_active_agent
        self._supervisor_agent = supervisor_agent
        self._requesting_help = False
        self._active_agent_by_thread = {thread_id: current_active_agent}

    @property
    def thread_id(self) -> str:
        return self._thread_id

    def set_thread_id(self, thread_id: str):
        if thread_id == self._thread_id:
            return
        # Persist current routing for the outgoing thread.
        self._active_agent_by_thread[self._thread_id] = self._current_active_agent
        self._thread_id = thread_id
        # Restore routing for the incoming thread (None if never seen).
        self._current_active_agent = self._active_agent_by_thread.get(thread_id)

    @property
    def current_active_agent(self) -> str | None:
        return self._current_active_agent

    def set_current_active_agent(self, agent_name: str | None):
        if agent_name is None:
            self._current_active_agent = None
        else:
            self._current_active_agent = Agent.validate_name(agent_name)
        self._active_agent_by_thread[self._thread_id] = self._current_active_agent

    @property
    def supervisor_agent(self) -> str | None:
        return self._supervisor_agent

    def set_supervisor_agent(self, agent_name: str | None):
        if agent_name is None:
            self._supervisor_agent = None
        else:
            self._supervisor_agent = Agent.validate_name(agent_name)

    @property
    def requesting_help(self) -> bool:
        return self._requesting_help

    def set_requesting_help(self, requesting_help: bool):
        self._requesting_help = requesting_help


class ABIAgentState(MessagesState):
    system_prompt: str
    # Routing state persisted through the LangGraph checkpointer so that agent
    # delegation survives across separate HTTP turns (each turn rebuilds the
    # agent tree with a fresh AgentSharedState, so in-memory routing alone is
    # lost between requests).
    current_active_agent: str | None
    supervisor_agent: str | None


@dataclass
class Event:
    payload: Any = field()


@dataclass
class ToolUsageEvent(Event):
    pass


@dataclass
class ToolResponseEvent(Event):
    # False when the tool's output must not be listed as chat sources: a tool
    # opts out with ``metadata={"chat_source": False}`` (internal lookups whose
    # URLs are identifiers, not references).
    chat_source: bool = True


@dataclass
class AIMessageEvent(Event):
    agent_name: str


@dataclass
class FinalStateEvent(Event):
    pass


@dataclass
class CallModelEvent(Event):
    agent_name: str


@dataclass
class AgentRoutingEvent(Event):
    agent_name: str


@dataclass
class AgentConfiguration:
    on_tool_usage: Callable[[AnyMessage], None] = field(
        default_factory=lambda: lambda _: None
    )
    on_tool_response: Callable[[AnyMessage], None] = field(
        default_factory=lambda: lambda _: None
    )
    on_ai_message: Callable[[AnyMessage, str], None] = field(
        default_factory=lambda: lambda _, __: None
    )
    on_agent_calling: Callable[[str], None] = field(
        default_factory=lambda: lambda _: None
    )
    on_agent_routing: Callable[[str], None] = field(
        default_factory=lambda: lambda _: None
    )
    system_prompt: str | Callable[[list[AnyMessage]], str] = field(
        default="You are a helpful assistant. If a tool you used did not return the result you wanted, look for another tool that might be able to help you. If you don't find a suitable tool. Just output 'I DONT KNOW'"
    )

    def get_system_prompt(self, messages: list[AnyMessage]) -> str:
        return (
            self.system_prompt(messages)
            if callable(self.system_prompt)
            else self.system_prompt
        )


class CompletionQuery(BaseModel):
    prompt: str = Field(..., description="The prompt to send to the agent")
    thread_id: str | int = Field(
        ..., description="The thread ID to use for the conversation"
    )


class Agent(Expose):
    """An Agent class that orchestrates interactions between a language model and tools.

    Performance Features:
        • Lazy Initialization: Efficient resource utilization through lazy loading
        • Connection Pooling: Optimized database connections for memory backends
        • Parallel Execution: Concurrent tool execution where dependencies allow
        • Caching: Intelligent caching of tool results and model responses
        • Resource Management: Proper cleanup and resource management

    Attributes:
        _name (str): Unique identifier for the agent
        _description (str): Human-readable description of the agent's purpose
        _chat_model (BaseChatModel): The underlying language model with tool binding
        _chat_model_with_tools (Runnable): Language model configured with available tools
        _tools (list[Union[Tool, Agent]]): Original list of provided tools and agents
        _structured_tools (list[Union[Tool, BaseTool]]): Processed and validated tools
        _tools_by_name (dict[str, Union[Tool, BaseTool]]): Tool lookup dictionary
        _native_tools (list[dict]): Native tools compatible with the language model
        _agents (list[Agent]): List of sub-agents for delegation
        _checkpointer (BaseCheckpointSaver): Memory backend for conversation persistence
        _state (AgentSharedState): Shared state management for conversation threads
        graph (CompiledStateGraph): Compiled workflow graph for conversation execution
        _configuration (AgentConfiguration): Configuration settings for agent behavior
        _event_queue (Queue): Event queue for real-time event streaming
        _chat_model_output_version (str|None): Version identifier for model output format
    """

    # Per-agent step budget, declared here so subclasses can raise it and the
    # per-request copy in ``duplicate`` can carry it over. 0 means "leave
    # LangGraph's default alone", which is why every read guards on ``> 0``.
    recursion_limit: int = 0

    _name: str
    _description: str

    _chat_model: BaseChatModel
    _chat_model_with_tools: Runnable[
        Any
        | str
        | Sequence[BaseMessage | list[str] | tuple[str, str] | str | dict[str, Any]],
        BaseMessage,
    ]
    _chat_model_without_workspace_tools: Runnable[
        Any
        | str
        | Sequence[BaseMessage | list[str] | tuple[str, str] | str | dict[str, Any]],
        BaseMessage,
    ]
    _tools: list[Tool | BaseTool | Agent]
    _original_tools: list[Tool | BaseTool | Agent]
    _tools_by_name: dict[str, Tool | BaseTool]
    _native_tools: list[dict]
    _enable_default_tools: bool

    # An agent can have other agents.
    # He will be responsible to load them as tools.
    _agents: list[Agent] = []

    # Opt-in: when True, this agent is a *sequential supervisor*. Its sub-agents
    # return control to it when they finish (instead of ending the turn), so it can
    # delegate to them one after another in a single turn. Applied in __init__ so it
    # survives per-request reconstruction (as_api / duplicate rebuild fresh state).
    sequential_supervisor: bool = False

    # Set on a *sub-agent instance* by a sequential_supervisor parent to the parent's
    # name. Purely per-instance (never the shared state, which is tree-wide and would
    # corrupt sibling agents). When set, call_model returns control to that supervisor
    # on completion instead of ending the turn.
    _returns_to_supervisor: str | None = None

    _chekpointer: BaseCheckpointSaver
    _state: AgentSharedState

    graph: CompiledStateGraph
    _workflow: StateGraph
    _configuration: AgentConfiguration

    _on_tool_usage: Callable[[AnyMessage], None]
    _on_tool_response: Callable[[AnyMessage], None]
    _on_ai_message: Callable[[AnyMessage, str], None]

    # Avent queue used to stream tool usage and responses.
    _event_queue: Queue

    _chat_model_output_version: str | None = None
    _markdown_pretty_display: bool

    @classmethod
    def New(
        cls,
        agent_shared_state: AgentSharedState | None = None,
        agent_configuration: AgentConfiguration | None = None,
    ) -> Agent:
        """Create a new instance of the agent.

        Args:
            agent_shared_state: Optional[AgentSharedState]: The shared state of the agent.
            agent_configuration: Optional[AgentConfiguration]: The configuration of the agent.

        Returns:
            Agent: A new instance of the agent.
        """
        raise NotImplementedError("This method is not implemented")

    @staticmethod
    def _content_to_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict):
                    text = item.get("text")
                    if isinstance(text, str) and text:
                        parts.append(text)
                        continue
                    reasoning = item.get("reasoning_content")
                    if isinstance(reasoning, dict):
                        reasoning_text = reasoning.get("text")
                        if isinstance(reasoning_text, str) and reasoning_text:
                            continue
                    content_text = item.get("content")
                    if isinstance(content_text, str) and content_text:
                        parts.append(content_text)
                        continue
                elif isinstance(item, str) and item:
                    parts.append(item)
            if parts:
                return "\n".join(parts)
            return ""
        return str(content)

    @staticmethod
    def _ai_content_effectively_empty(content: Any) -> bool:
        """True when an assistant reply has no user-visible text."""
        if not content:
            return True
        if isinstance(content, str):
            return not content.strip()
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    btype = block.get("type")
                    if btype == "text" and (block.get("text") or "").strip():
                        return False
                    if btype == "tool_use":
                        return False
                elif isinstance(block, str) and block.strip():
                    return False
            return True
        return False

    @staticmethod
    def _has_tool_calls(message: AnyMessage) -> bool:
        tool_calls = getattr(message, "tool_calls", None)
        if tool_calls:
            return True
        return bool(pd.get(message, "additional_kwargs.tool_calls"))

    def __init__(
        self,
        name: str,
        description: str,
        chat_model: BaseChatModel | ChatModel,
        tools: list[Tool | BaseTool | Agent] | None = None,
        agents: list[Agent] | None = None,
        memory: BaseCheckpointSaver | None = None,
        state: AgentSharedState | None = None,
        configuration: AgentConfiguration = AgentConfiguration(),
        event_queue: Queue | None = None,
        native_tools: list[dict] | None = None,
        enable_default_tools: bool = True,
        markdown_pretty_display: bool = False,
    ):
        """Initialize a new Agent instance.

        Args:
            chat_model (BaseChatModel): The language model to use for chat interactions.
                Should support tool binding.
            tools (list[Tool]): List of tools to make available to the agent.
            memory (BaseCheckpointSaver, optional): Component to save conversation state.
                If None, uses the engine's agent checkpointer (Document Service) when an
                engine is loaded, else PostgreSQL if POSTGRES_URL is set, else in-memory.
        """
        if native_tools is None:
            native_tools = []
        if agents is None:
            agents = []
        if tools is None:
            tools = []
        self._name = Agent.validate_name(name)
        logger.debug(f"'{self._name}' is being initialized")
        self._description = description
        self._markdown_pretty_display = markdown_pretty_display
        # A state of its own unless given one (a default instance would be shared).
        self._state = state if state is not None else AgentSharedState()
        self._original_tools = tools
        self._original_agents = agents

        # We set the supervisor agent and current active agent before the default tools are injected.
        if (
            self._state.supervisor_agent is not None
            and self._name != self._state.supervisor_agent
        ):
            self._state.set_supervisor_agent(self._state.supervisor_agent)
            logger.debug(
                f"'{self._name}' has supervisor agent '{self._state.supervisor_agent}'"
            )

        # Add tool request help if the agent has a supervisor agent.
        @tool(return_direct=True)
        def request_help(reason: str):
            """
            Request help from the supervisor agent when you (the LLM) are uncertain about the next step or do not have the required capability to fulfill the user's request.

            Use this tool if:
            - You are unsure how to proceed.
            - You lack the necessary knowledge or ability to complete the task.
            - The user's request is outside your capabilities or unclear.

            Args:
                reason (str): A brief explanation of why you are requesting help (e.g., "I am uncertain about the next step", "I do not have the required capability", "The user's request is unclear").

            The supervisor agent will review your reason and provide assistance or take over the conversation.
            """
            logger.debug(f"'{self.name}' is requesting help from the supervisor agent")
            return f"Requesting help from the supervisor agent because {reason}."

        has_supervisor = (
            self._state.supervisor_agent is not None
            and self._state.supervisor_agent.strip() != ""
            and self._state.supervisor_agent != self._name
        )
        if has_supervisor:
            tools.append(request_help)

        # We validate the names of the agents.
        agent_names: list[str] = [
            Agent.validate_name(agent.name) for agent in self._original_agents
        ] + [self._name]
        if (
            self._state.current_active_agent is not None
            and self._state.current_active_agent in agent_names
        ):
            self._state.set_current_active_agent(self._state.current_active_agent)
            logger.debug(
                f"'{self._name}' has current active agent '{self._state.current_active_agent}'"
            )

        # We inject default tools
        self._enable_default_tools = enable_default_tools
        if self._enable_default_tools:
            tools += default_tools(self)

        # We store the original list of provided tools. This will be usefull for duplication.
        self._tools = tools
        self._native_tools = native_tools

        # Assertions
        assert isinstance(name, str)
        assert isinstance(description, str)
        assert isinstance(chat_model, BaseChatModel | ChatModel)

        # We store the provided tools in __structured_tools because we will need to know which ones are provided by the user and which one are agents.
        # This is needed when we duplicate the agent.
        _structured_tools, _agents = self.prepare_tools(
            cast(list[Union[Tool, BaseTool, "Agent"]], tools), self._original_agents
        )
        self._structured_tools = _structured_tools
        self._agents = _agents

        # Sequential-supervisor wiring (opt-in via the class attribute). Tag each
        # sub-agent *instance* (not the shared state — that is tree-wide and shared
        # with any outer supervisor like AbiAgent, so mutating it corrupts siblings)
        # with this agent's name, so that when the sub-agent finishes it returns
        # control here instead of ending the turn (see call_model). Re-applied on
        # every reconstruction because __init__ runs on duplicate/as_api.
        if getattr(self, "sequential_supervisor", False):
            for _sub_agent in self._agents:
                if _sub_agent.name != self._name:
                    _sub_agent._returns_to_supervisor = self._name

        # We assert that the tool that are provided are valid.
        for t in self._structured_tools:
            assert isinstance(t, StructuredTool)
            assert hasattr(t, "name")
            assert hasattr(t, "description")
            assert hasattr(t, "func")
            assert hasattr(t, "args_schema")

        self._tools_by_name: dict[str, Tool | BaseTool] = {
            tool.name: tool for tool in self._structured_tools
        }

        base_chat_model: BaseChatModel = (
            chat_model if isinstance(chat_model, BaseChatModel) else chat_model.model
        )
        assert isinstance(base_chat_model, BaseChatModel)

        self._chat_model = base_chat_model
        if hasattr(base_chat_model, "output_version"):
            self._chat_model_output_version = base_chat_model.output_version

        self._bind_chat_models()

        # Use provided memory or create based on environment
        if memory is None:
            self._checkpointer = create_checkpointer()
        else:
            self._checkpointer = memory

        # We set the configuration.
        self._configuration = configuration
        self._on_tool_usage = configuration.on_tool_usage
        self._on_tool_response = configuration.on_tool_response
        self._on_ai_message = configuration.on_ai_message
        self._on_call_model = configuration.on_agent_calling
        self._on_agent_routing = configuration.on_agent_routing

        # Initialize the event queue.
        if event_queue is None:
            self._event_queue = Queue()
        else:
            self._event_queue = event_queue
        self._sync_event_queue_with_subagents()

        # We build the graph.
        self.build_graph()

    @property
    def structured_tools(self) -> list[Tool | BaseTool]:
        return self._structured_tools

    @property
    def state(self) -> AgentSharedState:
        return self._state

    @cache(lambda name: f"validate_name_{name}", cache_type=DataType.TEXT)
    @staticmethod
    def validate_name(name: str) -> str:
        # Only allow characters valid for graph node names (e.g. ':' is reserved and not allowed).
        pattern = r"^[a-zA-Z0-9_-]+$"
        if not re.match(pattern, name):
            # Replace invalid/reserved characters (including ':') with '_'
            valid_name = re.sub(r"[^a-zA-Z0-9_-]", "_", name)
            # logger.debug(
            #     f"Name '{name}' does not match pattern '{pattern}' (e.g. ':' is reserved). Renaming to '{valid_name}'."
            # )
            return valid_name.replace("__", "_")
        return name

    @staticmethod
    def validate_tool_name(tool: BaseTool) -> BaseTool:
        tool.name = Agent.validate_name(tool.name)
        return tool

    @staticmethod
    def _requires_workspace(tool: Tool | BaseTool | dict) -> bool:
        """A tool is workspace-gated when its metadata declares it. Such tools
        are only exposed to the model when a coding workspace is bound to the
        current request."""
        metadata = getattr(tool, "metadata", None)
        return bool(metadata and metadata.get(REQUIRES_WORKSPACE_KEY))

    @staticmethod
    def validate_agent_name(agent: Agent) -> Agent:
        agent._name = Agent.validate_name(agent.name)
        return agent

    def prepare_tools(
        self, tools: list[Tool | BaseTool | Agent], agents: list[Agent]
    ) -> tuple[list[Tool | BaseTool], list[Agent]]:
        """
        If we have Agents in tools, we are properly loading them as handoff tools.
        It will effectively make the 'self' agent a supervisor agent.

        Ensures no duplicate tools or agents are added by tracking unique names/instances.
        """
        _tools: list[Tool | BaseTool] = []
        _agents: list[Agent] = []
        _tool_names: set[str] = set()
        _agent_names: set[str] = set()

        # We process tools knowing that they can either be StructutedTools or Agent.
        for t in tools:
            if isinstance(t, Agent):
                # TODO: We might want to duplicate the agent first.
                # logger.debug(f"Agent passed as tool: {t}")
                if t.name not in _agent_names:
                    _agents.append(t)
                    _agent_names.add(t.name)
                    for agent_tool in t.as_tools():
                        agent_tool = Agent.validate_tool_name(agent_tool)
                        if agent_tool.name not in _tool_names:
                            _tools.append(agent_tool)
                            _tool_names.add(agent_tool.name)
            else:
                # Accept both Tool and BaseTool
                if hasattr(t, "name"):
                    t = Agent.validate_tool_name(t)
                    if t.name not in _tool_names:
                        _tools.append(t)
                        _tool_names.add(t.name)

        # We process agents that are not provided in tools.
        for agent in agents:
            if agent.name not in _agent_names:
                _agents.append(agent)
                _agent_names.add(agent.name)
                for agent_tool in agent.as_tools():
                    agent_tool = Agent.validate_tool_name(agent_tool)
                    if agent_tool.name not in _tool_names:
                        _tools.append(agent_tool)
                        _tool_names.add(agent_tool.name)

        return _tools, _agents

    def as_tools(self, parent_graph: bool = False) -> list[BaseTool]:
        return [make_handoff_tool(agent=self, parent_graph=parent_graph)]

    def _bind_chat_models(self) -> None:
        """Bind the chat model to this agent's tools (its structured tools, its
        sub-agents' handoffs, its native tools), with and without the tools a
        coding workspace gates."""
        self._chat_model_with_tools = self._chat_model
        # Variant bound WITHOUT context-gated tools (e.g. coding-workspace tools),
        # used when the current request is not tied to a workspace so the model
        # never sees tools it cannot use. Falls back to the full model when there
        # are no gated tools to strip.
        self._chat_model_without_workspace_tools = self._chat_model
        if self._tools or self._native_tools:
            tools_to_bind: list[Tool | BaseTool | dict] = []
            tools_to_bind.extend(self._structured_tools)
            tools_to_bind.extend(self._native_tools)

            # Test if the chat model can bind tools by trying with a default tool first
            if can_bind_tools(self._chat_model):
                self._chat_model_with_tools = self._chat_model.bind_tools(tools_to_bind)
                gated = [t for t in tools_to_bind if not Agent._requires_workspace(t)]
                self._chat_model_without_workspace_tools = (
                    self._chat_model.bind_tools(gated)
                    if len(gated) != len(tools_to_bind)
                    else self._chat_model_with_tools
                )
            else:
                logger.warning(
                    f"Chat model {type(self._chat_model).__name__} does not support tool calling. Tools will not be available for agent '{self._name}'."
                )
                # Keep the original model without tools
                self._chat_model_with_tools = self._chat_model
                self._chat_model_without_workspace_tools = self._chat_model

    def build_graph(self, patcher: Callable | None = None):
        graph = StateGraph(ABIAgentState)

        graph.add_node(self.render_system_prompt)
        graph.add_edge(START, "render_system_prompt")

        graph.add_node(self.current_active_agent)
        graph.add_edge("render_system_prompt", "current_active_agent")

        graph.add_node(self.continue_conversation)

        graph.add_node(self.call_model)

        graph.add_node(self.call_tools)

        for agent in self._agents:
            agent = self.validate_agent_name(agent)
            logger.debug(f"Adding sub-agent '{agent._name}' to graph '{self._name}'")
            graph.add_node(agent._name, agent.graph)

        # Patcher is callable that can be passed and that will impact the graph before we compile it.
        # This is used to be able to give more flexibility about how the graph is being built.
        if patcher:
            graph = patcher(graph)

        self.graph = graph.compile(checkpointer=self._checkpointer)

    def render_system_prompt(self, state: ABIAgentState) -> Command:
        system_prompt = self._configuration.get_system_prompt(state["messages"])
        return Command(update={"system_prompt": system_prompt})

    def get_last_human_message(self, state: ABIAgentState) -> Any | None:
        """Get the appropriate human message based on AI message context.

        Args:
            state (ABIAgentState): Current conversation state

        Returns:
            Any | None: The relevant human message
        """
        last_ai_message: Any | None = pd.find(
            state["messages"][::-1], lambda m: isinstance(m, AIMessage)
        )
        if (
            last_ai_message is not None
            and last_ai_message.additional_kwargs.get("owner") == self.name
        ):
            return pd.find(
                state["messages"][::-1], lambda m: isinstance(m, HumanMessage)
            )
        elif (
            last_ai_message is not None
            and hasattr(last_ai_message, "additional_kwargs")
            and last_ai_message.additional_kwargs is not None
            and "owner" in last_ai_message.additional_kwargs
        ):
            return pd.filter_(
                state["messages"][::-1], lambda m: isinstance(m, HumanMessage)
            )[1]
        else:
            return pd.find(
                state["messages"][::-1], lambda m: isinstance(m, HumanMessage)
            )

    def _path_to(self, name: str, _seen: set[int] | None = None) -> list[Agent] | None:
        """Sub-agents from a direct one down to the agent ``name``, or None
        when ``name`` is not in this agent's graph."""
        seen = _seen if _seen is not None else {id(self)}
        for agent in self._agents:
            if id(agent) in seen:
                continue
            seen.add(id(agent))
            if Agent.validate_name(agent.name) == name:
                return [agent]
            below = agent._path_to(name, seen)
            if below is not None:
                return [agent, *below]
        return None

    def _in_tree(self, name: str) -> bool:
        return name == self._name or self._path_to(name) is not None

    def current_active_agent(self, state: ABIAgentState) -> Command:
        """Goto the current active agent.

        Args:
            state (ABIAgentState): Current conversation state

        Returns:
            Command: Command to goto the current active agent
        """
        # Restore routing from the checkpointed graph state. Within a single
        # long-lived instance ``self._state`` is already authoritative, so we
        # only hydrate when it is empty — which is exactly the case at the start
        # of a new HTTP turn, where the agent tree was freshly duplicated with a
        # blank AgentSharedState. This is what makes a prior handoff survive
        # across requests instead of falling back to the supervisor every turn.
        #
        # The thread is not always this agent's: Nexus keeps one thread per
        # conversation when the user switches agents, and every engine agent
        # shares one checkpointer. Only adopt names from this agent's tree;
        # routing to another agent's node ends the turn without a model call.
        persisted_active = state.get("current_active_agent")
        if persisted_active is not None and self._state.current_active_agent is None:
            if self._in_tree(persisted_active):
                self._state.set_current_active_agent(persisted_active)
            else:
                logger.debug(
                    f"Ignoring active agent '{persisted_active}' from the thread: "
                    f"not in '{self._name}' graph"
                )
        persisted_supervisor = state.get("supervisor_agent")
        if (
            persisted_supervisor is not None
            and self._state.supervisor_agent is None
            and self._in_tree(persisted_supervisor)
        ):
            self._state.set_supervisor_agent(persisted_supervisor)

        # Log the current active agent
        logger.debug(f"😏 Supervisor agent: '{self._state.supervisor_agent}'")
        logger.debug(f"🟢 Active agent: '{self._state.current_active_agent}'")
        logger.debug(f"🤖 Current Agent: '{self._name}'")

        # Get the last human message
        last_human_message = self.get_last_human_message(state)

        # Handle agent routing via @mention
        if (
            last_human_message is not None
            and isinstance(last_human_message.content, str)
            and last_human_message.content.startswith("@")
            and last_human_message.content.split(" ")[0].split("@")[1] != self.name
        ):
            at_mention = last_human_message.content.split(" ")[0].split("@")[1]
            logger.debug(f"🔀 Handle agent routing via @mention to '{at_mention}'")

            # Check if we have an agent with this name.
            agent = pd.find(
                self._agents, lambda a: a.name.lower() == at_mention.lower()
            )

            # Remove mention from the last human message with re.sub
            import re

            last_human_message.content = re.sub(
                r"^@[^ ]* ", "", last_human_message.content
            )

            if agent is not None:
                agent_name = Agent.validate_name(agent.name)
                self._state.set_current_active_agent(agent_name)
                self._notify_agent_routing(agent_name)
                return Command(
                    goto=agent_name,
                    update={
                        "messages": state["messages"],
                        "current_active_agent": agent_name,
                    },
                )
            else:
                logger.debug(f"❌ Agent '{at_mention}' not found")

        if (
            self._state.current_active_agent is not None
            and self._state.current_active_agent != self._name
        ):
            active_name = self._state.current_active_agent
            human_text = (
                last_human_message.content
                if last_human_message is not None
                and isinstance(last_human_message.content, str)
                else ""
            )
            path = self._path_to(active_name)
            active_agent = path[-1] if path else None
            retain = path is not None
            if path is None:
                logger.debug(
                    f"Active agent '{active_name}' is not in '{self._name}' graph"
                )
            retain_fn = (
                getattr(type(active_agent), "retains_active_turn", None)
                if active_agent is not None
                else None
            )
            if callable(retain_fn):
                try:
                    retain = bool(retain_fn(human_text))
                except Exception:  # noqa: BLE001
                    logger.debug(
                        "retains_active_turn failed for '%s'; keeping sticky handoff",
                        active_name,
                        exc_info=True,
                    )
                    retain = True
            if retain and path is not None:
                logger.debug(f"⏩ Continuing conversation with: '{active_name}'")
                # self._notify_agent_routing(active_name)
                # Go through the direct sub-agent that holds it: a deeper agent
                # is a node of that sub-agent's graph, not of this one.
                return Command(goto=path[0].name)
            logger.debug(
                f"↩️  Releasing sticky agent '{active_name}' back to '{self._name}'"
            )
            self._state.set_current_active_agent(self._name)

        # self._state.set_current_active_agent(self.name)
        logger.debug(f"💬 Starting chatting with: '{self._name}'")
        updated_system_prompt = state["system_prompt"]
        if (
            self.state.supervisor_agent is not None
            and self.state.supervisor_agent.strip() != ""
            and self.state.supervisor_agent != self.name
            and "SUPERVISOR SYSTEM PROMPT" not in state["system_prompt"]
        ):
            # This agent is a subagent with a supervisor
            subagent_prompt = f"""
SUPERVISOR SYSTEM PROMPT:

Remember, you are a specialized agent working under the supervision of {self.state.supervisor_agent}.

1. Stay focused on your specialized role and core capabilities.
2. Follow your system prompt instructions precisely.
3. For EVERY user message, first evaluate if you can handle it within your core capabilities.
4. If the user message is not clear, ask for clarification and evaluate again if you can handle it within your core capabilities.
5. If you encounter ANY of these situations:
   - You are uncertain about how to proceed
   - The task seems outside your core capabilities 
   - You need clarification about requirements
   - You want to confirm a critical action
   - You are not 100% confident in your ability to handle the task
   Then you MUST use the `request_help` tool to ask your supervisor for help.
   IMPORTANT: Do NOT explain to the user that you cannot perform the task or say it is outside your scope. Instead, IMMEDIATELY and directly use `request_help`.
6. Do not attempt tasks beyond your defined role.
7. Always maintain consistency with your system prompt rules.
8. When in doubt, ALWAYS request help rather than risk mistakes. Do not type or explain your inability—just use the tool.

Your supervisor will help ensure you operate effectively within your role while providing guidance for complex scenarios.

--------------------------------

SUBAGENT SYSTEM PROMPT:

{state["system_prompt"]}
"""
            updated_system_prompt = subagent_prompt

        if "CURRENT_DATE" not in state["system_prompt"]:
            from datetime import UTC, datetime

            current_date_str = f"CURRENT_DATE: The current date is {datetime.now(UTC).strftime('%Y-%m-%d')}\n"
            # self._system_prompt = self._system_prompt + "\n" + current_date_str
            updated_system_prompt = updated_system_prompt + "\n" + current_date_str
            return Command(
                goto="continue_conversation",
                update={"system_prompt": updated_system_prompt},
            )

        # logger.debug(f"💬 System prompt: {self._system_prompt}")
        return Command(
            goto="continue_conversation",
            update={"system_prompt": updated_system_prompt},
        )

    def continue_conversation(self, state: ABIAgentState) -> Command:
        return Command(goto="call_model")

    def _pretty_display_markdown(
        self,
        response: BaseMessage,
    ) -> BaseMessage:
        prompt = [
            SystemMessage(
                content=(
                    """You are a Markdown formatting pass for AI responses.

## Objective
Reformat the input into clean, readable Markdown. Preserve all meaning and details — do not add or remove information.

## Formatting rules

- Write in prose by default. Use structure only when it genuinely improves readability.
- Bullets: only for genuinely enumerable content. Write short lists inline: "options include x, y, and z."
- Headers: only for long, document-like content. Avoid in conversational or explanatory responses.
- Bold: reserved for key terms. Not for decorative emphasis.
- Code blocks: always use for code, commands, file paths, and technical strings.
- Tables: only for structured comparisons with clear categories.
- Length: match the complexity of the content. Remove filler, padding, and restatements.

## Spacing conventions

- After a greeting: add two blank lines before continuing.
- Before a question to the user: add two blank lines above it.

## Constraints

- Return only the reformatted response — no preamble, no commentary.
- Preserve technical accuracy: warnings, links, code, commands, and citations must be kept intact.
- Preserve the language of the input.
- If the input is already well-formatted, make minimal changes."""
                )
            ),
            HumanMessage(content=(f"Initial content:\n{response.content}")),
        ]

        try:
            # A formatting pass needs no tools. With tools bound, some models
            # answer the formatting prompt with a tool call or an empty
            # message, and the user's real answer was replaced by "".
            formatted_response = self._chat_model.invoke(prompt)
            logger.debug(
                f"Markdown pretty display response: {formatted_response.content}"
            )

            formatted = formatted_response.content
            if (
                not isinstance(formatted, str)
                or not formatted.strip()
                or getattr(formatted_response, "tool_calls", None)
            ):
                return response

            response.content = formatted.strip()
            return response
        except Exception as e:  # noqa: BLE001
            logger.warning(
                f"Markdown pretty display failed for agent '{self._name}': {e}"
            )
            return response

    @staticmethod
    def _drop_empty_tool_arg_keys(args: dict[str, Any]) -> dict[str, Any]:
        """Drop empty-string keys that Amazon Bedrock Document types reject.

        ``gpt-oss`` models on Bedrock emit ``{"": {}}`` for zero-argument tools.
        That is still a JSON object, so a type-only check lets it through, but
        Converse then raises ValidationException on ``toolUse.input``. Return the
        same dict when nothing is dropped so callers can detect no-op by identity.
        """
        if "" not in args:
            return args
        logger.warning(
            "Dropping empty-string key(s) from tool-call args; Bedrock rejects them"
        )
        return {k: v for k, v in args.items() if k != ""}

    @staticmethod
    def _coerce_tool_args_to_object(args: Any) -> dict[str, Any]:
        """Ensure tool-call args are a JSON object (``dict``).

        Providers such as Amazon Bedrock Converse reject ``toolUse.input`` unless
        it is a JSON object. Some models (notably OpenAI OSS models on Bedrock)
        emit empty lists, empty strings, ``None``, JSON-encoded strings, or
        ``{"": {}}`` for zero-argument tools. Coerce those shapes so any default
        chat model can safely continue a tool-calling turn.
        """
        if args is None:
            return {}
        if isinstance(args, dict):
            return Agent._drop_empty_tool_arg_keys(args)
        if isinstance(args, str):
            text = args.strip()
            if not text:
                return {}
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                logger.warning(
                    "Discarding non-JSON tool-call args string; coercing to {}"
                )
                return {}
            if isinstance(parsed, dict):
                return Agent._drop_empty_tool_arg_keys(parsed)
            logger.warning(
                "Tool-call args JSON is not an object (%s); coercing to {}",
                type(parsed).__name__,
            )
            return {}
        if isinstance(args, (list, tuple)):
            # boto3 Document decoding historically turns ``{}`` into ``[]``.
            if len(args) == 0:
                return {}
            if len(args) == 1 and isinstance(args[0], dict):
                return Agent._drop_empty_tool_arg_keys(args[0])
            # A multi-element list (or a single non-dict element) cannot be a JSON
            # object; there is no lossless coercion, so surface the drop.
            logger.warning(
                "Discarding non-object tool-call args list of length %d; coercing to {}",
                len(args),
            )
            return {}
        logger.warning(
            "Discarding unsupported tool-call args of type %s; coercing to {}",
            type(args).__name__,
        )
        return {}

    @staticmethod
    def _is_json_object_string(text: str) -> bool:
        """Return True when ``text`` already encodes a JSON object (``dict``)."""
        stripped = text.strip()
        if not stripped:
            return False
        try:
            return isinstance(json.loads(stripped), dict)
        except json.JSONDecodeError:
            return False

    @classmethod
    def _coerce_object_at_key(
        cls, container: dict[str, Any], key: str
    ) -> tuple[dict[str, Any], bool]:
        """Coerce ``container[key]`` to a JSON object, returning ``(new, changed)``.

        Shared primitive for every tool-input shape (LangChain ``tool_calls``,
        ``tool_use``/``toolUse`` content blocks, and raw ``args``). When ``key`` is
        absent the container is returned unchanged — we never inject a key the
        provider omitted. When present but already an object the same object is
        returned so callers can detect "no change" by identity.
        """
        if key not in container:
            return container, False
        current = container[key]
        coerced = cls._coerce_tool_args_to_object(current)
        if coerced is current:
            return container, False
        return {**container, key: coerced}, True

    # Chat models that write their tool calls as text (``<tool_call>{...}``,
    # ``[tool_call: name]{...}``) instead of native calls, matched in the
    # model's name. Only for these is such markup read, and only as a handoff.
    text_tool_call_models: ClassVar[tuple[str, ...]] = ("qwen", "hermes")

    @classmethod
    def _writes_tool_calls_as_text(cls, chat_model: object) -> bool:
        """Whether ``chat_model`` is one of ``text_tool_call_models``."""
        for attribute in ("model_name", "model", "model_id"):
            value = getattr(chat_model, attribute, None)
            if isinstance(value, str) and value:
                name = value.lower()
                return any(marker in name for marker in cls.text_tool_call_models)
        return False

    _TEXT_TOOL_NAME_ALIASES = {
        "documents_agent": "transfer_to_Documents",
        "documentsagent": "transfer_to_Documents",
        "documents": "transfer_to_Documents",
        "slides_agent": "transfer_to_Slides",
        "slidesagent": "transfer_to_Slides",
        "slides": "transfer_to_Slides",
    }

    @staticmethod
    def _resolve_text_tool_name(tag_name: str | None, json_name: str | None) -> str:
        """Pick the executable tool name from Qwen/Hermes markup.

        Qwen often writes ``[tool_call: transfer_to_Documents]`` and then a JSON
        body whose ``name`` is a hallucinated id such as ``documents_agent``.
        The tag is the one that matches a bound handoff tool.
        """
        raw = (tag_name or "").strip() or (json_name or "").strip()
        if not raw:
            return ""
        if raw.startswith("transfer_to_"):
            return Agent.validate_name(raw)
        key = raw.lower().replace("-", "_").replace(" ", "_")
        alias = Agent._TEXT_TOOL_NAME_ALIASES.get(key)
        if alias:
            return alias
        return Agent.validate_name(raw)

    @classmethod
    def _payload_to_tool_call(
        cls, tag_name: str | None, payload: dict[str, Any], call_id: str
    ) -> ToolCall | None:
        json_name = payload.get("name")
        if isinstance(json_name, dict):
            json_name = json_name.get("name")
        if not isinstance(json_name, str):
            json_name = None
        name = cls._resolve_text_tool_name(tag_name, json_name)
        if not name:
            return None
        if "arguments" in payload:
            args = payload.get("arguments")
        elif "args" in payload:
            args = payload.get("args")
        elif "parameters" in payload:
            args = payload.get("parameters")
        else:
            args = {k: v for k, v in payload.items() if k not in {"name", "function"}}
        return {
            "name": name,
            "args": cls._coerce_tool_args_to_object(args),
            "id": call_id,
            "type": "tool_call",
        }

    @staticmethod
    def _read_json_object_at(
        text: str, start: int
    ) -> tuple[dict[str, Any] | None, int]:
        index = start
        length = len(text)
        while index < length and text[index].isspace():
            index += 1
        if index >= length or text[index] != "{":
            return None, start
        try:
            parsed, end = json.JSONDecoder().raw_decode(text, index)
        except json.JSONDecodeError:
            return None, start
        if not isinstance(parsed, dict):
            return None, start
        return parsed, end

    @classmethod
    def _extract_text_tool_calls(cls, text: str) -> tuple[list[ToolCall], str]:
        """Lift ``[tool_call:]`` / ``<tool_call>`` markup into LangChain tool_calls.

        Qwen-3.x via an OpenAI-compatible gateway often keeps native tool
        calling for a default tool, then writes the real handoff as chat text.
        Without this, the markup is stored as the assistant paragraph and the
        transfer never runs.
        """
        if not text or (
            "[tool_call" not in text.lower() and "<tool_call" not in text.lower()
        ):
            return [], text

        extracted: list[ToolCall] = []
        spans: list[tuple[int, int]] = []
        lower = text.lower()
        cursor = 0
        while cursor < len(text):
            tag_name: str | None = None
            bracket = lower.find("[tool_call:", cursor)
            xml = lower.find("<tool_call>", cursor)
            if bracket == -1 and xml == -1:
                break
            if xml == -1 or (bracket != -1 and bracket < xml):
                name_start = bracket + len("[tool_call:")
                name_end = text.find("]", name_start)
                if name_end == -1:
                    break
                tag_name = text[name_start:name_end].strip()
                payload, payload_end = cls._read_json_object_at(text, name_end + 1)
                close = lower.find("[/tool_call]", payload_end)
                if payload is None or close == -1:
                    cursor = name_end + 1
                    continue
                call = cls._payload_to_tool_call(
                    tag_name, payload, f"call_{uuid.uuid4().hex[:12]}"
                )
                if call is not None:
                    extracted.append(call)
                    spans.append((bracket, close + len("[/tool_call]")))
                cursor = close + len("[/tool_call]")
                continue

            body_start = xml + len("<tool_call>")
            payload, payload_end = cls._read_json_object_at(text, body_start)
            if payload is None:
                line_end = text.find("\n", body_start)
                close_early = lower.find("</tool_call>", body_start)
                token_end = line_end if line_end != -1 else close_early
                if token_end != -1:
                    maybe_name = text[body_start:token_end].strip()
                    if maybe_name and "{" not in maybe_name:
                        tag_name = maybe_name
                        payload, payload_end = cls._read_json_object_at(
                            text, token_end + 1
                        )
            close = lower.find("</tool_call>", payload_end)
            if payload is None or close == -1:
                cursor = body_start
                continue
            call = cls._payload_to_tool_call(
                tag_name, payload, f"call_{uuid.uuid4().hex[:12]}"
            )
            if call is not None:
                extracted.append(call)
                spans.append((xml, close + len("</tool_call>")))
            cursor = close + len("</tool_call>")

        if not extracted:
            return [], text

        cleaned = text
        for start, end in reversed(spans):
            cleaned = cleaned[:start] + cleaned[end:]
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        return extracted, cleaned

    @classmethod
    def _strip_text_tool_markup_from_content(
        cls, content: Any, cleaned_text: str
    ) -> Any:
        if isinstance(content, str):
            return cleaned_text
        if not isinstance(content, list):
            return content
        new_blocks: list[Any] = []
        for block in content:
            if isinstance(block, str):
                stripped = cls._extract_text_tool_calls(block)[1]
                if stripped.strip():
                    new_blocks.append(stripped)
                continue
            if isinstance(block, dict) and block.get("type") == "text":
                raw = block.get("text")
                if isinstance(raw, str):
                    stripped = cls._extract_text_tool_calls(raw)[1]
                    if stripped.strip():
                        new_blocks.append({**block, "text": stripped})
                    continue
            new_blocks.append(block)
        return new_blocks if new_blocks else ""

    @classmethod
    def _promote_text_tool_calls(cls, message: AIMessage) -> AIMessage:
        """Turn Qwen/Hermes handoff markup in content into ``tool_calls``.

        Only when the answer is nothing but the markup, and only for handoffs
        (``transfer_to_*``): markup quoted inside prose, as a summary of a page
        or a tool result repeats it, stays text and is never run.
        """
        text = cls._content_to_text(message.content)
        extracted, cleaned = cls._extract_text_tool_calls(text)
        if not extracted or cleaned.strip():
            return message
        if not all(
            str(call.get("name") or "").startswith("transfer_to_") for call in extracted
        ):
            return message

        existing = list(getattr(message, "tool_calls", None) or [])
        seen: set[tuple[str, str]] = set()
        merged: list[ToolCall] = []
        for call in existing:
            if not isinstance(call, dict):
                merged.append(cast(ToolCall, call))
                continue
            key = (
                str(call.get("name") or ""),
                json.dumps(call.get("args") or {}, sort_keys=True, default=str),
            )
            seen.add(key)
            merged.append(cast(ToolCall, call))
        for call in extracted:
            key = (
                str(call.get("name") or ""),
                json.dumps(call.get("args") or {}, sort_keys=True, default=str),
            )
            if key in seen:
                continue
            seen.add(key)
            merged.append(call)

        content_changed = cleaned != text
        content = (
            cls._strip_text_tool_markup_from_content(message.content, cleaned)
            if content_changed
            else message.content
        )
        if merged == existing and content is message.content:
            return message
        return AIMessage(
            content=content,
            tool_calls=merged,
            invalid_tool_calls=list(getattr(message, "invalid_tool_calls", None) or []),
            id=message.id,
            additional_kwargs=dict(getattr(message, "additional_kwargs", None) or {}),
            response_metadata=dict(getattr(message, "response_metadata", None) or {}),
            usage_metadata=getattr(message, "usage_metadata", None),
            name=getattr(message, "name", None),
            example=getattr(message, "example", False),
        )

    @classmethod
    def _normalize_ai_message_tool_inputs(
        cls, message: AIMessage, promote_text_handoffs: bool = False
    ) -> AIMessage:
        """Rewrite an AIMessage so every tool input is a dict object.

        ``promote_text_handoffs``: also read a handoff written as text markup
        (``_promote_text_tool_calls``), for models that write their calls so.
        """
        if promote_text_handoffs:
            message = cls._promote_text_tool_calls(message)
        tool_calls = list(getattr(message, "tool_calls", None) or [])
        normalized_calls: list[ToolCall] = []
        calls_changed = False
        for call in tool_calls:
            if not isinstance(call, dict):
                normalized_calls.append(cast(ToolCall, call))
                continue
            new_call, changed = cls._coerce_object_at_key(call, "args")
            calls_changed = calls_changed or changed
            normalized_calls.append(cast(ToolCall, new_call))

        content = message.content
        content_changed = False
        if isinstance(content, list):
            new_blocks: list[Any] = []
            for block in content:
                if not isinstance(block, dict):
                    new_blocks.append(block)
                    continue
                # LangChain uses type=tool_use; Bedrock wire form uses toolUse.
                if block.get("type") == "tool_use":
                    new_block, changed = cls._coerce_object_at_key(block, "input")
                    content_changed = content_changed or changed
                    new_blocks.append(new_block)
                elif isinstance(block.get("toolUse"), dict):
                    new_tool_use, changed = cls._coerce_object_at_key(
                        block["toolUse"], "input"
                    )
                    if changed:
                        content_changed = True
                        new_blocks.append({**block, "toolUse": new_tool_use})
                    else:
                        new_blocks.append(block)
                else:
                    new_blocks.append(block)
            if content_changed:
                content = new_blocks

        additional_kwargs = dict(getattr(message, "additional_kwargs", None) or {})
        kwargs_changed = False
        raw_tool_calls = additional_kwargs.get("tool_calls")
        if isinstance(raw_tool_calls, list):
            new_raw: list[Any] = []
            for call in raw_tool_calls:
                if not isinstance(call, dict):
                    new_raw.append(call)
                    continue
                # OpenAI-style nested function.arguments is a JSON *string*, so it
                # needs string (re)serialization rather than the dict-valued path.
                function = call.get("function")
                if isinstance(function, dict) and "arguments" in function:
                    arguments = function["arguments"]
                    # Leave a valid object untouched: a dict, or a string
                    # encoding one. Re-encoding a valid object would only
                    # reformat it and spuriously flag the message as changed.
                    # Still rewrite objects that contain empty-string keys —
                    # Bedrock Document types reject those.
                    if isinstance(arguments, dict):
                        coerced = cls._coerce_tool_args_to_object(arguments)
                        if coerced is arguments:
                            new_raw.append(call)
                        else:
                            kwargs_changed = True
                            new_raw.append(
                                {
                                    **call,
                                    "function": {**function, "arguments": coerced},
                                }
                            )
                    elif isinstance(arguments, str) and cls._is_json_object_string(
                        arguments
                    ):
                        parsed = json.loads(arguments)
                        coerced = cls._coerce_tool_args_to_object(parsed)
                        if coerced is parsed:
                            new_raw.append(call)
                        else:
                            kwargs_changed = True
                            new_raw.append(
                                {
                                    **call,
                                    "function": {
                                        **function,
                                        "arguments": json.dumps(coerced),
                                    },
                                }
                            )
                    else:
                        kwargs_changed = True
                        new_raw.append(
                            {
                                **call,
                                "function": {
                                    **function,
                                    "arguments": json.dumps(
                                        cls._coerce_tool_args_to_object(arguments)
                                    ),
                                },
                            }
                        )
                elif "args" in call:
                    new_call, changed = cls._coerce_object_at_key(call, "args")
                    kwargs_changed = kwargs_changed or changed
                    new_raw.append(new_call)
                else:
                    new_raw.append(call)
            if kwargs_changed:
                additional_kwargs["tool_calls"] = new_raw

        if not (calls_changed or content_changed or kwargs_changed):
            return message

        return AIMessage(
            content=content,
            tool_calls=normalized_calls,
            invalid_tool_calls=list(getattr(message, "invalid_tool_calls", None) or []),
            id=message.id,
            additional_kwargs=additional_kwargs,
            response_metadata=dict(getattr(message, "response_metadata", None) or {}),
            usage_metadata=getattr(message, "usage_metadata", None),
            name=getattr(message, "name", None),
            example=getattr(message, "example", False),
        )

    @classmethod
    def _normalize_tool_inputs_in_messages(
        cls, messages: list[AnyMessage], promote_text_handoffs: bool = False
    ) -> list[AnyMessage]:
        """Normalize tool inputs across a message history before model invoke."""
        normalized: list[AnyMessage] = []
        changed = False
        for message in messages:
            if isinstance(message, AIMessage):
                new_message = cls._normalize_ai_message_tool_inputs(
                    message, promote_text_handoffs
                )
                if new_message is not message:
                    changed = True
                normalized.append(new_message)
            else:
                normalized.append(message)
        return normalized if changed else messages

    def _strip_inbound_handoff_artifacts(
        self, messages: list[AnyMessage]
    ) -> list[AnyMessage]:
        """Hide inbound handoff call/response pairs from the sub-agent's LLM.

        When a supervisor hands off to this agent, two artifacts end up in the
        propagated message history:
        1. An AIMessage carrying a ``transfer_to_<self>`` tool_call (from the
           supervisor's LLM).
        2. A ToolMessage with content ``__handoff__:<self>`` produced by
           ``make_handoff_tool``.

        Both are plumbing the sub-agent's LLM does not need to see, and the
        second one in particular reads as a success signal — small models
        pattern-match it to "task complete, just respond" and skip the real
        tool call (the symptom: a fabricated success message with no
        underlying tool result). This helper removes both so the sub-agent
        sees a clean user/assistant transcript.

        Through a chain of supervisors (Bob -> Abi -> Apps) the upstream pairs
        (``transfer_to_Abi``) reach this agent too and read the same way, so
        every handoff pair is removed except the outbound ones this agent
        emitted itself (to its OWN sub-agents).

        The original ``state["messages"]`` is not mutated — this only adjusts
        what the LLM sees on this turn.
        """
        if not messages:
            return messages

        outbound = {
            f"transfer_to_{getattr(agent, '_name', '')}"
            for agent in getattr(self, "_agents", None) or []
        }
        inbound_ids: set[str] = set()
        for m in messages:
            name = getattr(m, "name", None)
            if (
                isinstance(m, ToolMessage)
                and isinstance(name, str)
                and name.startswith("transfer_to_")
                and name not in outbound
            ):
                tcid = getattr(m, "tool_call_id", None)
                if isinstance(tcid, str):
                    inbound_ids.add(tcid)

        if not inbound_ids:
            return messages

        def _strip_content_tool_use(content: Any) -> Any:
            """Drop tool_use blocks whose id is inbound from list-form content.

            Anthropic extended-thinking responses carry ``content`` as a list of
            blocks (``thinking`` / ``text`` / ``tool_use``). The ``tool_use``
            block is the raw counterpart of a ``tool_calls`` entry; removing the
            entry from ``.tool_calls`` alone leaves the block in ``content``,
            which the API then rejects as a ``tool_use`` with no ``tool_result``.
            """
            if not isinstance(content, list):
                return content
            return [
                b
                for b in content
                if not (
                    isinstance(b, dict)
                    and b.get("type") == "tool_use"
                    and b.get("id") in inbound_ids
                )
            ]

        def _content_effectively_empty(content: Any) -> bool:
            """True when content has no user-visible text and no tool_use block.

            Bare ``thinking`` / ``redacted_thinking`` blocks are plumbing, not a
            standalone assistant turn, so a message left with only those (after
            the tool_use is stripped) should be dropped entirely.
            """
            if not content:
                return True
            if isinstance(content, str):
                return not content.strip()
            if isinstance(content, list):
                for b in content:
                    if isinstance(b, dict):
                        btype = b.get("type")
                        if btype == "text" and (b.get("text") or "").strip():
                            return False
                        if btype == "tool_use":
                            return False
                    elif isinstance(b, str) and b.strip():
                        return False
                return True
            return False

        cleaned: list[AnyMessage] = []
        for m in messages:
            if (
                isinstance(m, ToolMessage)
                and getattr(m, "tool_call_id", None) in inbound_ids
            ):
                continue
            if isinstance(m, AIMessage):
                tool_calls = list(getattr(m, "tool_calls", None) or [])
                kept = [tc for tc in tool_calls if tc.get("id") not in inbound_ids]
                new_content = _strip_content_tool_use(m.content)
                tool_calls_changed = len(kept) != len(tool_calls)
                content_changed = new_content is not m.content and (
                    new_content != m.content
                )
                if tool_calls_changed or content_changed:
                    if not kept and _content_effectively_empty(new_content):
                        continue
                    m = AIMessage(
                        content=new_content,
                        tool_calls=kept,
                        id=m.id,
                        additional_kwargs=dict(
                            getattr(m, "additional_kwargs", {}) or {}
                        ),
                    )
            cleaned.append(m)
        return cleaned

    def call_model(
        self,
        state: ABIAgentState,
    ) -> Command[Literal["call_tools", "__end__", "current_active_agent"]]:
        self._state.set_current_active_agent(self.name)
        logger.debug(f"🧠 Calling model for agent '{self._name}'")
        self._notify_call_model(self._name)

        # Persist routing into the checkpointed graph state so that the next
        # HTTP turn (which rebuilds the agent tree from scratch) restores who is
        # currently handling the conversation instead of resetting to the
        # supervisor. A handoff downstream (see make_handoff_tool) overrides
        # this value within the same step.
        routing_update: dict[str, Any] = {
            "current_active_agent": self._state.current_active_agent,
            "supervisor_agent": self._state.supervisor_agent,
        }

        # Inserting system prompt before messages.
        messages = state["messages"]
        if (
            self._state.supervisor_agent is not None
            and self._state.supervisor_agent.strip() != ""
            and self._state.supervisor_agent != self._name
        ):
            messages = self._strip_inbound_handoff_artifacts(messages)
        if state["system_prompt"]:
            messages = [
                SystemMessage(content=state["system_prompt"]),
            ] + messages
        # Bedrock (and some other providers) require toolUse.input to be a JSON
        # object. Normalize any prior assistant tool calls before re-sending.
        promote_text_handoffs = self._writes_tool_calls_as_text(self._chat_model)
        messages = self._normalize_tool_inputs_in_messages(
            messages, promote_text_handoffs
        )
        messages = compact_old_tool_messages(messages)
        logger.debug(f"Messages before calling model: {messages}")

        # Calling model. Only expose workspace-gated tools when a coding
        # workspace is bound to this request; otherwise the model never sees
        # tools it cannot use.
        chat_model = (
            self._chat_model_with_tools
            if coder_workspace_base.get()
            else self._chat_model_without_workspace_tools
        )
        try:
            if documents_turn_active() or slides_turn_active():
                response = _invoke_office_chat_model(chat_model, messages)
            else:
                response = chat_model.invoke(messages)
        except Exception as e:  # noqa: BLE001
            logger.error(f"Model invocation failed for agent '{self._name}': {e}")
            return Command(
                goto="__end__",
                update={
                    **routing_update,
                    "messages": [AIMessage(content=_friendly_model_invoke_error(e))],
                },
            )
        logger.debug(f"Model response: {response}")

        # Normalize freshly returned tool inputs so the next turn (and Bedrock
        # re-serialization) always sees a JSON object for toolUse.input.
        if isinstance(response, AIMessage):
            response = self._normalize_ai_message_tool_inputs(
                response, promote_text_handoffs
            )
            response = _surface_refusal(response)

        # Handle tool calls if present
        if (
            isinstance(response, AIMessage)
            and hasattr(response, "tool_calls")
            and len(response.tool_calls) > 0
        ):
            logger.debug("⏩ Calling tools")
            # TODO: Rethink this.
            # This is done to prevent an LLM to call multiple tools at once.
            # It's important because, as some tools are subgraphs, and that we are passing the full state, the subgraph will be able to mess with the state.
            # Therefore, if the LLM calls a tool here like the "add" method, and at the same time request the multiplication agent, the agent will mess with the state, and the result of the "add" tool will be lost.
            #### ----->  A solution would be to rebuild the state to make sure that the following message of a tool call it the response of that call. If we do that we should theroetically be able to call multiple tools at once, which would be more effective.
            # response.tool_calls = [response.tool_calls[0]]

            return Command(
                goto="call_tools",
                update={**routing_update, "messages": [response]},
            )

        if self._markdown_pretty_display:
            logger.debug("Applying Markdown pretty display to response")
            response = self._pretty_display_markdown(response)

        # Empty final replies under a supervisor become blank chat bubbles. Hand
        # control back so the supervisor can answer the same user turn instead
        # of persisting an empty AIMessage.
        has_supervisor = (
            self._state.supervisor_agent is not None
            and self._state.supervisor_agent.strip() != ""
            and self._state.supervisor_agent != self._name
        )
        if (
            isinstance(response, AIMessage)
            and not self._has_tool_calls(response)
            and self._ai_content_effectively_empty(response.content)
            and has_supervisor
        ):
            supervisor = self._state.supervisor_agent
            assert supervisor is not None
            logger.info(
                "Empty reply from '%s'; returning control to supervisor '%s'",
                self._name,
                supervisor,
            )
            self._state.set_current_active_agent(supervisor)
            return Command(
                goto="current_active_agent",
                graph=Command.PARENT,
                update={
                    **routing_update,
                    "current_active_agent": supervisor,
                },
            )

        # Sequential supervisor mode (opt-in): if a sequential_supervisor parent
        # tagged this sub-agent instance, hand control back to that supervisor when
        # we finish — so it can run the next step — instead of ending the whole turn.
        # Mirrors the request_help return path but triggers on normal completion.
        return_to = getattr(self, "_returns_to_supervisor", None)
        if return_to is not None and return_to != self._name:
            logger.debug(
                f"↩️  Sub-agent '{self._name}' returning control to supervisor "
                f"'{return_to}'"
            )
            self._state.set_current_active_agent(return_to)
            return Command(
                goto="current_active_agent",
                graph=Command.PARENT,
                update={
                    **routing_update,
                    "current_active_agent": return_to,
                    "messages": [response],
                },
            )

        return Command(
            goto="__end__",
            update={**routing_update, "messages": [response]},
        )

    @staticmethod
    def _merge_direct_tool_contents(messages: list[ToolMessage]) -> Any:
        """Build the reply for a turn whose tools are all ``return_direct``.

        One response is forwarded untouched, so structured content blocks reach
        the client exactly as the tool produced them.

        Multiple text responses are joined into one reply. When any response
        contains structured blocks, concatenate the blocks in call order and
        wrap plain strings as text blocks. Keep one assistant message without
        discarding images or other non-text content.
        """
        if len(messages) == 1:
            return messages[0].content
        if all(isinstance(message.content, str) for message in messages):
            return "\n\n".join(
                message.content
                for message in messages
                if isinstance(message.content, str) and message.content.strip()
            )
        blocks: list[str | dict] = []
        for message in messages:
            if isinstance(message.content, str):
                if message.content:
                    blocks.append({"type": "text", "text": message.content})
            else:
                blocks.extend(message.content)
        return blocks

    def call_tools(self, state: ABIAgentState) -> list[Command]:
        # Check if messages are present in the state.
        if (
            "messages" not in state
            or not isinstance(state["messages"], list)
            or len(state["messages"]) == 0
        ):
            logger.warning("No messages in state, cannot call tools")
            return [Command(goto="__end__")]

        # Check if the last message is an AIMessage and has tool calls.
        last_message: AnyMessage = state["messages"][-1]
        if (
            not isinstance(last_message, AIMessage)
            or not hasattr(last_message, "tool_calls")
            or len(last_message.tool_calls) == 0
        ):
            # Never the message itself: it is the model's answer.
            logger.warning(
                "No tool calls found in last message but call_tools was called "
                f"({type(last_message).__name__}, id {getattr(last_message, 'id', None)})"
            )
            return [Command(goto="__end__", update={"messages": [last_message]})]

        # Get the tool calls from the last message.
        tool_calls: list[ToolCall] = last_message.tool_calls
        assert len(tool_calls) > 0, state["messages"][-1]

        # Initialize the results list.
        results: list[Command] = []
        had_tool_error: bool = False

        # Initialize the called tools list.
        called_tools: list[BaseTool] = []
        for tool_call in tool_calls:
            tool_name: str = tool_call["name"]
            logger.debug(f"🛠️  Calling tool: {tool_name}")

            # Guard against hallucinated / out-of-scope tool names. A raw dict
            # lookup here would raise KeyError and kill the whole invoke thread
            # (the user sees a generic crash). Instead, surface a ToolMessage the
            # model can read so it can self-correct on the next loop.
            tool_ = self._tools_by_name.get(tool_name)
            if tool_ is None:
                available = sorted(self._tools_by_name.keys())
                logger.error(
                    f"🚨 Agent '{self._name}' tried to call unknown tool "
                    f"'{tool_name}'. Available tools: {available}"
                )
                had_tool_error = True
                results.append(
                    Command(
                        update={
                            "messages": [
                                ToolMessage(
                                    content=(
                                        f"Tool '{tool_name}' is not available to "
                                        f"agent '{self._name}'. Available tools: "
                                        f"{available}"
                                    ),
                                    name=tool_name,
                                    tool_call_id=tool_call["id"],
                                )
                            ]
                        },
                    )
                )
                continue

            tool_input_fields = tool_.get_input_schema().model_json_schema()[
                "properties"
            ]

            # For tools with InjectedToolCallId, we must pass the full ToolCall object
            # according to LangChain's requirements
            args: dict[str, Any] | ToolCall = tool_call

            # Check if tool needs state injection
            if "state" in tool_input_fields:
                args = {**tool_call, "state": state}  # inject state

            # Check if tool is a handoff tool
            is_handoff = tool_call["name"].startswith("transfer_to_")
            if is_handoff is True:
                if any(self._command_sets_active_agent(cmd) for cmd in results):
                    # Qwen often emits the same transfer_to_* twice in one
                    # turn. A second Command that writes current_active_agent
                    # crashes LangGraph (INVALID_CONCURRENT_GRAPH_UPDATE).
                    logger.debug(
                        f"Skipping duplicate handoff '{tool_name}': "
                        "current_active_agent already set this step"
                    )
                    results.append(
                        Command(
                            update={
                                "messages": [
                                    ToolMessage(
                                        content=(f"__handoff_duplicate__:{tool_name}"),
                                        name=tool_name,
                                        tool_call_id=tool_call["id"],
                                        additional_kwargs={"internal": True},
                                    )
                                ]
                            }
                        )
                    )
                    continue
                args = {"state": state, "tool_call": {**tool_call, "role": "tool_call"}}

            # A handoff to an agent that is not (or no longer) a sub-agent of this
            # one: the agents a caller may not use are left out of its turn.
            if tool_name.startswith("transfer_to_") and tool_name.removeprefix(
                "transfer_to_"
            ) not in {Agent.validate_name(a.name) for a in self._agents}:
                had_tool_error = True
                results.append(
                    Command(
                        update={
                            "messages": [
                                ToolMessage(
                                    content=f"Tool '{tool_name}' is not available to agent '{self._name}'.",
                                    name=tool_name,
                                    tool_call_id=tool_call["id"],
                                )
                            ]
                        },
                    )
                )
                continue

            # A module's workflow or pipeline the caller may not run here.
            refused = tool_scope_refused(tool_)
            if refused is not None:
                kind, module, name = refused
                had_tool_error = True
                results.append(
                    Command(
                        update={
                            "messages": [
                                ToolMessage(
                                    content=f"You may not run the {kind} {name} of {module} here.",
                                    name=tool_name,
                                    tool_call_id=tool_call["id"],
                                )
                            ]
                        },
                    )
                )
                continue

            # Try to invoke the tool.
            try:
                logger.debug(f"🔧 Tool arguments: {args.get('args')}")
                tool_response = tool_.invoke(args)
                logger.debug(
                    f"📦 Tool response: {tool_response.content if hasattr(tool_response, 'content') else tool_response}"
                )
                if (
                    tool_response is not None
                    and hasattr(tool_response, "name")
                    and tool_response.name == "request_help"
                    and self._state.supervisor_agent is not None
                    and self._state.supervisor_agent.strip() != ""
                    and self._state.supervisor_agent != self.name
                ):
                    self._state.set_current_active_agent(self._state.supervisor_agent)
                    self._state.set_requesting_help(True)
                    results.append(
                        Command(goto="current_active_agent", graph=Command.PARENT)
                    )
                    return results

                called_tools.append(tool_)

                # Handle tool response.
                if isinstance(tool_response, ToolMessage):
                    results.append(Command(update={"messages": [tool_response]}))
                elif isinstance(tool_response, Command):
                    results.append(tool_response)
                else:
                    logger.warning(
                        f"Tool call {tool_name} returned an unexpected type: {type(tool_response)}"
                    )
                    results.append(
                        Command(
                            goto="__end__",
                            update={
                                "messages": [
                                    ToolMessage(
                                        content=str(tool_response),
                                        tool_call_id=tool_call["id"],
                                    )
                                ]
                            },
                        )
                    )
            except Exception as e:  # noqa: BLE001
                logger.error(f"🚨 Tool call {tool_name} failed: {e}")
                had_tool_error = True
                called_tools.append(tool_)
                results.append(
                    Command(
                        update={
                            "messages": [
                                ToolMessage(
                                    content=tool_error_message(tool_name, e),
                                    name=tool_name,
                                    tool_call_id=tool_call["id"],
                                )
                            ]
                        },
                    )
                )

        assert len(results) > 0, state

        # Checking if every called tools has return_direct set to True.
        # This is used to know if we can send the ToolMessage to the call_model node.
        return_direct: bool = True
        for t in called_tools:
            if hasattr(t, "return_direct") and t.return_direct is False:
                return_direct = False
                break

        # If the last response is a ToolMessage, we want the model to interpret it.
        last_tool_reponse: ToolMessage | Command | None = pd.get(
            results[-1], "update.messages[-1]", None
        )
        logger.debug(f"last_tool_reponse: {last_tool_reponse}")

        # Every tool response this turn produced, in call order. A turn can
        # carry more than one: the model is free to ask for several tools at
        # once, and when they are all return_direct every one of those
        # responses is an answer addressed to the user, not just the last.
        direct_tool_responses: list[ToolMessage] = [
            message
            for message in (
                pd.get(result, "update.messages[-1]", None) for result in results
            )
            if isinstance(message, ToolMessage)
            and isinstance(message.name, str)
            and not message.name.startswith("transfer_to_")
        ]
        if had_tool_error:
            # A tool call failed — including the case where a sub-agent
            # hallucinated a ``transfer_to_*`` handoff tool it does not own and
            # invoked it on itself. Re-call the model so it reads the error
            # ToolMessage and self-corrects on the next loop. This is hoisted
            # above the handoff guard below on purpose: a *successful* handoff
            # navigates via ``Command(goto=...)`` and never sets
            # ``had_tool_error``, so real handoffs are unaffected — but a *failed*
            # transfer still carries a ``transfer_to_*`` name and would otherwise
            # be swallowed by that guard, ending the turn on a raw error with no
            # user-facing reply.
            logger.debug("⏩ Calling model to interpret the tool error response.")
            results.append(Command(goto="call_model"))
        elif (
            isinstance(last_tool_reponse, ToolMessage)
            and hasattr(last_tool_reponse, "name")
            and last_tool_reponse.name is not None
            and not last_tool_reponse.name.startswith("transfer_to_")
        ):
            if return_direct is False:
                logger.debug("⏩ Calling model to interpret the tool response.")
                results.append(Command(goto="call_model"))
            else:
                logger.debug(
                    "📧 Injecting ToolMessage into AIMessage for the user to see."
                )
                results.append(
                    Command(
                        update={
                            "messages": [
                                AIMessage(
                                    content=self._merge_direct_tool_contents(
                                        direct_tool_responses
                                    )
                                )
                            ]
                        }
                    )
                )

        logger.debug(f"✅ Tool results: {results}")
        return self._one_routing_write_per_step(results)

    @staticmethod
    def _command_sets_active_agent(cmd: Command) -> bool:
        update = getattr(cmd, "update", None)
        return isinstance(update, dict) and "current_active_agent" in update

    @staticmethod
    def _one_routing_write_per_step(results: list[Command]) -> list[Command]:
        """Keep a single current_active_agent write per LangGraph step.

        LastValue channels reject two values. Parallel transfer_to_* calls
        from one model turn used to crash the invoke thread.
        """
        seen = False
        collapsed: list[Command] = []
        for cmd in results:
            if not Agent._command_sets_active_agent(cmd):
                collapsed.append(cmd)
                continue
            if not seen:
                seen = True
                collapsed.append(cmd)
                continue
            update = cmd.update or {}
            messages = update.get("messages")
            if messages:
                collapsed.append(Command(update={"messages": messages}))
        return collapsed

    @property
    def workflow(self) -> StateGraph:
        return self._workflow

    def _identity(self) -> dict[str, Any]:
        """Snapshot the per-request identity ContextVars (set by API layer)."""
        return {
            "user_id": agent_user_id.get(),
            "chat_id": agent_chat_id.get() or self._state.thread_id,
            "container": agent_container.get(),
        }

    def _publish_agent_event(self, event: Any) -> None:
        """Best-effort publish to the process-wide EventService.

        Silently no-ops when no EventService is configured (tests, library use
        outside a loaded engine). Failures in the EventService must never
        break the conversation flow.
        """
        events = get_default_event_service()
        if events is None:
            return
        try:
            events.publish(event)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Agent '{self._name}': failed to publish event: {exc}")

    def _stringify_content(self, value: Any) -> str | None:
        """Coerce a LangChain message content (str, list of blocks, or None) to a string for event storage."""
        if value is None:
            return None
        if isinstance(value, str):
            return value
        try:
            import json

            return json.dumps(value, default=str)
        except Exception:  # noqa: BLE001
            return str(value)

    def _notify_tool_usage(self, message: AnyMessage):
        self._event_queue.put(ToolUsageEvent(payload=message))
        self._on_tool_usage(message)
        identity = self._identity()
        import json

        for call in getattr(message, "tool_calls", []) or []:
            args = (
                call.get("args")
                if isinstance(call, dict)
                else getattr(call, "args", None)
            )
            try:
                args_str = json.dumps(args, default=str) if args is not None else None
            except Exception:  # noqa: BLE001
                args_str = str(args)
            self._publish_agent_event(
                AgentToolCalled(
                    agent_name=self._name,
                    tool_name=call.get("name")
                    if isinstance(call, dict)
                    else getattr(call, "name", None),
                    tool_call_id=call.get("id")
                    if isinstance(call, dict)
                    else getattr(call, "id", None),
                    tool_args=args_str,
                    **identity,
                )
            )

    @staticmethod
    def _tool_response_key(message: Any) -> Any:
        """Dedupe key for a tool response seen on the stream.

        LangChain leaves ``ToolMessage.id`` unset, so keying on it makes every
        response after the first in a turn collide on ``None`` and get
        dropped. ``tool_call_id`` is the identifier the model actually
        assigned; fall back to object identity when there is none.
        """
        if isinstance(message, dict):
            return message.get("tool_call_id") or id(message)
        return getattr(message, "tool_call_id", None) or message.id or id(message)

    def _find_tool(self, name: str, seen: set[int] | None = None) -> Any:
        """The tool called *name* in this agent or, depth first, its sub-agents.

        A supervisor streams its sub-agents' graphs too, so the tool behind a
        response it reports may belong to any agent below it.
        """
        seen = seen if seen is not None else set()
        if id(self) in seen:
            return None
        seen.add(id(self))
        tool = getattr(self, "_tools_by_name", {}).get(name)
        if tool is not None:
            return tool
        for agent in getattr(self, "_agents", None) or []:
            tool = agent._find_tool(name, seen)
            if tool is not None:
                return tool
        return None

    def _is_chat_source(self, message: AnyMessage) -> bool:
        """Whether the URLs in this tool response may be listed as sources."""
        tool = self._find_tool(str(getattr(message, "name", "") or ""))
        metadata = getattr(tool, "metadata", None) or {}
        return metadata.get("chat_source") is not False

    def _notify_tool_response(self, message: AnyMessage):
        self._event_queue.put(
            ToolResponseEvent(
                payload=message, chat_source=self._is_chat_source(message)
            )
        )
        self._on_tool_response(message)
        content = self._stringify_content(getattr(message, "content", None))
        self._publish_agent_event(
            AgentToolResponded(
                agent_name=self._name,
                tool_name=getattr(message, "name", None),
                tool_call_id=getattr(message, "tool_call_id", None),
                content=content,
                content_length=len(content) if content is not None else None,
                **self._identity(),
            )
        )

    def _notify_ai_message(self, message: AnyMessage, agent_name: str):
        self._event_queue.put(AIMessageEvent(payload=message, agent_name=agent_name))
        self._on_ai_message(message, agent_name)
        self._call_hook(self.onAImessage, message, agent_name)
        content = self._stringify_content(getattr(message, "content", None))
        self._publish_agent_event(
            AgentAIMessageEmitted(
                agent_name=agent_name,
                content=content,
                content_length=len(content) if content is not None else None,
                **self._identity(),
            )
        )

    def _notify_call_model(self, agent_name: str):
        self._event_queue.put(CallModelEvent(payload=agent_name, agent_name=agent_name))
        self._on_call_model(agent_name)
        self._publish_agent_event(
            AgentModelCalled(agent_name=agent_name, **self._identity())
        )

    def _notify_agent_routing(self, agent_name: str):
        self._event_queue.put(
            AgentRoutingEvent(payload=agent_name, agent_name=agent_name)
        )
        self._on_agent_routing(agent_name)
        self._publish_agent_event(
            AgentRouted(
                agent_name=self._name,
                routed_to=agent_name,
                **self._identity(),
            )
        )

    def _sync_event_queue_with_subagents(self):
        """Ensure all nested sub-agents publish runtime events to the same queue."""
        for agent in self._agents:
            agent._event_queue = self._event_queue
            agent._sync_event_queue_with_subagents()

    def _call_hook(self, hook: Callable[..., Any], *args: Any) -> None:
        """Invoke a subclass hook best-effort.

        The return value is discarded and exceptions are swallowed: a hook is
        purely an observation point and must never alter or break the
        conversation flow.
        """
        try:
            hook(*args)
        except Exception as exc:  # noqa: BLE001
            name = getattr(hook, "__name__", "hook")
            logger.warning(f"Agent '{self._name}': {name} raised: {exc}")

    # Subclass hooks. No-ops on the base class -- override them in an agent that
    # inherits from Agent to observe the conversation as it happens. Nothing is
    # expected back: the return value is ignored and a raising hook is logged
    # and swallowed rather than propagated.

    def onHumanMessage(self, message: AnyMessage) -> None:
        """Called every time a new human message enters the conversation.

        Fires once per user turn, before the message reaches the model.

        Args:
            message (AnyMessage): The HumanMessage that was just received.
        """

    def onAImessage(self, message: AnyMessage, agent_name: str) -> None:
        """Called every time a new AI message is emitted.

        Fires for assistant messages produced by this agent and by any of its
        sub-agents -- ``agent_name`` tells them apart. Assistant messages that
        only carry tool calls do not count as AI messages here; those are
        reported through the ``on_tool_usage`` callback instead.

        Args:
            message (AnyMessage): The AIMessage that was just emitted.
            agent_name (str): Name of the agent that produced the message.
        """

    def on_tool_usage(self, callback: Callable[[AnyMessage], None]):
        """Register a callback to be called when a tool is used.

        The callback will be invoked whenever the model makes a tool call,
        before the tool is actually executed.

        Args:
            callback (Callable[[AnyMessage], None]): Function to call with the message
                containing the tool call
        """
        self._on_tool_usage = callback
        # # Also set the callback on all sub-agents to ensure they notify properly
        # for agent in self._agents:
        #     agent.on_tool_usage(callback)

    def on_tool_response(self, callback: Callable[[AnyMessage], None]):
        """Register a callback to be called when a tool response is received.

        The callback will be invoked whenever a tool response message is processed,
        before passing the messages to the model.

        Args:
            callback (Callable[[AnyMessage], None]): Function to call with the message
                containing the tool response
        """
        self._on_tool_response = callback
        # # Also set the callback on all sub-agents to ensure they notify properly
        # for agent in self._agents:
        #     agent.on_tool_response(callback)

    def on_ai_message(self, callback: Callable[[AnyMessage, str], None]):
        """Register a callback to be called when an AI message is received."""
        self._on_ai_message = callback
        # Also set the callback on all sub-agents to ensure they notify properly
        for agent in self._agents:
            agent.on_ai_message(callback)

    @property
    def app(self):
        """Get the underlying Langchain app.
        This property exposes the underlying Langchain app for advanced usage scenarios.
        Users can call app.invoke() directly with custom message sequences and configurations
        if they need more control than the standard invoke() method provides.

        Returns:
            RunnableSequence: The Langchain runnable sequence that processes messages
        """
        return self._app

    def stream(self, prompt: str) -> Generator[dict[str, Any] | Any, None, None]:
        """Process a user prompt through the agent and yield responses as they come.

        Args:
            prompt (str): The user's text prompt to process

        Yields:
            str: The model's response text
        """
        # A turn no boundary bound (a script, the CLI) trusts the URLs of its own
        # prompt, for this call only; the Nexus chat, /complete and the gateway
        # bind the user's message alone (confirmation.py), never a preamble.
        token = None
        if agent_turn_trust.get() is None:
            token = agent_turn_trust.set(
                TurnTrust.from_text(self._stringify_content(prompt) or "")
            )
        try:
            yield from self._stream_turn(prompt)
        finally:
            if token is not None:
                try:
                    agent_turn_trust.reset(token)
                except ValueError:
                    # Closed from another context (another turn's): its trust
                    # is its own, and this one went with the context it was in.
                    pass

    def _stream_turn(self, prompt: str) -> Generator[dict[str, Any] | Any, None, None]:
        """The turn of ``stream``, once its trust is bound."""
        prompt_str = self._stringify_content(prompt)
        self._publish_agent_event(
            AgentUserMessageReceived(
                agent_name=self._name,
                content=prompt_str,
                content_length=len(prompt_str) if prompt_str is not None else None,
                **self._identity(),
            )
        )

        human_message = HumanMessage(content=prompt)
        self._call_hook(self.onHumanMessage, human_message)

        notified = {}

        stream_config: RunnableConfig = {
            # The caller travels with the run: the engine's memory binds each
            # thread to it, and LangGraph saves writes outside this context.
            "configurable": memory_config(self._state.thread_id)
        }
        # Default LangGraph limit is 25. A slides or documents turn (search,
        # then one batched write) needs more. 160 is the office-agent budget.
        # This also covers a deck or document requested from the main chat,
        # where no file is open yet at the start of the turn.
        if slides_turn_active():
            stream_config["recursion_limit"] = SLIDES_RECURSION_LIMIT
        elif documents_turn_active():
            stream_config["recursion_limit"] = DOCUMENTS_RECURSION_LIMIT
        else:
            # An agent may declare its own budget (class attribute). Grounded
            # answers (read the code, then explain) and supervisor handoffs run
            # past LangGraph's default 25 steps.
            own_limit = getattr(self, "recursion_limit", None)
            if isinstance(own_limit, int) and own_limit > 0:
                stream_config["recursion_limit"] = own_limit
        for chunk in self.graph.stream(
            {"messages": [human_message]},
            config=stream_config,
            subgraphs=True,
        ):
            source, payload = chunk
            agent_name = self._name if len(source) == 0 else source[0].split(":")[0]
            if isinstance(payload, dict):
                last_messages = []
                v = next(iter(payload.values()))

                if v is None:
                    continue

                if isinstance(v, dict):
                    if (
                        "messages" in v
                        and isinstance(v["messages"], list)
                        and len(v["messages"]) > 0
                    ):
                        last_messages = [v["messages"][-1]]
                    else:
                        continue
                elif isinstance(v, list):
                    last_messages = []
                    for e in v:
                        if (
                            isinstance(e, dict)
                            and "messages" in e
                            and isinstance(e["messages"], list)
                            and len(e["messages"]) > 0
                        ):
                            last_messages.append(e["messages"][-1])
                else:
                    continue

                for last_message in last_messages:
                    if isinstance(last_message, AIMessage):
                        if self._has_tool_calls(last_message):
                            # This is a tool call.
                            self._notify_tool_usage(last_message)
                        else:
                            # This if is here to filter each source of AIMessage. Which means that it will notify ai message only if the methods:
                            # - call_model
                            # - call_tools
                            # are called.
                            # If you need another method to be able to return an AIMessage or a Command(..., update={"messages": [AIMessage(...)]}) we either need to add it to the list or have this specific method calling self._notify_ai_message directly.

                            allowed_sources_of_ai_message = ["call_model", "call_tools"]
                            if any(
                                source in payload
                                for source in allowed_sources_of_ai_message
                            ):
                                self._notify_ai_message(last_message, agent_name)

                    elif isinstance(last_message, ToolMessage):
                        is_handoff_tool_response = (
                            hasattr(last_message, "name")
                            and isinstance(last_message.name, str)
                            and last_message.name.startswith("transfer_to_")
                        )
                        response_key = self._tool_response_key(last_message)
                        if (
                            response_key not in notified
                            and is_handoff_tool_response is False
                        ):
                            self._notify_tool_response(last_message)
                            notified[response_key] = True
                    else:
                        if "tool_call_id" in last_message:
                            if last_message["tool_call_id"] not in notified:
                                self._notify_tool_response(last_message)
                                notified[last_message["tool_call_id"]] = True
            yield chunk

    def invoke(self, prompt: str) -> str:
        """Process a user prompt through the agent and return the response.

        This method takes a text prompt from the user, processes it through the underlying
        Langchain app, and returns the model's response. The prompt is wrapped in a
        HumanMessage and processed in a new message sequence.

        Args:
            prompt (str): The user's text prompt to process


            str: The model's response text
        """

        chunks: list[dict[str, Any]] = []
        for chunk in self.stream(prompt):
            if isinstance(chunk, tuple):
                chunk = chunk[1]

            if not isinstance(chunk, dict):
                continue

            chunks.append(chunk)

        if len(chunks) == 0:
            return ""

        last_chunk_values = list(chunks[-1].values())
        if len(last_chunk_values) == 0:
            return ""
        value = last_chunk_values[0]
        messages = []
        if (
            isinstance(value, dict)
            and "messages" in value
            and isinstance(value["messages"], list)
        ):
            messages = value["messages"]
        elif isinstance(value, list) and len(value) > 0:
            last_item = value[-1]
            if (
                isinstance(last_item, dict)
                and "messages" in last_item
                and isinstance(last_item["messages"], list)
            ):
                messages = last_item["messages"]

        if len(messages) == 0:
            return ""

        last_message = messages[-1]
        if hasattr(last_message, "content"):
            content = last_message.content
        else:
            content = str(last_message) if last_message is not None else ""
        # content = list(chunks[-1].values())[0]["messages"][-1].content

        completion_content = self._content_to_text(content)
        self._publish_agent_event(
            AgentInvocationCompleted(
                agent_name=self._name,
                content=completion_content,
                content_length=len(completion_content)
                if completion_content is not None
                else None,
                **self._identity(),
            )
        )

        return completion_content

    def reset(self):
        """Reset the agent's conversation state.

        This method increments the internal thread ID counter, effectively starting a new
        conversation thread. Any subsequent invocations will be processed as part of a
        new conversation context.
        """
        try:
            current_thread_id = int(self._state.thread_id)
            self._state.set_thread_id(str(current_thread_id + 1))
        except (ValueError, TypeError):
            # If thread_id is not a valid integer, generate a new UUID
            self._state.set_thread_id(str(uuid.uuid4()))

    def _tools_for_duplicate(self, clone: Agent) -> list[Tool | BaseTool | Agent]:
        """Rebuild the tool list the same way ``__init__`` does, without re-init."""
        from naas_abi_core.services.agent.tools.default_tools import default_tools

        tools: list[Tool | BaseTool | Agent] = list(self._original_tools)
        if clone._enable_default_tools:
            tools.extend(default_tools(clone))

        has_supervisor = (
            clone._state.supervisor_agent is not None
            and clone._state.supervisor_agent.strip() != ""
            and clone._state.supervisor_agent != clone._name
        )
        if has_supervisor:

            @tool(return_direct=True)
            def request_help(reason: str):
                """
                Request help from the supervisor agent when you (the LLM) are uncertain about the next step or do not have the required capability to fulfill the user's request.

                Use this tool if:
                - You are unsure how to proceed.
                - You lack the necessary knowledge or ability to complete the task.
                - The user's request is outside your capabilities or unclear.

                Args:
                    reason (str): A brief explanation of why you are requesting help (e.g., "I am uncertain about the next step", "I do not have the required capability", "The user's request is unclear").

                The supervisor agent will review your reason and provide assistance or take over the conversation.
                """
                logger.debug(
                    f"'{clone.name}' is requesting help from the supervisor agent"
                )
                return f"Requesting help from the supervisor agent because {reason}."

            tools.append(request_help)

        return tools

    def _populate_duplicate_shell(self, clone: Agent) -> None:
        """Copy subclass-specific fields onto a shell duplicate before ``build_graph``."""

    def _duplicate_shell(
        self,
        queue: Queue,
        shared_state: AgentSharedState,
        duplicated_children: list[Agent],
        *,
        narrowed: bool = False,
    ) -> Agent:
        """Fast per-request clone: reuse wired tools/models, only rebuild graphs.

        ``narrowed``: some sub-agents were left out, so the template's models,
        bound with their handoff tools, are rebound to the clone's own tools."""
        clone = object.__new__(type(self))

        clone._name = self._name
        clone._description = self._description
        clone._markdown_pretty_display = self._markdown_pretty_display
        clone._enable_default_tools = self._enable_default_tools
        clone._configuration = self._configuration
        clone._state = shared_state
        clone._event_queue = queue
        clone._checkpointer = self._checkpointer
        clone._original_agents = duplicated_children
        clone._original_tools = list(self._original_tools)
        clone._native_tools = list(getattr(self, "_native_tools", None) or [])

        clone._chat_model = self._chat_model
        clone._chat_model_with_tools = self._chat_model_with_tools
        clone._chat_model_without_workspace_tools = (
            self._chat_model_without_workspace_tools
        )
        clone._chat_model_output_version = getattr(
            self, "_chat_model_output_version", None
        )

        clone._on_tool_usage = self._configuration.on_tool_usage
        clone._on_tool_response = self._configuration.on_tool_response
        clone._on_ai_message = self._configuration.on_ai_message
        clone._on_call_model = self._configuration.on_agent_calling
        clone._on_agent_routing = self._configuration.on_agent_routing

        tools = self._tools_for_duplicate(clone)
        structured_tools, runtime_agents = clone.prepare_tools(
            cast(list[Tool | BaseTool | Agent], tools),
            duplicated_children,
        )
        clone._tools = tools
        clone._structured_tools = structured_tools
        clone._agents = runtime_agents
        clone._tools_by_name = {tool.name: tool for tool in structured_tools}
        if narrowed:
            clone._bind_chat_models()

        if getattr(clone, "sequential_supervisor", False):
            for sub_agent in clone._agents:
                if sub_agent.name != clone._name:
                    sub_agent._returns_to_supervisor = clone._name

        self._populate_duplicate_shell(clone)
        clone._sync_event_queue_with_subagents()
        clone.build_graph()
        return clone

    def duplicate(
        self,
        queue: Queue | None = None,
        agent_shared_state: AgentSharedState | None = None,
        *,
        keep: Callable[[Agent], bool] | None = None,
    ) -> Agent:
        """Create a new instance of the agent with the same configuration.

        This method creates a deep copy of the agent with the same configuration
        but with its own independent state. This is useful when you need to run
        multiple instances of the same agent concurrently.

        ``keep``: the sub-agents the copy may have, at every depth (the agents a
        caller may use). A sub-agent it refuses is left out before the copy is
        built: no handoff tool, no graph node, no intent routes to it.

        Returns:
            Agent: A new Agent instance with the same configuration
        """
        shared_state = agent_shared_state or AgentSharedState()

        if queue is None:
            queue = Queue()

        children = [a for a in self._original_agents if keep is None or keep(a)]
        duplicated_children: list[Agent] = [
            duplicate_sub_agent(agent, queue, shared_state, keep) for agent in children
        ]

        new_agent = self._duplicate_shell(
            queue,
            shared_state,
            duplicated_children,
            narrowed=len(children) != len(self._original_agents),
        )

        own_limit = getattr(self, "recursion_limit", None)
        if isinstance(own_limit, int) and own_limit > 0:
            new_agent.recursion_limit = own_limit

        return new_agent

    def as_api(
        self,
        router: APIRouter,
        route_name: str = "",
        name: str = "",
        description: str = "",
        description_stream: str = "",
        tags: list[str | Enum] | None = None,
    ) -> None:
        """Adds API endpoints for this agent to the given router.

        The kernel API does not call this: the engine serves no ``/agents``
        routes. Callers use Nexus ``/api/v1/chat/completions`` with a personal
        key (apps/api/AGENTS.md). It stays for an app with a router of its own.

        Args:
            router (APIRouter): The router to add endpoints to
            route_name (str): Optional prefix for route names. Defaults to ""
            name (str): Optional name to add to the endpoints. Defaults to ""
            description (str): Optional description to add to the endpoints. Defaults to ""
            description_stream (str): Optional description to add to the stream endpoints. Defaults to ""
            tags (list[str]): Optional list of tags to add to the endpoints. Defaults to None
        """

        route_name = route_name or self._name
        name = name or self._name.capitalize().replace("_", " ")
        description = description or self._description
        description_stream = description_stream or self._description

        @router.post(
            f"/{route_name}/completion" if route_name else "/completion",
            name=f"{name} completion",
            description=description,
            tags=tags,
        )
        def completion(query: CompletionQuery):
            if isinstance(query.thread_id, int):
                query.thread_id = str(query.thread_id)

            fresh_state = AgentSharedState(thread_id=query.thread_id)
            new_agent = self.duplicate(agent_shared_state=fresh_state)
            try:
                return new_agent.invoke(query.prompt)
            except ThreadNotOwned as exc:
                from fastapi import HTTPException

                # Another principal's thread: refused, not a server error.
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except ThreadClaimRace as exc:
                from fastapi import HTTPException

                # Released while claiming: a retry settles it.
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        @router.post(
            f"/{route_name}/stream-completion" if route_name else "/stream-completion",
            name=f"{name} stream completion",
            description=description_stream,
            tags=tags,
        )
        async def stream_completion(query: CompletionQuery):
            if isinstance(query.thread_id, int):
                query.thread_id = str(query.thread_id)

            fresh_queue: Queue = Queue()
            fresh_state = AgentSharedState(thread_id=query.thread_id)
            new_agent = self.duplicate(
                queue=fresh_queue, agent_shared_state=fresh_state
            )
            # Only SSE fields go on the wire; in-process flags such as
            # `chat_source` are not ServerSentEvent arguments.
            return EventSourceResponse(
                (
                    {"event": event["event"], "data": event["data"]}
                    if isinstance(event, dict)
                    else event
                    for event in new_agent.stream_invoke(query.prompt)
                ),
                media_type="text/event-stream; charset=utf-8",
            )

    def stream_invoke(self, prompt: str):
        """Process a user prompt through the agent and yield responses as they come.

        Args:
            prompt (str): The user's text prompt to process

        Yields:
            dict: Event data formatted for SSE
        """

        # Start a thread to run the invoke and put results in queue
        def run_invoke():
            try:
                final_state = self.invoke(prompt)
            except Exception as e:  # noqa: BLE001
                # `exc_info` is a stdlib-logging kwarg; loguru treats any kwarg as
                # a `str.format` argument, so passing it makes loguru re-format an
                # already-interpolated message. Provider errors carry literal
                # braces (e.g. OpenRouter's `{'error': {...}}` body), which then
                # raise `KeyError` from inside the logging call and mask the real
                # failure. `logger.opt(exception=True)` attaches the traceback
                # without touching the message.
                logger.opt(exception=True).error(
                    f"Agent invoke thread error for '{self._name}': {e}"
                )
                final_state = _friendly_model_invoke_error(e)
            self._event_queue.put(FinalStateEvent(payload=final_state))

        from threading import Thread

        # Carry identity ContextVars across the thread boundary
        # so events published from inside invoke() stay tagged with the caller's
        # request scope. Raw Thread() does not inherit context by default.
        ctx = copy_context()
        thread = Thread(target=ctx.run, args=(run_invoke,))
        thread.start()

        final_state = None
        while True:
            try:
                message = self._event_queue.get(timeout=0.05)
                if isinstance(message, ToolUsageEvent):
                    yield {
                        "event": "tool_usage",
                        "data": str(message.payload.tool_calls[0]["name"]),
                    }
                elif isinstance(message, ToolResponseEvent):
                    raw = str(pd.get(message, "payload.content", "NULL"))
                    tool_response: dict[str, Any] = {
                        "event": "tool_response",
                        "data": _truncate_tool_content(raw, _MAX_TOOL_RESULT_CHARS),
                    }
                    if not message.chat_source:
                        tool_response["chat_source"] = False
                    yield tool_response
                elif isinstance(message, AIMessageEvent):
                    yield {
                        "event": "ai_message",
                        "data": self._content_to_text(message.payload.content),
                    }
                elif isinstance(message, CallModelEvent):
                    yield {
                        "event": "call_model",
                        "data": str(message.payload),
                    }
                elif isinstance(message, AgentRoutingEvent):
                    yield {
                        "event": "agent_routing",
                        "data": str(message.payload),
                    }
                elif isinstance(message, FinalStateEvent):
                    final_state = message.payload
                    break
            except Empty:
                # An empty queue is the only state in which a dead worker can be
                # observed reliably: if `run_invoke` died before queueing a
                # FinalStateEvent, nothing will ever arrive. This check used to
                # sit after the `get()` above, so it was unreachable in exactly
                # that case — `get` raised Empty, we swallowed it, and the loop
                # spun forever instead of reporting the dead thread.
                # `empty()` is re-checked to close the race where the worker
                # queues an event and exits between the timeout and `is_alive()`.
                if (
                    not thread.is_alive()
                    and self._event_queue.empty()
                    and final_state is None
                ):
                    # We have a problem.
                    raise RuntimeError(
                        "Agent thread has died and no final state event was received."
                    )

        response = self._content_to_text(final_state)
        logger.debug(f"Response: {response}")

        # Use a buffer to handle text chunks
        buffer = ""
        for char in response:
            buffer += char
            if char in ["\n", "\r"]:
                # if buffer.strip():  # Only send non-empty lines
                yield {"event": "message", "data": buffer.rstrip()}
                buffer = ""

        # Don't forget remaining text
        if buffer.strip():
            yield {"event": "message", "data": buffer}

        yield {"event": "done", "data": "[DONE]"}

    @property
    def tools(self) -> list[Tool | BaseTool]:
        """Get the list of tools available to the agent.

        Returns:
            list[Tool]: List of tools configured for this agent
        """
        return self._structured_tools

    @property
    def name(self) -> str:
        """Get the name of the agent.

        Returns:
            str: The agent's name
        """
        return self._name

    @property
    def description(self) -> str:
        """Get the description of the agent.

        Returns:
            str: The agent's description
        """
        return self._description

    @property
    def agents(self) -> list[Agent]:
        return self._agents

    @property
    def chat_model(self) -> BaseChatModel:
        """Get the chat model used by the agent.

        Returns:
            BaseChatModel: The agent's chat model
        """
        if isinstance(self._chat_model, ChatModel):
            return self._chat_model.model
        return self._chat_model

    @property
    def configuration(self) -> AgentConfiguration:
        """Get the configuration used by the agent.

        Returns:
            AgentConfiguration: The agent's configuration
        """
        return self._configuration

    def hello(self) -> str:
        return "Hello"


def duplicate_sub_agent(
    agent: Agent,
    queue: Queue,
    shared_state: AgentSharedState,
    keep: Callable[[Agent], bool] | None,
) -> Agent:
    """``agent.duplicate``, handing ``keep`` down to a sub-agent whose
    ``duplicate`` takes it (a subclass overriding it may not: its own sub-agents
    are then left to the caller's pruning and the run-time checks)."""
    if keep is not None and "keep" in inspect.signature(agent.duplicate).parameters:
        return agent.duplicate(queue, shared_state, keep=keep)
    return agent.duplicate(queue, shared_state)


def make_handoff_tool(*, agent: Agent, parent_graph: bool = False) -> BaseTool:
    """Create a tool that can return handoff via a Command"""
    agent_name = Agent.validate_name(agent.name)
    tool_name = f"transfer_to_{agent_name}"

    @tool(tool_name)
    def handoff_to_agent(
        # # optionally pass current graph state to the tool (will be ignored by the LLM)
        state: Annotated[dict, InjectedState],
        # optionally pass the current tool call ID (will be ignored by the LLM)
        tool_call: Annotated[ToolCall, ToolCall],
    ):
        """Ask another agent for help."""
        tool_message = ToolMessage(
            content=f"__handoff__:{agent_name}",
            name=tool_name,
            tool_call_id=tool_call["id"],
            additional_kwargs={
                "internal": True,
                "handoff_target": agent_name,
            },
        )

        agent.state.set_current_active_agent(agent_name)

        return Command(
            # navigate to another agent node in the PARENT graph
            goto=agent_name,
            graph=Command.PARENT if parent_graph else None,
            # This is the state update that the agent `agent_name` will see when it is invoked.
            # We're passing agent's FULL internal message history AND adding a tool message to make sure
            # the resulting chat history is valid. See the paragraph above for more information.
            # ``current_active_agent`` is persisted through the checkpointer so the
            # delegation is restored on the next turn instead of routing back to
            # the supervisor.
            update={
                "messages": state["messages"] + [tool_message],
                "current_active_agent": agent_name,
            },
        )

    assert isinstance(handoff_to_agent, BaseTool)

    return handoff_to_agent
