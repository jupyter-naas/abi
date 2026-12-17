"""``services.work``: the work service (projects, the board, runs, workflows); off unless configured.

```yaml
services:
  work:
    lease_seconds: 30     # the work lease: one process serves
    sweep_seconds: 300    # how often the holder runs the sweep rules
    profiles:             # the agent_session profile of each agent provider (default: the provider's id)
      claude: claude-code # given when not set: Standard's agents start the built-in profile `claude-code`
    coordinator_profile: coordinator  # the profile of every coordinator's session (default: its provider's)
    master_profile: master            # the profile of every Master's session (default: its provider's)
```

A coordinator's or a Master's profile names the tool group `coordinator` or `master` (``agent_session`` profiles'
``tools``): its agent then calls the coordinator's or the Master's operations as MCP tools.

Its documents are in the engine's document service (namespace ``naas_abi_core.services.work``), its file bytes in
the engine's object storage, and who did what in the activity log. A run starts an agent session of
``services.agent_session`` (none configured: each start is refused) and hears its states on the bus. In NATS mode only the serving engine serves it;
without NATS, the API process (``Engine.serve_work``). Among those, the process that holds the work lease serves
(``services/work/host/lease.py``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from naas_abi_core.services.work.workflows.domain.standard import DEFAULT_PROFILES
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if TYPE_CHECKING:
    from naas_abi_core.services.work.WorkService import WorkService


class WorkServiceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lease_seconds: float = Field(default=30.0, ge=3.0)
    sweep_seconds: float = Field(default=300.0, gt=0)
    profiles: dict[str, str] = Field(
        default_factory=lambda: dict(DEFAULT_PROFILES), validate_default=True
    )
    coordinator_profile: str | None = Field(default=None, min_length=1)
    master_profile: str | None = Field(default=None, min_length=1)

    @field_validator("profiles", mode="after")
    @classmethod
    def with_default_profiles(cls, profiles: dict[str, str]) -> dict[str, str]:
        """The configured map on the default one: `claude` names `claude-code` unless the configuration names it."""
        return {**DEFAULT_PROFILES, **profiles}

    @model_validator(mode="after")
    def sweep_after_lease(self) -> WorkServiceConfiguration:
        if self.sweep_seconds < self.lease_seconds / 6:
            raise ValueError(
                "services.work.sweep_seconds: at least a sixth of lease_seconds"
            )
        return self

    def load(self) -> WorkService:
        """The service, not yet started: it builds its host on the engine's services when it starts."""
        from naas_abi_core.services.work.WorkService import WorkService

        return WorkService(
            lease_seconds=self.lease_seconds,
            sweep_seconds=self.sweep_seconds,
            profiles=self.profiles,
            coordinator_profile=self.coordinator_profile,
            master_profile=self.master_profile,
        )

    def local_storage(self, *, document: str | None = None) -> str | None:
        """Where its documents live (single-serving-engine ADR): the document service's."""
        if document:
            return f"projects, tasks and workflows in the document service: {document}"
        return None
