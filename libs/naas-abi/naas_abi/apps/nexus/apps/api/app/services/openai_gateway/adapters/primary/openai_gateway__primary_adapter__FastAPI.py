"""OpenAI-compatible shim over abi agents.

Exposes a minimal OpenAI Chat Completions surface (`/v1/chat/completions`,
`/v1/models`) that maps onto abi's in-process agent invocation. This lets the
Continue VS Code extension (or any OpenAI-compatible client) inside a coding
workspace talk to abi agents: the OpenAI ``model`` field is the abi agent name.

Auth is the normal Nexus bearer token (the workspace is provisioned with a
per-user token). Every abi agent is a module scope: a caller lists and runs
only the agents it may use (``module:UseAgent``) in a workspace whose chat it
holds, the one it names (``?workspace_id=``) or else any of its own, and the
agent reaches only the sub-agents the caller may use there. The agent-invocation and agent-listing are kept as module-level
functions (`_stream_agent_text`, `_list_agent_model_ids`) so the OpenAI
translation layer is unit-testable without running a real agent.

Agents published by remote modules are reached too, through the remote agent
directory as the Nexus chat reaches them: ``/models`` lists each one the caller
may use by its key (``<module>/<agent>``), and a completion names it by that key
or by its bare name when no other agent has it. An engine agent of the same name
wins. The run is placed in the workspace the turn is decided in, and only the
prompt crosses to the module. A failure before the answer ends as a generic
message; the reason is logged, never sent.

An External viewer's turn is kept as their Nexus conversation ``openai-<chat id>`` in the
workspace it is decided in (``conversations.record_turn``, after the answer, waited for
at most ``conversations.RECORD_SECONDS``: the response is unchanged), so a portal's
chats are listed with the person's Nexus chats (#2047). The agent's memory thread is
another id, bound to the caller (``_thread_id``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from typing import TYPE_CHECKING, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.agents.scopes import (
    class_scope,
    usable_process_scopes,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.service import render_user_context_block
from naas_abi.apps.nexus.apps.api.app.services.iam.any_workspace import (
    require_in_any_workspace,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import (
    AUTHZ,
    AuthzDenied,
    ModuleScope,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of
from naas_abi.apps.nexus.apps.api.app.services.openai_gateway import conversations
from naas_abi_core.services.agent.context import (
    agent_usable_module_scopes,
    agent_workspace_enabled_class_names,
    coder_workspace_base,
    coder_workspace_secret,
)
from naas_abi_core.services.iam.module_scopes import AGENT
from pydantic import BaseModel

if TYPE_CHECKING:
    from naas_abi.apps.nexus.apps.api.app.services.agents.remote.port import (
        RemoteAgent,
        RemoteAgentDirectory,
    )

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(get_current_user_required)])

# What a client reads when a remote agent's run fails before its answer: the
# reason (a module id, a NATS code) is internal and only logged.
REMOTE_AGENT_FAILED = "\n\n**Error:** The agent could not answer. Please try again later."

_ALLOWED_ROLES = {"user", "assistant", "system"}
_Role = Literal["user", "assistant", "system"]


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatCompletionRequest(BaseModel):
    model: str
    messages: list[ChatMessage]
    stream: bool = False
    # Accepted for OpenAI compatibility; currently advisory only.
    temperature: float | None = None
    max_tokens: int | None = None
    user: str | None = None


def _coerce_role(role: str) -> _Role:
    if role in _ALLOWED_ROLES:
        return cast(_Role, role)
    if role == "developer":
        return "system"
    return "user"


def _format_tool_event(chunk: dict) -> str:
    """Render an agent activity event (tool call / result) as markdown so it
    streams visibly into the OpenAI-compatible client (Continue).

    The abi agent runs its tools *server-side*, so we surface them as assistant
    **text** rather than via the OpenAI ``tool_calls`` protocol — the latter would
    make the client believe it must execute the tools itself.
    """
    event = chunk.get("event")
    if event == "tool_usage":
        tool = str(chunk.get("tool") or "").strip()
        return f"\n\n🔧 **{tool}**\n" if tool else ""
    if event == "tool_response":
        out = str(chunk.get("output") or "").strip()
        if not out:
            return ""
        if len(out) > 1000:
            out = out[:1000] + "\n… (truncated)"
        return f"\n```\n{out}\n```\n"
    return ""


def _user_context_preamble(current_user: User, messages: list[ChatMessage]) -> str | None:
    """The caller's profile, for the agent to be told who it is acting for.

    Only the profile half of what Nexus injects can be answered here. The
    skills catalog is scoped to a workspace and an OpenAI chat-completions
    request names none: the credential minted for a coding workspace names its
    user and its sidecar, and nothing in it identifies a Nexus workspace. The note that ships alongside the catalog would be worse than
    absent, because it points at the Skills agent and Settings > Skills, a
    Nexus UI that an editor client does not have.

    The profile is a different matter. ``get_current_user_required`` has
    already turned the bearer token into the full user record before this runs,
    so the tenant was resolved and then dropped.

    First turn only, as in Nexus: a prior assistant message means this thread
    already carries the profile, and the client resends the whole history on
    every turn.
    """
    if any(m.role == "assistant" for m in messages):
        return None
    return render_user_context_block(current_user).strip() or None


async def _stream_agent_text(
    model: str,
    messages: list[ChatMessage],
    thread_id: str,
    ws_base: str | None = None,
    ws_secret: str | None = None,
    user_context_preamble: str | None = None,
    allowed: frozenset[str] | None = None,
    processes: frozenset[tuple[str, str, str]] | None = None,
    models: Any = None,
    container: str | None = None,
) -> AsyncGenerator[str, None]:
    """Invoke an abi agent in-process and yield text deltas only; ``allowed``
    are the agent classes the caller may use (the agent and its sub-agents),
    ``processes`` the module workflows and pipelines its tools may run, ``models``
    the chat models of the workspace the turn is decided in
    (``iam/workspace_models``: its agents switched to its default), ``container`` that
    workspace's, which the engine reads."""
    from naas_abi.apps.nexus.apps.api.app.services.provider_runtime import (
        Message,
        ProviderConfig,
        stream_with_abi_inprocess,
    )

    # Bind the caller's coding workspace so workspace filesystem/terminal tools
    # act on the right container. Set here (the generator's task context) so it
    # propagates into the agent run (asyncio tasks + to_thread inherit context).
    if ws_base:
        coder_workspace_base.set(ws_base)
        coder_workspace_secret.set(ws_secret)
    if allowed is not None:
        agent_workspace_enabled_class_names.set(allowed)
    if processes is not None:
        agent_usable_module_scopes.set(processes)
    if models is not None:
        from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import set_for_turn

        set_for_turn(models)
    if container is not None:
        from naas_abi_core.services.agent.context import agent_container

        agent_container.set(container)

    pr_messages = [Message(role=_coerce_role(m.role), content=m.content) for m in messages]
    config = ProviderConfig(id="abi", name="abi", type="abi", enabled=True, model=model)
    # Stream the agent's text AND its tool activity (calls + results) as it happens,
    # so the client shows what the agent is doing instead of just the final answer.
    async for chunk in stream_with_abi_inprocess(
        pr_messages, config, thread_id, user_context_preamble=user_context_preamble
    ):
        if isinstance(chunk, str) and chunk:
            yield chunk
        elif isinstance(chunk, dict):
            piece = _format_tool_event(chunk)
            if piece:
                yield piece


