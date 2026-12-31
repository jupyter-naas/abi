"""A fake ACP agent, for tests and QA: no model, behaviours chosen by words.

Run it as a process (ACP over stdin and stdout)::

    python -m naas_abi_core.services.agent_session.testing.fake_acp_agent \
        [--state-dir DIR]

It keeps each session's history in ``DIR`` (default: ``$FAKE_ACP_STATE_DIR``,
else ``.fake_acp_agent`` in its working folder), so ``session/load`` works
after a restart (``loadSession: true``): it sends the stored updates again.

Words in the prompt choose what it does, in their order:

==============  ===========================================================
``text``        a thought, then an answer in three chunks
``tool``        a tool call (``pending``), then two updates, ``completed``
``diff``        a tool call whose content is a diff (an edit of a file)
``plan``        a plan of two entries
``permission``  asks for permission (``allow`` / ``reject``); the tool runs,
                or not, from the answer; a cancelled request cancels the turn
``pair``        asks for permission, then again once the file ``pair`` is in
                its state folder, with the first request still open; then
                waits for both answers (a cancelled one cancels the turn)
``question``    a form question (``elicitation/create``), only when the
                client declares form elicitation; else it says it cannot ask
``usage``       a ``usage_update``, and usage in the prompt's answer
``mode``        tells its current mode
``wait``        waits until the client cancels the turn
``hold``        waits until the file ``release`` is in its state folder, or
                a cancel
``error``       answers the prompt with a JSON-RPC error
``limit``       answers the prompt as ``claude-agent-acp`` does at a
                subscription's usage limit: a JSON-RPC internal error with
                ``data`` ``{"errorKind": "rate_limit", "rateLimit": {"status":
                "rejected", "resetsAt": <epoch seconds>, "rateLimitType":
                "five_hour"}}`` (the reset: ``$FAKE_ACP_LIMIT_RESETS_AT``, else
                in one hour)
``throttle``    a short rate limit: ``data`` ``{"errorKind": "rate_limit"}``
                with no ``rateLimit``
``env``         says the names of its environment variables, and its folder
``system``      says the system prompt the client gave in ``_meta`` (``systemPrompt``)
``mcp``         says the MCP servers of the session's new or load (name, URL, headers)
``stderr``      writes a line to stderr
``spawn``       starts a child ``sleep 300``, its pid in ``child.pid``
``exit``        stops with exit status 3
``servers``     says the MCP servers of its ``session/new`` or ``session/load``:
                name, URL and the names of their headers (never a value)
``agents``      calls the tool ``list_agents`` of the MCP server ``abi`` and
                says its answer
``ask``         calls the tool ``ask`` of the MCP server ``abi`` (``Which
                colour?``, red or blue) and says its answer; a cancel of the
                turn stops the call
``files``       says one line for each ``resource_link`` of the prompt: its
                name, the size and the sha256 of the file at the link's path
                (``file://``), or ``missing``; a blank line between them
``meta``        says the ``_meta`` of the session's new or load (its keys
                with no ``_``: ``systemPrompt``, ``claudeCode``...)
``newmodel``    as a typed ``/model haiku``: its option, then its answers, are
                of another model (only as one of the programs below)
``fallback``    from now on, the provider answers with another model; the
                option stays as it is (only as ``claude-code``)
``neweffort``   as a typed ``/effort low`` (only as one of the programs below)
``helper``      what a helper agent makes the program send: options and a
                hook's output of another ACP session, and a hook of this one
                that says nothing (only as one of the programs below)
==============  ===========================================================

With no known word, it answers ``echo: <the prompt>``.

A prompt whose first word is ``call`` is tool calls only: each of its lines
``call <tool> <JSON object>`` calls that tool of the MCP server ``abi`` and
says ``<tool>: <answer>``; the words above do nothing in it.

It declares ``loadSession`` and HTTP MCP servers (``mcpCapabilities.http``).
Its environment can take them away: ``FAKE_ACP_NO_LOAD=1`` (no
``loadSession``), ``FAKE_ACP_NO_HTTP_MCP=1`` (no HTTP MCP).
``FAKE_ACP_LOAD_ERROR`` chooses how it answers the load of a session that it
does not have: ACP's "Resource not found" (default), ``codex`` or ``opencode``
as these agents do; ``opencode-broken``: every load and ``session/list`` fail,
as with a session store that OpenCode cannot read.
``FAKE_ACP_WORDS`` (comma-separated) limits the words it acts on to those: a
work agent's brief, full of words, is then echoed. With ``call`` among them, the
lines ``call <tool> <JSON object>`` of any prompt are run, wherever they are: a
column's recipe can say what its agent calls.
``FAKE_ACP_TIMES=1``: the answer of each tool call also says its time (``ms``),
for a load test.

It reports no model and no effort, unless ``FAKE_ACP_AS`` names a program that
it reports as: ``claude-code``, ``codex`` or ``opencode`` (the agent's name,
the options' ids and what follows a change, as their pinned versions do).
``FAKE_ACP_MODEL`` is then its model at a start (else ``fake-own-model``),
``FAKE_ACP_USED_MODEL`` the model of the provider's answers (else its
option's), ``FAKE_ACP_EFFORTS`` (comma-separated) the levels it takes (else
``low,medium,high,max``; empty: it has no such option), and
``FAKE_ACP_EFFORT_HANGS=1`` makes it never answer a change of the effort.

**TUI mode** (a terminal takeover's own TUI)::

    python -m naas_abi_core.services.agent_session.testing.fake_acp_agent \
        [--state-dir DIR] --tui SESSION_ID

On a terminal, on the same ACP session (its history must exist). Each line
it reads is a prompt, with the words above (only those that need no client
question): it writes the turn to the history, so the next ``session/load``
sends it again, and shows the answer. Commands: ``/size`` shows the terminal
size as ``stty size`` does (``<rows> <cols>``), ``/echo <text>`` shows the
text and keeps nothing, ``/term`` shows ``term=<TERM>``, ``/exit [status]`` stops (status 0 by default). After
a resize it draws its screen again: ``[redraw <rows> <cols>]``.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urlparse

from acp import PROTOCOL_VERSION, RequestError, run_agent
from acp.agent.connection import AgentSideConnection
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AgentPlanUpdate,
    AgentThoughtChunk,
    AvailableCommand,
    AvailableCommandsUpdate,
    ClientCapabilities,
    ConfigOptionUpdate,
    ContentToolCallContent,
    Cost,
    CurrentModeUpdate,
    ElicitationFormSessionMode,
    ElicitationSchema,
    ElicitationStringPropertySchema,
    FileEditToolCallContent,
    Implementation,
    InitializeResponse,
    ListSessionsResponse,
    LoadSessionResponse,
    McpCapabilities,
    NewSessionResponse,
    PermissionOption,
    PlanEntry,
    PromptResponse,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    SessionInfo,
    SessionMode,
    SessionModeState,
    SessionNotification,
    SetSessionConfigOptionResponse,
    SetSessionModeResponse,
    TextContentBlock,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
    Usage,
    UsageUpdate,
    UserMessageChunk,
)

NAME = "fake-acp-agent"
VERSION = "1.0.0"
MODES = ("default", "auto")
# What ``FAKE_ACP_AS`` names: the agent's name, the id of its effort option,
# and that option's value at a start.
PROGRAMS = {
    "claude-code": ("@agentclientprotocol/claude-agent-acp", "effort", "default"),
    "codex": ("@agentclientprotocol/codex-acp", "reasoning_effort", "low"),
    "opencode": ("OpenCode", "effort", "low"),
}
OTHER_MODEL, OTHER_MODEL_USED = "haiku", "claude-haiku-5-5"


def _text(value: str) -> TextContentBlock:
    return TextContentBlock(type="text", text=value)


def _servers(given: Any) -> list[dict[str, Any]]:
    servers = []
    for server in given or ():
        data = (
            server.model_dump(mode="json", by_alias=True)
            if hasattr(server, "model_dump")
            else dict(server)
        )
        headers = data.get("headers") or []
        servers.append(
            {
                "name": data.get("name"),
                "url": data.get("url"),
                "headers": {h["name"]: h["value"] for h in headers},
            }
        )
    return servers


class FakeAcpAgent:
    def __init__(
        self,
        state_dir: str,
        *,
        in_process: bool = False,
        stderr: Any = None,
        exit_hook: Any = None,
        env: Mapping[str, str] | None = None,
    ):
        self.state = Path(state_dir)
        given = os.environ if env is None else env
        self._can_load = given.get("FAKE_ACP_NO_LOAD") != "1"
        self._http_mcp = given.get("FAKE_ACP_NO_HTTP_MCP") != "1"
        self._load_error = given.get("FAKE_ACP_LOAD_ERROR") or ""
        words = given.get("FAKE_ACP_WORDS")
        self._words = (
            None
            if words is None
            else {w.strip() for w in words.split(",") if w.strip()}
        )
        self._as = given.get("FAKE_ACP_AS") or ""
        self._first_model = given.get("FAKE_ACP_MODEL") or "fake-own-model"
        self._used_model = given.get("FAKE_ACP_USED_MODEL")
        self._efforts = [
            e
            for e in given.get("FAKE_ACP_EFFORTS", "low,medium,high,max").split(",")
            if e
        ]
        self._effort_hangs = given.get("FAKE_ACP_EFFORT_HANGS") == "1"
        # Each session's options (model, effort), and the effort it works
        # with, which its option may not say.
        self._options: dict[str, dict[str, str]] = {}
        self._real_effort: dict[str, str] = {}
        self._times = given.get("FAKE_ACP_TIMES") == "1"
        self._exit_hook = exit_hook
        (self.state / "sessions").mkdir(parents=True, exist_ok=True)
        self.in_process = in_process
        self._stderr = stderr
        self.client: AgentSideConnection | None = None
        self.capabilities: ClientCapabilities | None = None
        self._cancelled: dict[str, asyncio.Event] = {}
        self._modes: dict[str, str] = {}
        # The ``_meta.systemPrompt`` of each session's new or load, as given.
        self._system: dict[str, Any] = {}
        # The whole ``_meta`` of each session's new or load (its keys).
        self._meta: dict[str, dict[str, Any]] = {}
        # The MCP servers of each session's new or load, as given.
        self._mcp: dict[str, list[dict[str, Any]]] = {}
        # The blocks of each session's prompt that runs.
        self._prompts: dict[str, list[Any]] = {}
        self._tools = 0

    def on_connect(self, conn: AgentSideConnection) -> None:
        self.client = conn

    # -- history ------------------------------------------------------------------

    def _history(self, session_id: str) -> Path:
        if not session_id or "/" in session_id or session_id.startswith("."):
            raise RequestError.invalid_params({"sessionId": session_id})
        return self.state / "sessions" / f"{session_id}.jsonl"

    async def _send(self, session_id: str, update: Any, *, keep: bool = True) -> None:
        if keep:
            with self._history(session_id).open("a") as history:
                history.write(
                    json.dumps(
                        update.model_dump(mode="json", by_alias=True, exclude_none=True)
                    )
                    + "\n"
                )
        assert self.client is not None
        await self.client.session_update(session_id=session_id, update=update)

    # -- ACP agent methods ----------------------------------------------------------

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | None = None,
        client_info: Implementation | None = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        self.capabilities = client_capabilities
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(
                load_session=self._can_load,
                mcp_capabilities=McpCapabilities(http=self._http_mcp),
            ),
            agent_info=Implementation(
                name=PROGRAMS[self._as][0] if self._as else NAME, version=VERSION
            ),
        )

    # -- the model and the effort (``FAKE_ACP_AS``) -----------------------------------

    def _config(self, session_id: str) -> list[Any] | None:
        """The options of the session; at its new or load, those of a start."""
        if not self._as:
            return None
        _name, effort_id, first = PROGRAMS[self._as]
        now = self._options.setdefault(
            session_id, {"model": self._first_model, "effort": first}
        )
        rows = [("model", "model", now["model"], [now["model"], OTHER_MODEL])]
        if self._efforts:
            levels = [first, *self._efforts]
            rows.append((effort_id, "thought_level", now["effort"], levels))
        return [
            SessionConfigOptionSelect(
                type="select",
                id=option_id,
                name=option_id,
                category=category,
                current_value=value,
                options=[
                    SessionConfigSelectOption(name=v, value=v)
                    for v in dict.fromkeys(values)
                ],
            )
            for option_id, category, value, values in rows
        ]

    async def _tell_options(self, session_id: str) -> None:
        await self._send(
            session_id,
            ConfigOptionUpdate(config_options=self._config(session_id) or []),
            keep=False,
        )

    async def set_config_option(
        self, config_id: str, session_id: str, value: str | bool, **kwargs: Any
    ) -> SetSessionConfigOptionResponse:
        options = self._config(session_id) or []
        option = next((o for o in options if o.id == config_id), None)
        if option is None or value not in [o.value for o in option.options]:
            raise RequestError.invalid_params({"configId": config_id, "value": value})
        if option.category == "thought_level":
            if self._effort_hangs:
                await asyncio.Event().wait()
            self._options[session_id]["effort"] = str(value)
            self._real_effort[session_id] = str(value)
        else:
            self._options[session_id]["model"] = str(value)
        if self._as == "codex":
            await self._tell_options(session_id)
        return SetSessionConfigOptionResponse(
            config_options=self._config(session_id) or []
        )

    async def _hook(
        self, session_id: str, stdout: str, *, of: str | None = None
    ) -> None:
        """A hook's output as Claude Code's adapter sends it, when the client
        asked for both in the session's ``_meta``."""
        asked = (self._meta.get(session_id) or {}).get("claudeCode") or {}
        options = asked.get("options") or {}
        hooks = (options.get("settings") or {}).get("hooks") or {}
        if (
            not asked.get("emitRawSDKMessages")
            or not options.get("includeHookEvents")
            or "Stop" not in hooks
        ):
            return
        assert self.client is not None
        await self.client.ext_notification(
            "claude/sdkMessage",
            {
                "sessionId": of or session_id,
                "message": {
                    "type": "system",
                    "subtype": "hook_response",
                    "hook_event": "Stop",
                    "stdout": stdout,
                },
            },
        )

    async def _turn_reports(self, session_id: str) -> None:
        """What Claude Code says at the end of a turn: the model of the
        provider's answer, then its hook."""
        if self._as != "claude-code":
            return
        model = self._options[session_id]["model"]
        used = OTHER_MODEL_USED if model == OTHER_MODEL else self._used_model or model
        await self._send(
            session_id,
            UsageUpdate(used=1200, size=200000, field_meta={"_claude/model": used}),
            keep=False,
        )
        effort = self._real_effort.get(session_id, "high") if self._efforts else ""
        await self._hook(session_id, f"abi-effort={effort}")

    async def _do_newmodel(self, session_id: str, cancelled: asyncio.Event) -> None:
        if self._as:
            self._options[session_id]["model"] = OTHER_MODEL
            await self._tell_options(session_id)

    async def _do_fallback(self, session_id: str, cancelled: asyncio.Event) -> None:
        self._used_model = OTHER_MODEL_USED

    async def _do_neweffort(self, session_id: str, cancelled: asyncio.Event) -> None:
        if self._as:
            self._real_effort[session_id] = "low"
            if self._as != "claude-code":  # which says it by its hook alone
                self._options[session_id]["effort"] = "low"
                await self._tell_options(session_id)

    async def _do_helper(self, session_id: str, cancelled: asyncio.Event) -> None:
        if self._as:
            other = uuid.uuid4().hex
            self._options[other] = {"model": "helper-model", "effort": "medium"}
            await self._tell_options(other)
            await self._hook(session_id, "abi-effort=medium", of=other)
            await self._hook(session_id, "")

    def _mode_state(self, session_id: str) -> SessionModeState:
        return SessionModeState(
            current_mode_id=self._modes.get(session_id, "auto"),
            available_modes=[SessionMode(id=mode, name=mode) for mode in MODES],
        )

    async def new_session(self, cwd: str, **kwargs: Any) -> NewSessionResponse:
        session_id = uuid.uuid4().hex
        self._history(session_id).touch()
        self._system[session_id] = kwargs.get("systemPrompt")
        self._meta[session_id] = _meta_of(kwargs)
        self._mcp[session_id] = _servers(kwargs.get("mcp_servers"))
        return NewSessionResponse(
            session_id=session_id,
            modes=self._mode_state(session_id),
            config_options=self._config(session_id),
        )

    def _not_loaded(self, session_id: str) -> RequestError:
        """As the real agents answer for a conversation they do not have."""
        if self._load_error == "codex":
            return RequestError.internal_error(
                {"details": f"no rollout found for thread id {session_id}"}
            )
        if self._load_error.startswith("opencode"):
            return RequestError(
                -32603,
                "Internal error: OpenCode service failure",
                {"service": "session"},
            )
        return RequestError.resource_not_found(session_id)

    async def list_sessions(
        self, cwd: str | None = None, cursor: str | None = None, **kwargs: Any
    ) -> ListSessionsResponse:
        if self._load_error == "opencode-broken":
            raise self._not_loaded("")
        return ListSessionsResponse(
            sessions=[
                SessionInfo(cwd=cwd or "/", session_id=history.stem)
                for history in sorted((self.state / "sessions").glob("*.jsonl"))
            ]
        )

    async def load_session(
        self, cwd: str, session_id: str, **kwargs: Any
    ) -> LoadSessionResponse:
        history = self._history(session_id)
        if not history.exists() or self._load_error == "opencode-broken":
            raise self._not_loaded(session_id)
        self._system[session_id] = kwargs.get("systemPrompt")
        self._meta[session_id] = _meta_of(kwargs)
        self._mcp[session_id] = _servers(kwargs.get("mcp_servers"))
        self._options.pop(session_id, None)
        self._real_effort.pop(session_id, None)
        for line in history.read_text().splitlines():
            if not line.strip():
                continue
            update = SessionNotification.model_validate(
                {"sessionId": session_id, "update": json.loads(line)}
            ).update
            if isinstance(update, CurrentModeUpdate):
                self._modes[session_id] = update.current_mode_id
            await self._send(session_id, update, keep=False)
        # As the real adapters do: state that is not history, after it.
        await self._send(
            session_id,
            AvailableCommandsUpdate(
                session_update="available_commands_update",
                available_commands=[AvailableCommand(name="plan", description="Plan")],
            ),
            keep=False,
        )
        return LoadSessionResponse(
            modes=self._mode_state(session_id),
            config_options=self._config(session_id),
        )

    async def set_session_mode(
        self, session_id: str, mode_id: str, **kwargs: Any
    ) -> SetSessionModeResponse:
        if mode_id not in MODES:
            raise RequestError.invalid_params({"modeId": mode_id})
        self._modes[session_id] = mode_id
        await self._send(session_id, CurrentModeUpdate(current_mode_id=mode_id))
        return SetSessionModeResponse()

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        self._cancelled.setdefault(session_id, asyncio.Event()).set()

    async def authenticate(self, method_id: str, **kwargs: Any) -> None:
        return None

    async def prompt(
        self, session_id: str, prompt: list[Any], **kwargs: Any
    ) -> PromptResponse:
        self._history(session_id)  # validates the id
        cancelled = self._cancelled[session_id] = asyncio.Event()
        self._prompts[session_id] = list(prompt)
        text = " ".join(getattr(block, "text", "") for block in prompt).strip()
        await self._send(session_id, UserMessageChunk(content=_text(text)))
        if text.split(maxsplit=1)[:1] == ["call"] or self._told_to_call(text):
            if await self._calls(session_id, cancelled, text) == "cancelled":
                return PromptResponse(stop_reason="cancelled")
            return PromptResponse(stop_reason="end_turn")
        words = [w.strip(".,!?").lower() for w in text.split()]
        usage: Usage | None = None
        known = False
        for word in words:
            if self._words is not None and word not in self._words:
                continue
            handler = getattr(self, f"_do_{word}", None)
            if handler is None:
                continue
            known = True
            outcome = await handler(session_id, cancelled)
            if outcome == "cancelled":
                return PromptResponse(stop_reason="cancelled")
            if isinstance(outcome, Usage):
                usage = outcome
        if not known:
            await self._say(session_id, f"echo: {text}")
        await self._turn_reports(session_id)
        return PromptResponse(stop_reason="end_turn", usage=usage)

    # -- behaviours -----------------------------------------------------------------

    async def _say(self, session_id: str, text: str) -> None:
        await self._send(session_id, AgentMessageChunk(content=_text(text)))

    def _tool_id(self) -> str:
        self._tools += 1
        return f"tool-{uuid.uuid4().hex[:8]}"

    async def _do_text(self, session_id: str, cancelled: asyncio.Event) -> None:
        await self._send(session_id, AgentThoughtChunk(content=_text("Thinking.")))
        for chunk in ("Hello ", "from the ", "fake agent."):
            await self._say(session_id, chunk)

    async def _do_tool(self, session_id: str, cancelled: asyncio.Event) -> None:
        tool = self._tool_id()
        await self._send(
            session_id,
            ToolCallStart(
                tool_call_id=tool,
                title="Run ls",
                kind="execute",
                status="pending",
                raw_input={"command": "ls"},
                locations=[ToolCallLocation(path="/sandbox")],
            ),
        )
        await self._send(
            session_id, ToolCallProgress(tool_call_id=tool, status="in_progress")
        )
        await self._send(
            session_id,
            ToolCallProgress(
                tool_call_id=tool,
                status="completed",
                content=[
                    ContentToolCallContent(type="content", content=_text("README.md"))
                ],
                raw_output={"exit": 0},
            ),
        )

    async def _do_diff(self, session_id: str, cancelled: asyncio.Event) -> None:
        tool = self._tool_id()
        await self._send(
            session_id,
            ToolCallStart(
                tool_call_id=tool,
                title="Edit README.md",
                kind="edit",
                status="completed",
                content=[
                    FileEditToolCallContent(
                        type="diff",
                        path="/sandbox/README.md",
                        old_text="old line\n",
                        new_text="new line\n",
                    ),
                    FileEditToolCallContent(
                        type="diff",
                        path="/sandbox/NEW.md",
                        old_text=None,
                        new_text="hi\n",
                    ),
                ],
                locations=[ToolCallLocation(path="/sandbox/README.md", line=1)],
            ),
        )

    async def _do_plan(self, session_id: str, cancelled: asyncio.Event) -> None:
        await self._send(
            session_id,
            AgentPlanUpdate(
                entries=[
                    PlanEntry(
                        content="Read the code", priority="high", status="completed"
                    ),
                    PlanEntry(
                        content="Write the fix", priority="medium", status="pending"
                    ),
                ]
            ),
        )

    async def _do_permission(
        self, session_id: str, cancelled: asyncio.Event
    ) -> str | None:
        tool = self._tool_id()
        await self._send(
            session_id,
            ToolCallStart(
                tool_call_id=tool,
                title="Run rm -rf build",
                kind="execute",
                status="pending",
            ),
        )
        assert self.client is not None
        answer = await self.client.request_permission(
            session_id=session_id,
            tool_call=ToolCallUpdate(tool_call_id=tool, title="Run rm -rf build"),
            options=[
                PermissionOption(
                    option_id="allow", name="Allow once", kind="allow_once"
                ),
                PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
            ],
        )
        outcome = answer.outcome
        if outcome.outcome == "cancelled":
            return "cancelled"
        allowed = getattr(outcome, "option_id", None) == "allow"
        await self._send(
            session_id,
            ToolCallProgress(
                tool_call_id=tool,
                status="completed" if allowed else "failed",
                content=[
                    ContentToolCallContent(
                        type="content", content=_text("ran" if allowed else "rejected")
                    )
                ],
            ),
        )
        return None

    async def _do_pair(self, session_id: str, cancelled: asyncio.Event) -> str | None:
        assert self.client is not None
        client = self.client

        def ask(tool: str) -> asyncio.Future[Any]:
            return asyncio.ensure_future(
                client.request_permission(
                    session_id=session_id,
                    tool_call=ToolCallUpdate(tool_call_id=tool, title="Run make"),
                    options=[
                        PermissionOption(
                            option_id="allow", name="Allow once", kind="allow_once"
                        )
                    ],
                )
            )

        asked = [ask(self._tool_id())]
        second = self.state / "pair"
        while not second.exists():
            if cancelled.is_set():
                return "cancelled"
            await asyncio.sleep(0.02)
        second.unlink(missing_ok=True)
        asked.append(ask(self._tool_id()))
        answers = await asyncio.gather(*asked)
        if any(answer.outcome.outcome == "cancelled" for answer in answers):
            return "cancelled"
        await self._say(session_id, "both answered")
        return None

    async def _do_question(
        self, session_id: str, cancelled: asyncio.Event
    ) -> str | None:
        elicitation = self.capabilities.elicitation if self.capabilities else None
        if elicitation is None or elicitation.form is None:
            await self._say(session_id, "I cannot ask: no form elicitation.")
            return None
        assert self.client is not None
        answer = await self.client.create_elicitation(
            message="Which colour?",
            mode=ElicitationFormSessionMode(
                session_id=session_id,
                requested_schema=ElicitationSchema(
                    properties={
                        "colour": ElicitationStringPropertySchema(title="Colour")
                    },
                    required=["colour"],
                ),
            ),
        )
        if answer.action == "cancel":
            return "cancelled"
        if answer.action == "decline":
            await self._say(session_id, "No answer.")
            return None
        content = getattr(answer, "content", None) or {}
        await self._say(session_id, f"You chose {json.dumps(content, sort_keys=True)}.")
        return None

    async def _do_usage(self, session_id: str, cancelled: asyncio.Event) -> Usage:
        await self._send(
            session_id,
            UsageUpdate(used=1200, size=200000, cost=Cost(amount=0.01, currency="USD")),
        )
        return Usage(
            total_tokens=30, input_tokens=20, output_tokens=10, cached_read_tokens=5
        )

    async def _do_mode(self, session_id: str, cancelled: asyncio.Event) -> None:
        await self._say(session_id, f"mode: {self._modes.get(session_id, 'auto')}")

    async def _do_wait(self, session_id: str, cancelled: asyncio.Event) -> str:
        await cancelled.wait()
        return "cancelled"

    async def _do_hold(self, session_id: str, cancelled: asyncio.Event) -> str | None:
        release = self.state / "release"
        while not release.exists():
            if cancelled.is_set():
                return "cancelled"
            await asyncio.sleep(0.02)
        release.unlink(missing_ok=True)
        await self._say(session_id, "released")
        return None

    async def _do_error(self, session_id: str, cancelled: asyncio.Event) -> None:
        raise RequestError.internal_error({"details": "fake failure"})

    async def _do_limit(self, session_id: str, cancelled: asyncio.Event) -> None:
        """A usage limit, in the form of ``claude-agent-acp``: the message is
        Claude Code's own text, ``data`` says the kind and the reset."""
        resets_at = int(
            os.environ.get("FAKE_ACP_LIMIT_RESETS_AT") or time.time() + 3600
        )
        raise RequestError(
            -32603,
            "You've hit your limit · resets soon",
            {
                "errorKind": "rate_limit",
                "rateLimit": {
                    "status": "rejected",
                    "resetsAt": resets_at,
                    "rateLimitType": "five_hour",
                },
            },
        )

    async def _do_throttle(self, session_id: str, cancelled: asyncio.Event) -> None:
        """A short rate limit: no ``rateLimit`` info."""
        raise RequestError(
            -32603, "API Error: Rate limit reached", {"errorKind": "rate_limit"}
        )

    async def _do_env(self, session_id: str, cancelled: asyncio.Event) -> None:
        names = sorted(os.environ) if not self.in_process else []
        await self._say(session_id, json.dumps({"env": names, "cwd": os.getcwd()}))

    async def _do_system(self, session_id: str, cancelled: asyncio.Event) -> None:
        """Say the ``_meta.systemPrompt`` of this session's new or load."""
        await self._say(
            session_id, json.dumps({"system_prompt": self._system.get(session_id)})
        )

    async def _do_meta(self, session_id: str, cancelled: asyncio.Event) -> None:
        """Say the ``_meta`` of this session's new or load."""
        await self._say(session_id, json.dumps({"meta": self._meta.get(session_id)}))

    def _told_to_call(self, text: str) -> bool:
        """``FAKE_ACP_WORDS`` names ``call``, and a line of the prompt is one."""
        return "call" in (self._words or ()) and any(
            line.split(maxsplit=1)[:1] == ["call"] for line in text.splitlines()
        )

    async def _calls(
        self, session_id: str, cancelled: asyncio.Event, text: str
    ) -> str | None:
        """Each line ``call <tool> <JSON object>``: that tool's call, in order."""
        for line in text.splitlines():
            parts = line.strip().split(maxsplit=2)
            if len(parts) < 2 or parts[0] != "call":
                continue
            try:
                arguments = json.loads(parts[2]) if len(parts) == 3 else {}
            except ValueError:
                await self._say(session_id, f"{parts[1]}: arguments not JSON")
                continue
            if await self._tool(session_id, cancelled, parts[1], arguments) == (
                "cancelled"
            ):
                return "cancelled"
        return None

    async def _do_mcp(self, session_id: str, cancelled: asyncio.Event) -> None:
        """Say the MCP servers of this session's new or load."""
        await self._say(session_id, json.dumps({"mcp": self._mcp.get(session_id, [])}))

    async def _do_files(self, session_id: str, cancelled: asyncio.Event) -> None:
        """Say the name, the size and the sha256 of each linked file."""
        lines = []
        for block in self._prompts.get(session_id, []):
            if getattr(block, "type", None) != "resource_link":
                continue
            uri = urlparse(block.uri)
            path = Path(unquote(uri.path)) if uri.scheme == "file" else None
            summary = await asyncio.to_thread(_digest, path)
            lines.append(f"{block.name} {summary}")
        # A blank line between them: the page shows Markdown, which joins single lines.
        await self._say(session_id, "\n\n".join(lines) or "no files")

    async def _do_stderr(self, session_id: str, cancelled: asyncio.Event) -> None:
        line = "fake-acp-agent: a line on stderr\n"
        if self._stderr is not None:
            self._stderr(line)
        else:
            sys.stderr.write(line)
            sys.stderr.flush()

    async def _do_spawn(self, session_id: str, cancelled: asyncio.Event) -> None:
        if self.in_process:
            return
        child = await asyncio.create_subprocess_exec("sleep", "300")  # a test child
        (self.state / "child.pid").write_text(str(child.pid))

    async def _do_servers(self, session_id: str, cancelled: asyncio.Event) -> None:
        """Say the MCP servers it got: never a header's value."""
        await self._say(
            session_id,
            json.dumps(
                {
                    "mcp_servers": [
                        {
                            "name": server["name"],
                            "url": server["url"],
                            "headers": sorted(server["headers"]),
                        }
                        for server in self._mcp.get(session_id, [])
                    ]
                }
            ),
        )

    async def _do_agents(self, session_id: str, cancelled: asyncio.Event) -> str | None:
        return await self._tool(session_id, cancelled, "list_agents", {})

    async def _do_ask(self, session_id: str, cancelled: asyncio.Event) -> str | None:
        return await self._tool(
            session_id,
            cancelled,
            "ask",
            {"question": "Which colour?", "choices": ["red", "blue"]},
        )

    async def _tool(
        self,
        session_id: str,
        cancelled: asyncio.Event,
        name: str,
        arguments: dict[str, Any],
    ) -> str | None:
        """Call a tool of the MCP server ``abi`` with the headers the client
        gave, and say its answer; ``cancelled`` when the turn is cancelled
        first."""
        server = next(
            (
                s
                for s in self._mcp.get(session_id, [])
                if s["name"] == "abi" and s["url"]
            ),
            None,
        )
        if server is None:
            await self._say(session_id, f"{name}: no MCP server abi")
            return None
        call = asyncio.ensure_future(
            _call_tool(
                server["url"], server["headers"], name, arguments, times=self._times
            )
        )
        stop = asyncio.ensure_future(cancelled.wait())
        try:
            await asyncio.wait({call, stop}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
        if not call.done():
            call.cancel()
            return "cancelled"
        await self._say(session_id, f"{name}: {call.result()}")
        return None

    async def _do_exit(self, session_id: str, cancelled: asyncio.Event) -> None:
        if self._exit_hook is not None:
            self._exit_hook(3)
            await asyncio.Event().wait()  # stopped from outside
        sys.stderr.flush()
        os._exit(3)


# -- TUI mode ---------------------------------------------------------------------

TUI_PROMPT = "> "


class _TerminalClient:
    """The TUI's ACP client side: it shows each update on the terminal."""

    def __init__(self, show: Any) -> None:
        self._show = show

    async def session_update(self, session_id: str, update: Any) -> None:
        if isinstance(update, AgentMessageChunk):
            self._show(getattr(update.content, "text", ""))  # chunks of one line
        elif isinstance(update, AgentThoughtChunk):
            self._show(f"(thought) {getattr(update.content, 'text', '')}\r\n")
        elif isinstance(update, ToolCallStart):
            self._show(f"[tool] {update.title}\r\n")

    async def request_permission(self, **kwargs: Any) -> Any:
        raise RequestError.method_not_found("session/request_permission")

    async def create_elicitation(self, **kwargs: Any) -> Any:
        raise RequestError.method_not_found("elicitation/create")


class FakeTui:
    """The fake agent's TUI on one session: ``line`` takes one line of input;
    ``show`` writes to the terminal; ``size`` gives (cols, rows)."""

    def __init__(
        self,
        *,
        state_dir: str,
        session_id: str,
        show: Any,
        size: Any,
        env: Mapping[str, str] | None = None,
        in_process: bool = True,
    ) -> None:
        self.session_id = session_id
        self._show, self._size = show, size
        self._env = os.environ if env is None else env
        self.agent = FakeAcpAgent(state_dir, in_process=in_process, env=env)
        self.agent.client = cast(Any, _TerminalClient(show))

    def start(self) -> int | None:
        """The first screen; an exit status when the session is unknown."""
        try:
            history = self.agent._history(self.session_id)
        except RequestError:
            history = None
        if history is None or not history.exists():
            self._show(f"Unknown session {self.session_id}\r\n")
            return 2
        self._show(f"fake-acp-agent TUI, session {self.session_id}\r\n{TUI_PROMPT}")
        return None

    def redraw(self) -> None:
        cols, rows = self._size()
        self._show(f"\r\n[redraw {rows} {cols}]\r\n{TUI_PROMPT}")

    async def line(self, text: str) -> int | None:
        """One line of input; an exit status to stop."""
        text = text.strip()
        if text == "/exit" or text.startswith("/exit "):
            value = text[len("/exit") :].strip()
            return int(value) if value.isdigit() else 0
        if text == "/size":
            cols, rows = self._size()
            self._show(f"{rows} {cols}\r\n")
        elif text.startswith("/echo "):
            self._show(text[len("/echo ") :] + "\r\n")
        elif text == "/term":
            self._show(f"term={self._env.get('TERM', '')}\r\n")
        elif text:
            try:
                await self.agent.prompt(self.session_id, [_text(text)])
            except RequestError as exc:
                self._show(f"error: {exc}")
            self._show("\r\n")
        self._show(TUI_PROMPT)
        return None


async def serve_tui(end: Any, *, state_dir: str, args: Any, env: Any = None) -> None:
    """The TUI mode on an in-process terminal (the in-memory transport's agent
    end, opened with a terminal size). It echoes its input, as a terminal
    does, and reads a line at each CR or LF."""
    from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
        AgentExit,
    )

    parsed = _parser().parse_args(list(args))
    if not parsed.tui:
        raise AgentExit(64)

    def show(text: str) -> None:
        end.write_nowait(text.encode())

    tui = FakeTui(
        state_dir=state_dir,
        session_id=parsed.tui,
        show=show,
        size=lambda: (end.terminal.cols, end.terminal.rows),
        env=env,
    )
    end.on_resize = tui.redraw
    status = tui.start()
    pending = bytearray()
    while status is None:
        data = await end.read()
        if not data:
            break  # the terminal closed
        show(data.replace(b"\r", b"\r\n").decode("utf-8", errors="replace"))
        pending.extend(data)
        while status is None:
            cut = min(
                (i for i in (pending.find(b"\r"), pending.find(b"\n")) if i >= 0),
                default=-1,
            )
            if cut < 0:
                break
            line = bytes(pending[:cut]).decode("utf-8", errors="replace")
            del pending[: cut + 1]
            status = await tui.line(line)
    end.close_all()
    if status:
        raise AgentExit(status)


