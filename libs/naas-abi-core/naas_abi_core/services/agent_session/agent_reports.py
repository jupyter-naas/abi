"""What the programs report of the model and the effort that they work with.

ACP has one standard report: a session's *options* (``configOptions``), in the
answers of ``session/new``, ``session/load`` and ``session/set_config_option``,
and in ``config_option_update``. The option of the category ``model`` is the
model, the one of the category ``thought_level`` is the effort; their ids are
the program's own. ``ProgramReports`` reads them, for every program.

``ClaudeCodeReports`` has what is special to Claude Code, whose options do not
tell all: its adapter says the model of the provider's answers in the
``_meta`` of ``usage_update``, and nothing says the real effort (its option is
``default``, or stays as it was after a typed ``/effort``). Two hooks give it:
a command that writes ``$CLAUDE_EFFORT`` before each tool and at the end of
each turn, whose output comes back as the adapter's raw message.

Each reader takes the settings known so far and gives the new ones; it does no
I/O. A value that the program *used* stays until its option changes: an option
that did not change says nothing new.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

from acp.schema import ConfigOptionUpdate, UsageUpdate

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    NO_EFFORT,
    AgentInfo,
    AgentSettings,
    AgentValue,
    Profile,
)

MODEL_CATEGORY = "model"
EFFORT_CATEGORY = "thought_level"
MAX_VALUE = 256  # the characters of a value that are kept


def _option(options: list[Any] | None, category: str) -> Any | None:
    """The first option of ``category`` that has a text value."""
    for option in options or ():
        if getattr(option, "category", None) == category and isinstance(
            getattr(option, "current_value", None), str
        ):
            return option
    return None


def effort_option_id(options: list[Any] | None) -> str | None:
    """The id of the option that sets the effort; None: the program has none."""
    option = _option(options, EFFORT_CATEGORY)
    return None if option is None else option.id


def _concrete(value: Any) -> str | None:
    """A value a program gives; None for an empty one, and for ``default``,
    which names no model and no level."""
    if not isinstance(value, str):
        return None
    value = value.strip()[:MAX_VALUE]
    return None if value in ("", NO_EFFORT) else value


def _with_option(known: AgentValue, option: str | None) -> AgentValue:
    """``known`` with the program's option: a change of it is newer than the
    value that the program used."""
    if option == known.option:
        return known
    return replace(known, option=option, used=None)


class ProgramReports:
    """What every program reports: ACP's options."""

    def __init__(self, profile: Profile) -> None:
        self._profile = profile

    def model(self, value: Any) -> str | None:
        """A model as ABI names it: the program's own id of the profile's
        model is that model."""
        value = _concrete(value)
        if value is not None and value == self._profile.model_id:
            return self._profile.model
        return value

    def meta(self, meta: dict[str, Any]) -> dict[str, Any]:
        """The ``_meta`` of ``session/new`` and ``session/load``, with what
        makes the program report."""
        return meta

    def options(
        self, settings: AgentSettings, options: list[Any] | None
    ) -> AgentSettings:
        """The settings with a whole list of options (None: none was given)."""
        if options is None:
            return settings
        model = _option(options, MODEL_CATEGORY)
        effort = _option(options, EFFORT_CATEGORY)
        return replace(
            settings,
            model=_with_option(
                settings.model,
                None if model is None else self.model(model.current_value),
            ),
            effort=_with_option(
                settings.effort,
                None if effort is None else _concrete(effort.current_value),
            ),
        )

    def update(self, settings: AgentSettings, update: Any) -> AgentSettings:
        """The settings after a ``session/update``."""
        if isinstance(update, ConfigOptionUpdate):
            return self.options(settings, update.config_options)
        return settings

    def notification(
        self,
        settings: AgentSettings,
        method: str,
        params: dict[str, Any],
        acp_session_id: str | None,
    ) -> AgentSettings:
        """The settings after a notification of the program's own."""
        return settings


