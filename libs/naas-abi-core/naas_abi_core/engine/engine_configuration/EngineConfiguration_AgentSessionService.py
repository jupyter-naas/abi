"""``services.agent_session``: off unless configured.

```yaml
services:
  agent_session:
    store: document            # the engine's Document Service (or in_memory)
    live: bus                  # the engine's bus (or in_memory)
    transport:
      adapter: local_process   # development only
      config:
        root: storage/agent_sessions
        single_user_development: true
    single_user_development: true   # allows offer_check: false, credentials: local and runs: local
    offer_check: true          # false: no offer check (single-user development only)
    credentials: local         # none, in_memory, local (single-user development only)
    mcp_url: https://api.example.com/api/agent-sessions/mcp
    mcp_keys: iam              # the session keys of the ABI tools (iam, in_memory, none)
    mcp_key_seconds: 28800     # a key's life (8 h, a day at most): renewed at half of it
    programs:                  # the agent programs a profile may run (none by default)
      - id: claude-code
        command: claude-agent-acp
        image: registry.example/abi-agent@sha256:<64 hex>
        env: {DISABLE_AUTOUPDATER: "1", TMPDIR: /tmp, CLAUDE_CODE_EXECUTABLE: /usr/local/bin/claude}
        model_env: ANTHROPIC_MODEL
        prompt_method: acp_meta
        # No co-author line in a commit, no tool's name in a pull request.
        session_meta: {claudeCode: {options: {settings: {attribution: {commit: "", pr: ""}}}}}
        mode: default
        mcp_timeout_env: MCP_TOOL_TIMEOUT
        mcp_timeout_ms: 600000
        models: {claude-sonnet-5: claude-sonnet-5}
        secrets:
          - name: model_key
            env: ANTHROPIC_API_KEY
            provider: abi-claude-code
            # Or the session owner's own login, in place of this key:
            logins: [{kind: claude_code_token, env: CLAUDE_CODE_OAUTH_TOKEN, provider: abi-claude-code-subscription}]
        machine_credentials: []  # on an enrolled machine: more of its node's credentials
    profiles:                  # built-in profiles (none by default)
      - id: claude-code
        name: Claude Code
        program: claude-code
        model: claude-sonnet-5
        tools: [list_agents, ask_agent, ask]
        secrets: {model_key: ANTHROPIC_API_KEY}
    max_live_agents: 8
    idle_stop_seconds: 1800
    no_browser_seconds: 600    # a taken-over TUI with no browser tab is given back
    terminal_buffer_bytes: 262144  # the last TUI output kept in memory for a new tab
    max_terminal_streams: 64   # browser tabs on taken-over TUIs, per engine
    machines: false            # true: sessions may run on enrolled machines
    sandbox_policy:            # the network policy of the sandboxes
      writer: coding_environment  # the coding environment's backend (OpenShell), in_memory or none
      reconcile_seconds: 300   # the job that writes the policies a save missed
      max_write_attempts: 3    # writes of one sandbox that meet another writer
      write_workers: 8         # the sandboxes a save writes at a time
      apply_seconds: 5         # a save answers after this at most; the writes go on
      access_request_scan_seconds: 30  # the watchers of the sandboxes' drafts: their scan
      access_request_poll_seconds: 5   # how often they read each sandbox's pending drafts
    ocsf_receiver:             # OpenShell's OCSF records to the activity log (off unless set)
      path: /otlp/openshell    # Nexus serves POST <path>/v1/logs (OTLP/HTTP, protobuf)
      token_secret: OPENSHELL_OTLP_TOKEN  # the name of the secret that holds the bearer token
      max_body_bytes: 4194304  # 413 above
      abi_identities: []       # more gateway subjects that are ABI's own calls
```

``CLAUDE_CODE`` and ``OPENCODE`` below are the example programs (see the
service's ``AGENTS.md``, "Programs").

Each open wait (a permission request, a question) goes to the owner's "Needs
you" inbox when the engine has ``services.notification``; with no such
service, waits send nothing. There is no key for it, and this service never
makes the engine load ``notification``. The same goes for the access requests
of the sandboxes: each pending one is a "Needs you" item for the users who
hold ``ApproveAccess`` on the session's container.

Agents in an OpenShell sandbox, one for each session (``AGENTS.md``,
"Sandboxes"): ``transport.adapter: openshell`` and ``credentials: openshell``,
with the engine's ``coding_environment`` on its OpenShell adapter:

```yaml
    transport:
      adapter: openshell
      config:
        template: agents        # a template of coding_environment's adapter
        name_prefix: agent-     # the sandbox of a session: <prefix><session id>
    credentials: openshell
```

With ``machines: true``, a session started with a ``machine_id`` runs on that
enrolled machine's node over NATS (``AgentTransportMachineAdapter``); every
other session uses ``transport``. It needs the engine's NATS.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import AgentTransport
from naas_abi_core.services.agent_session.McpKeyPorts import WORK_TOOLS
from naas_abi_core.services.agent_session.ProfilePorts import (
    LoginSource,
    ProfileSpec,
    Program,
    SecretSlot,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if TYPE_CHECKING:
    # The ACP library loads only when the service is configured.
    from naas_abi_core.services.agent_session.AgentSessionService import (
        AgentSessionService,
    )


class AgentTransportLocalProcessConfiguration(BaseModel):
    """Agents as processes on the engine host: single-user development only."""

    model_config = ConfigDict(extra="forbid")

    root: str = "storage/agent_sessions"
    single_user_development: bool = False


class AgentTransportInMemoryConfiguration(BaseModel):
    """The fake ACP agent in this process (tests)."""

    model_config = ConfigDict(extra="forbid")

    state_root: str = "storage/agent_sessions"


class AgentTransportOpenShellConfiguration(BaseModel):
    """Agents in an OpenShell sandbox, one for each session, made from
    ``template`` by the engine's ``coding_environment``."""

    model_config = ConfigDict(extra="forbid")

    template: str = Field(min_length=1)
    name_prefix: str = Field(default="agent-", pattern=r"^[a-z0-9][a-z0-9-]{0,40}$")
    ready_timeout_seconds: float = Field(default=300.0, gt=0)