async def _tui_process(state_dir: str, session_id: str) -> int:
    """The TUI mode on this process's terminal (stdin, stdout)."""
    import signal

    loop = asyncio.get_running_loop()

    def show(text: str) -> None:
        os.write(1, text.encode())

    def size() -> tuple[int, int]:
        current = os.get_terminal_size(0)
        return current.columns, current.lines

    tui = FakeTui(
        state_dir=state_dir,
        session_id=session_id,
        show=show,
        size=size,
        in_process=False,
    )
    loop.add_signal_handler(signal.SIGWINCH, tui.redraw)
    status = tui.start()
    while status is None:
        line = await asyncio.to_thread(sys.stdin.readline)
        if not line:
            return 0  # the terminal closed
        status = await tui.line(line)
    return status


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fake_acp_agent", description=__doc__)
    parser.add_argument(
        "--state-dir",
        default=os.environ.get("FAKE_ACP_STATE_DIR", ".fake_acp_agent"),
    )
    parser.add_argument("--tui", default=None, metavar="SESSION_ID")
    return parser


def _digest(path: Path | None) -> str:
    """``<size> <sha256>`` of the file at ``path``, or ``missing``."""
    if path is None or not path.is_file():
        return "missing"
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return f"{size} {digest.hexdigest()}"


