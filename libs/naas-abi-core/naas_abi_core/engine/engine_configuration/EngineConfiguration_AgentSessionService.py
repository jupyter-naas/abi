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
    profiles:
      - id: fake
        command: python
        args: ["-m", "naas_abi_core.services.agent_session.testing.fake_acp_agent"]
        mode: default
    max_live_agents: 8
    idle_stop_seconds: 1800
    machines: false            # true: sessions may run on enrolled machines
```

Each open wait (a permission request, a question) goes to the owner's "Needs
you" inbox when the engine has ``services.notification``; with no such
service, waits send nothing. There is no key for it, and this service never
makes the engine load ``notification``.

With ``machines: true``, a session started with a ``machine_id`` runs on that
enrolled machine's node over NATS (``AgentTransportMachineAdapter``); every
other session uses ``transport``. It needs the engine's NATS.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentTransport,
    Profile,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class AgentTransportConfiguration(GenericLoader):
    adapter: Literal["local_process", "in_memory", "custom"]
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
        return self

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
        return super().load()

    def local_storage(self) -> str | None:
        if self.adapter == "local_process":
            root = AgentTransportLocalProcessConfiguration(**(self.config or {})).root
            return f"agent processes and their folders under {root}"
        if self.adapter == "in_memory":
            return "this process"
        return self.custom_local_storage()


class AgentProfileConfiguration(BaseModel):
    """A static profile. Values in ``env`` are not secret: secrets never go in
    a profile."""

    model_config = ConfigDict(extra="forbid")

    id: str
    command: str
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None
    mode: str | None = None
    placement: dict[str, str] = Field(default_factory=dict)
    name: str = ""

    def profile(self) -> Profile:
        return Profile(
            id=self.id,
            command=self.command,
            args=tuple(self.args),
            env=dict(self.env),
            cwd=self.cwd,
            mode=self.mode,
            placement=dict(self.placement),
            name=self.name or self.id,
        )


class AgentSessionServiceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store: Literal["document", "in_memory"] = "document"
    live: Literal["bus", "in_memory"] = "bus"
    transport: AgentTransportConfiguration
    profiles: list[AgentProfileConfiguration] = Field(default_factory=list)
    max_live_agents: int = Field(default=8, ge=1)
    idle_stop_seconds: float = Field(default=1800.0, gt=0)
    idle_check_seconds: float = Field(default=30.0, gt=0)
    text_merge_ms: int = Field(default=250, ge=0)
    text_merge_bytes: int = Field(default=4096, ge=1)
    max_event_bytes: int = Field(default=256 * 1024, ge=4096)
    stream_poll_seconds: float = Field(default=15.0, gt=0)
    # Sessions on enrolled machines (their nodes, over NATS): off by default.
    machines: bool = False

    @model_validator(mode="after")
    def unique_profiles(self) -> AgentSessionServiceConfiguration:
        ids = [p.id for p in self.profiles]
        if len(ids) != len(set(ids)):
            raise ValueError("services.agent_session.profiles: each id once")
        return self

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
        from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
            SessionStoreDocumentAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
            SessionStoreInMemoryAdapter,
        )
        from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
            ProfileResolverStaticAdapter,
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

        transport = self.transport.load()
        profiles = ProfileResolverStaticAdapter(p.profile() for p in self.profiles)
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
            ),
            stream_poll_seconds=self.stream_poll_seconds,
            machine_store=MachineStoreDocumentAdapter()
            if self.store == "document"
            else MachineStoreInMemoryAdapter(),
        )

    def local_storage(self, *, document: str | None = None) -> str | None:
        """Where the sessions and the agents live (single-serving-engine ADR)."""
        reasons = []
        if self.store == "in_memory":
            reasons.append("sessions and enrolled machines in this process")
        elif document:
            reasons.append(
                f"sessions and enrolled machines in the document service: {document}"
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