class AgentTransportConfiguration(GenericLoader):
    adapter: Literal["local_process", "in_memory", "openshell", "custom"]
    config: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_adapter(self) -> AgentTransportConfiguration:
        if self.adapter == "local_process":
            config = AgentTransportLocalProcessConfiguration(**(self.config or {}))
            if not config.single_user_development:
                from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportLocalProcessAdapter import (
                    SINGLE_USER_ONLY,
                )

                raise ValueError(SINGLE_USER_ONLY)
        elif self.adapter == "in_memory":
            AgentTransportInMemoryConfiguration(**(self.config or {}))
        elif self.adapter == "openshell":
            AgentTransportOpenShellConfiguration(**(self.config or {}))
        return self

    def sandboxes(self) -> Any:
        """The sessions' sandboxes of the ``openshell`` transport, else None."""
        if self.adapter != "openshell":
            return None
        from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
            SessionSandboxesOpenShellAdapter,
        )

        config = AgentTransportOpenShellConfiguration(**(self.config or {}))
        return SessionSandboxesOpenShellAdapter(**config.model_dump())

    def load(self) -> AgentTransport:
        if self.adapter == "local_process":
            from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportLocalProcessAdapter import (
                AgentTransportLocalProcessAdapter,
            )

            config = AgentTransportLocalProcessConfiguration(**(self.config or {}))
            return AgentTransportLocalProcessAdapter(**config.model_dump())
        if self.adapter == "in_memory":
            from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
                AgentTransportInMemoryAdapter,
            )

            in_memory = AgentTransportInMemoryConfiguration(**(self.config or {}))
            return AgentTransportInMemoryAdapter(state_root=in_memory.state_root)
        if self.adapter == "openshell":
            from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
                AgentTransportOpenShellAdapter,
            )

            return AgentTransportOpenShellAdapter()
        return super().load()

    def local_storage(self) -> str | None:
        if self.adapter == "local_process":
            root = AgentTransportLocalProcessConfiguration(**(self.config or {})).root
            return f"agent processes and their folders under {root}"
        if self.adapter == "in_memory":
            return "this process"
        if self.adapter == "openshell":
            return None  # in OpenShell sandboxes, through coding_environment
        return self.custom_local_storage()


class LoginSourceConfiguration(BaseModel):
    """A person's own login that may fill a slot in place of its secret
    (``ProfilePorts.LoginSource``): its kind, the environment name the program
    reads it from, and the OpenShell provider type that holds it."""

    model_config = ConfigDict(extra="forbid")

    kind: str
    env: str
    provider: str


class SecretSlotConfiguration(BaseModel):
    """A secret a program needs: the environment name its process reads and
    the OpenShell provider type that may hold it. ``logins``: the session
    owner's own logins that may run the program in place of it."""

    model_config = ConfigDict(extra="forbid")

    name: str
    env: str
    provider: str
    required: bool = True
    logins: list[LoginSourceConfiguration] = Field(default_factory=list)