def _meta_of(kwargs: Mapping[str, Any]) -> dict[str, Any]:
    """The ``_meta`` keys of a new or a load (ACP's own fields have a ``_``)."""
    return {k: v for k, v in kwargs.items() if "_" not in k and v is not None}


async def _call_tool(
    url: str,
    headers: dict[str, str],
    name: str,
    arguments: dict[str, Any],
    *,
    times: bool = False,
) -> str:
    """One MCP tool call over streamable HTTP: its text and structured content,
    or what failed (the error's type and HTTP status, never a header). ``times``:
    and the time of the call itself, in ms (not of the connection's start)."""
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    try:
        async with Client(StreamableHttpTransport(url, headers=headers)) as client:
            start = time.monotonic()
            result = await client.call_tool(name, arguments, raise_on_error=False)
            took = {"ms": round((time.monotonic() - start) * 1000, 1)} if times else {}
    except Exception as exc:  # noqa: BLE001 - said to the client, as a fact
        status = getattr(getattr(exc, "response", None), "status_code", None)
        for inner in getattr(exc, "exceptions", ()) or ():
            status = status or getattr(
                getattr(inner, "response", None), "status_code", None
            )
        return json.dumps({"error": type(exc).__name__, "status": status})
    text = "".join(getattr(block, "text", "") for block in result.content)
    return json.dumps(
        {
            "is_error": result.is_error,
            "text": text,
            "data": getattr(result, "structured_content", None),
            **took,
        },
        default=str,
    )


