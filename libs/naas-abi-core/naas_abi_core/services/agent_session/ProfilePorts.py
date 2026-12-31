"""Agent profiles: the programs of the engine configuration, the profiles that
run them, their checks, and the ports of the offer and the credentials.

A **program** is one agent binary that the engine configuration allows: its
command, its image, its environment defaults, how it gets its model and its
prompt, its models (canonical id -> the program's own id), its secret slots
and the non-secret environment keys that a profile may set.

A **profile** picks a program and sets only what the program lets it set: a
model of its list, the tools, a prompt, a first mode, where it runs, the
secret key names of its slots and the allowed environment values. It never
sets a command, an image, the program's model id, an endpoint or a secret's
provider type. Built-in profiles come from the engine configuration; workspace
profiles are documents of the ``agent_session`` store.

``resolve`` merges a profile with its program into the ``Profile`` that the
runner starts: a session keeps that copy from its start. This module imports
no adapter.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_SESSION_ID,
    InvalidProfileError,
    Profile,
    Session,
    effort_ok,
)
from naas_abi_core.services.agent_session.LoginPorts import KINDS, LoginToken

PROFILE_SCHEMA = 1  # ``_schema`` of a stored workspace profile

# The ABI tools a profile may give its agent (over MCP, with its session key).
# ``coordinator`` and ``master`` are groups: the work service's tools of a
# coordinator's (a thread's too) or a Master's agent session, which the session
# gets only while the work service finds it a live one of that kind.
TOOL_GROUPS = ("coordinator", "master")
# What lets an agent reach other agents: never in a work agent's profile.
AGENT_TOOLS = ("list_agents", "ask_agent")
TOOLS = (*AGENT_TOOLS, "ask", *TOOL_GROUPS)
# Where a profile's agent runs: an OpenShell sandbox, or a local process
# (development only).
RUNS = ("sandbox", "local")
Runs = Literal["sandbox", "local"]
# How a program gets the profile's prompt: ACP ``_meta.systemPrompt`` with
# ``append`` in ``session/new`` and ``session/load``; a key of its JSON
# configuration; else the first text block of the session's first prompt.
PROMPT_METHODS = ("acp_meta", "config", "first_prompt")
PromptMethod = Literal["acp_meta", "config", "first_prompt"]

PROFILE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# A secret's key, as the secret service accepts it (``module/KEY`` too).
SECRET_KEY = re.compile(r"[A-Za-z0-9_./:-]{1,256}")
# A long run of letters and digits with no separator: a token, not a name.
_TOKEN_RUN = re.compile(r"[A-Za-z0-9]{32,}")
# A credential name on an enrolled machine (``abi-node credential add NAME``).
MACHINE_CREDENTIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
SLOT_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
PROVIDER_TYPE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
IMAGE_PINNED = re.compile(r"[^\s@]+@sha256:[0-9a-f]{64}")
CONFIG_PATH = re.compile(r"[A-Za-z_$][A-Za-z0-9_$-]*(?:\.[A-Za-z_$][A-Za-z0-9_$-]*)*")

MAX_NAME = 128
MAX_DESCRIPTION = 2048
MAX_PROMPT = 32 * 1024
MAX_ENV_VALUE = 4096
MAX_ENV = 32

# Environment names that hold a secret. The rule is wide on purpose (a refused
# name is the safe side): a part of the name, with or without an underscore.
SECRET_NAME = re.compile(
    r"API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|SECRET|TOKEN|PASSW(?:OR)?D|PASSPHRASE"
    r"|CREDENTIAL|COOKIE|(?:^|_)(?:KEY|PASS|AUTH)(?:$|_)|_PWD(?:$|_)",
    re.IGNORECASE,
)
# Values that hold a secret: a URL with a password, ABI keys, and the common
# forms of provider keys.
SECRET_VALUE = re.compile(
    r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"  # scheme://user:password@
    r"|\babi_[sp]k_"  # ABI service and personal keys
    r"|\bsk-[A-Za-z0-9_-]{16,}"  # OpenAI, Anthropic (sk-ant-...)
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_)"  # GitHub
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"  # AWS access key ids
    r"|\bxox[abposr]-"  # Slack
    r"|\bAIza[0-9A-Za-z_-]{30,}"  # Google
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
# Parts of an environment name that set the model, an endpoint, the MCP
# configuration or how a process loads code: never a key a profile may set.
_NOT_SETTABLE_PART = re.compile(
    r"(?:^|_)(?:MODELS?|MCP|URL|URI|ENDPOINT|BASE|HOST|PROXY|SERVER|CONFIG|PROVIDER"
    r"|EXECUTABLE|PATH|PRELOAD)(?:$|_)",
    re.IGNORECASE,
)
_NOT_SETTABLE = frozenset(
    {"HOME", "SHELL", "ENV", "BASH_ENV", "NODE_OPTIONS", "PYTHONSTARTUP", "TMPDIR"}
)


def settable_env_name(name: str) -> bool:
    """Whether a program may list ``name`` as a key that a profile sets: never
    a secret, the model, an endpoint, the MCP configuration or a loader key."""
    upper = name.upper()
    return (
        bool(ENV_NAME.fullmatch(name))
        and not SECRET_NAME.search(name)
        and not _NOT_SETTABLE_PART.search(name)
        and upper not in _NOT_SETTABLE
        and not upper.startswith(("LD_", "DYLD_"))
    )


# ---------------------------------------------------------------------------
# Programs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoginSource:
    """A person's own login that a program takes in place of a slot's secret:
    its kind (``LoginPorts.KINDS``), the environment name its process reads,
    and the OpenShell provider type that holds it. Only the session owner's
    own login of that kind fills it, never a secret a profile names."""

    kind: str
    env: str
    provider: str


@dataclass(frozen=True)
class SecretSlot:
    """A secret a program needs: the environment name its process reads, and
    the OpenShell provider type that may hold it (so a model key goes only to
    its vendor's hosts). A profile fills a slot with a secret key name: the
    organisation's key. ``logins``: the owners' own logins that the program
    takes in its place; a session on one gets no value in ``env``. A slot
    with logins may stay empty in a profile: its sessions then run on logins
    only."""

    name: str
    env: str
    provider: str
    required: bool = True
    logins: tuple[LoginSource, ...] = ()


@dataclass(frozen=True)
class Program:
    id: str
    command: str
    args: tuple[str, ...] = ()
    # The agent image, pinned by digest (``<name>@sha256:<64 hex>``).
    image: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)  # non-secret defaults
    # The model: an environment name that gets the program's model id
    # (``ANTHROPIC_MODEL``), and/or a key of the JSON configuration.
    model_env: str | None = None
    # A JSON configuration in one environment variable
    # (``OPENCODE_CONFIG_CONTENT``): its base, and the keys (dotted paths)
    # that get the model and the prompt.
    config_env: str | None = None
    config: Mapping[str, Any] = field(default_factory=dict)
    config_model_key: str | None = None
    config_prompt_key: str | None = None
    prompt_method: PromptMethod = "first_prompt"
    mode: str | None = None  # the first mode (``session/set_mode``)
    modes: tuple[str, ...] = ()  # the modes a profile may pick (empty: any)
    # How long an MCP tool call may take: the program's own setting.
    mcp_timeout_env: str | None = None
    mcp_timeout_ms: int | None = None
    models: Mapping[str, str] = field(default_factory=dict)  # canonical -> own id
    secrets: tuple[SecretSlot, ...] = ()
    allowed_env: tuple[str, ...] = ()  # non-secret keys a profile may set
    name: str = ""
    # On an enrolled machine the node gives its own local credentials, by name
    # (``abi-node credential add NAME``): these, and the variable of each
    # secret slot the profile fills. No secret value goes to a machine.
    machine_credentials: tuple[str, ...] = ()
    # The program's own terminal screen (TUI) for one session, for a takeover:
    # the argument list (command first) with ``{session_id}``, the ACP session
    # id. It runs with the program's environment plus ``terminal_env``: the
    # settings that start it with no first-run question (onboarding, folder
    # trust) and in the same mode rules. Empty: no takeover.
    terminal: tuple[str, ...] = ()
    terminal_env: Mapping[str, str] = field(default_factory=dict)
    # The ACP ``_meta`` (in ``session/new`` and ``session/load``) of every
    # session of the program, under ``tools_meta`` or ``task_tools_meta``, which
    # win. Claude Code's holds the setting that adds no co-author line to a commit
    # and no tool's name to a pull request: ``{"claudeCode": {"options":
    # {"settings": {"attribution": {"commit": "", "pr": ""}}}}}``.
    session_meta: Mapping[str, Any] = field(default_factory=dict)
    # The ACP ``_meta`` (in ``session/new`` and ``session/load``) that lets the
    # agent call ABI's own MCP tools (the server ``abi``) with no permission
    # request, every other tool still asking. Only a profile that names a tool
    # group (``TOOL_GROUPS``) gets it: a work agent calls its own tools alone.
    # Claude Code's ACP adapter: ``{"claudeCode": {"options": {"allowedTools":
    # ["mcp__abi"]}}}``.
    tools_meta: Mapping[str, Any] = field(default_factory=dict)
    # The same for the agent of a work's run (a session with the Work tools of
    # its own task, ``McpKeyPorts.WORK_TOOLS``): its profile may have
    # ``ask_agent`` too, which still asks, so this names those tools one by one
    # (``mcp__abi__task_show``...), never the whole server.
    task_tools_meta: Mapping[str, Any] = field(default_factory=dict)

    def slot(self, name: str) -> SecretSlot | None:
        return next((s for s in self.secrets if s.name == name), None)


def check_program(program: Program) -> None:
    """Raise ``ValueError`` for a program the configuration cannot hold."""
    where = f"program {program.id!r}"
    if not PROFILE_ID.fullmatch(program.id):
        raise ValueError(f"{where}: an id of lower-case letters, digits, - and _")
    if not program.command:
        raise ValueError(f"{where}: a command")
    if program.image is not None and not IMAGE_PINNED.fullmatch(program.image):
        raise ValueError(f"{where}: an image pinned by digest (<name>@sha256:<hex>)")
    if not program.models:
        raise ValueError(f"{where}: at least one model")
    if program.model_env is None and program.config_model_key is None:
        raise ValueError(f"{where}: model_env or config_model_key gives the model")
    if (
        program.config_model_key or program.config_prompt_key
    ) and not program.config_env:
        raise ValueError(f"{where}: a configuration key needs config_env")
    if program.prompt_method == "config" and not program.config_prompt_key:
        raise ValueError(f"{where}: prompt_method config needs config_prompt_key")
    for key in (program.config_model_key, program.config_prompt_key):
        if key is not None and not CONFIG_PATH.fullmatch(key):
            raise ValueError(f"{where}: {key!r} is not a dotted configuration key")
    named = [program.model_env, program.config_env, program.mcp_timeout_env]
    for name in [*named, *program.env, *(s.env for s in program.secrets)]:
        if name is not None and not ENV_NAME.fullmatch(name):
            raise ValueError(f"{where}: {name!r} is not an environment name")
    for name, value in program.env.items():
        if SECRET_NAME.search(name) or SECRET_VALUE.search(value):
            raise ValueError(f"{where}: the default {name} looks like a secret")
    slots = [s.name for s in program.secrets]
    if len(slots) != len(set(slots)):
        raise ValueError(f"{where}: each secret slot once")
    for name in program.machine_credentials:
        if not MACHINE_CREDENTIAL.fullmatch(name):
            raise ValueError(f"{where}: {name!r} is not a machine credential name")
    for slot in program.secrets:
        if not SLOT_NAME.fullmatch(slot.name):
            raise ValueError(f"{where}: secret slot {slot.name!r}: a lower-case name")
        if not PROVIDER_TYPE.fullmatch(slot.provider):
            raise ValueError(f"{where}: secret slot {slot.name!r}: a provider type")
    check_login_sources(program, where)
    reserved = (
        {n for n in named if n}
        | {s.env for s in program.secrets}
        | {source.env for s in program.secrets for source in s.logins}
    )
    for name in program.allowed_env:
        if name in reserved or not settable_env_name(name):
            raise ValueError(
                f"{where}: {name} cannot be set by a profile (a secret, the model, "
                "an endpoint, the MCP configuration or a loader key)"
            )
    for canonical, own in program.models.items():
        if not canonical or not own:
            raise ValueError(f"{where}: a model needs a canonical id and its own id")
    if program.mode is not None and program.modes and program.mode not in program.modes:
        raise ValueError(f"{where}: its mode {program.mode!r} is not in its modes")
    if program.mcp_timeout_ms is not None and program.mcp_timeout_ms < 1:
        raise ValueError(f"{where}: mcp_timeout_ms is positive")
    check_terminal(program.terminal, program.terminal_env, where)
    check_tools_meta(program.session_meta, where, "session_meta")
    check_tools_meta(program.tools_meta, where)
    check_tools_meta(program.task_tools_meta, where, "task_tools_meta")


MAX_TOOLS_META = 4096
# The names ``session/new`` and ``session/load`` take as parameters (the ACP
# client's own; every other key goes into ``_meta``), and the profile's
# ``systemPrompt``: a key of ``tools_meta`` that named one would fail the start,
# or set that parameter.
RESERVED_META_KEYS = (
    "cwd",
    "session_id",
    "mcp_servers",
    "additional_directories",
    "system_prompt",
    "config_options",
    "systemPrompt",
)


def check_tools_meta(
    meta: Mapping[str, Any], where: str, setting: str = "tools_meta"
) -> None:
    """A program's ``session_meta``, ``tools_meta`` or ``task_tools_meta``: a JSON object of at most ``MAX_TOOLS_META``
    bytes, with no value that looks like a secret and no key of
    ``RESERVED_META_KEYS`` at its top level."""
    try:
        text = json.dumps(meta)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: {setting} is a JSON object") from None
    if not isinstance(meta, Mapping) or len(text.encode()) > MAX_TOOLS_META:
        raise ValueError(
            f"{where}: {setting} is a JSON object of {MAX_TOOLS_META} bytes at most"
        )

    def strings(value: Any) -> Any:
        if isinstance(value, str):
            yield value
        elif isinstance(value, Mapping):
            for key, item in value.items():
                yield str(key)
                yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)

    if any(SECRET_VALUE.search(s) for s in strings(meta)):
        raise ValueError(f"{where}: a value of {setting} looks like a secret")
    reserved = sorted(k for k in meta if k in RESERVED_META_KEYS)
    if reserved:
        raise ValueError(
            f"{where}: {setting} cannot hold {', '.join(reserved)}: "
            "session/new and session/load give these themselves"
        )


def check_login_sources(program: Program, where: str) -> None:
    """The logins a program's slots take: a known kind, once in the program;
    an environment name of its own (not a slot's, not the program's); a
    provider type."""
    kinds: set[str] = set()
    envs = {s.env for s in program.secrets} | set(program.env)
    for slot in program.secrets:
        for source in slot.logins:
            here = f"{where}: secret slot {slot.name!r}: login {source.kind!r}"
            if source.kind not in KINDS:
                raise ValueError(f"{here}: a login kind, one of {sorted(KINDS)}")
            if source.kind in kinds:
                raise ValueError(f"{here}: each login kind in one slot, once")
            kinds.add(source.kind)
            if not ENV_NAME.fullmatch(source.env) or source.env in envs:
                raise ValueError(
                    f"{here}: an environment name of its own (not a slot's)"
                )
            envs.add(source.env)
            if not PROVIDER_TYPE.fullmatch(source.provider):
                raise ValueError(f"{here}: a provider type")
            if source.provider == slot.provider:
                raise ValueError(f"{here}: a provider type of its own, not the slot's")


def check_terminal(
    terminal: Sequence[str], terminal_env: Mapping[str, str], where: str
) -> None:
    """A program's TUI command: a command, then arguments, with the ACP
    session id once as ``{session_id}``; no secret in an argument or in its
    environment."""
    if not terminal:
        if terminal_env:
            raise ValueError(f"{where}: terminal_env needs a terminal command")
        return
    if not terminal[0] or TERMINAL_SESSION_ID in terminal[0]:
        raise ValueError(f"{where}: terminal starts with its command")
    if sum(arg.count(TERMINAL_SESSION_ID) for arg in terminal) != 1:
        raise ValueError(f"{where}: terminal names {TERMINAL_SESSION_ID} once")
    for arg in terminal:
        if SECRET_VALUE.search(arg):
            raise ValueError(f"{where}: an argument of terminal looks like a secret")
    for name, value in terminal_env.items():
        if not ENV_NAME.fullmatch(name):
            raise ValueError(f"{where}: {name!r} is not an environment name")
        if SECRET_NAME.search(name) or SECRET_VALUE.search(value):
            raise ValueError(f"{where}: terminal_env {name} looks like a secret")


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------

# The fields a profile sets: anything else in an input is refused by name.
SPEC_FIELDS = (
    "name",
    "description",
    "program",
    "model",
    "tools",
    "prompt",
    "mode",
    "runs",
    "secrets",
    "env",
    "effort",
)
# What a workspace profile never sets, and why (the refusal says it).
_NOT_A_PROFILE_FIELD = {
    "command": "a command",
    "args": "a command",
    "image": "an image",
    "endpoint": "an endpoint",
    "base_url": "an endpoint",
    "url": "an endpoint",
    "model_id": "the program's model id",
    "provider": "a secret's provider type",
    "providers": "a secret's provider type",
    "placement": "a placement",
}


@dataclass(frozen=True)
class ProfileSpec:
    """What a profile sets (a create, or the whole of an update)."""

    name: str
    program: str
    model: str
    description: str = ""
    tools: tuple[str, ...] = ()
    prompt: str = ""
    mode: str | None = None
    runs: Runs = "sandbox"
    secrets: Mapping[str, str] = field(default_factory=dict)  # slot -> key name
    env: Mapping[str, str] = field(default_factory=dict)
    # The effort of its agents, a level of the program (``high``); None: the
    # program's own default. A program that refuses it starts all the same.
    effort: str | None = None


def spec_from_input(data: Mapping[str, Any]) -> ProfileSpec:
    """A spec from a request's fields. A field a profile never sets (a
    command, an image, an endpoint, the program's model id, a provider type)
    or does not know is refused by name."""
    for key in data:
        if key in _NOT_A_PROFILE_FIELD:
            raise InvalidProfileError(
                f"A profile does not set {_NOT_A_PROFILE_FIELD[key]} ({key}): "
                "its program does"
            )
        if key not in SPEC_FIELDS:
            raise InvalidProfileError(f"A profile has no field {key!r}")
    try:
        return ProfileSpec(
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            program=str(data.get("program") or ""),
            model=str(data.get("model") or ""),
            tools=tuple(str(t) for t in data.get("tools") or ()),
            prompt=str(data.get("prompt") or ""),
            mode=None if data.get("mode") in (None, "") else str(data["mode"]),
            runs=data.get("runs") or "sandbox",
            secrets={
                str(k): str(v) for k, v in dict(data.get("secrets") or {}).items()
            },
            env={str(k): str(v) for k, v in dict(data.get("env") or {}).items()},
            effort=None if data.get("effort") in (None, "") else str(data["effort"]),
        )
    except (TypeError, ValueError, AttributeError) as exc:
        raise InvalidProfileError(f"A profile's fields are not valid: {exc}") from None


@dataclass(frozen=True)
class AgentProfile:
    """A built-in profile (``builtin``, no workspace) or a workspace profile."""

    id: str
    spec: ProfileSpec
    builtin: bool = False
    workspace_id: str | None = None
    # The IAM container of the call that created it (a workspace's).
    container: str | None = None
    version: int = 0  # the store's compare-and-set version (0: not stored)
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def but(self, **changes: Any) -> AgentProfile:
        return replace(self, **changes)


@dataclass(frozen=True)
class ProfileView:
    """A profile as a caller lists it: ``usable`` (the caller may start it,
    ``UseProfile``), ``model_offered`` (the workspace offers its model),
    ``terminal`` (its program has a TUI: its session may be taken over),
    ``logins`` (the kinds of a person's own login its program may run on, in
    its order) and ``login_only`` (it has no organisation key for a slot a
    login fills: it runs on its owner's login only)."""

    profile: AgentProfile
    usable: bool
    model_offered: bool
    terminal: bool = False
    logins: tuple[str, ...] = ()
    login_only: bool = False


def check_profile_id(profile_id: str) -> None:
    if not PROFILE_ID.fullmatch(profile_id or ""):
        raise InvalidProfileError(
            "A profile id is 1 to 64 lower-case letters, digits, - and _, "
            "starting with a letter or a digit"
        )


def secret_key_name(key: str) -> bool:
    """Whether ``key`` is a secret's key name, and not a value pasted in its
    place: the secret service's form, and no known token form (``sk-...``,
    ``ghp_...``) or long run of letters and digits."""
    return (
        bool(SECRET_KEY.fullmatch(key or ""))
        and not SECRET_VALUE.search(key)
        and not _TOKEN_RUN.search(key)
    )


def _said(name: str, pattern: re.Pattern[str]) -> str:
    """A name a message may repeat: one of ``pattern`` that is not a value."""
    if (
        pattern.fullmatch(name)
        and not SECRET_VALUE.search(name)
        and not _TOKEN_RUN.search(name)
    ):
        return repr(name)
    return "(a name that is not valid: not repeated)"


def check_spec(
    spec: ProfileSpec,
    programs: Mapping[str, Program],
    *,
    local_runs: bool = False,
) -> Program:
    """Each field of ``spec`` against its program; the program.
    ``local_runs``: the deployment lets a profile run as a local process
    (``single_user_development``); else ``runs: local`` is refused."""
    if not spec.name.strip() or len(spec.name) > MAX_NAME:
        raise InvalidProfileError(f"A profile has a name of 1 to {MAX_NAME} characters")
    if len(spec.description) > MAX_DESCRIPTION:
        raise InvalidProfileError(
            f"A profile's description has at most {MAX_DESCRIPTION} characters"
        )
    program = programs.get(spec.program)
    if program is None:
        raise InvalidProfileError(f"There is no program {spec.program!r}")
    if spec.model not in program.models:
        raise InvalidProfileError(
            f"The program {program.id} does not run the model {spec.model!r}: "
            f"one of {sorted(program.models)}"
        )
    unknown = [t for t in spec.tools if t not in TOOLS]
    if unknown or len(set(spec.tools)) != len(spec.tools):
        raise InvalidProfileError(
            f"A profile's tools are some of {list(TOOLS)}, once each"
        )
    groups = [t for t in spec.tools if t in TOOL_GROUPS]
    others = [t for t in spec.tools if t in AGENT_TOOLS]
    if groups and others:
        # A work agent calls ABI's tools with no permission request (its
        # program's tools_meta): never another agent, unasked.
        raise InvalidProfileError(
            f"A profile with the work tools ({', '.join(groups)}) has none of "
            f"{', '.join(AGENT_TOOLS)}: its agent calls ABI's tools unasked"
        )
    if len(spec.prompt) > MAX_PROMPT or "\x00" in spec.prompt:
        raise InvalidProfileError(
            f"A profile's prompt has at most {MAX_PROMPT} characters"
        )
    if spec.mode is not None and program.modes and spec.mode not in program.modes:
        raise InvalidProfileError(
            f"The program {program.id} has no mode {spec.mode!r}: one of {list(program.modes)}"
        )
    if spec.effort is not None and not effort_ok(spec.effort):
        raise InvalidProfileError(
            "A profile's effort is a level of its program (low, high...): leave it "
            "empty for the program's own default"
        )
    if spec.runs not in RUNS:
        raise InvalidProfileError(f"A profile runs in one of {list(RUNS)}")
    if spec.runs == "local" and not local_runs:
        raise InvalidProfileError(
            "A profile runs as a local process only in single-user development"
        )
    for slot_name, key in spec.secrets.items():
        if program.slot(slot_name) is None:
            raise InvalidProfileError(
                f"The program {program.id} has no secret slot {_said(slot_name, SLOT_NAME)}"
            )
        if not secret_key_name(key):
            # The message never repeats the value: it may be a real key.
            raise InvalidProfileError(
                f"The secret slot {slot_name} takes a secret's key name, not a value"
            )
    for slot in program.secrets:
        # A slot that takes logins may stay empty: its sessions run on their
        # owners' logins only (no organisation's key).
        if slot.required and not slot.logins and slot.name not in spec.secrets:
            raise InvalidProfileError(
                f"The program {program.id} needs its secret slot {slot.name!r}"
            )
    if len(spec.env) > MAX_ENV:
        raise InvalidProfileError(f"A profile sets at most {MAX_ENV} environment keys")
    for name, value in spec.env.items():
        if name not in program.allowed_env:
            raise InvalidProfileError(
                f"The program {program.id} does not let a profile set "
                f"{_said(name, ENV_NAME)}"
            )
        if len(value) > MAX_ENV_VALUE or "\x00" in value or SECRET_VALUE.search(value):
            raise InvalidProfileError(
                f"The value of {name} is not allowed: no secret value and at most "
                f"{MAX_ENV_VALUE} characters (a secret goes in a secret slot)"
            )
    return program


# ---------------------------------------------------------------------------
# Resolution: a profile and its program -> what the runner starts
# ---------------------------------------------------------------------------


def _set_key(config: dict[str, Any], path: str, value: Any) -> None:
    *parents, last = path.split(".")
    node = config
    for part in parents:
        child = node.get(part)
        if not isinstance(child, dict):
            child = node[part] = {}
        node = child
    node[last] = value


def _merged(under: Mapping[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    """A deep copy of ``under`` with ``over`` on it: objects are merged key by
    key, any other value of ``over`` wins."""
    merged: dict[str, Any] = json.loads(json.dumps(under))
    for key, value in over.items():
        held = merged.get(key)
        merged[key] = (
            _merged(held, value)
            if isinstance(held, dict) and isinstance(value, Mapping)
            else json.loads(json.dumps(value))
        )
    return merged


def resolve(profile: AgentProfile, program: Program) -> Profile:
    """The ``Profile`` the runner starts: the program's command and image, its
    environment defaults, then the profile's allowed values, then the model
    (and the prompt, for a program that takes it in its configuration). The
    secret slots carry key names only: ``CredentialDelivery`` gives values."""
    spec = profile.spec
    own_model = program.models[spec.model]
    env = dict(program.env)
    env.update(spec.env)
    if program.model_env:
        env[program.model_env] = own_model
    if program.config_env:
        config = json.loads(json.dumps(program.config))  # a deep copy
        if program.config_model_key:
            _set_key(config, program.config_model_key, own_model)
        if (
            program.config_prompt_key
            and spec.prompt
            and program.prompt_method == "config"
        ):
            _set_key(config, program.config_prompt_key, spec.prompt)
        env[program.config_env] = json.dumps(config, separators=(",", ":"))
    if program.mcp_timeout_env and program.mcp_timeout_ms:
        env[program.mcp_timeout_env] = str(program.mcp_timeout_ms)
    placement: dict[str, str] = {}
    if program.image:
        placement["image"] = program.image
    credentials = list(program.machine_credentials)
    credentials += [s.env for s in program.secrets if s.name in spec.secrets]
    if credentials:
        # Names only, for an enrolled machine's node (its own local values).
        placement["credentials"] = ",".join(dict.fromkeys(credentials))
    return Profile(
        id=profile.id,
        command=program.command,
        args=tuple(program.args),
        env=env,
        mode=spec.mode or program.mode,
        placement=placement,
        name=spec.name,
        program=program.id,
        model=spec.model,
        tools=tuple(spec.tools),
        prompt=spec.prompt,
        prompt_method=program.prompt_method,
        runs=spec.runs,
        secrets=tuple(
            (slot.env, slot.provider, spec.secrets[slot.name])
            for slot in program.secrets
            if slot.name in spec.secrets
        ),
        logins=tuple(
            (source.kind, source.env, source.provider, slot.env)
            for slot in program.secrets
            for source in slot.logins
        ),
        builtin=profile.builtin,
        version=profile.version,
        terminal=tuple(program.terminal),
        terminal_env=dict(program.terminal_env),
        meta=_merged(
            program.session_meta,
            program.tools_meta if any(t in TOOL_GROUPS for t in spec.tools) else {},
        ),
        task_meta=_merged(program.session_meta, program.task_tools_meta),
        effort=spec.effort,
        own_effort=spec.effort,
        program_name=program.name or program.id,
        model_id=own_model,
    )


# ---------------------------------------------------------------------------
# Ports
# ---------------------------------------------------------------------------


class StoredProfileNotFound(KeyError):
    pass


class ProfileStore(ABC):
    """Workspace profiles. ``create`` is create-only; ``put`` replaces the
    profile at ``profile.version`` (compare-and-set) and returns it at its new
    version; ``delete`` removes it at ``version``. A lost compare-and-set
    raises ``StoreConflict``."""

    @abstractmethod
    def create(self, profile: AgentProfile) -> AgentProfile: ...

    @abstractmethod
    def put(self, profile: AgentProfile) -> AgentProfile: ...

    @abstractmethod
    def get(self, workspace_id: str, profile_id: str) -> AgentProfile: ...

    @abstractmethod
    def delete(self, workspace_id: str, profile_id: str, version: int) -> None: ...

    @abstractmethod
    def list(self, workspace_id: str) -> list[AgentProfile]:
        """Every profile of the workspace, by id (at most ``MAX_PROFILES``)."""


# The most profiles one workspace holds.
MAX_PROFILES = 200


class OfferCheck(ABC):
    """What the workspace of a session offers. It reads the IAM container of
    the session's start call (bound to the caller), never a request field.
    The host that knows the offers (Nexus) registers its adapter at start."""

    @abstractmethod
    def feature_offered(self, container: str | None) -> bool:
        """Whether the workspace of ``container`` offers agent sessions."""

    @abstractmethod
    def model_offered(self, container: str | None, model: str) -> bool:
        """Whether the workspace of ``container`` offers the model (canonical id)."""

    @abstractmethod
    def default_model(self, container: str | None) -> str | None:
        """The workspace's default model (no profile switches to it in this
        version: a model that is not offered is refused)."""

    def caller_may_use(self, container: str | None) -> bool:
        """Whether the call's caller (its ``CallContext``) may use agent sessions
        in the workspace of ``container``: a level or a Deny can keep a person
        from the feature that the workspace offers. Asked at a start, a resume,
        a prompt and an answer, in the caller's call. A host with no grants of
        features keeps no one from it."""
        return True

    def logins_offered(self, container: str | None) -> bool:
        """Whether people may use their own logins (the feature
        ``agent_session_logins``): with ``container`` None, whether the
        platform offers it (adding a login checks it); else whether the
        workspace of ``container`` offers it too. A host that does not know
        the feature offers it nowhere."""
        return False


# The action that a delivery checks on each key it gives an agent.
SECRET_USE = "secret:Use"


class SecretNotAvailableError(PermissionError):
    """A secret of the profile has no value, or the session's owner may not use
    it. It names the key, never a value."""

    def __init__(self, key: str) -> None:
        super().__init__(f"The secret {key} is not available to this session")
        self.key = key


class SecretToMachineError(PermissionError):
    """A secret, a secret grant or a key asked for a session on an enrolled
    machine: none goes there."""


def refuse_on_machine(session: Session) -> None:
    """``SecretToMachineError`` for a session on an enrolled machine."""
    if session.machine_id:
        raise SecretToMachineError(
            f"Session {session.id} runs on an enrolled machine: no secret, "
            "secret grant or key goes to a machine (its node gives its own "
            "credentials)"
        )


@dataclass(frozen=True)
class LoginLaunch:
    """A login a session's agent runs on, for ``CredentialDelivery.launch_login``:
    the login (its id, kind and owner), where it goes (``env`` of the provider
    type ``provider``, a program's ``LoginSource``), the slot variable it
    replaces (``replaces``: that slot's secret is not given), and the token, in
    process only (its ``repr`` shows ``***``)."""

    login_id: str
    kind: str
    owner: str
    env: str
    provider: str
    replaces: str
    token: LoginToken = field(repr=False)


class CredentialDelivery(ABC):
    """The credentials of a session's agent process.

    * ``launch``: the environment of the profile's secret slots, for the
      launch. A sandbox adapter gives placeholders (the sandbox resolves them
      at its egress); only the local adapter (development) gives real values.
      What the agent's place still holds from an earlier start goes first; if
      it cannot go, the launch fails: no agent runs with an old credential.
    * ``mcp_headers``: the headers of ABI's MCP server in ``session/new`` and
      ``session/load``, with the session's key as the agent sees it. The key
      works when the call returns: the agent's first request has it.
    * ``rotate``: a new MCP key for a live agent, which may reach it some
      seconds later; False when the adapter cannot change it under a live
      agent (the runner then restarts it between turns).
    * ``revoke``: the session's credentials end (idle stop, close, failure,
      engine shutdown), also when its owner lost the right to them. It can be
      done again. The runner does so at its checks for what a failed
      revoke left; the next launch and the close take it too.

    No value goes to a log, an event or an error. **No secret goes to an
    enrolled machine**: ``launch``, ``mcp_headers`` and ``rotate`` refuse a
    session on a machine (``refuse_on_machine``), before anything is
    granted. Its node gives its own machine-local credentials.
    """

    # Whether ``rotate`` gives a live agent its new MCP key (a sandbox's
    # provider does). False: the runner renews a key by a restart of the agent
    # between turns (``session/load`` with the new key in its header).
    rotates_live: bool = True
    # Whether ``launch_login`` gives an agent a person's own login. Only an
    # adapter that keeps the token out of the agent's reach does (a sandbox's
    # provider: placeholders only). False: every session runs on the
    # organisation's key.
    takes_logins: bool = False

    def usable(self, session: Session, profile: Profile) -> tuple[str, ...] | None:
        """The keys of the profile's slots that the session's owner may ``Use``
        now (``secret:Use``, as ``launch`` would check it): asked before the
        launch records them and before anything is sent. A key outside it is
        refused by the delivery and never reaches the sandbox. None: the
        adapter cannot tell (each slot counts)."""
        return None

    @abstractmethod
    def launch(self, session: Session, profile: Profile) -> dict[str, str]:
        """The profile's secrets, on the organisation's key. Each credential
        that an earlier start left goes first, also one that the profile does
        not have any more: an agent never holds a login and the key it
        replaces. A secret that has no value, or that the owner may not use:
        ``SecretNotAvailableError``."""

    def launch_login(
        self, session: Session, profile: Profile, login: LoginLaunch
    ) -> dict[str, str]:
        """As ``launch``, on the session owner's own login: the login in
        ``login.env``, and no secret of the slot it replaces. Only for
        ``takes_logins``."""
        raise NotImplementedError(
            f"{type(self).__name__} gives no agent a person's own login"
        )

    @abstractmethod
    def mcp_headers(self, session: Session, key: str | None) -> dict[str, str]: ...

    @abstractmethod
    def rotate(self, session: Session, key: str) -> bool: ...

    @abstractmethod
    def revoke(self, session: Session) -> None: ...


def builtin_profiles(
    entries: Sequence[tuple[str, ProfileSpec]],
    programs: Mapping[str, Program],
    *,
    local_runs: bool = False,
) -> dict[str, AgentProfile]:
    """The built-in profiles of the configuration, each checked (``ValueError``)."""
    profiles: dict[str, AgentProfile] = {}
    for profile_id, spec in entries:
        try:
            check_profile_id(profile_id)
            check_spec(spec, programs, local_runs=local_runs)
        except InvalidProfileError as exc:
            raise ValueError(f"profile {profile_id!r}: {exc}") from None
        if profile_id in profiles:
            raise ValueError(f"profile {profile_id!r}: each id once")
        profiles[profile_id] = AgentProfile(id=profile_id, spec=spec, builtin=True)
    return profiles