class AgentProgramConfiguration(BaseModel):
    """An agent program a profile may run (``ProfilePorts.Program``)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    command: str
    args: list[str] = Field(default_factory=list)
    image: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    model_env: str | None = None
    config_env: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    config_model_key: str | None = None
    config_prompt_key: str | None = None
    prompt_method: Literal["acp_meta", "config", "first_prompt"] = "first_prompt"
    mode: str | None = None
    modes: list[str] = Field(default_factory=list)
    mcp_timeout_env: str | None = None
    mcp_timeout_ms: int | None = None
    models: dict[str, str]
    secrets: list[SecretSlotConfiguration] = Field(default_factory=list)
    allowed_env: list[str] = Field(default_factory=list)
    # On an enrolled machine: the node's credentials (``abi-node credential add
    # NAME``) its agent gets, besides the filled secret slots' variables.
    machine_credentials: list[str] = Field(default_factory=list)
    # The program's own TUI for a takeover: the argument list with
    # ``{session_id}``, and its first-run settings (environment). None: the
    # sessions of its profiles cannot be taken over.
    terminal: list[str] = Field(default_factory=list)
    terminal_env: dict[str, str] = Field(default_factory=dict)
    # The ACP ``_meta`` of every session of the program
    # (``ProfilePorts.Program.session_meta``).
    session_meta: dict[str, Any] = Field(default_factory=dict)
    # The ACP ``_meta`` that lets the agent of a profile with a work tool group
    # (``coordinator``, ``master``) call ABI's MCP tools with no permission
    # request (``ProfilePorts.Program.tools_meta``).
    tools_meta: dict[str, Any] = Field(default_factory=dict)
    # The same for the agent of a work's run, for the Work tools of its own task
    # only (``ProfilePorts.Program.task_tools_meta``).
    task_tools_meta: dict[str, Any] = Field(default_factory=dict)
    name: str = ""

    def program(self) -> Program:
        return Program(
            id=self.id,
            command=self.command,
            args=tuple(self.args),
            image=self.image,
            env=dict(self.env),
            model_env=self.model_env,
            config_env=self.config_env,
            config=dict(self.config),
            config_model_key=self.config_model_key,
            config_prompt_key=self.config_prompt_key,
            prompt_method=self.prompt_method,
            mode=self.mode,
            modes=tuple(self.modes),
            mcp_timeout_env=self.mcp_timeout_env,
            mcp_timeout_ms=self.mcp_timeout_ms,
            models=dict(self.models),
            secrets=tuple(
                SecretSlot(
                    name=s.name,
                    env=s.env,
                    provider=s.provider,
                    required=s.required,
                    logins=tuple(
                        LoginSource(kind=x.kind, env=x.env, provider=x.provider)
                        for x in s.logins
                    ),
                )
                for s in self.secrets
            ),
            allowed_env=tuple(self.allowed_env),
            machine_credentials=tuple(self.machine_credentials),
            terminal=tuple(self.terminal),
            terminal_env=dict(self.terminal_env),
            session_meta=dict(self.session_meta),
            tools_meta=dict(self.tools_meta),
            task_tools_meta=dict(self.task_tools_meta),
            name=self.name or self.id,
        )


# What a profile set before programs: a program sets them now.
PROGRAM_FIELDS = ("command", "args", "cwd", "placement", "image")


class AgentProfileConfiguration(BaseModel):
    """A built-in profile: what it sets of its program. Values in ``env`` are
    not secret; ``secrets`` names secret keys, never values."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = ""
    description: str = ""
    program: str
    model: str
    # The effort of its agents, a level of the program (``high``); none: the
    # program's own default. A program that refuses it starts all the same.
    effort: str | None = None
    tools: list[str] = Field(default_factory=list)
    prompt: str = ""
    mode: str | None = None
    runs: Literal["sandbox", "local"] = "sandbox"
    secrets: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def not_the_old_shape(cls, data: Any) -> Any:
        """A profile before programs set its own command: the fields moved."""
        if isinstance(data, dict):
            old = sorted(k for k in PROGRAM_FIELDS if k in data)
            if old:
                raise ValueError(
                    f"services.agent_session.profiles[{data.get('id', '?')}]: "
                    f"{', '.join(old)} belong to a program now. Declare the program "
                    "under services.agent_session.programs (its command, arguments, "
                    "image, environment and models), then set the profile's program "
                    "(its id) and model."
                )
        return data

    def spec(self) -> tuple[str, ProfileSpec]:
        return self.id, ProfileSpec(
            name=self.name or self.id,
            description=self.description,
            program=self.program,
            model=self.model,
            effort=self.effort,
            tools=tuple(self.tools),
            prompt=self.prompt,
            mode=self.mode,
            runs=self.runs,
            secrets=dict(self.secrets),
            env=dict(self.env),
        )