async def serve(
    end: Any,
    *,
    state_dir: str,
    in_process: bool = False,
    env: Mapping[str, str] | None = None,
) -> None:
    """Serve ACP on an ``AgentConnection`` (the in-memory transport's agent end);
    ``env``: the environment of its launch (in process: not the test's)."""
    from naas_abi_core.services.agent_session.acp_transport import ByteStreamTransport
    from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
        AgentExit,
    )

    exits: list[int] = []

    def exit_hook(status: int) -> None:
        exits.append(status)
        end.close_all()  # as a process that stops: both streams end

    agent = FakeAcpAgent(
        state_dir,
        in_process=in_process,
        stderr=getattr(end, "write_stderr", None),
        exit_hook=exit_hook if in_process else None,
        env=env,
    )
    conn = AgentSideConnection(
        cast(Any, agent),
        ByteStreamTransport(end),
        listening=False,
        use_unstable_protocol=True,
    )
    try:
        await conn.listen()
    finally:
        await conn.close()
    if exits:
        raise AgentExit(exits[0])


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    if args.tui:
        status = asyncio.run(_tui_process(args.state_dir, args.tui))
        sys.stdout.flush()
        os._exit(status)
    agent = cast(Any, FakeAcpAgent(args.state_dir))
    asyncio.run(run_agent(agent, use_unstable_protocol=True))


if __name__ == "__main__":
    main()