def _list_agent_model_ids() -> list[str]:
    """Best-effort list of invokable abi agent names (for /v1/models)."""
    try:
        from naas_abi.apps.nexus.apps.api.app.services.provider_runtime import (
            _build_local_agent_index,
        )

        _, hints = _build_local_agent_index()
        names = sorted({hint.split("/")[-1] for hint in hints if hint})
        return names or ["aia"]
    except Exception:
        return ["aia"]


async def _stream_remote_text(
    key: str,
    messages: list[ChatMessage],
    thread_id: str,
    *,
    user_context_preamble: str | None,
    invocation_id: str | None,
    workspace_id: str | None,
    directory: RemoteAgentDirectory | None = None,
) -> AsyncGenerator[str, None]:
    """Run a turn of the remote agent ``key`` (``<module>/<agent>``) and yield its
    text, its tool steps rendered as for an engine agent. A run that fails
    before its answer is done ends with ``REMOTE_AGENT_FAILED``."""
    from naas_abi.apps.nexus.apps.api.app.services.agents.remote.port import (
        RemoteAgentUnavailable,
    )
    from naas_abi.apps.nexus.apps.api.app.services.agents.remote.streaming import (
        NoUserMessage,
        remote_agent_chunks,
    )
    from naas_abi.apps.nexus.apps.api.app.services.provider_runtime import (
        Message,
        ProviderConfig,
    )

    pr_messages = [Message(role=_coerce_role(m.role), content=m.content) for m in messages]
    config = ProviderConfig(id="remote", name="remote", type="remote", enabled=True, model=key)
    try:
        async for chunk in remote_agent_chunks(
            pr_messages,
            config,
            thread_id,
            user_context_preamble=user_context_preamble,
            invocation_id=invocation_id,
            directory=directory,
            workspace_id=workspace_id,
        ):
            if isinstance(chunk, str) and chunk:
                yield chunk
            elif isinstance(chunk, dict):
                piece = _format_tool_event(chunk)
                if piece:
                    yield piece
    except NoUserMessage:
        yield "Error: No user message to send"
    except RemoteAgentUnavailable as exc:
        logger.warning("Remote agent %s unavailable: %s", key, exc.reason)
        yield REMOTE_AGENT_FAILED
    except Exception:  # noqa: BLE001 - a client is told the run failed, never why
        logger.exception("Remote agent %s failed", key)
        yield REMOTE_AGENT_FAILED


