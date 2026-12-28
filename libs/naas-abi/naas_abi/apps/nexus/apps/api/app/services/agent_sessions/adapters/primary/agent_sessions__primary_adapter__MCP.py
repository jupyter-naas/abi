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
``agent_session`` in the session's workspace (else 404, with the reason in
words: ``RIGHT_LOST``): the key's scope
always allows that one check (``McpKeyPorts.mcp_scope``). Each tool then runs
as ``api`` for the session's owner, in the session's container (its
workspace, or a project of it where a work run started it), narrowed by the
key's scope (the session's workspace and below it): at most the owner's
rights.

**Tools.** Only the tools of the session's profile (its copy from the start),
and the Work tools for a session in a project:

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

**The Work tools of a run's agent.** A session placed in a ``work:project``
(the work service starts one for each agent of a run) has the 13 tools
``task_show``, ``task_note``, ``task_move``... in addition to its profile's
tools, also with a profile with no tools (``McpKeyPorts.session_tools``, as the
runner mints the key). Each one runs ``WorkService.agent_task`` in process as
the owner, on the task linked to the session (``..._MCP_task.py``): at most the
owner's rights, and what the workflow lets an agent do. ``task_files``,
``task_attach`` and ``task_note`` with ``at`` also use the session's sandbox. A
session in a workspace has none of them.

**Work tools.** A profile's ``tools`` may name a group, ``coordinator`` or
``master``: the session then has the work service's tools of a coordinator's
(a thread's too) or a Master's agent session, named as the work table names
them (``coordinator_status``, ``coordinator_escalate``, ``master_api``...;
``runs/domain/agent_tools.py`` in ``naas_abi_core``'s work service), each with
its operation's text and the JSON schema of its arguments. ``tools/list``
shows those the work service gives the session now (``Work.agent_tools``, as
the owner): none while it is no live coordinator, thread or Master of the
owner's. A call goes to ``Work.agent_operation`` as the owner (in process, or
over NATS on a client engine): the work service runs it as the agent's own
account on behalf of its person, so IAM checks that account and the person,
never the key's scope; a session that is no live one of the group answers
that it is not one. A refusal comes back as the tool's error, with the work
service's words. A long call (a Master's write waits for its person) sends
progress notifications as ``ask`` does.

**Where.** The tools use the ``agent_session`` service in process: the Nexus API
must be the serving engine (as for the offer check). Elsewhere: 503.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Annotated, Any

