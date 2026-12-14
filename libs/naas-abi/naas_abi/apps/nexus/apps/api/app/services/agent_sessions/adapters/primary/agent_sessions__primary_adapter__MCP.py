"""ABI's MCP route for the agents of agent sessions: ``/api/agent-sessions/mcp``.

A running agent whose profile has tools gets this route in ``session/new`` and
``session/load`` (ACP's ``mcp_servers``, an HTTP server named ``abi``), with
its **session key** as a bearer: a personal key of the session's owner,
audience ``abi:delegated:agent-session``, bound to the session (its
``resource``) and narrowed (its ``abi_scope``). MCP over streamable HTTP,
stateless: each POST runs ``fastmcp``'s server in the request's own task.

**Who.** The route takes a session key (or the token it buys) and nothing
else: a session, an API key or a coding key is refused (403), and the key is
refused on every other route (``services/auth/credentials.py``). The session
comes from the key, never from the request. The core service checks that the
session is live and that the key is its **current** key
(``AgentSessionService.mcp_session``): after a close, an idle stop, a failure,
an engine restart or a renewal the key is refused at once (401), also while a
token it bought is still valid. The owner must use the feature
``agent_session`` in the session's workspace (else 404): the key's scope
always allows that one check (``McpKeyPorts.mcp_scope``). Each tool then runs
as ``api`` for the session's owner, in the session's container (its
workspace, or a project of it where a work run started it), narrowed by the
key's scope (the session's workspace and below it): at most the owner's
rights.

**Tools.** Only the tools of the session's profile (its copy from the start):

* ``list_agents``: the ABI agents the owner may use in the session's workspace
  (as the OpenAI gateway lists them: the workspace's chat and ``UseAgent``).
* ``ask_agent``: a turn of one ABI agent as the owner, in the session's
  workspace, through the gateway's in-process path (so the workspace's model
  offer applies); ``conversation`` continues an earlier one.
* ``ask``: a question to the owner. The service writes the ``question`` event
  and opens its wait (as ``elicitation/create`` does), then the route follows
  the session's events until the ``question_answer`` of that request, and
  sends MCP progress notifications as a keepalive (with a progress token). A
  cancel of the turn, the turn's end or a stop of the session ends the call.
  A call that ends with no answer (the agent's tool timeout, a dropped
  request, a cancel of the client) withdraws its question: it answers
  ``cancel`` (by the service), so no question stays open that nothing waits
  for.

**Where.** The tools use the ``agent_session`` service in process: the Nexus API
must be the serving engine (as for the offer check). Elsewhere: 503.
"""

from __future__ import annotations

import re
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Annotated, Any

import anyio
from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from mcp.server.streamable_http import StreamableHTTPServerTransport
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    FEATURE,
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import AGENT_SESSION
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, AuthzDenied
from naas_abi_core import logger
from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    EventKind,
    McpKeyRefusedError,
    Session,
    SessionState,
)
from naas_abi_core.services.agent_session.McpKeyPorts import ASK, ASK_AGENT, LIST_AGENTS
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

router = APIRouter()

# The ``ask`` call: a progress notification after this long with no answer.
KEEPALIVE_SECONDS = 15.0
# One read of the session's events, in a worker thread: at most this long.
READ_SECONDS = 1.0
# The longest message to an ABI agent, and a conversation id.
MESSAGE_CHARS = 32_000
_CONVERSATION = re.compile(r"[A-Za-z0-9_-]{1,64}")
# A session that ends the wait for an answer.
_ENDED = {SessionState.STOPPED.value, SessionState.CLOSED.value, SessionState.FAILED.value}


@dataclass(frozen=True)
class Bound:
    """The session a request's key is bound to, and the service."""

    service: Any
    session: Session

    @property
    def owner(self) -> str:
        return self.session.owner

    @property
    def workspace(self) -> str:
        return self.session.workspace_id


_BOUND: ContextVar[Bound | None] = ContextVar("agent_session_mcp_bound", default=None)


def _bound() -> Bound:
    bound = _BOUND.get()
    if bound is None:  # never: the endpoint sets it before the server runs
        raise ToolError("This tool runs only on ABI's MCP route of an agent session")
    return bound


# -- the gateway's in-process path (module attributes: tests replace them) -----------


def _gateway() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.openai_gateway.adapters.primary import (
        openai_gateway__primary_adapter__FastAPI as gateway,
    )

    return gateway


async def _chat_allowed(owner: str, workspace: str) -> bool:
    """The owner holds the chat of the session's workspace (the gateway's rule)."""
    return bool(await AUTHZ.allowed("UseFeature", user=owner, workspace=workspace, id="chat"))