async def _remote_agents() -> dict[str, RemoteAgent]:
    """The agents remote modules publish, by key, as the agent listing reads
    them (a snapshot of at most 30 s); empty when discovery cannot be read."""
    from naas_abi.apps.nexus.apps.api.app.services.agents.adapters.primary import (
        agents__primary_adapter__FastAPI as agents_api,
    )

    return dict(await agents_api._current_remote_agents() or {})


def _remote_named(model: str, remote: dict[str, RemoteAgent]) -> RemoteAgent | None:
    """The remote agent ``model`` names: its key, or its bare name when only one
    remote agent has it."""
    if model in remote:
        return remote[model]
    named = [agent for agent in remote.values() if agent.name == model]
    return named[0] if len(named) == 1 else None


def _remote_scope(agent: RemoteAgent) -> ModuleScope:
    return ModuleScope(AGENT, agent.module_id, agent.name)


def _agent_classes() -> tuple[dict[str, type], dict[str, str]]:
    """The engine's agent classes by registry key, and the module of each."""
    from naas_abi.apps.nexus.apps.api.app.services.agents.adapters.primary import (
        agents__primary_adapter__FastAPI as agents_api,
    )

    return agents_api._get_agent_class_registry(), agents_api.agent_class_modules()


def _agent_scope_of(model: str) -> tuple[str, ModuleScope] | None:
    """The registry key and module scope of the agent ``model`` runs, as the
    in-process runtime resolves the name; None when it names no agent."""
    from naas_abi.apps.nexus.apps.api.app.services.provider_runtime import (
        _inprocess_agent_class_name,
        _resolve_inprocess_abi_agent,
    )

    agent = _resolve_inprocess_abi_agent(model)
    if agent is None:
        return None
    key = _inprocess_agent_class_name(agent)
    _classes, module_of = _agent_classes()
    scope = class_scope(key, type(agent), module_of)
    return (key, scope) if scope is not None else None