import anyio
from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import Tool
from fastmcp.tools.tool import ToolResult
from mcp.server.streamable_http import StreamableHTTPServerTransport
from mcp.types import ToolAnnotations
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    FEATURE,
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__MCP_task import (  # noqa: E501
    NOT_SERVED_HERE,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__MCP_task import (  # noqa: E501
    Tools as TaskTools,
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
from naas_abi_core.services.agent_session.McpKeyPorts import (
    ASK,
    ASK_AGENT,
    COORDINATOR,
    LIST_AGENTS,
    MASTER,
    session_tools,
)
from naas_abi_core.services.iam.IAMPorts import IAMError, PermissionDeniedError
from naas_abi_core.services.work.runs.domain.agent_tools import TASK_TOOLS, AgentTool, group_tools
from naas_abi_core.services.work.runs.domain.agent_tools import TOOLS as WORK_TOOLS
from naas_abi_core.services.work.WorkPorts import (
    WorkConflict,
    WorkError,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
    WorkUnknown,
)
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


# The profile's tool groups of the work agents.
WORK_GROUPS = (COORDINATOR, MASTER)
NOT_ONE = (
    "This agent session isn't a live coordinator's, thread's or Master's: its work tools "
    "answer while it runs as one."
)
NOT_CONFIGURED = "The work service is not configured on this engine."
RIGHT_LOST = (
    "The person this session belongs to may no longer use agent sessions in its workspace, so "
    "no ABI tool answers. A workspace administrator can give the right back."
)
UNAVAILABLE = "The work service is not available now: try again soon."


@dataclass(frozen=True)
class Bound:
    """The session a request's key is bound to, the service, and the work
    service (None: not configured, or the session has no tool of it)."""

    service: Any
    session: Session
    work: Any = None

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


# -- the work tools ----------------------------------------------------------------------


class WorkTool(Tool):
    """One tool of a work agent: ``Work.agent_operation`` as the session's owner."""

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        result = await _work_call(_bound(), self.name, arguments)
        return ToolResult(content=json.dumps(result, ensure_ascii=False), structured_content=result)


class TaskTool(Tool):
    """One Work tool of a run's agent, on the task linked to its session."""

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        bound = _bound()
        if bound.work is None:
            raise ToolError(NOT_CONFIGURED)
        tools = TaskTools(session=bound.session, sessions=bound.service, work=bound.work)
        answer = await _patient(tools.call, self.name, arguments)
        return ToolResult(content=answer.text, structured_content=answer.data)


def _work_tool(tool: AgentTool, kind: type[Tool] = WorkTool) -> Tool:
    return kind(
        name=tool.name,
        description=tool.description,
        parameters=dict(tool.parameters),
        annotations=ToolAnnotations(readOnlyHint=tool.reads),
    )


def _current_context() -> Context | None:
    try:
        from fastmcp.server.dependencies import get_context

        return get_context()
    except RuntimeError:
        return None


async def _work_call(bound: Bound, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if bound.work is None:
        raise ToolError(NOT_CONFIGURED)
    result: dict[str, Any] = await _patient(
        bound.work.agent_operation, bound.session.id, name, arguments
    )
    return result


async def _patient(call_work: Callable[..., Any], *args: Any) -> Any:
    """One call, in a worker thread; a progress notification every
    ``KEEPALIVE_SECONDS`` while it runs. The refusals of the work service, of
    IAM and of the session's sandbox as the tool's error."""
    call = asyncio.ensure_future(run_in_threadpool(call_work, *args))
    call.add_done_callback(lambda done: done.cancelled() or done.exception())
    ctx = _current_context()
    progress = 0
    while not call.done():
        await asyncio.wait({call}, timeout=KEEPALIVE_SECONDS)
        if not call.done() and ctx is not None:
            progress += 1
            await ctx.report_progress(progress, None, "The work service is working on it")
    try:
        return call.result()
    except WorkNotFound as exc:
        raise ToolError(str(exc) or NOT_ONE) from None
    except (WorkInvalid, WorkConflict, PermissionDeniedError) as exc:
        raise ToolError(str(exc) or type(exc).__name__) from None
    except WorkUnavailable as exc:
        said = str(exc) if str(exc) == NOT_SERVED_HERE else UNAVAILABLE
        raise ToolError(said) from None
    except WorkUnknown as exc:
        raise ToolError(str(exc)) from None
    # Any other refusal (WorkBusy...): its reason, never a masked error.
    except (WorkError, IAMError, AgentSessionError) as exc:
        raise ToolError(str(exc) or type(exc).__name__) from None


def _groups(tools: frozenset[str]) -> list[str]:
    return [group for group in WORK_GROUPS if group in tools]


async def _work_tools_now(bound: Bound) -> set[str]:
    """The work tools the session gets now (the work service's gate), as its owner."""
    if bound.work is None:
        return set()
    try:
        return set(await run_in_threadpool(bound.work.agent_tools, bound.session.id))
    except Exception as exc:  # noqa: BLE001 - none listed; a call still gets the service's answer
        logger.warning(f"agent_session MCP: the work tools not listed ({type(exc).__name__})")
        return set()


class _WorkToolsListed(Middleware):
    """``tools/list`` shows only the work tools the work service gives the
    session now; the other tools of the profile always."""

    async def on_list_tools(self, context: MiddlewareContext, call_next: Any) -> Any:
        tools = await call_next(context)
        if not any(tool.name in WORK_TOOLS for tool in tools):
            return tools
        now = await _work_tools_now(_bound())
        return [tool for tool in tools if tool.name not in WORK_TOOLS or tool.name in now]


@lru_cache(maxsize=16)
def _server(tools: frozenset[str]) -> FastMCP:
    """The MCP server with ``tools`` only (one per set of tools)."""
    groups = _groups(tools)
    instructions = (
        "ABI's tools for this agent session: list and ask ABI agents, and "
        "ask the session's user a question."
    )
    if groups:
        instructions += (
            " The work tools (coordinator_*, master_*) act on the work service "
            "as your agent's own account, for your person."
        )
    task_tools = [tool for name, tool in TASK_TOOLS.items() if name in tools]
    if task_tools:
        instructions += (
            " The task_* tools act on the task linked to this session. A brief "
            "names them as operations: the operation task.move is the tool "
            "task_move, task.note the tool task_note, and so on."
        )
    server = FastMCP(
        "abi",
        instructions=instructions,
        # A tool's own refusals (ToolError) are said; nothing else is.
        mask_error_details=True,
    )
    for name in sorted(tools):
        tool = _DESCRIPTIONS.get(name)
        if tool is not None:
            server.tool(tool, name=name)
    for group in groups:
        for work_tool in group_tools(group):
            server.add_tool(_work_tool(work_tool))
    for task_tool in task_tools:
        server.add_tool(_work_tool(task_tool, TaskTool))
    if groups:
        server.add_middleware(_WorkToolsListed())
    return server


# -- the endpoint ----------------------------------------------------------------------


def _refused(status: int, detail: str) -> Response:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def _tools_of(session: Session) -> frozenset[str]:
    """The tools of the session's agent: those its key was minted for."""
    return frozenset(session_tools(session, session.profile))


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
        # The key is this session's own: the agent may know why, and tell its person.
        return _refused(404, RIGHT_LOST)
    work = None
    tools = _tools_of(session)
    if _groups(tools) or tools & TASK_TOOLS.keys():
        from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI import (  # noqa: E501
            get_work_service,
        )

        work = get_work_service(request)
    return Bound(service=service, session=session, work=work)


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
        server = _server(_tools_of(bound.session))._mcp_server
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