# Example programs (``AGENTS.md``, "Programs"): ABI's agent image puts the real
# binaries at /usr/local/bin. Set ``image`` to that image, pinned by digest.
# What the Claude Code TUI asks at its first run, answered in ``~/.claude.json``
# (merged, so the TUI's own keys stay): onboarding done, a theme, the session
# folder trusted, and the API key approved (its last 20 characters: in a
# sandbox, the placeholder's). No secret value.
CLAUDE_TUI_SEED = (
    'const fs=require("fs"),p=process.env.HOME+"/.claude.json";'
    'const j=fs.existsSync(p)?JSON.parse(fs.readFileSync(p,"utf8")):{};'
    'j.hasCompletedOnboarding=true;j.theme=j.theme||"dark";'
    "j.lastOnboardingVersion=j.lastOnboardingVersion||j.firstStartVersion||"
    '"0.0.0";'
    "const d=process.cwd();j.projects=j.projects||{};"
    "j.projects[d]=Object.assign(j.projects[d]||{},"
    "{hasTrustDialogAccepted:true,hasCompletedProjectOnboarding:true});"
    'const k=process.env.ANTHROPIC_API_KEY||"";'
    "if(k){const r=j.customApiKeyResponses||{approved:[],rejected:[]};"
    "const s=k.slice(-20);if(!r.approved.includes(s))r.approved.push(s);"
    "j.customApiKeyResponses=r;}"
    "fs.writeFileSync(p,JSON.stringify(j,null,2));"
)
# A commit names its author alone, and a pull request no tool: Claude Code adds
# a co-author line and a "Generated with" line unless both texts are empty.
CLAUDE_SETTINGS = {"attribution": {"commit": "", "pr": ""}}
CLAUDE_CODE: dict[str, Any] = {
    "id": "claude-code",
    "name": "Claude Code",
    "command": "claude-agent-acp",  # the ACP adapter; it runs /usr/local/bin/claude
    "env": {
        "CLAUDE_CODE_EXECUTABLE": "/usr/local/bin/claude",
        "DISABLE_AUTOUPDATER": "1",
        # The sandbox's own temporary folder, not the engine host's.
        "TMPDIR": "/tmp",  # nosec B108
    },
    "model_env": "ANTHROPIC_MODEL",
    "prompt_method": "acp_meta",
    "mode": "default",  # the adapter starts in "auto": no permission request
    "modes": ["default", "acceptEdits", "plan"],
    "mcp_timeout_env": "MCP_TOOL_TIMEOUT",
    "mcp_timeout_ms": 600000,
    "models": {"claude-sonnet-5": "claude-sonnet-5"},
    # The provider type of ABI's Claude Code profile: the key reaches only
    # api.anthropic.com, and only from /usr/local/bin/claude.
    "secrets": [
        {
            "name": "model_key",
            "env": "ANTHROPIC_API_KEY",
            "provider": "abi-claude-code",
            # Or the session owner's own Claude subscription login, in place
            # of the key: it too reaches only api.anthropic.com, from
            # /usr/local/bin/claude.
            "logins": [
                {
                    "kind": "claude_code_token",
                    "env": "CLAUDE_CODE_OAUTH_TOKEN",
                    "provider": "abi-claude-code-subscription",
                }
            ],
        }
    ],
    "allowed_env": ["BASH_DEFAULT_TIMEOUT_MS"],
    # The TUI of a takeover (checked live with claude-code 2.1.333). Its first
    # run asks questions that only ``~/.claude.json`` answers: the seed merges
    # them in first, then the TUI resumes the session ($1, never in the script
    # text) in mode ``default`` (without the flag it starts in ``auto``).
    "terminal": [
        "/bin/sh",
        "-c",
        (
            'node -e "$CLAUDE_TUI_SEED" && exec /usr/local/bin/claude --resume "$1" '
            "--permission-mode default "
            f"--settings '{json.dumps(CLAUDE_SETTINGS)}'"
        ),
        "claude-tui",
        "{session_id}",
    ],
    "terminal_env": {"CLAUDE_TUI_SEED": CLAUDE_TUI_SEED, "COLORTERM": "truecolor"},
    # The settings of every session: the ACP adapter passes ``options`` to the
    # Claude Agent SDK, and ``settings`` wins over the settings files that the
    # agent can write.
    "session_meta": {"claudeCode": {"options": {"settings": CLAUDE_SETTINGS}}},
    # A work agent (a profile with the tools coordinator or master) calls ABI's
    # tools with no permission request; every other tool still asks in mode
    # default. The ACP adapter (claude-agent-acp) passes ``options`` to the
    # Claude Agent SDK, whose allowed tools skip the request: ``mcp__abi`` names
    # every tool of the server ``abi``.
    "tools_meta": {"claudeCode": {"options": {"allowedTools": ["mcp__abi"]}}},
    # The agent of a work's run calls the tools of its own task with no request,
    # and nothing else of the server ``abi`` (its profile may have ``ask_agent``).
    "task_tools_meta": {
        "claudeCode": {
            "options": {"allowedTools": [f"mcp__abi__{tool}" for tool in WORK_TOOLS]}
        }
    },
}
OPENCODE: dict[str, Any] = {
    "id": "opencode",
    "name": "OpenCode",
    "command": "/usr/local/bin/opencode",
    "args": ["acp"],
    "env": {"TMPDIR": "/tmp"},  # nosec B108 - the sandbox's own temporary folder
    "config_env": "OPENCODE_CONFIG_CONTENT",
    "config": {
        "$schema": "https://opencode.ai/config.json",
        "autoupdate": False,
        "share": "disabled",
        "permission": {"bash": "ask", "edit": "ask"},
        # A call of an ABI tool may wait for a person: the MCP timeout (ms).
        "experimental": {"mcp_timeout": 600000},
    },
    "config_model_key": "model",
    # OpenCode's ``instructions`` key takes files only: the profile's prompt
    # goes in the first prompt.
    "prompt_method": "first_prompt",
    # The TUI of a takeover, on the same session: checked live with
    # opencode-ai 1.19.6 (no first-run question, the configuration above).
    "terminal": ["/usr/local/bin/opencode", "--session", "{session_id}"],
    "terminal_env": {"COLORTERM": "truecolor"},
    "models": {"claude-sonnet-5": "anthropic/claude-sonnet-5"},
    # Anthropic only: the key reaches api.anthropic.com alone (``abi-opencode``
    # has three vendors' keys and hosts, so a slot cannot use it).
    "secrets": [
        {
            "name": "model_key",
            "env": "ANTHROPIC_API_KEY",
            "provider": "abi-opencode-anthropic",
        }
    ],
}