def _model_scopes() -> dict[str, ModuleScope]:
    """Each name ``/v1/models`` lists, with the module scope of its agent."""
    from naas_abi.apps.nexus.apps.api.app.services.provider_runtime import (
        _build_local_agent_index,
    )

    classes, module_of = _agent_classes()
    by_module = {key.partition("/")[0]: key for key in classes}
    _index, hints = _build_local_agent_index()
    found: dict[str, ModuleScope] = {}
    for hint in hints:
        module_path, _, model_id = hint.rpartition("/")
        key = by_module.get(module_path)
        scope = class_scope(key, classes[key], module_of) if key else None
        if scope is not None:
            found[model_id] = scope
    return found


async def _chat_workspaces(user: User, workspace: str | None) -> list[tuple[str | None, str]]:
    """The workspaces, as ``(org, workspace)`` (``None`` for a workspace in no
    organization), whose chat the caller may hold: the one it names, else its
    own. ``AuthzDenied`` when there is none."""
    await require_in_any_workspace("UseFeature", user=user, workspace=workspace, id="chat")
    if workspace:
        container = await AUTHZ.container_of(workspace)
        return [(org_of(container), workspace)] if container is not None else []
    return list(await MEMBERSHIPS.workspaces_of(user.id))


async def _usable_classes(user: User, workspace: str) -> frozenset[str]:
    """The agent classes the caller may use in ``workspace``."""
    classes, module_of = await run_in_threadpool(_agent_classes)
    usable = await AUTHZ.filter_scopes(
        list(classes.items()),
        user=user,
        workspace=workspace,
        scope_of=lambda item: class_scope(item[0], item[1], module_of),
    )
    return frozenset(key for key, _cls in usable)