# -- the tools ------------------------------------------------------------------------


async def list_agents() -> list[str]:
    """The ABI agents you may ask (``ask_agent``) in this session's workspace."""
    bound = _bound()
    if not await _chat_allowed(bound.owner, bound.workspace):
        return []
    gateway = _gateway()
    scopes = await run_in_threadpool(gateway._model_scopes)
    usable = {
        name
        for name, _scope in await AUTHZ.filter_scopes(
            list(scopes.items()),
            user=bound.owner,
            workspace=bound.workspace,
            scope_of=lambda item: item[1],
        )
    }
    names = await run_in_threadpool(gateway._list_agent_model_ids)
    return [name for name in names if name in usable]


async def ask_agent(
    agent: Annotated[str, Field(description="An agent that list_agents gives.")],
    message: Annotated[
        str, Field(description="What to ask the agent.", min_length=1, max_length=MESSAGE_CHARS)
    ],
    conversation: Annotated[
        str | None,
        Field(description="The conversation of an earlier answer, to continue it."),
    ] = None,
) -> dict[str, str]:
    """Ask an ABI agent, as the session's user, in the session's workspace. The
    answer holds the agent's text and its conversation id."""
    bound = _bound()
    if conversation is not None and _CONVERSATION.fullmatch(conversation) is None:
        raise ToolError("conversation: the id an earlier answer gave")
    gateway = _gateway()
    resolved = await run_in_threadpool(gateway._agent_scope_of, agent)
    if resolved is None or not await _chat_allowed(bound.owner, bound.workspace):
        raise ToolError(f"Unknown agent {agent!r}: list_agents gives the agents you may ask")
    _key, scope = resolved
    try:
        await AUTHZ.require_scope(
            scope, user=bound.owner, workspace=bound.workspace, feature="chat"
        )
    except AuthzDenied:
        raise ToolError(
            f"Unknown agent {agent!r}: list_agents gives the agents you may ask"
        ) from None
    from naas_abi.apps.nexus.apps.api.app.services.agents.scopes import (
        usable_process_scopes,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import (
        models_in_workspace,
    )

    allowed = await gateway._usable_classes(bound.owner, bound.workspace)
    processes = await usable_process_scopes(bound.owner, bound.workspace)
    # The turn runs on the models of the session's workspace (its offer).
    models = await models_in_workspace(bound.workspace)
    conversation = conversation or uuid.uuid4().hex
    text = ""
    async for delta in gateway._stream_agent_text(
        agent,
        [gateway.ChatMessage(role="user", content=message)],
        f"agent-session-{bound.session.id}-{conversation}",
        allowed=allowed,
        processes=processes,
        models=models,
    ):
        text += delta
    return {"agent": agent, "conversation": conversation, "answer": text}


async def ask(
    question: Annotated[
        str, Field(description="The question to the user.", min_length=1, max_length=4000)
    ],
    choices: Annotated[
        list[str] | None,
        Field(description="The answers the user picks from (else free text).", max_length=20),
    ] = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Ask the session's user a question and wait for the answer (no time
    limit). ``action`` is ``accept`` (with ``content.answer``), ``decline`` or
    ``cancel`` (the user cancelled, or the turn or the session ended)."""
    bound = _bound()
    service, session_id = bound.service, bound.session.id
    try:
        fresh = await run_in_threadpool(service.get, session_id)
        # Follow from before the question: its answer cannot come first.
        stream = await run_in_threadpool(service.stream, session_id, after_seq=fresh.last_seq)
    except AgentSessionError as exc:
        raise ToolError(str(exc)) from None
    request_id: str | None = None
    answered = False
    try:
        try:
            request_id = await run_in_threadpool(service.ask, session_id, question, choices=choices)
        except AgentSessionError as exc:
            raise ToolError(str(exc)) from None
        answer = await _answer(stream, request_id, ctx)
        answered = True
        return answer
    finally:
        stream.close()
        if request_id is not None and not answered:
            # Shielded: a cancelled call still withdraws its question.
            with anyio.CancelScope(shield=True):
                await _withdraw(service, session_id, request_id)


async def _withdraw(service: Any, session_id: str, request_id: str) -> None:
    """The question of a call that ended with no answer answers ``cancel``."""
    try:
        await run_in_threadpool(service.withdraw_question, session_id, request_id)
    except Exception as exc:  # noqa: BLE001 - the turn's end closes it anyway
        logger.warning(
            f"agent_session MCP: question {request_id} not withdrawn ({type(exc).__name__})"
        )


async def _answer(stream: Any, request_id: str, ctx: Context | None) -> dict[str, Any]:
    """Follow the session's events (bus, then store) until the answer of
    ``request_id``; a progress notification every ``KEEPALIVE_SECONDS``."""
    quiet_since = time.monotonic()
    progress = 0
    while True:
        event = await run_in_threadpool(stream.read, READ_SECONDS)
        if event is None:
            if stream.ended:
                return {"action": "cancel", "reason": "the session ended"}
            if time.monotonic() - quiet_since >= KEEPALIVE_SECONDS:
                progress += 1
                quiet_since = time.monotonic()
                if ctx is not None:
                    await ctx.report_progress(progress, None, "Waiting for the user's answer")
            continue
        data = event.data
        if event.kind == EventKind.QUESTION_ANSWER and data.get("request_id") == request_id:
            answer: dict[str, Any] = {"action": data.get("action") or "cancel"}
            if data.get("content") is not None:
                answer["content"] = data["content"]
            return answer
        if event.kind == EventKind.TURN_END:
            return {"action": "cancel", "reason": "the turn ended"}
        if event.kind == EventKind.STATUS and data.get("state") in _ENDED:
            return {"action": "cancel", "reason": "the session stopped"}


_DESCRIPTIONS = {
    LIST_AGENTS: list_agents,
    ASK_AGENT: ask_agent,
    ASK: ask,
}


@lru_cache(maxsize=8)
def _server(tools: frozenset[str]) -> FastMCP:
    """The MCP server with ``tools`` only (one per set of tools)."""
    server = FastMCP(
        "abi",
        instructions=(
            "ABI's tools for this agent session: list and ask ABI agents, and "
            "ask the session's user a question."
        ),
        # A tool's own refusals (ToolError) are said; nothing else is.
        mask_error_details=True,
    )
    for name in sorted(tools):
        tool = _DESCRIPTIONS.get(name)
        if tool is not None:
            server.tool(tool, name=name)
    return server


# -- the endpoint ----------------------------------------------------------------------


def _refused(status: int, detail: str) -> Response:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


async def _binding(request: Request) -> Bound | Response:
    """The session of the request's key, or the refusal."""
    state = request.state
    credential = getattr(state, "nexus_credential", None)
    if credential is None or credential.kind != AGENT_SESSION:
        refused = getattr(state, "nexus_credential_refused", None)
        if refused is not None or credential is not None:
            kind = refused or credential.kind
            return _refused(403, f"A {kind} credential cannot be used here")
        return _refused(401, "Not authenticated")
    service = get_agent_session_service(request)
    if service is None:
        return _refused(404, "Not found")
    if not callable(getattr(service, "mcp_session", None)):
        return _refused(
            503, "ABI's MCP route runs on the serving engine: this API process is not it"
        )
    try:
        session = await run_in_threadpool(service.mcp_session, credential.resource)
    except McpKeyRefusedError as exc:
        return _refused(401, str(exc))
    if not await AUTHZ.allowed(
        "UseFeature", user=session.owner, workspace=session.workspace_id, id=FEATURE
    ):
        return _refused(404, "Not found")
    return Bound(service=service, session=session)


class McpEndpoint:
    """ASGI: one stateless MCP exchange per request, in the request's task (the
    call context and the bound session reach each tool)."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        if request.method != "POST":
            response = Response(status_code=405, headers={"Allow": "POST"})
            await response(scope, receive, send)
            return
        bound = await _binding(request)
        if isinstance(bound, Response):
            await bound(scope, receive, send)
            return
        tools = frozenset(bound.session.profile.tools if bound.session.profile else ())
        server = _server(tools)._mcp_server
        context = replace(current_call_context(), container=bound.session.container)
        token = _BOUND.set(bound)
        try:
            with use_call_context(context):
                await _serve(server, scope, receive, send)
        finally:
            _BOUND.reset(token)


async def _serve(server: Any, scope: Scope, receive: Receive, send: Send) -> None:
    transport = StreamableHTTPServerTransport(
        mcp_session_id=None, is_json_response_enabled=False, event_store=None
    )

    async def run(*, task_status: Any = anyio.TASK_STATUS_IGNORED) -> None:
        async with transport.connect() as (read_stream, write_stream):
            task_status.started()
            try:
                await server.run(
                    read_stream,
                    write_stream,
                    server.create_initialization_options(),
                    stateless=True,
                )
            except Exception as exc:  # noqa: BLE001 - the request ends; logged by type
                logger.warning(f"agent_session MCP: the exchange failed ({type(exc).__name__})")

    async with anyio.create_task_group() as group:
        try:
            await group.start(run)
            await transport.handle_request(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await transport.terminate()


router.add_route("/mcp", McpEndpoint(), methods=["GET", "POST", "DELETE"], include_in_schema=False)