# The adapter's ``initialize`` name, in each of its packages' scopes.
CLAUDE_CODE_AGENT = re.compile(r"(?:^|/)claude-(?:agent|code)-acp$")
CLAUDE_MODEL_META = "_claude/model"
CLAUDE_RAW_MESSAGE = "claude/sdkMessage"  # with ACP's ``_`` before it on the wire
# The hook's command. Its input (JSON on stdin) has ``agent_id`` only in a
# helper agent, which has an effort of its own: nothing is said of it.
CLAUDE_EFFORT_COMMAND = (
    """case "$(cat)" in *'"agent_id":'*) ;; """
    """*) printf 'abi-effort=%s' "$CLAUDE_EFFORT" ;; esac"""
)
CLAUDE_EFFORT_SAID = re.compile(r"abi-effort=([a-z0-9_-]{0,32})\s*")
# ``PreToolUse`` gives the level in a long first turn, ``Stop`` in a turn with
# no tool. ``$CLAUDE_EFFORT`` is empty in the hooks at a session's start.
CLAUDE_HOOK_EVENTS = ("PreToolUse", "Stop")


def claude_effort_meta() -> dict[str, Any]:
    """The ``_meta`` that makes Claude Code say its effort."""
    hook = {"hooks": [{"type": "command", "command": CLAUDE_EFFORT_COMMAND}]}
    return {
        "claudeCode": {
            "emitRawSDKMessages": [{"type": "system", "subtype": "hook_response"}],
            "options": {
                "includeHookEvents": True,
                "settings": {"hooks": {event: [hook] for event in CLAUDE_HOOK_EVENTS}},
            },
        }
    }


def merged(given: Any, added: Any) -> Any:
    """``given`` with ``added``: objects key by key, lists one after the other;
    else ``given`` stays."""
    if isinstance(given, dict) and isinstance(added, dict):
        both = {**added, **given}
        for key in given.keys() & added.keys():
            both[key] = merged(given[key], added[key])
        return both
    if isinstance(given, list) and isinstance(added, list):
        return [*given, *added]
    return given


class ClaudeCodeReports(ProgramReports):
    """Claude Code, by its ACP adapter."""

    def meta(self, meta: dict[str, Any]) -> dict[str, Any]:
        return json.loads(json.dumps(merged(meta, claude_effort_meta())))

    def update(self, settings: AgentSettings, update: Any) -> AgentSettings:
        if isinstance(update, UsageUpdate):
            # The model of the main agent's answer (never of a helper's).
            model = self.model((update.field_meta or {}).get(CLAUDE_MODEL_META))
            if model is not None:
                return replace(settings, model=replace(settings.model, used=model))
            return settings
        return super().update(settings, update)

    def notification(
        self,
        settings: AgentSettings,
        method: str,
        params: dict[str, Any],
        acp_session_id: str | None,
    ) -> AgentSettings:
        message = params.get("message")
        if (
            method.removeprefix("_") != CLAUDE_RAW_MESSAGE
            or params.get("sessionId") != acp_session_id
            or not isinstance(message, dict)
            or message.get("subtype") != "hook_response"
            or message.get("hook_event") not in CLAUDE_HOOK_EVENTS
        ):
            return settings
        said = CLAUDE_EFFORT_SAID.fullmatch(str(message.get("stdout") or ""))
        if said is None:
            return settings  # another hook, or a helper agent's
        effort = _concrete(said.group(1))
        if effort is None:
            # The model takes no effort: the option says nothing true either.
            return replace(
                settings, effort=replace(settings.effort, used=None, option=None)
            )
        return replace(settings, effort=replace(settings.effort, used=effort))


def reports_of(agent: AgentInfo, profile: Profile) -> ProgramReports:
    """The reader of the program that answered ``initialize`` as ``agent``."""
    if CLAUDE_CODE_AGENT.search(agent.name):
        return ClaudeCodeReports(profile)
    return ProgramReports(profile)