def _chunk(
    completion_id: str,
    model: str,
    *,
    role: str | None = None,
    content: str | None = None,
    finish_reason: str | None = None,
) -> dict:
    delta: dict[str, str] = {}
    if role is not None:
        delta["role"] = role
    if content is not None:
        delta["content"] = content
    return {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


async def _sse(
    completion_id: str,
    model: str,
    deltas: AsyncIterator[str],
    marker: str = "",
) -> AsyncGenerator[str, None]:
    yield f"data: {json.dumps(_chunk(completion_id, model, role='assistant'))}\n\n"
    async for delta in deltas:
        yield f"data: {json.dumps(_chunk(completion_id, model, content=delta))}\n\n"
    if marker:
        yield f"data: {json.dumps(_chunk(completion_id, model, content=marker))}\n\n"
    yield f"data: {json.dumps(_chunk(completion_id, model, finish_reason='stop'))}\n\n"
    yield "data: [DONE]\n\n"


# The records still being written after their answer ended (kept from the collector).
_RECORDS: set[asyncio.Future[Any]] = set()


async def _recorded(
    deltas: AsyncIterator[str], record: Callable[[str], Awaitable[None]]
) -> AsyncGenerator[str, None]:
    """``deltas`` as they come, then the whole answer recorded (``record``) once
    they end."""
    parts: list[str] = []
    async for delta in deltas:
        parts.append(delta)
        yield delta
    await record("".join(parts))


# A hidden chat-id marker embedded in each assistant reply. The client (Continue)
# resends prior assistant messages verbatim, so the id round-trips back to us; the
# markdown renderer hides the HTML comment from the user.
_CHAT_MARKER_RE = re.compile(r"<!--\s*abi-chat:([0-9a-f]{8,})\s*-->")


def _chat_marker(chat_id: str) -> str:
    return f"<!-- abi-chat:{chat_id} -->"


def _resolve_chat_id(messages: list[ChatMessage]) -> str:
    """The conversation id, recovered from the marker embedded in a prior reply,
    or a fresh one for a new conversation.

    OpenAI chat-completions requests are stateless and carry no conversation id, so
    we mint one on the first turn and hide it in the reply as an HTML comment. The
    client resends that reply in the history, so on later turns we read it back and
    derive the agent's checkpointer thread from it and the caller (``_thread_id``) —
    giving each conversation stable, collision-free memory, while a brand-new chat
    (no marker) starts fresh.
    """
    for m in messages:
        if m.role == "assistant" and m.content:
            match = _CHAT_MARKER_RE.search(m.content)
            if match:
                return match.group(1)
    return uuid.uuid4().hex


def _thread_id(user_id: str, chat_id: str) -> str:
    """The agent's checkpointer thread of a gateway chat, bound to its caller.

    The chat id comes back from the client (the marker of a reply it resends), so
    it proves nothing: a caller holding someone else's reply (a portal serving
    several people) must not resume that person's thread and agent memory. The
    thread is the caller's own, whatever chat id they send."""
    owner = hashlib.sha256(user_id.encode()).hexdigest()[:16]
    return f"openai-{chat_id}-{owner}"


async def _sidecar_of(user_id: str, sidecar_base: str) -> tuple[str | None, str | None]:
    """The exec sidecar Nexus bound to ``user_id``'s workspace at ``sidecar_base``
    when it provisioned it: ``(base, secret)``, or nothing for an unknown one."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.models import CodingEnvironmentModel
    from sqlalchemy import select

    async with AsyncSessionLocal() as db:
        row = (
            (
                await db.execute(
                    select(CodingEnvironmentModel).where(
                        CodingEnvironmentModel.user_id == user_id,
                        CodingEnvironmentModel.sidecar_base == sidecar_base,
                    )
                )
            )
            .scalars()
            .first()
        )
    if row is None or not row.sidecar_base or not row.sidecar_secret:
        return None, None
    return str(row.sidecar_base), str(row.sidecar_secret)


async def _workspace_target(request: Request) -> tuple[str | None, str | None]:
    """Resolve the caller's coding-workspace sidecar (base URL + secret).

    The coding environment's own credential names its workspace: its key is
    bound to the sidecar (``resource``) when Nexus provisions it, and IAM signs
    that into the token, so the base is server-derived, never client-supplied;
    the secret is the one Nexus stored for that sidecar. Any other credential
    (a session, an API key) names no workspace."""
    from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import CODING

    credential = getattr(request.state, "nexus_credential", None)
    if credential is None or credential.kind != CODING or not credential.resource:
        return None, None
    return await _sidecar_of(credential.user_id, credential.resource)


@router.get(
    "/models",
    dependencies=[declares("UseFeature"), declares("module:UseAgent")],
)
async def list_models(
    request: Request,
    current_user: User = Depends(get_current_user_required),
) -> dict:
    """The agents the caller may use in a workspace whose chat it holds."""
    workspaces = await _chat_workspaces(current_user, request.query_params.get("workspace_id"))
    scopes = await run_in_threadpool(_model_scopes)
    remote = await _remote_agents()
    remote_scopes = {key: _remote_scope(agent) for key, agent in remote.items()}
    usable: set[str] = set()
    remote_usable: set[str] = set()
    for _org, workspace in workspaces:
        if not await AUTHZ.allowed("UseFeature", user=current_user, workspace=workspace, id="chat"):
            continue
        for found, named in ((usable, scopes), (remote_usable, remote_scopes)):
            found.update(
                name
                for name, _scope in await AUTHZ.filter_scopes(
                    list(named.items()),
                    user=current_user,
                    workspace=workspace,
                    scope_of=lambda item: item[1],
                )
            )
    model_ids = [m for m in await run_in_threadpool(_list_agent_model_ids) if m in usable]
    model_ids += sorted(remote_usable - set(model_ids))
    created = int(time.time())
    return {
        "object": "list",
        "data": [
            {"id": model_id, "object": "model", "created": created, "owned_by": "abi"}
            for model_id in model_ids
        ],
    }


@router.post(
    "/chat/completions",
    response_model=None,
    dependencies=[declares("UseFeature"), declares("module:UseAgent")],
)
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
) -> StreamingResponse | dict:
    # The agent is the ``model`` of the body, so the check waits for it; a client
    # that names a workspace (``?workspace_id=``) is held to that one.
    named = request.query_params.get("workspace_id")
    workspaces = await _chat_workspaces(current_user, named)
    resolved = await run_in_threadpool(_agent_scope_of, body.model or "")
    remote_agent = None
    if resolved is None:
        remote_agent = _remote_named(body.model or "", await _remote_agents())
        if remote_agent is None:
            raise HTTPException(status_code=404, detail=f"Unknown model {body.model!r}")
        scope = _remote_scope(remote_agent)
    else:
        _key, scope = resolved
    if named:
        await AUTHZ.require_scope(scope, user=current_user, workspace=named, feature="chat")
        where: str | None = named
    else:
        where = await AUTHZ.scope_allowed_in_any(
            scope,
            user=current_user,
            workspaces=workspaces,
            feature="chat",
        )
    if where is None:
        raise AuthzDenied(403, detail="You may not use this agent")
    completion_id = f"chatcmpl-{uuid.uuid4().hex}"
    # Stable per-conversation thread id (recovered from / embedded in the reply)
    # so follow-up turns keep the agent's checkpointer memory.
    chat_id = _resolve_chat_id(body.messages)
    thread_id = _thread_id(current_user.id, chat_id)
    marker = f"\n\n{_chat_marker(chat_id)}"
    preamble = _user_context_preamble(current_user, body.messages)
    deltas: AsyncIterator[str]
    if remote_agent is not None:
        # Placed in the workspace the turn is decided in, as the Nexus chat
        # places it in the workspace its agent row belongs to.
        deltas = _stream_remote_text(
            remote_agent.key,
            body.messages,
            thread_id,
            user_context_preamble=preamble,
            invocation_id=completion_id,
            workspace_id=where,
        )
    else:
        allowed = await _usable_classes(current_user, where)
        processes = await usable_process_scopes(current_user, where)
        from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import (
            models_in_workspace,
            turn_container,
        )

        # The turn runs on the models of the workspace it is decided in.
        models = await models_in_workspace(where)
        ws_base, ws_secret = await _workspace_target(request)
        deltas = _stream_agent_text(
            body.model,
            body.messages,
            thread_id,
            ws_base,
            ws_secret,
            preamble,
            allowed=allowed,
            processes=processes,
            models=models,
            container=await turn_container(where),
        )

    prompt = next((m.content for m in reversed(body.messages) if m.role == "user"), "")
    # Kept as a Nexus conversation for a portal's people only (``RECORDED_LEVELS``).
    keep = await conversations.kept_for(current_user)

    async def record(answer: str) -> None:
        if not keep:
            return
        write = asyncio.ensure_future(
            conversations.record_turn(
                user=current_user,
                workspace_id=where,
                chat_id=chat_id,
                agent=body.model,
                prompt=prompt,
                answer=answer,
            )
        )
        _RECORDS.add(write)
        write.add_done_callback(_RECORDS.discard)
        try:
            # Awaited before the answer ends, at most RECORD_SECONDS: a slow write goes
            # on without holding the stream.
            await asyncio.wait_for(asyncio.shield(write), conversations.RECORD_SECONDS)
        except TimeoutError:
            logger.warning(f"Gateway chat {chat_id}: still recording, the answer ends")

    if body.stream:
        return StreamingResponse(
            _sse(completion_id, body.model, _recorded(deltas, record), marker),
            media_type="text/event-stream",
        )

    text = ""
    async for delta in deltas:
        text += delta
    await record(text)
    text += marker
    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": body.model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