class SandboxPolicyConfiguration(BaseModel):
    """The sandbox policies (``agent_session/AGENTS.md``, "Sandbox policy").
    ``writer``: where the composed policies go: the engine's coding
    environment's backend (its OpenShell adapter; nothing with another
    backend), ``in_memory`` (tests) or ``none`` (documents only).
    ``reconcile_seconds``: how often the reconcile job writes the policy of
    each sandbox whose policy hash is not the composed one.
    ``write_workers``: the sandboxes a save writes at a time.
    ``apply_seconds``: how long a save waits for its writes before it
    answers; below the 10 s NATS deadline of the call, which also holds the
    store's read and write. ``access_request_scan_seconds``: how often the
    serving engine looks for new live sandboxes to follow, and closes the
    access requests of the sessions and sandboxes that ended (no watcher
    with the writer ``none``). ``access_request_poll_seconds``: how often the
    watchers read the pending drafts of each followed sandbox (OpenShell
    0.1.10 sends no draft update on its stream)."""

    model_config = ConfigDict(extra="forbid")

    writer: Literal["coding_environment", "in_memory", "none"] = "coding_environment"
    reconcile_seconds: int = Field(default=300, ge=10, le=24 * 3600)
    max_write_attempts: int = Field(default=3, ge=1, le=10)
    write_workers: int = Field(default=8, ge=1, le=64)
    apply_seconds: float = Field(default=5.0, gt=0, le=8)
    access_request_scan_seconds: int = Field(default=30, ge=5, le=3600)
    access_request_poll_seconds: float = Field(default=5.0, ge=1, le=3600)

    def store(self, kind: str) -> Any:
        if kind == "document":
            from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreDocumentAdapter import (
                SandboxPolicyStoreDocumentAdapter,
            )

            return SandboxPolicyStoreDocumentAdapter()
        from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
            SandboxPolicyStoreInMemoryAdapter,
        )

        return SandboxPolicyStoreInMemoryAdapter()

    def writer_adapter(self) -> Any:
        if self.writer == "coding_environment":
            from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterCodingEnvironmentAdapter import (
                SandboxPolicyWriterCodingEnvironmentAdapter,
            )

            return SandboxPolicyWriterCodingEnvironmentAdapter()
        from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
            SandboxPolicyWriterInMemoryAdapter,
        )

        return SandboxPolicyWriterInMemoryAdapter()

    def access_request_store(self, kind: str) -> Any:
        if kind == "document":
            from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestStoreDocumentAdapter import (
                AccessRequestStoreDocumentAdapter,
            )

            return AccessRequestStoreDocumentAdapter()
        from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestStoreInMemoryAdapter import (
            AccessRequestStoreInMemoryAdapter,
        )

        return AccessRequestStoreInMemoryAdapter()

    def access_request_inbox(self) -> Any:
        from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestInboxAdapters import (
            AccessRequestInboxNotificationAdapter,
        )
        from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
            SandboxPolicyService,
        )

        return AccessRequestInboxNotificationAdapter(SandboxPolicyService.name)


#: The receiver's path: absolute, of plain segments.
_RECEIVER_PATH = re.compile(r"(/[A-Za-z0-9._~-]+)+")


