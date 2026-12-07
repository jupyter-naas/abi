from typing import Literal
from urllib.parse import urlsplit

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
    config_model,
)
from naas_abi_core.engine.engine_configuration.utils.PydanticModelValidator import (
    pydantic_model_validator,
)
from naas_abi_core.engine.nats_credentials import rpc_client
from naas_abi_core.services.source_control.SourceControlPorts import (
    ISourceControlAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)


class SourceControlAdapterForgejoConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str  # e.g. https://forge.example.com
    admin_token: str  # "{{ secret.FORGEJO_ADMIN_TOKEN }}"
    organization: str = ""
    timeout: int = 30


class SourceControlAdapterGitLabConfiguration(BaseModel):
    """GitLab (gitlab.com or self-managed) over its REST API (v4), as one bot.

    source_control_adapter:
      adapter: "gitlab"
      config:
        api_url: "https://gitlab.com/api/v4"   # self-managed: https://<host>/api/v4
        token: "{{ secret.GITLAB_TOKEN }}"     # scope api: a bot user's personal
                                               # token, or a group access token
        group: ""        # set: ensure_repo and create_repo make projects there only;
                         # scope of list_repos
        repo_tokens: false   # true only where project access tokens exist
                             # (Premium, Ultimate, self-managed)
        timeout: 30
    """

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    api_url: str = "https://gitlab.com/api/v4"
    token: str = Field(min_length=1, repr=False)
    group: str = ""
    repo_tokens: bool = False
    timeout: int = Field(default=30, gt=0)

    @field_validator("api_url")
    @classmethod
    def _api_url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(
                "must be an http(s) URL, such as https://gitlab.com/api/v4"
            )
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("must hold no credentials, query or fragment")
        return value.strip()

    @field_validator("token")
    @classmethod
    def _token(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class SourceControlConfigurationError(Exception):
    """A source_control adapter configuration that cannot load. Not a
    ValueError on purpose: pydantic would wrap one, and its error text would
    then show the configuration given, a token included."""


def _gitlab_configuration(
    config: dict | None,
) -> SourceControlAdapterGitLabConfiguration:
    try:
        return SourceControlAdapterGitLabConfiguration.model_validate(config or {})
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in error['loc']) or 'config'}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise SourceControlConfigurationError(
            "Invalid configuration for services.source_control."
            f"source_control_adapter 'gitlab' adapter: {problems}"
        ) from None


class SourceControlAdapterInMemoryConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceControlAdapterLocalGitConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repos_root: str


class SourceControlAdapterNATSConfiguration(BaseModel):
    """Source control adapter NATS RPC client configuration.

    Talks to a remote ``SourceControlPrimaryAdapterNATS`` over NATS
    request/reply -- see naas_abi_core/proto/source_control/v1/source_control.proto.

    source_control_adapter:
      adapter: "nats_rpc"
      config:
        nats_url: "nats://127.0.0.1:4222"
        service_key: "{{ secret.ABI_UPSTREAM_SERVICE_KEY }}"
    """

    model_config = ConfigDict(extra="forbid")

    nats_url: str = "nats://127.0.0.1:4222"
    # A key of the upstream engine (abi_sk_...), exchanged for its tokens.
    service_key: str = Field(repr=False)


class SourceControlAdapterConfiguration(GenericLoader):
    adapter: Literal[
        "forgejo", "gitlab", "in_memory", "local_git", "nats_rpc", "custom"
    ]
    # Never in a repr: it holds the adapter's token.
    config: dict | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def validate_adapter(self) -> "SourceControlAdapterConfiguration":
        if self.adapter != "custom":
            assert self.config is not None, (
                "config is required if adapter is not custom"
            )

        if self.adapter == "forgejo":
            pydantic_model_validator(
                SourceControlAdapterForgejoConfiguration,
                self.config,
                "Invalid configuration for services.source_control."
                "source_control_adapter 'forgejo' adapter",
            )
        elif self.adapter == "gitlab":
            _gitlab_configuration(self.config)
        elif self.adapter == "in_memory":
            pydantic_model_validator(
                SourceControlAdapterInMemoryConfiguration,
                self.config or {},
                "Invalid configuration for services.source_control."
                "source_control_adapter 'in_memory' adapter",
            )
        elif self.adapter == "local_git":
            pydantic_model_validator(
                SourceControlAdapterLocalGitConfiguration,
                self.config,
                "Invalid configuration for services.source_control."
                "source_control_adapter 'local_git' adapter",
            )
        elif self.adapter == "nats_rpc":
            pydantic_model_validator(
                SourceControlAdapterNATSConfiguration,
                self.config,
                "Invalid configuration for services.source_control."
                "source_control_adapter 'nats_rpc' adapter",
            )

        return self

    def load(self) -> ISourceControlAdapter:
        if self.adapter == "forgejo":
            assert self.config is not None, "config is required for forgejo adapter"
            from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
                ForgejoAdapter,
            )

            return ForgejoAdapter(**self.config)
        elif self.adapter == "gitlab":
            from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
                GitLabAdapter,
            )

            return GitLabAdapter(**_gitlab_configuration(self.config).model_dump())
        elif self.adapter == "in_memory":
            from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
                InMemoryAdapter,
            )

            return InMemoryAdapter(**(self.config or {}))
        elif self.adapter == "local_git":
            assert self.config is not None, "config is required for local_git adapter"
            from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
                LocalGitAdapter,
            )

            return LocalGitAdapter(**self.config)
        elif self.adapter == "nats_rpc":
            assert self.config is not None, "config is required for nats_rpc adapter"
            from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
                SourceControlSecondaryAdapterNATSClient,
            )

            return rpc_client(SourceControlSecondaryAdapterNATSClient, **self.config)
        elif self.adapter == "custom":
            return super().load()
        else:
            raise ValueError(f"Unknown adapter: {self.adapter}")

    def local_storage(self) -> str | None:
        """Where the repositories live (single-serving-engine ADR)."""
        if self.adapter == "in_memory":
            return "this process"
        if self.adapter == "local_git":
            root = config_model(
                SourceControlAdapterLocalGitConfiguration, self.config
            ).repos_root
            return f"repositories under {root}"
        if self.adapter == "custom":
            return self.custom_local_storage()
        return None  # forgejo, gitlab; nats_rpc is another engine's


class SourceControlServiceConfiguration(BaseModel):
    source_control_adapter: SourceControlAdapterConfiguration

    def load(self) -> SourceControlService:
        return SourceControlService(adapter=self.source_control_adapter.load())