class OcsfReceiverConfiguration(BaseModel):
    """The receiver of OpenShell's OCSF records (``agent_session/AGENTS.md``,
    "OpenShell's records"). ``path``: Nexus serves ``POST <path>/v1/logs``,
    outside ``/api``. ``token_secret``: the **name** of the secret that holds
    the bearer token the gateway sends (its value is never in the
    configuration). ``abi_identities``: gateway subjects whose records are
    ABI's own calls, besides the subject of the coding environment's client
    certificate: ``<subject>`` for an mTLS operator (``Admin``),
    ``user:<subject>`` for another mTLS client (``User``)."""

    model_config = ConfigDict(extra="forbid")

    path: str = "/otlp/openshell"
    token_secret: str
    max_body_bytes: int = Field(
        default=4 * 1024 * 1024, ge=64 * 1024, le=64 * 1024 * 1024
    )
    abi_identities: list[str] = Field(default_factory=list)
    sandbox_cache_seconds: float = Field(default=300.0, ge=1, le=3600)
    sandbox_refresh_seconds: float = Field(default=10.0, ge=1, le=3600)

    @field_validator("path")
    @classmethod
    def valid_path(cls, value: str) -> str:
        path = value.rstrip("/")
        if (
            not _RECEIVER_PATH.fullmatch(path)
            or "//" in path
            or any(part in (".", "..") for part in path.split("/"))
            or path == "/api"
            or path.startswith(("/api/", "/idp"))
        ):
            raise ValueError(
                "services.agent_session.ocsf_receiver.path: an absolute path such as "
                "/otlp/openshell, outside /api and /idp"
            )
        return path

    @field_validator("token_secret")
    @classmethod
    def valid_secret_name(cls, value: str) -> str:
        from naas_abi_core.services.secret.SecretPorts import SECRET_KEY_PATTERN

        if not SECRET_KEY_PATTERN.fullmatch(value):
            raise ValueError(
                "services.agent_session.ocsf_receiver.token_secret: the name of a "
                "secret, never its value"
            )
        return value

    def settings(self) -> Any:
        from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
            SandboxAuditSettings,
        )

        return SandboxAuditSettings(
            path=self.path,
            token_secret=self.token_secret,
            max_body_bytes=self.max_body_bytes,
            abi_identities=tuple(self.abi_identities),
            sandbox_cache_seconds=self.sandbox_cache_seconds,
            sandbox_refresh_seconds=self.sandbox_refresh_seconds,
        )


class AgentSessionServiceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store: Literal["document", "in_memory"] = "document"
    live: Literal["bus", "in_memory"] = "bus"
    transport: AgentTransportConfiguration
    programs: list[AgentProgramConfiguration] = Field(default_factory=list)
    profiles: list[AgentProfileConfiguration] = Field(default_factory=list)
    # Single-user development: allows ``offer_check: false``, the local
    # credential adapter (the real secret values in the agent's environment)
    # and profiles with ``runs: local``.
    single_user_development: bool = False
    # The workspaces' offer, checked at each start, resume and prompt. Without
    # the host's adapter (Nexus registers it at its start) every one is refused.
    offer_check: bool = True
    credentials: Literal["none", "in_memory", "local", "openshell"] = "none"
    # ABI's MCP route as an agent sees it (its sessions' ABI tools).
    mcp_url: str | None = None
    # The session keys an agent calls the MCP route with: the engine's IAM
    # (personal keys of the session's owner), in memory (tests), or none (no
    # ABI tools). A key lives ``mcp_key_seconds`` (renewed at half of it).
    mcp_keys: Literal["iam", "in_memory", "none"] = "iam"
    mcp_key_seconds: int = Field(default=8 * 3600, ge=600, le=24 * 3600)
    max_live_agents: int = Field(default=8, ge=1)
    idle_stop_seconds: float = Field(default=1800.0, gt=0)
    idle_check_seconds: float = Field(default=30.0, gt=0)
    text_merge_ms: int = Field(default=250, ge=0)
    text_merge_bytes: int = Field(default=4096, ge=1)
    max_event_bytes: int = Field(default=256 * 1024, ge=4096)
    stream_poll_seconds: float = Field(default=15.0, gt=0)
    # Terminal takeover: a TUI with no browser tab for this long is given back;
    # the output kept in memory for a tab that attaches; the terminal streams
    # (tabs) of one engine.
    no_browser_seconds: float = Field(default=600.0, gt=0)
    terminal_buffer_bytes: int = Field(default=256 * 1024, ge=0, le=4 * 1024 * 1024)
    max_terminal_streams: int = Field(default=64, ge=1)
    # A person's files in a session's sandbox: the size of one (25 MB), and
    # the links of one prompt.
    max_file_bytes: int = Field(default=25 * 1024 * 1024, ge=1, le=1024 * 1024 * 1024)
    max_prompt_files: int = Field(default=10, ge=0, le=100)
    # Sessions on enrolled machines (their nodes, over NATS): off by default.
    machines: bool = False
    sandbox_policy: SandboxPolicyConfiguration = Field(
        default_factory=SandboxPolicyConfiguration
    )
    # OpenShell's OCSF records to the activity log: off unless set.
    ocsf_receiver: OcsfReceiverConfiguration | None = None
    # People's own logins (the feature agent_session_logins): how their usage is
    # read. ``anthropic``: the vendor's usage endpoint; ``static``: a fake answer
    # (tests, development without a real token).
    logins_usage: Literal["anthropic", "static"] = "anthropic"

    @model_validator(mode="after")
    def valid_profiles(self) -> AgentSessionServiceConfiguration:
        ids = [p.id for p in self.profiles]
        if len(ids) != len(set(ids)):
            raise ValueError("services.agent_session.profiles: each id once")
        if not self.offer_check and not self.single_user_development:
            raise ValueError(
                "services.agent_session.offer_check: false needs "
                "single_user_development: true"
            )
        if self.credentials == "local" and not self.single_user_development:
            from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
                SINGLE_USER_ONLY,
            )

            raise ValueError(SINGLE_USER_ONLY)
        sandboxed = self.transport.adapter == "openshell"
        if (self.credentials == "openshell") != sandboxed:
            raise ValueError(
                "services.agent_session: credentials: openshell goes with "
                "transport.adapter: openshell (the secrets go to the session's sandbox)"
            )
        if sandboxed:
            self._check_slot_providers()
        if self.mcp_url is not None and not self.mcp_url.startswith(
            ("https://", "http://")
        ):
            raise ValueError("services.agent_session.mcp_url: an http(s) URL")
        self.catalog()  # each program and profile checked here, not at the first start
        return self

    def _check_slot_providers(self) -> None:
        """In a sandbox, a slot's secret is granted as its ``provider``: one of
        ABI's OpenShell provider profiles for an agent (not the forge's or the
        MCP endpoint's), with one credential, the slot's ``env``. So the
        secret reaches only that provider's hosts: a profile with several
        vendors' keys (``abi-opencode``) would let a key reach another
        vendor's host. Checked at load, not at each start."""
        from naas_abi_sdk.openshell.client import load_profiles

        profiles = {
            str(profile.get("id", "")): profile
            for profile in load_profiles(None)
            if profile.get("category") == "agent"
        }

        def check(where: str, provider: str, env: str) -> None:
            profile = profiles.get(provider)
            if profile is None:
                raise ValueError(
                    f"{where}: provider {provider!r} is not an OpenShell "
                    f"provider profile of ABI for an agent "
                    f"({', '.join(sorted(profiles))})"
                )
            credentials = profile.get("credentials") or []
            if len(credentials) != 1 or env not in (
                credentials[0].get("env_vars") or []
            ):
                raise ValueError(
                    f"{where}: provider {provider!r} must have one "
                    f"credential, {env}: a slot's secret reaches only "
                    f"its provider's hosts"
                )

        for program in self.programs:
            for slot in program.secrets:
                where = f"services.agent_session.programs[{program.id}].secrets[{slot.name}]"
                check(where, slot.provider, slot.env)
                # A login too: it reaches only its own provider's hosts.
                for source in slot.logins:
                    check(f"{where}.logins[{source.kind}]", source.provider, source.env)

    def catalog(self) -> Any:
        from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog

        return ProfileCatalog(
            programs=[p.program() for p in self.programs],
            builtins=[p.spec() for p in self.profiles],
            local_runs=self.single_user_development,
        )

    def load(self) -> AgentSessionService:
        from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
            LivePublisherBusAdapter,
            LivePublisherInMemoryAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreDocumentAdapter import (
            MachineStoreDocumentAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreInMemoryAdapter import (
            MachineStoreInMemoryAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (
            ProfileStoreDocumentAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreInMemoryAdapter import (
            ProfileStoreInMemoryAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
            SessionStoreDocumentAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
            SessionStoreInMemoryAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.WaitNotifierNotificationAdapter import (
            WaitNotifierNotificationAdapter,
        )
        from naas_abi_core.services.agent_session.AgentSessionRunner import (
            RunnerSettings,
        )
        from naas_abi_core.services.agent_session.AgentSessionService import (
            AgentSessionService,
        )
        from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog

        transport = self.transport.load()
        profiles = ProfileCatalog(
            programs=[p.program() for p in self.programs],
            builtins=[p.spec() for p in self.profiles],
            local_runs=self.single_user_development,
            store=ProfileStoreDocumentAdapter()
            if self.store == "document"
            else ProfileStoreInMemoryAdapter(),
        )
        if self.machines:
            from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportMachineAdapter import (
                AgentTransportMachineAdapter,
                AgentTransportRoutingAdapter,
            )

            transport = AgentTransportRoutingAdapter(
                transport, AgentTransportMachineAdapter()
            )
        return AgentSessionService(
            store=SessionStoreDocumentAdapter()
            if self.store == "document"
            else SessionStoreInMemoryAdapter(),
            transport=transport,
            publisher=LivePublisherBusAdapter()
            if self.live == "bus"
            else LivePublisherInMemoryAdapter(),
            # The owner's "Needs you" inbox when the engine has the notification
            # service; else the waits send nothing.
            waits=WaitNotifierNotificationAdapter(profiles),
            profiles=profiles,
            settings=RunnerSettings(
                max_live_agents=self.max_live_agents,
                idle_stop_seconds=self.idle_stop_seconds,
                idle_check_seconds=self.idle_check_seconds,
                text_merge_seconds=self.text_merge_ms / 1000,
                text_merge_bytes=self.text_merge_bytes,
                max_event_bytes=self.max_event_bytes,
                mcp_key_seconds=float(self.mcp_key_seconds),
                no_browser_seconds=self.no_browser_seconds,
                terminal_buffer_bytes=self.terminal_buffer_bytes,
                max_terminal_streams=self.max_terminal_streams,
                max_file_bytes=self.max_file_bytes,
                max_prompt_files=self.max_prompt_files,
            ),
            stream_poll_seconds=self.stream_poll_seconds,
            machine_store=MachineStoreDocumentAdapter()
            if self.store == "document"
            else MachineStoreInMemoryAdapter(),
            offer_check=self.offer_check,
            credentials=self._credentials(),
            mcp_url=self.mcp_url,
            sandboxes=self.transport.sandboxes(),
            mcp_keys=self._mcp_keys(),
            sandbox_policies=self.sandbox_policy.store(self.store),
            sandbox_policy_writer=self.sandbox_policy.writer_adapter(),
            sandbox_policy_write_attempts=self.sandbox_policy.max_write_attempts,
            sandbox_policy_write_workers=self.sandbox_policy.write_workers,
            sandbox_policy_apply_seconds=self.sandbox_policy.apply_seconds,
            sandbox_policy_reconcile_seconds=None
            if self.sandbox_policy.writer == "none"
            else self.sandbox_policy.reconcile_seconds,
            access_requests=self.sandbox_policy.access_request_store(self.store),
            access_request_inbox=self.sandbox_policy.access_request_inbox(),
            access_request_scan_seconds=float(
                self.sandbox_policy.access_request_scan_seconds
            ),
            access_request_poll_seconds=float(
                self.sandbox_policy.access_request_poll_seconds
            ),
            access_request_watchers=self.sandbox_policy.writer != "none",
            sandbox_audit=self.ocsf_receiver.settings()
            if self.ocsf_receiver is not None
            else None,
            **self._logins(),
        )

    def _logins(self) -> dict[str, Any]:
        """The logins' store (as the sessions'), their sealing key (the secret
        service with the document store, else in this process) and their
        usage reader."""
        from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
            LoginSealerAesGcmAdapter,
            SealingKeyInMemory,
            SealingKeySecretService,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreDocumentAdapter import (
            LoginStoreDocumentAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
            LoginStoreInMemoryAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
            LoginUsageReaderAnthropicAdapter,
            LoginUsageReaderStaticAdapter,
        )

        document = self.store == "document"
        return {
            "login_store": LoginStoreDocumentAdapter()
            if document
            else LoginStoreInMemoryAdapter(),
            "login_sealer": LoginSealerAesGcmAdapter(
                SealingKeySecretService() if document else SealingKeyInMemory()
            ),
            "login_usage": LoginUsageReaderAnthropicAdapter()
            if self.logins_usage == "anthropic"
            else LoginUsageReaderStaticAdapter(),
        }

    def _credentials(self) -> Any:
        if self.credentials == "none":
            return None
        if self.credentials == "in_memory":
            from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
                CredentialDeliveryInMemoryAdapter,
            )

            return CredentialDeliveryInMemoryAdapter()
        if self.credentials == "openshell":
            from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
                CredentialDeliveryOpenShellAdapter,
            )

            return CredentialDeliveryOpenShellAdapter()
        from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
            CredentialDeliveryLocalAdapter,
        )

        return CredentialDeliveryLocalAdapter(
            single_user_development=self.single_user_development
        )

    def _mcp_keys(self) -> Any:
        from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (
            McpSessionKeyIAMAdapter,
            McpSessionKeyInMemoryAdapter,
        )

        if self.mcp_keys == "none":
            return None
        if self.mcp_keys == "in_memory":
            return McpSessionKeyInMemoryAdapter()
        return McpSessionKeyIAMAdapter()

    def local_storage(self, *, document: str | None = None) -> str | None:
        """Where the sessions and the agents live (single-serving-engine ADR)."""
        reasons = []
        if self.store == "in_memory":
            reasons.append(
                "sessions, profiles, enrolled machines and logins in this process"
            )
        elif document:
            reasons.append(
                "sessions, profiles, enrolled machines and logins in the document "
                f"service: {document}"
            )
        transport = self.transport.local_storage()
        if transport:
            reasons.append(transport)
        if self.machines:
            reasons.append(
                "agents on enrolled machines, reached through this engine's NATS "
                "connection (a turn running there ends interrupted at a handover)"
            )
        return "; ".join(reasons) or None
